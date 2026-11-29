"""WHICH PROVIDER A MODEL BELONGS TO, AND WHICH LINKS A CHAIN MAY CARRY.

v2.2.355. TWO CONTRACTS, ONE READER EACH.

* ``provider_for_model(model_id)`` -- the provider that serves a model
  id. The prefix tables live HERE, and ``RealModelClient._classify``
  delegates to this function, so the tables are read in exactly one
  place.

* ``effective_chain(entries, env)`` -- the chain a role may use, given
  the environment the company runs under.

THE RULE: THE ENVIRONMENT IS THE WIRING.

A provider is wired in a company exactly when its key is in that
company's environment, because the control plane delivers the key of
an ENABLED connection and delivers NOTHING at all for a DISABLED one.
So the chain a role may use is decided by the environment, and the
three configurations an operator can set are three answers of ONE
rule:

* BOTH enabled -- the cloud links come first, in the order the
  operator gave them, and the LOCAL wire is the LAST link. When the
  cloud does not answer, the chain walks on to the model the operator
  runs on their own machine.
* ONLY LOCAL enabled -- every cloud link is dropped, so the local
  model is the only link left, and it is what the role talks to.
* ONLY CLOUD enabled -- the local wire is not wired, so there is no
  local link, and the chain is the cloud's.

A link whose provider is NOT wired is DROPPED, not tried: there is no
key for it, so the call could only come back "missing key", and the
company would spend a turn learning what the operator already said.

THE LOCAL WIRE IS THE ``custom`` PROVIDER.

``custom:`` is the OpenAI-compatible endpoint an operator runs on
their own machine (llama-server, LM Studio, vLLM, Ollama's compat
layer). It is the SECOND wire the kernel speaks, after the cloud, and
it is the fallback: the cloud is asked first because it is the better
model, and the local wire answers when the cloud does not.

The model the local wire serves is named by the operator on the
connection, and the control plane delivers that name with the rest of
the connection (``CUSTOM_PROBE_MODEL``). The kernel never guesses it:
a link to a model the endpoint does not serve is a dead link, and the
kernel has machinery for that -- but a link to a model that was never
named is a link nobody asked for.
"""
from __future__ import annotations

import os
from typing import Any, Mapping, Sequence

# ---- the prefix tables -------------------------------------------------
#
# v2.2.355. These tables MOVED here from ``RealModelClient`` so that
# the chain composer and the model client read the SAME facts. The
# order of the checks is the order they had: the first match wins, and
# a model that matches nothing is OpenAI's.

OPENAI_PREFIXES = ("gpt-", "o1", "o3", "o4", "gpt-image", "sora", "dall-e")
ANTHROPIC_PREFIXES = ("claude-",)
GOOGLE_PREFIXES = ("gemini-", "imagen-", "veo-", "nano-")
MINIMAX_PREFIXES = (
    "minimax-", "hailuo", "speech-", "abab-",
    "image-", "music-", "lyrics-",
    "voice-", "rapid-",
    "api-vlm", "web-search", "web_search",
)
OPENAI_COMPAT_PREFIXES = ("custom:",)  # explicit OpenAI-compat endpoint

#: The provider of the LOCAL wire.
LOCAL_PROVIDER = "custom"

#: The env var each provider's key is read from. This is the kernel's
#: OWN map -- the control plane spells the same convention out again
#: for its own reader, because the control plane must be able to
#: answer "is this provider live?" without importing the kernel.
PROVIDER_KEY_ENV = {
    "openai": "OPENAI_API_KEY",
    "anthropic": "ANTHROPIC_API_KEY",
    "google": "GOOGLE_API_KEY",
    "minimax": "MINIMAX_API_KEY",
    "custom": "CUSTOM_API_KEY",
}

#: The env var that carries the model a connection serves.
PROVIDER_MODEL_ENV = {
    "custom": "CUSTOM_PROBE_MODEL",
}


def provider_for_model(model_id: str) -> str:
    """The provider that serves this model id.

    ``custom:`` is the OpenAI-compatible wire, so ``custom:foo`` is
    served by the ``custom`` provider and asks the endpoint for
    ``foo``.
    """
    m = (model_id or "").lower()
    if m.startswith(OPENAI_PREFIXES):
        return "openai"
    if m.startswith(ANTHROPIC_PREFIXES):
        return "anthropic"
    if m.startswith(GOOGLE_PREFIXES):
        return "google"
    if m.startswith(MINIMAX_PREFIXES):
        return "minimax"
    if m.startswith(OPENAI_COMPAT_PREFIXES):
        return "custom"
    return "openai"  # default


def env_key_for(provider: str) -> str:
    """The env var this provider's key is read from."""
    return PROVIDER_KEY_ENV.get(provider) or f"{provider.upper()}_API_KEY"


def env_base_url_for(provider: str) -> str:
    """The env var this provider's endpoint is read from."""
    return f"{provider.upper()}_BASE_URL"


def env_model_for(provider: str) -> str:
    """The env var that carries the model this provider serves."""
    return PROVIDER_MODEL_ENV.get(provider) or f"{provider.upper()}_PROBE_MODEL"


def key_for(provider: str, env: Mapping[str, str] | None = None) -> str | None:
    """The provider's key, or None when there is none.

    None means "this kernel cannot read a key for that provider" --
    which is different from "the key is the empty string".
    """
    name = PROVIDER_KEY_ENV.get(provider)
    if not name:
        return None
    environ = os.environ if env is None else env
    return (environ.get(name) or "").strip() or None


def provider_is_wired(provider: str, env: Mapping[str, str] | None = None) -> bool:
    """True when this provider can actually be called.

    A provider is wired when its KEY is in the environment: that is
    what the control plane delivers for an ENABLED connection, and
    what it withholds for a DISABLED one.

    The local wire also needs its ENDPOINT. An OpenAI-compatible
    server has no default address -- there is nothing to fall back on
    -- so a key without an endpoint is not a wire, it is half a wire.
    """
    environ = os.environ if env is None else env
    if not key_for(provider, environ):
        return False
    if provider == LOCAL_PROVIDER:
        return bool((environ.get(env_base_url_for(provider)) or "").strip())
    return True


def local_model(env: Mapping[str, str] | None = None) -> str:
    """The model the local wire serves, as a model id, or "".

    The id carries the ``custom:`` prefix, because that is how the
    kernel is told which wire to ask. A name the operator already
    prefixed is left alone.
    """
    environ = os.environ if env is None else env
    name = (environ.get(env_model_for(LOCAL_PROVIDER)) or "").strip()
    if not name:
        return ""
    if name.lower().startswith(LOCAL_PROVIDER + ":"):
        return name
    return f"{LOCAL_PROVIDER}:{name}"


def effective_chain(
    entries: Sequence[Mapping[str, Any]] | None,
    env: Mapping[str, str] | None = None,
) -> list[dict[str, Any]]:
    """The chain a role may use, given the environment it runs under.

    Three rules, and they are the whole contract:

    1. a link whose provider is NOT wired is DROPPED;
    2. the links that survive keep the order the operator gave them,
       so the cloud stays FIRST;
    3. the local wire is the LAST link: when the cloud does not
       answer, the chain walks on to the operator's own machine.

    Rule 3 does not add a second local link: a chain that already
    names the local wire keeps the operator's own link for it.
    """
    environ = os.environ if env is None else env
    out: list[dict[str, Any]] = []
    has_local = False
    for entry in entries or []:
        if not isinstance(entry, Mapping):
            continue
        model_id = str(entry.get("model_id") or "").strip()
        if not model_id:
            continue
        provider = provider_for_model(model_id)
        if not provider_is_wired(provider, environ):
            continue
        if provider == LOCAL_PROVIDER:
            has_local = True
        out.append(dict(entry))
    if not has_local and provider_is_wired(LOCAL_PROVIDER, environ):
        model = local_model(environ)
        if model:
            # The local model does not reason in the cloud's sense, and
            # the wire does not take a thinking mode at all: "off" says
            # so once, where the chain says it.
            out.append({"model_id": model, "prefer": "off"})
    return out
