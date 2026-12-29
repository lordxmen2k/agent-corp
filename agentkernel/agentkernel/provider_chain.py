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
  operator gave them, and there is NO local link. While the cloud is
  enabled it is the only provider, and a cloud failure is the
  operator's to hear about rather than something to paper over with a
  quieter model.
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
it is a REPLACEMENT, not a fallback (v2.2.356): it is added to a
chain only when that chain has no wired provider left -- which is the
case when the operator switched the cloud OFF. A chain that already
names it keeps the operator's own link for it, so a Bot the operator
put the local model on keeps running on it even while the cloud is on.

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

#: Model ids the MINIMAX wire serves that do not carry its own prefix.
#:
#: v2.2.395. The provider serves eleven ids and exactly one of them --
#: the third-party ``DeepSeek-Flash`` (DeepSeek V4.1 Flash, 1214) -- is
#: not prefixed ``minimax-``. An id that matched no prefix used to fall
#: through to the OPENAI default, so in a deployment with no OpenAI key
#: ``effective_chain`` DROPPED the link, nothing wired was left, and the
#: local wire answered instead: the chain said DeepSeek and the crew
#: talked to the model on the operator's own machine.
#:
#: The match is EXACT on purpose. A ``deepseek-`` prefix would also route
#: DeepSeek's own ids (``deepseek-chat``, ``deepseek-reasoner``) to a
#: wire that does not serve them, and a model the provider does not
#: serve is not a model the customer can pick.
#:
#: Verified against the provider's own list (GET /v1/models) on the
#: deployed product, 2026-12-29. When the provider retires or renames
#: the id, this entry is what has to change.
MINIMAX_THIRD_PARTY_IDS = ("deepseek-flash",)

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
    if m in MINIMAX_THIRD_PARTY_IDS:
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
    primary: str = "",
) -> list[dict[str, Any]]:
    """The chain a role may use, given the environment it runs under.

    FOUR rules, and they are the whole contract:

    1. a link whose provider is NOT wired is DROPPED;
    2. the links that survive keep the order the operator gave them,
       so the cloud stays FIRST;
    3. THE LOCAL WIRE IS A REPLACEMENT, NOT A FALLBACK: it is added
       only when the role has NO wired provider left;
    4. the local wire is never added twice: a chain that already
       names it keeps the operator's own link for it.

    Rule 3 is the owner's rule (v2.2.356). While the cloud is
    enabled, the cloud is the ONLY provider: a cloud failure is the
    operator's to hear about -- parked on a limit that resets, ended on
    a refused key, retried and then failed on a transient error -- and
    it is NOT something to answer with a quieter model on the
    operator's own machine. The local wire is added exactly when the
    operator switched the cloud OFF and the role has nothing else to
    talk to.

    THE ROLE'S PROVIDERS ARE ITS LINKS AND ITS PRIMARY. The primary is
    the model the client tries first, and it is attempted on its own,
    so it counts even though it is not in the chain any more. A role
    whose chain is empty but whose primary is a wired cloud model has
    a provider -- and must not be handed the local wire as a backstop.
    """
    environ = os.environ if env is None else env
    out: list[dict[str, Any]] = []
    for entry in entries or []:
        if not isinstance(entry, Mapping):
            continue
        model_id = str(entry.get("model_id") or "").strip()
        if not model_id:
            continue
        provider = provider_for_model(model_id)
        if not provider_is_wired(provider, environ):
            continue
        out.append(dict(entry))

    # The role's providers: the links that survived, plus the primary
    # the client tries first.
    has_other = False
    has_local = False
    for entry in out:
        if provider_for_model(str(entry.get("model_id") or "")) == LOCAL_PROVIDER:
            has_local = True
        else:
            has_other = True
    if primary:
        primary_provider = provider_for_model(primary)
        if primary_provider == LOCAL_PROVIDER:
            has_local = True
        elif provider_is_wired(primary_provider, environ):
            has_other = True

    if has_other or has_local:
        return out
    # Nothing is wired for this role: the local wire REPLACES what is
    # not there.
    if not provider_is_wired(LOCAL_PROVIDER, environ):
        return out
    model = local_model(environ)
    if model:
        # The local model does not reason in the cloud's sense, and
        # the wire does not take a thinking mode at all: "off" says
        # so once, where the chain says it.
        out.append({"model_id": model, "prefer": "off"})
    return out
