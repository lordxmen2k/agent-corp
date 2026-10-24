"""v2.2.132 operations: the spend gate, cancelling a job, notifications.

v2.2.132. Four things a control plane has to be able to do, and could
not:

* STOP spending -- ``/spend-gate`` says whether a company is over its
  floor, and ``/spend-gate/{id}/enforce`` closes the gate and stops
  the work that is already running.
* CANCEL a job -- ``POST /threads/{id}/cancel`` moves a running job to
  the terminal ``cancelled`` state and stops the runtime's job.
* TELL somebody -- ``/notify/config`` says where the webhook is,
  ``/notify/outbox`` shows what was dispatched (and what is still
  waiting), and ``/notify/flush`` drains the outbox now.
* SEE what is happening -- ``GET /api/metrics`` (in ``app.main``) is
  the Prometheus surface.

Every route here sits behind the global API key like every other
``/api`` route, and none of them is owner-only: none of them hands out
a secret. The notification endpoint's SIGNING SECRET is never
returned by ``/notify/config`` -- only whether one is set.
"""
from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, HTTPException, Request

log = logging.getLogger("agent-corp.v2132-ops")

router = APIRouter(prefix="/api/v2", tags=["v2.2.132"])


# --------------------------------------------------------------------------
# Cancel a job that is running
# --------------------------------------------------------------------------

@router.post("/threads/{thread_id}/cancel")
def cancel_job(thread_id: str, body: dict[str, Any] | None = None,
              request: Request = None):
    """Cancel a job.

    The job moves to the terminal state ``cancelled`` and the company
    runtime retires the job it was running, so the work stops rather
    than finishing in the background. A job that already finished (or
    was already cancelled) is refused with 409 -- cancelling a shipped
    job is not a thing, and saying so is better than pretending.

    Scoped (v2.2.133): a customer may cancel their OWN job and nobody
    else's. Cancelling another tenant's job is a 404, not a 403 -- the
    caller must not learn that it exists. Without this, the cancel
    route was the one hole in the tenant scoping: every other thread
    route was scoped, and this one was not.
    """
    from app.thread_dispatch import cancel_thread

    # The scope check comes FIRST: a caller must not be able to learn
    # anything about a job they do not own, not even that it exists.
    try:
        from app import tenancy
        from app.bot_models import get_bot_session
        with get_bot_session() as s:
            principal = tenancy.resolve_principal(request)
            tenancy.get_scoped_thread(s, thread_id, principal)
    except HTTPException:
        raise
    except Exception:  # noqa: BLE001
        # The scoping machinery is unavailable: refuse rather than serve
        # an unscoped route. A cancel that cannot be scoped is a cancel
        # that must not happen.
        log.exception("could not scope the cancel of %s", str(thread_id)[:8])
        raise HTTPException(503, "cannot verify job ownership right now")

    payload = body or {}
    reason = str(payload.get("reason") or "").strip()
    by = str(payload.get("by") or "operator").strip() or "operator"
    return cancel_thread(thread_id, reason=reason, by=by)


# --------------------------------------------------------------------------
# The spend gate
# --------------------------------------------------------------------------

@router.get("/spend-gate")
def list_spend_gates():
    """The gate decision for every company."""
    from app import budget_gate
    from app.db import Company, make_session

    with make_session() as s:
        ids = [c.id for c in s.query(Company).all()]
    return {"gates": [budget_gate.evaluate(cid) for cid in ids]}


@router.get("/spend-gate/{company_id}")
def spend_gate(company_id: str):
    """The gate decision for one company: the balance, the floor, and
    whether the gate is closed."""
    from app import budget_gate

    return budget_gate.evaluate(company_id)


@router.put("/spend-gate/{company_id}")
def set_spend_gate(company_id: str, body: dict[str, Any]):
    """Set the spend floor for one company.

    ``{"floor": 500, "enabled": true, "reason": "monthly cap"}``.
    A floor of 0 means "stop when the balance runs out".
    """
    from app import budget_gate

    floor = body.get("floor")
    if floor is not None:
        try:
            floor = float(floor)
        except (TypeError, ValueError):
            floor = None
    enabled = body.get("enabled")
    if enabled is not None:
        enabled = bool(enabled)
    reason = body.get("reason")
    return budget_gate.set_policy(company_id, floor=floor, enabled=enabled,
                                  reason=(str(reason) if reason is not None else None))


@router.post("/spend-gate/{company_id}/enforce")
def enforce_spend_gate(company_id: str):
    """Close the gate now, and stop the work the company is already doing.

    This is the manual version of what the periodic sweep does.
    """
    from app import budget_gate

    return budget_gate.enforce_company(company_id)


# --------------------------------------------------------------------------
# Notifications
# --------------------------------------------------------------------------

@router.get("/notify/config")
def notify_config():
    """Where the webhook is, and whether notifications are on.

    The signing secret is never returned -- only whether one is set.
    """
    from app import notify

    return notify.config()


@router.put("/notify/config")
def set_notify_config(body: dict[str, Any]):
    """Configure the webhook endpoint.

    ``{"url": "https://example.test/hook", "enabled": true,
    "secret": "shared-secret"}``.
    """
    from app import notify

    url = body.get("url")
    enabled = body.get("enabled")
    secret = body.get("secret")
    return notify.set_config(
        url=(str(url) if url is not None else None),
        enabled=(bool(enabled) if enabled is not None else None),
        secret=(str(secret) if secret is not None else None),
    )


@router.get("/notify/outbox")
def notify_outbox(limit: int = 50, status: str | None = None):
    """What was dispatched, and what is still waiting."""
    from app import notify

    rows = notify.outbox(limit=limit, status=status)
    return {"notifications": rows, "count": len(rows),
            "pending": notify.pending_count()}


@router.post("/notify/flush")
def flush_notifications():
    """Drain the outbox now (the background flusher does this too)."""
    from app import notify

    return notify.flush()
