"""API key authentication for the control plane.

v2.2.65. Every endpoint under ``/api`` was open. Anyone who could reach
the control plane could read every company's jobs, start jobs, spend
credits, read the deliverable files and see which providers are
configured. On a laptop that is a footnote; on a host with a port open
it is the whole product.

The key is OPTIONAL, and enforced only when it is configured:

* ``AGENT_CORP_API_KEY`` -- the key itself.
* ``AGENT_CORP_API_KEY_FILE`` -- a file holding the key (a mounted
  secret), which is the better way to pass one.

If neither is set, the API stays open, exactly as before. That is
deliberate: the product must still run on a laptop with nothing
configured, and a security control that has to be turned on before it
works is a control nobody turns on.

When a key IS configured, every ``/api`` request must carry it:

* ``X-API-Key: <key>``, or
* ``Authorization: Bearer <key>``.

The comparison is constant-time, so a wrong key cannot be found one
character at a time.

Where the key comes from in the live deployment
------------------------------------------------
``config/secrets.env`` is the ONE secrets file. It is mounted
read-only into the control-plane container at
``/etc/agent-corp/secrets.env`` and the boot-time secrets loader
exports every ``KEY=VALUE`` in it into the environment. So the
deployment wiring is one line in that file::

    AGENT_CORP_API_KEY=<the key>

with the control plane restarted afterwards (the environment is read
at boot). The same file carries ``MINIMAX_API_KEY`` for the company
runtime, so there is one place to edit and no second secret store.

A key that must never be committed lives in a file that is
gitignored; the repository only ever carries the NAME of the
variable, with an empty value.

The mode is never a secret: the API says which mode it is in
(``/api/v2/auth/key`` and ``/api/health``), and the boot log says it
too. A key is never logged, never put in an error message, and never
returned by any route except the owner-only key endpoint.

Customers (v2.1.31)
-------------------
The key above is the OPERATOR's key: one credential for the whole
control plane. A customer of the platform gets a credential of their
own -- issued by the operator, stored as a hash, and scoped to that
customer's own jobs.

Both credentials are presented the same way (``X-API-Key`` or
``Authorization: Bearer``). Which one it is decides what the caller
may see:

* the operator's key -- everything;
* a customer's key -- that customer's own jobs, and nothing else.

A customer's key opens the API but never opens it wider than that
customer, so a customer cannot read another customer's job by
guessing its id.
"""
from __future__ import annotations

import hashlib
import hmac
import os
import secrets
from pathlib import Path

# Paths that are NOT behind the key.
#
# The health check is how an orchestrator (or a container probe) knows
# the process is alive; making it need a credential means a probe that
# cannot read the key reports the service as down when it is up.
# Nothing here returns or changes anything.
OPEN_PREFIXES = ("/api/health", "/healthz", "/api/v2/health")

# The API surface that must never be open when a key is configured.
PROTECTED_PREFIX = "/api"

# The routes that are OWNER-ONLY.
#
# The control plane has ONE privileged credential: the API key. It is
# what the middleware checks for every ``/api`` route, and it is what
# an owner-only route checks again for itself -- a route that hands
# out the key must never be reachable without the credential that
# guards it.
#
# These paths are deliberately NOT in ``OPEN_PREFIXES``: adding one
# there would open the route for everyone.
OWNER_ONLY_PATHS = ("/api/v2/auth/key",)


def configured_key() -> str:
    """The configured API key, or "" when none is configured."""
    key = (os.environ.get("AGENT_CORP_API_KEY") or "").strip()
    if key:
        return key
    path = (os.environ.get("AGENT_CORP_API_KEY_FILE") or "").strip()
    if path:
        try:
            return Path(path).read_text(encoding="utf-8").strip()
        except OSError:
            return ""
    return ""


def auth_required() -> bool:
    """True when a key is configured, so every API call must carry it.

    This is the MODE of the API, and it is not a secret: the
    endpoints report it so an operator can see whether the product is
    open or closed without having to guess from a 401.
    """
    return bool(configured_key())


def _presented_key(headers) -> str:
    """The key the caller presented, if any."""
    raw = headers.get("x-api-key") or ""
    if not raw:
        auth = headers.get("authorization") or ""
        if auth.lower().startswith("bearer "):
            raw = auth[7:].strip()
    return raw.strip()


def presented_key(request) -> str:
    """The credential the caller presented, if any.

    The same header carries the operator's key and a customer's key;
    which one it is is decided by looking it up, not by guessing from
    the shape of the string.
    """
    headers = getattr(request, "headers", {}) or {}
    return _presented_key(headers)


def secret_matches(a: str, b: str) -> bool:
    """Constant-time comparison of two secrets.

    The bytes are compared, not the strings: ``hmac.compare_digest``
    refuses non-ASCII strings, and a header can carry anything, so a
    non-ASCII key would otherwise be a 500 instead of a refusal.
    """
    if not a or not b:
        return False
    return hmac.compare_digest(a.encode("utf-8"), b.encode("utf-8"))


# ---- customer credentials ------------------------------------------------
#
# A customer's key is generated, shown once, and stored as a HASH. The
# plaintext is never written down anywhere, so the database cannot
# leak it and the API never has to read it back.

CUSTOMER_KEY_PREFIX = "cust_"


def generate_customer_key() -> str:
    """A fresh customer key: 256 bits of entropy, URL-safe."""
    return CUSTOMER_KEY_PREFIX + secrets.token_urlsafe(32)


def customer_key_hash(key: str) -> str:
    """The stored form of a customer key: a SHA-256 hex digest."""
    return hashlib.sha256(str(key).encode("utf-8")).hexdigest()


def customer_for_key(key: str):
    """The customer a presented key belongs to, or None.

    The lookup is by the key's HASH, so the plaintext key is never
    stored and never has to be compared against a stored secret.

    None means "this key is not a customer's key": either it is
    nobody's, or it belongs to a customer whose key has been revoked.
    A database that cannot be read also answers None -- the caller
    then falls back to the operator's rules, which is what this
    control plane did before customers existed.
    """
    presented = (key or "").strip()
    if not presented:
        return None
    try:
        from app.bot_models import Customer, get_bot_session

        with get_bot_session() as s:
            row = (s.query(Customer)
                   .filter_by(api_key_hash=customer_key_hash(presented))
                   .first())
            if row is None:
                return None
            if (row.status or "active") != "active":
                return None
            return {
                "id": row.id,
                "display_name": row.display_name or "",
                "status": row.status or "active",
            }
    except Exception:  # noqa: BLE001
        return None


def check(request) -> str | None:
    """Return an error message when the request must be refused.

    ``None`` means the request may proceed.
    """
    path = str(getattr(getattr(request, "url", None), "path", "") or "")
    for prefix in OPEN_PREFIXES:
        if path == prefix or path.startswith(prefix + "/"):
            return None
    if not path.startswith(PROTECTED_PREFIX):
        return None
    key = configured_key()
    if not key:
        # No key configured: the API is open, as it always was.
        return None
    presented = presented_key(request)
    if not presented:
        return ("this API requires an API key. Send it as X-API-Key, or as "
                "Authorization: Bearer <key>.")
    if secret_matches(presented, key):
        return None
    # A customer's key is a credential too. It opens the API -- and it
    # opens it SCOPED to that customer's own jobs (the scoping happens
    # in the routes, through app.tenancy). It never opens it wider.
    if customer_for_key(presented) is not None:
        return None
    return "the API key is not valid."


def owner_ok(request) -> bool:
    """True when the caller holds the owner credential.

    The owner credential IS the API key: it is the only credential the
    control plane has for privileged routes, and the middleware
    already checks it for every ``/api`` path. An owner-only route
    checks it again here, so the route cannot be opened up by accident
    -- and the check is constant-time, like every other comparison of
    the key.

    A customer's key is NOT the owner credential, in either mode: a
    customer may read and run their own jobs, and may not read the
    operator's key or manage the operator's customers. With no key
    configured there is no credential to present and no secret to hand
    out, so the answer is "yes" and the route reports
    ``auth_required: false`` with an empty key. A control plane
    without a key configured stays OPEN, which is what a laptop
    install needs and what every existing test expects.
    """
    presented = presented_key(request)
    key = configured_key()
    if key:
        # A key IS configured: the owner credential is that key, and
        # nothing else is. A customer's key is not the owner's.
        return bool(presented) and secret_matches(presented, key)
    # Nothing configured: there is no credential to present and no
    # secret to hand out, so the answer is "yes" -- unless the caller
    # presented a CUSTOMER credential, which is never the owner's.
    if presented and customer_for_key(presented) is not None:
        return False
    return True
