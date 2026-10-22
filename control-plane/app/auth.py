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
