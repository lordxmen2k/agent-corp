"""Secrets loader — reads /etc/agent-corp/secrets.env (or any path in
AGENT_CORP_SECRETS_FILE) and exports every KEY=VALUE into os.environ
unless the variable is already set in the current environment.

This is the single entry point both the control plane and every Bot
runtime use to load API keys. It's deliberately tiny:

  - Only sets variables that aren't already set, so anything passed in
    via docker-compose env still wins.
  - Silently ignores missing files and malformed lines — secrets should
    never cause a process to fail to boot.
  - Logs (at INFO) how many keys it loaded so the user can confirm in
    the boot log.

The file format is the same .env syntax docker-compose understands:
KEY=VALUE, no quoting required for typical API tokens, blank lines and
lines starting with # are ignored.
"""
from __future__ import annotations

import logging
import os
from pathlib import Path

log = logging.getLogger("agent-corp.secrets")

_DEFAULT_PATHS = [
    Path(os.environ.get("AGENT_CORP_SECRETS_FILE", "/etc/agent-corp/secrets.env")),
    Path("/etc/agent-corp/secrets.env"),
    Path.home() / ".agent-corp" / "secrets.env",
    Path(__file__).resolve().parent.parent.parent / "config" / "secrets.env",
]


def load_secrets(verbose: bool = True) -> int:
    """Read the first existing secrets file and merge into os.environ.
    Returns the number of keys loaded. Already-set vars are not
    overwritten (env > file)."""
    loaded = 0
    for path in _DEFAULT_PATHS:
        if not path.is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except Exception as e:
            log.warning("secrets: cannot read %s: %s", path, e)
            continue
        for raw in text.splitlines():
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            if "=" not in line:
                continue
            key, _, value = line.partition("=")
            key = key.strip()
            value = value.strip().strip('"').strip("'")
            if not key:
                continue
            if key in os.environ and os.environ[key]:
                # env wins over file
                continue
            os.environ[key] = value
            loaded += 1
        if verbose:
            log.info("secrets: loaded %d keys from %s", loaded, path)
        break  # first existing file wins
    return loaded


def list_known_keys() -> list[str]:
    """Return the names of env vars that look like provider keys. Used
    by docker_ops to decide which os.environ entries to forward to a
    spawned Bot container."""
    return [k for k in os.environ if k.endswith("_API_KEY") and os.environ[k]]