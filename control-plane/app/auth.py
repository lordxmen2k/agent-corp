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
"""
from __future__ import annotations

import hmac
import os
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
    presented = _presented_key(getattr(request, "headers", {}) or {})
    if not presented:
        return ("this API requires an API key. Send it as X-API-Key, or as "
                "Authorization: Bearer <key>.")
    if not hmac.compare_digest(presented, key):
        return "the API key is not valid."
    return None


def owner_ok(request) -> bool:
    """True when the caller holds the owner credential.

    The owner credential IS the API key: it is the only credential the
    control plane has for privileged routes, and the middleware
    already checks it for every ``/api`` path. An owner-only route
    checks it again here, so the route cannot be opened up by accident
    -- and the check is constant-time, like every other comparison of
    the key.

    With no key configured there is no credential to present and no
    secret to hand out, so the answer is "yes" and the route reports
    ``auth_required: false`` with an empty key. A control plane
    without a key configured stays OPEN, which is what a laptop
    install needs and what every existing test expects.
    """
    key = configured_key()
    if not key:
        return True
    presented = _presented_key(getattr(request, "headers", {}) or {})
    if not presented:
        return False
    return hmac.compare_digest(presented, key)
