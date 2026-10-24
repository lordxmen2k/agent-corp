"""Tenant scoping for the v2 API: who is calling, and what they may see.

v2.1.31. The control plane had ONE identity -- the operator's API
key -- and ONE shared view of the work: ``GET /api/v2/threads``
returned every job of every company to whoever asked, and
``POST /api/v2/threads`` wrote a job with no owner at all. A paying
customer could not be represented, and one customer would have seen
another customer's jobs.

This module is where that hole is closed, and it is the ONLY place
that decides what a caller may see:

* a ``Principal`` is the caller's identity: the operator, or one
  customer;
* ``scope_threads`` narrows a query to the jobs that principal owns;
* ``get_scoped_thread`` fetches ONE job, and answers 404 -- not 403 --
  when the job is not the caller's. A caller must not be able to tell
  "this job does not exist" from "this job belongs to somebody else",
  because that difference IS the leak.

Ownership is the ``owner_user_id`` column that jobs already carry.
The operator's rows say ``"local"``; a customer's rows say the
customer's id. One column, two kinds of owner -- the same column the
dashboard and the kernel already read, so there is no parallel
concept to keep in step.

THE OPEN MODE
-------------
The API is open when no key is configured, and it stays open: that is
the laptop install, and every existing test depends on it. In that
mode a request that presents NO credential is the operator (it always
was). A request that presents a CUSTOMER credential is that customer,
and is scoped to that customer's jobs -- so turning the operator's key
on is not what makes the scoping work; presenting the customer's key
is. What the operator's key does is decide who is ALLOWED to present
a customer credential at all: with it configured, a customer credential
is the only way in, and no credential is refused.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from fastapi import HTTPException

from app import auth as api_auth
from app.bot_models import Customer, Thread, get_bot_session

# The owner id the operator's own rows carry. It is what every row
# said before customers existed, and it stays the operator's id.
OPERATOR_OWNER = "local"


@dataclass(frozen=True)
class Principal:
    """Who is calling.

    ``kind`` is ``"operator"`` or ``"customer"``. A customer always
    carries a ``customer_id``; the operator never does.
    """

    kind: str
    customer_id: str | None = None
    display_name: str = ""

    @property
    def is_operator(self) -> bool:
        return self.kind == "operator"

    @property
    def is_customer(self) -> bool:
        return self.kind == "customer"

    @property
    def owner_user_id(self) -> str:
        """The ``owner_user_id`` this caller writes on a row it creates."""
        if self.is_operator:
            return OPERATOR_OWNER
        return self.customer_id or OPERATOR_OWNER

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "customer_id": self.customer_id,
            "display_name": self.display_name,
        }


OPERATOR = Principal(kind="operator", display_name="owner")


def resolve_principal(request) -> Principal:
    """The identity behind this request.

    The credential is looked up, never guessed:

    * the operator's key (when one is configured) -> the operator;
    * a customer's key -> that customer;
    * no credential, or a key that is nobody's -> the operator, which
      is the open mode this product has always had.
    """
    presented = api_auth.presented_key(request)
    if not presented:
        return OPERATOR
    operator_key = api_auth.configured_key()
    if operator_key and api_auth.secret_matches(presented, operator_key):
        return OPERATOR
    cred = api_auth.customer_for_key(presented)
    if cred:
        return Principal(
            kind="customer",
            customer_id=str(cred.get("id") or ""),
            display_name=str(cred.get("display_name") or ""),
        )
    return OPERATOR


def require_operator(principal: Principal) -> None:
    """Refuse a customer.

    The operator's routes -- managing customers, reading the
    operator's key -- are the operator's, in both modes. A customer
    credential is not a way into them.
    """
    if principal.is_operator:
        return
    raise HTTPException(
        403, "this route needs the operator credential, not a customer's")


def scope_threads(query, principal: Principal):
    """The thread query, narrowed to what the caller may see."""
    if principal.is_operator:
        return query
    return query.filter(Thread.owner_user_id == (principal.customer_id or ""))


def get_scoped_thread(session, thread_id: str, principal: Principal) -> Thread:
    """Fetch one thread, if the caller may see it.

    404, not 403: a 403 would tell the caller that the job EXISTS and
    belongs to somebody else, which is exactly the thing a customer
    must not learn.
    """
    q = session.query(Thread).filter_by(id=thread_id)
    if not principal.is_operator:
        q = q.filter(Thread.owner_user_id == (principal.customer_id or ""))
    thread = q.first()
    if thread is None:
        raise HTTPException(404, "thread not found")
    return thread


def visible_thread_ids(session, principal: Principal) -> set[str]:
    """The ids of the threads the caller may see.

    Used where a route is about something that BELONGS to a thread
    (an approval, say) rather than being a thread itself.
    """
    q = session.query(Thread.id)
    if not principal.is_operator:
        q = q.filter(Thread.owner_user_id == (principal.customer_id or ""))
    return {row[0] for row in q.all()}


# ---- customers -----------------------------------------------------------


def _now() -> float:
    return datetime.now().timestamp()


def customer_to_dict(row: Customer) -> dict[str, Any]:
    """A customer, without its credential.

    The hash and the key are both absent: the key is shown once, when
    it is issued, and the hash is not a credential either.
    """
    return {
        "id": row.id,
        "display_name": row.display_name or "",
        "status": row.status or "active",
        "api_key_prefix": row.api_key_prefix or "",
        "created_at": row.created_at,
        "updated_at": row.updated_at,
    }


def create_customer(display_name: str) -> tuple[dict[str, Any], str]:
    """Create a customer and issue its key.

    Returns the customer and the key. The key is returned ONCE -- the
    control plane keeps only its hash, so there is no way to read it
    back later, by design.
    """
    name = (display_name or "").strip()
    if not name:
        raise HTTPException(400, "display_name is required")
    api_key = api_auth.generate_customer_key()
    customer_id = "cust_" + uuid.uuid4().hex[:12]
    now = _now()
    with get_bot_session() as s:
        row = Customer(
            id=customer_id,
            display_name=name,
            api_key_hash=api_auth.customer_key_hash(api_key),
            api_key_prefix=api_key[:12],
            status="active",
            created_at=now,
            updated_at=now,
        )
        s.add(row)
        s.commit()
        out = customer_to_dict(row)
    return out, api_key


def list_customers() -> list[dict[str, Any]]:
    """Every customer, oldest first, without credentials."""
    with get_bot_session() as s:
        rows = (s.query(Customer)
                .order_by(Customer.created_at.asc())
                .all())
        return [customer_to_dict(r) for r in rows]


def get_customer(customer_id: str) -> dict[str, Any]:
    """One customer, without its credential."""
    with get_bot_session() as s:
        row = s.query(Customer).filter_by(id=customer_id).first()
        if row is None:
            raise HTTPException(404, "customer not found")
        return customer_to_dict(row)


def revoke_customer(customer_id: str) -> dict[str, Any]:
    """Revoke a customer's key.

    The customer's jobs stay theirs -- they were paid for, and the
    history is real. What stops working is the credential.
    """
    with get_bot_session() as s:
        row = s.query(Customer).filter_by(id=customer_id).first()
        if row is None:
            raise HTTPException(404, "customer not found")
        row.status = "revoked"
        row.updated_at = _now()
        s.commit()
        out = customer_to_dict(row)
    return out


def rotate_customer_key(customer_id: str) -> tuple[dict[str, Any], str]:
    """Issue a new key for a customer, and kill the old one."""
    api_key = api_auth.generate_customer_key()
    with get_bot_session() as s:
        row = s.query(Customer).filter_by(id=customer_id).first()
        if row is None:
            raise HTTPException(404, "customer not found")
        row.api_key_hash = api_auth.customer_key_hash(api_key)
        row.api_key_prefix = api_key[:12]
        row.status = "active"
        row.updated_at = _now()
        s.commit()
        out = customer_to_dict(row)
    return out, api_key
