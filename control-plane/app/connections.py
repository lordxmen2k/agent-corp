"""Provider connections: the provider CONNECTION as an operator-editable fact.

v2.2.158. The kernel speaks exactly TWO provider shapes, and it reads
them from the environment:

* ``MINIMAX_API_KEY`` + ``MINIMAX_BASE_URL``
* ``CUSTOM_API_KEY`` + ``CUSTOM_BASE_URL``

Until now those values came from the deployment's environment -- the
secrets file, then docker-compose, then the control plane, then the
company process. An operator could therefore not change a provider's
key or endpoint from the product's interface: the only way was to edit
a file outside the product and recreate the stack.

This module makes the connection a fact the operator can edit. It is
stored where the operator can edit it, the key is encrypted at rest,
and it reaches the company the same way the environment reaches it
today: as env vars, at spawn.

The rules here are the product's rules, not decoration:

* the key is encrypted at rest and is NEVER returned. ``key_hint`` is
  the only part of a key that ever leaves this process;
* ``key_source`` says where the key in force comes from -- the stored
  connection first, then the deployment's environment;
* a connection cannot be enabled without what it needs (a custom
  connection needs an endpoint; there is no default for one);
* a DISABLED connection contributes nothing to the company's env --
  not a key, not an endpoint.

``minimax`` and ``custom`` are the only built-in connections. Every
other provider name is a CUSTOM connection, which is an
OpenAI-compatible endpoint. The catalog's ~20 providers are not wires
the kernel has: they are models this product lists, not endpoints the
runtime can talk to.
"""
from __future__ import annotations

import logging
import os
import re
import time
from typing import Any

from app.bot_models import Connection, get_bot_session
from app.keys import decrypt, encrypt

log = logging.getLogger("agent-corp.connections")

# A provider name becomes an env var name, so it has to be a safe
# identifier: lowercase, no spaces, no dots.
PROVIDER_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")

# The two shapes the kernel speaks.
KIND_MINIMAX = "minimax"
KIND_OPENAI = "openai_compatible"
KINDS = (KIND_MINIMAX, KIND_OPENAI)

# The two BUILT-IN connections. They exist whether or not a row is
# stored, so the operator always sees the kernel's two wires -- even on
# a deployment that has never touched them.
BUILTIN_CONNECTIONS: tuple[dict[str, Any], ...] = (
    {
        "provider": "minimax",
        "label": "MiniMax",
        "kind": KIND_MINIMAX,
        "default_base_url": "https://api.minimax.io/v1",
        "probe_model": "MiniMax-M3.1-Flash",
    },
    {
        "provider": "custom",
        "label": "Custom (OpenAI-compatible)",
        "kind": KIND_OPENAI,
        # No default: the kernel reads CUSTOM_BASE_URL and there is
        # nothing to fall back on, so the custom wire has no endpoint
        # until the operator gives it one.
        "default_base_url": "",
        # No default model either: an OpenAI-compatible endpoint serves
        # models this product has never heard of. The operator names
        # the one to probe.
        "probe_model": "",
    },
)


class UnknownConnection(LookupError):
    """No such provider: not a built-in, and no stored connection."""


class InvalidConnection(ValueError):
    """The request breaks one of the rules."""


# ---- names -------------------------------------------------------------

def env_key_for(provider: str) -> str:
    """The env var the kernel reads this provider's key from."""
    return f"{provider.upper()}_API_KEY"


def env_base_url_for(provider: str) -> str:
    """The env var the kernel reads this provider's endpoint from."""
    return f"{provider.upper()}_BASE_URL"


def env_model_for(provider: str) -> str:
    """The env var that carries the MODEL this provider serves.

    v2.2.355. A connection names the model it serves (the model the
    operator's own server has loaded). The kernel has to be told that
    name to be able to ASK for it -- the local wire is the fallback the
    chain walks on to, and a link to a model nobody named is a link
    nobody asked for.
    """
    return f"{provider.upper()}_PROBE_MODEL"


def validate_provider(provider: Any) -> str:
    """The provider name, checked.

    The name becomes an env var name, so it has to be a safe
    identifier. The rejected value is not echoed back: an operator who
    pasted a key into the provider field must not see it in an error
    message, or in a log.
    """
    name = str(provider or "").strip()
    if not PROVIDER_NAME_RE.match(name):
        raise InvalidConnection(
            "a provider name must be a safe identifier: lowercase "
            "letters, digits, '-' and '_', starting with a letter or a "
            "digit.")
    return name


def _builtin(provider: str) -> dict[str, Any] | None:
    """The built-in definition for a provider, or None."""
    for entry in BUILTIN_CONNECTIONS:
        if entry["provider"] == provider:
            return entry
    return None


# ---- stored rows -------------------------------------------------------

def _row_values(row: Any) -> dict[str, Any]:
    """A stored row, as plain values.

    The session is closed before the values are handed back, so the
    caller never holds a detached ORM object.
    """
    return {
        "provider": str(row.provider),
        "label": str(row.label or ""),
        "kind": str(row.kind or ""),
        "base_url": str(row.base_url or ""),
        "api_key_enc": row.api_key_enc,
        "probe_model": str(row.probe_model or ""),
        "enabled": bool(row.enabled),
        "created_at": row.created_at,
        "updated_at": row.updated_at,
    }


def _read_row(provider: str) -> dict[str, Any] | None:
    """The stored row for a provider, or None."""
    with get_bot_session() as s:
        row = s.query(Connection).filter_by(provider=provider).first()
        return _row_values(row) if row is not None else None


def _all_rows() -> list[dict[str, Any]]:
    """Every stored row, as plain values."""
    with get_bot_session() as s:
        rows = s.query(Connection).order_by(Connection.provider).all()
        return [_row_values(row) for row in rows]


def _default_values(provider: str) -> dict[str, Any]:
    """What a connection of this provider looks like before it is
    stored."""
    builtin = _builtin(provider) or {}
    return {
        "label": str(builtin.get("label") or provider),
        "kind": str(builtin.get("kind") or KIND_OPENAI),
        "base_url": "",
        "probe_model": str(builtin.get("probe_model") or ""),
        # A connection starts enabled when it has an endpoint. The
        # custom wire has no default endpoint, so it starts disabled.
        "enabled": bool(_effective_base_url(provider, "")),
    }


def _effective_base_url(provider: str, stored_base: str = "") -> str:
    """The endpoint in force: the operator's stored one, else the
    deployment's env, else the built-in default."""
    stored = (stored_base or "").strip()
    if stored:
        return stored
    env = (os.environ.get(env_base_url_for(provider)) or "").strip()
    if env:
        return env
    builtin = _builtin(provider)
    return str((builtin or {}).get("default_base_url") or "")


def _stored_key(row: dict[str, Any] | None) -> str:
    """The stored key, in plaintext -- or "" when there is none.

    This is one of the two places in the product where a stored key is
    decrypted: the company's env at spawn, and the provider probe.
    """
    if not row or not row.get("api_key_enc"):
        return ""
    try:
        return decrypt(row["api_key_enc"])
    except Exception:
        # A key this control plane cannot decrypt (a master key from
        # another deployment) is not a key. Say so without saying
        # anything about the key itself.
        log.warning("connection %s has a key this control plane cannot decrypt",
                    row.get("provider"))
        return ""


def _key_hint(key: str) -> str:
    """The only part of a key that leaves this process: the first four
    characters, an ellipsis, the last four.

    A key too short for that to be a hint rather than the key itself
    gets no hint at all.
    """
    if not key or len(key) < 12:
        return ""
    return f"{key[:4]}...{key[-4:]}"


# ---- the public shape --------------------------------------------------

def _public(provider: str, row: dict[str, Any] | None) -> dict[str, Any]:
    """One connection, as the API returns it.

    It says everything an operator needs and NOTHING about the key
    itself: ``key_present`` says there is a key, ``key_source`` says
    where it came from, and ``key_hint`` is the only part of a stored
    key that ever leaves this process.
    """
    builtin = _builtin(provider)
    stored_key = _stored_key(row)
    env_key = (os.environ.get(env_key_for(provider)) or "").strip()
    if stored_key:
        key_source = "stored"
    elif env_key:
        key_source = "environment"
    else:
        key_source = "none"

    label = (str((row or {}).get("label") or "")
             or str((builtin or {}).get("label") or provider))
    kind = (str((row or {}).get("kind") or "")
            or str((builtin or {}).get("kind") or KIND_OPENAI))
    probe_model = (str((row or {}).get("probe_model") or "")
                   or str((builtin or {}).get("probe_model") or ""))

    if row is not None:
        enabled = bool(row["enabled"])
    else:
        enabled = bool(_effective_base_url(provider))

    return {
        "provider": provider,
        "label": label,
        "kind": kind,
        "base_url": _effective_base_url(provider, str((row or {}).get("base_url") or "")),
        "enabled": enabled,
        "key_present": bool(stored_key or env_key),
        "key_source": key_source,
        "key_hint": _key_hint(stored_key),
        "env_key": env_key_for(provider),
        "env_base_url": env_base_url_for(provider),
        "probe_model": probe_model,
        "builtin": builtin is not None,
        "updated_at": float((row or {}).get("updated_at") or 0.0),
    }


def list_connections() -> list[dict[str, Any]]:
    """Every connection: the two built-ins first, then the stored
    custom ones.

    The built-ins come first and are always there: they are the
    kernel's two wires, and the operator has to be able to see them on
    a deployment that has never touched them.
    """
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for builtin in BUILTIN_CONNECTIONS:
        provider = builtin["provider"]
        seen.add(provider)
        out.append(_public(provider, _read_row(provider)))
    for row in _all_rows():
        provider = row["provider"]
        if provider in seen:
            continue
        seen.add(provider)
        out.append(_public(provider, row))
    return out


def get_connection(provider: str) -> dict[str, Any]:
    """One connection, in the public shape."""
    name = validate_provider(provider)
    row = _read_row(name)
    if row is None and _builtin(name) is None:
        raise UnknownConnection(name)
    return _public(name, row)


def known(provider: str) -> bool:
    """True when this control plane knows the provider."""
    name = str(provider or "").strip()
    if _builtin(name) is not None:
        return True
    return _read_row(name) is not None


# ---- writing -----------------------------------------------------------

def upsert_connection(
    provider: Any,
    *,
    label: Any = None,
    kind: Any = None,
    base_url: Any = None,
    key: Any = None,
    enabled: Any = None,
    probe_model: Any = None,
) -> dict[str, Any]:
    """Create a connection, or change the fields this call carries.

    The fields the call does NOT carry are left alone: a call that
    only sets an endpoint must not throw away the key that is already
    stored.

    A connection cannot be enabled without what it needs. A custom
    connection with no endpoint is refused, because the kernel reads
    CUSTOM_BASE_URL and there is no default for it. The minimax wire
    has a default endpoint, so it is always enable-able.
    """
    name = validate_provider(provider)
    if kind is not None and str(kind) not in KINDS:
        raise InvalidConnection(
            "the kernel speaks two provider shapes: 'minimax' and "
            "'openai_compatible'.")
    with get_bot_session() as s:
        row = s.query(Connection).filter_by(provider=name).first()
        values = _row_values(row) if row is not None else _default_values(name)
        if label is not None:
            values["label"] = str(label)
        if kind is not None:
            values["kind"] = str(kind)
        if base_url is not None:
            values["base_url"] = str(base_url).strip()
        if probe_model is not None:
            values["probe_model"] = str(probe_model).strip()
        if enabled is not None:
            values["enabled"] = bool(enabled)
        elif row is None:
            # A connection that is being created starts enabled when it
            # has an endpoint. The custom wire has no default endpoint,
            # so it starts disabled.
            values["enabled"] = bool(_effective_base_url(name, values["base_url"]))
        if key is not None:
            text = str(key)
            values["api_key_enc"] = encrypt(text) if text.strip() else None

        if values["enabled"] and not _effective_base_url(name, values["base_url"]):
            raise InvalidConnection(
                "this connection cannot be enabled without an endpoint: "
                "the kernel reads the base URL from the environment and "
                "there is no default for it.")

        if row is None:
            row = Connection(provider=name)
            s.add(row)
        row.label = values["label"]
        row.kind = values["kind"]
        row.base_url = values["base_url"]
        row.probe_model = values["probe_model"]
        row.enabled = values["enabled"]
        if key is not None:
            row.api_key_enc = values["api_key_enc"]
        row.updated_at = time.time()
        s.commit()
    return _public(name, _read_row(name))


def set_key(provider: str, key: Any) -> dict[str, Any]:
    """Store the provider's key, encrypted at rest.

    The key is never returned and never logged. The connection that
    gets it is created if it does not exist yet.
    """
    name = validate_provider(provider)
    text = str(key or "")
    if not text.strip():
        raise InvalidConnection("the key is empty.")
    if not known(name):
        raise UnknownConnection(name)
    with get_bot_session() as s:
        row = s.query(Connection).filter_by(provider=name).first()
        if row is None:
            values = _default_values(name)
            row = Connection(
                provider=name,
                label=values["label"],
                kind=values["kind"],
                base_url=values["base_url"],
                probe_model=values["probe_model"],
                enabled=values["enabled"],
            )
            s.add(row)
        row.api_key_enc = encrypt(text)
        row.updated_at = time.time()
        s.commit()
    return _public(name, _read_row(name))


def clear_key(provider: str) -> dict[str, Any]:
    """Forget the provider's stored key.

    The key in force afterwards is the deployment's env key, if there
    is one: clearing a stored key does not take the deployment's key
    away.
    """
    name = validate_provider(provider)
    if not known(name):
        raise UnknownConnection(name)
    with get_bot_session() as s:
        row = s.query(Connection).filter_by(provider=name).first()
        if row is not None:
            row.api_key_enc = None
            row.updated_at = time.time()
            s.commit()
    return _public(name, _read_row(name))


def delete_connection(provider: str) -> None:
    """Forget a stored connection.

    A CUSTOM connection is gone. A built-in one goes back to its
    defaults: the stored key is cleared, the endpoint is the default
    again, and it is enabled again. The built-in itself does not
    disappear -- the kernel has that wire whether the operator likes it
    or not.
    """
    name = validate_provider(provider)
    if not known(name):
        raise UnknownConnection(name)
    with get_bot_session() as s:
        row = s.query(Connection).filter_by(provider=name).first()
        if row is not None:
            s.delete(row)
            s.commit()


# ---- delivery ----------------------------------------------------------

def effective_key(provider: str) -> str:
    """The key in force for a provider: the stored one, else the
    deployment's env key.

    The plaintext, because the caller is about to use it: the company
    process needs the real key, and the probe needs to authenticate.
    """
    name = validate_provider(provider)
    stored = _stored_key(_read_row(name))
    if stored:
        return stored
    return (os.environ.get(env_key_for(name)) or "").strip()


def spawn_env() -> dict[str, str]:
    """The environment the company must run under.

    Every ENABLED connection contributes its key and its endpoint. A
    DISABLED connection contributes nothing at all -- not a key, not an
    endpoint -- because "disabled" means the operator took it out of
    the wiring.

    The key here is the DECRYPTED plaintext: the company process needs
    the real key to call the provider. It is stored encrypted at rest,
    and this is one of the two places it is ever decrypted (the other
    is the provider probe).
    """
    out: dict[str, str] = {}
    for conn in list_connections():
        if not conn["enabled"]:
            continue
        key = _stored_key(_read_row(conn["provider"]))
        if not key:
            key = (os.environ.get(conn["env_key"]) or "").strip()
        if key:
            out[conn["env_key"]] = key
        if conn["base_url"]:
            out[conn["env_base_url"]] = conn["base_url"]
        if conn["probe_model"]:
            out[env_model_for(conn["provider"])] = conn["probe_model"]
    return out
