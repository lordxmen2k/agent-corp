"""THE PROMPT MUST FIT THE PROVIDER.

v2.2.341.

A prompt that does not fit the provider's window is not a prompt. It is
a refusal waiting to happen: the provider answers HTTP 500 "Context
size has been exceeded", the kernel retries the same too-big request
four times, the turn dies, and the job sits in the state it reached --
with no files written and no reason anybody can see.

Live proof -- the owner's own local LM Studio server, 2026-11-24. The
server is llama.cpp with a 16,384-token window. The kernel's ceiling
was 60,000 CHARACTERS of context, which the kernel itself estimates at
~24k tokens (2.5 chars per token) -- half again the whole window. The
COO's turn carried the brief, three advisor answers and the bus
replay; the request came back 500 "Context size has been exceeded"
four times in a row, and the job stalled at ``coo_assigned`` with
nothing on disk.

THE RULE: the kernel knows which provider it is talking to, and a
provider's window is a fact about that provider. So the window is read
from the ENVIRONMENT -- ``<PROVIDER>_CONTEXT_TOKENS`` -- and the
prompt is trimmed to fit it BEFORE the request goes on the wire.

The name is per-PROVIDER on purpose. A budget for ``custom`` cannot
touch MiniMax, because a MiniMax call never asks for the custom
provider's budget. That is what makes it safe to set: the local
server's small window does not shrink the cloud provider's.

THE ESTIMATE IS DELIBERATELY PESSIMISTIC. A token is not a fixed
number of characters -- it depends on the text and on the tokenizer.
Measured on the owner's server (2026-11-24) the ratio was 2.44
chars/token for a short prompt and 4.38 for a long one, and the
kernel's own prompts are a mix of prose and JSON, which is the
expensive end. So the budget assumes the FEWEST characters per token:
the estimate then over-counts tokens, the prompt is trimmed further
than strictly necessary, and the request fits even when the ratio is
at its worst.
"""
from __future__ import annotations

import os

#: How many characters one token is, for BUDGET purposes.
#:
#: The pessimistic end of what was measured. Fewer characters per token
#: means the estimate counts MORE tokens for the same text, so the
#: prompt is trimmed further than strictly necessary -- and a prompt
#: that is smaller than it had to be still fits.
CHARS_PER_TOKEN = 2.0

#: The share of the window the PROMPT may take.
#:
#: The rest is the answer. A prompt that fills the whole window leaves
#: the model nothing to say, and the provider stops mid-sentence.
PROMPT_SHARE = 0.85


def provider_of(model: str) -> str:
    """The provider a model id lives on.

    ``custom:Ternary-Bonsai-2-27B-Q2_0.gguf`` is the ``custom``
    provider. A model id with no prefix has no provider here: the
    kernel's own shape (a bare ``MiniMax-M3``) is the cloud provider,
    whose window is not the operator's to set.
    """
    text = str(model or "").strip()
    if ":" not in text:
        return ""
    return text.split(":", 1)[0].strip().upper()


def provider_context_tokens(model: str) -> int:
    """The window of the provider this model lives on, in tokens.

    ZERO means "the provider did not say" -- and then nothing about
    the kernel's behaviour changes. A budget that cannot be read is
    not a budget.
    """
    provider = provider_of(model)
    if not provider:
        return 0
    raw = (os.environ.get(f"{provider}_CONTEXT_TOKENS") or "").strip()
    if not raw:
        return 0
    try:
        tokens = int(raw)
    except (TypeError, ValueError):
        return 0
    return max(0, tokens)


#: v2.2.359. WHAT THE PROVIDER SAID ABOUT ITS OWN WINDOW.
#:
#: The operator's setting (``<PROVIDER>_CONTEXT_TOKENS``) is what the
#: operator BELIEVES the provider's window is. The provider is the
#: authority on its own window -- and it says so, in the refusal, with a
#: number.
#:
#: Live proof -- the owner's own server, 2026-11-30. The operator had
#: ``CUSTOM_CONTEXT_TOKENS=16384`` (right for the server they meant to
#: use) and the server actually serving the company had a 4,096-token
#: window. The kernel trimmed to 16,384, sent 4,410 tokens, and the
#: server refused every single planner turn for hours. The operator's
#: setting was not wrong; it was about a DIFFERENT server.
#:
#: So the learned window is kept here, and the SMALLER of the two wins:
#: a request that does not fit a 4,096-token window does not fit a
#: 16,384-token one either.
_LEARNED_WINDOWS: dict[str, dict[str, float]] = {}


#: v2.2.365. THE KEY IS THE MODEL, NOT THE PROVIDER.
#:
#: The operator runs two local servers -- llama.cpp on :8080 and LM Studio
#: on :1234 -- and BOTH of them are the same ``custom`` provider. What a
#: provider says about ITS OWN window is a fact about the MODEL that was
#: running when it said it: a 9B behind a 4,096-token window says nothing
#: about the 32B behind an 8,192-token one.
#:
#: Measured on the operator's own servers (2026-11-30), the SAME request
#: on the same provider:
#:
#:   custom:ornith-1.5-9b        -> 4,096 tokens, no plan
#:   custom:Qwen_Qwen3-32B-IQ3_XS -> 8,192 tokens, a complete six-piece plan
#:
#: Filed under the provider, the 9B's 4,096 would have been applied to the
#: 32B the moment the operator plugged it in -- and the 32B's plan would
#: have been trimmed to fit a window that is not its own, and refused.
def _model_key(model: str) -> str:
    """The key a learned fact about this model is filed under."""
    return str(model or "").strip().lower()


#: v2.2.385. HOW MANY CHARACTERS ONE TOKEN IS.
#:
#: The kernel's own constant (2.0) is a GUESS, and a guess that is half
#: the truth costs the product half of the provider's window.
#:
#: Live proof -- the operator's own Northwind Labs job (48f3ba8f), round
#: 3, measured on the deployed v2.2.383 build, 2026-12-01. The crew wrote
#: a CORRECT ``data/fetcher.py`` (8,478 bytes) that read Yahoo's answer
#: where Yahoo puts it, and the reviewer REFUSED to rule on it:
#:
#:   Deliverable truncated: the request carried only 7245 of 16858
#:   characters of data/fetcher.py (cut at the body of `_request_json`)
#:
#: The review request is trimmed to the provider's window before it goes
#: on the wire, and the window was computed with the constant:
#:
#:   16,384 tokens x 0.85 x 2.0 chars/token = 27,852 chars
#:   - the tool schema (6,752) - the request's own keys (5,344)
#:   - the replay (8,111) - the marker room (400)      =  7,245 for the file
#:
#: The provider was asked, in the same session, how many tokens its own
#: window really holds: 24,056 tokens for 120,000 characters -- 5.0
#: chars per token. The provider ALSO reports the token count of every
#: request it takes, so the kernel does not have to guess at all.
#:
#: So the ratio is LEARNED from the provider's own count, the same
#: principle as v2.2.359: the provider is the authority on its own
#: window, and on how it counts.
def remember_provider_ratio(model: str, request_chars: int,
                            request_tokens: int) -> None:
    """Record how many characters one token was, in the provider's count.

    The DENSEST text seen is the safest estimate: fewer characters per
    token means MORE tokens for the same text, so the prompt is trimmed
    further than strictly necessary -- and a prompt that is smaller than
    it had to be still fits.
    """
    key = _model_key(model)
    if not key:
        return
    chars = int(request_chars or 0)
    tokens = int(request_tokens or 0)
    if chars <= 0 or tokens <= 0:
        return
    entry = _LEARNED_WINDOWS.setdefault(key, {})
    ratio = float(chars) / float(tokens)
    known_ratio = float(entry.get("ratio") or 0.0)
    entry["ratio"] = ratio if not known_ratio else min(known_ratio, ratio)


def remember_provider_window(model: str, window_tokens: int,
                             request_chars: int = 0,
                             request_tokens: int = 0) -> None:
    """Record what the provider said about ITS OWN window.

    The window is the provider's to state. The ratio is the provider's
    to measure: it counted the tokens of a request the kernel sent, and
    the kernel knows how many characters that request was.
    """
    # v2.2.365. Filed under the MODEL, not the provider: what this model
    # said about its own window is not a fact about the provider.
    key = _model_key(model)
    if not key or int(window_tokens or 0) <= 0:
        return
    entry = _LEARNED_WINDOWS.setdefault(key, {})
    known = int(entry.get("window") or 0)
    entry["window"] = (int(window_tokens) if not known
                       else min(known, int(window_tokens)))
    try:
        chars = int(request_chars or 0)
        tokens = int(request_tokens or 0)
    except (TypeError, ValueError):
        chars = tokens = 0
    if chars > 0 and tokens > 0:
        ratio = float(chars) / float(tokens)
        known_ratio = float(entry.get("ratio") or 0.0)
        # The DENSEST text seen is the safest estimate: fewer chars per
        # token means MORE tokens for the same text.
        entry["ratio"] = ratio if not known_ratio else min(known_ratio, ratio)


def forget_provider_window(model: str = "") -> None:
    """What the provider said, forgotten. For tests and for a restart."""
    if model:
        _LEARNED_WINDOWS.pop(_model_key(model), None)
        return
    _LEARNED_WINDOWS.clear()


def forget_provider_reasoning(model: str = "") -> None:
    """What the reasoning cost, forgotten. For tests and for a restart."""
    if model:
        _REASONING_COSTS.pop(_model_key(model), None)
        return
    _REASONING_COSTS.clear()


def provider_window_tokens(model: str) -> int:
    """The REAL window of the provider this model lives on, in tokens.

    ZERO means "nothing is known" -- and then the kernel's own behaviour
    is exactly as it was.
    """
    key = _model_key(model)
    if not key:
        return 0
    # v2.2.365. The operator's SETTING is per provider (the switchboard).
    # What the provider SAID is per model (the model that was running).
    configured = provider_context_tokens(model)
    learned = int((_LEARNED_WINDOWS.get(key) or {}).get("window") or 0)
    if configured and learned:
        return min(configured, learned)
    return learned or configured


def provider_chars_per_token(model: str) -> float:
    """How many characters one token is, for BUDGET purposes.

    The pessimistic default until the provider has measured one for
    itself. A provider that counted the tokens of a real request knows
    more about that request than a constant does.
    """
    key = _model_key(model)
    if not key:
        return CHARS_PER_TOKEN
    learned = float((_LEARNED_WINDOWS.get(key) or {}).get("ratio") or 0.0)
    if learned <= 0:
        return CHARS_PER_TOKEN
    return max(1.0, min(learned, 8.0))


#: v2.2.361. WHAT THE REASONING COST.
#:
#: The reasoning is paid out of the SAME room as the answer: it is
#: output tokens. Measured on the operator's own server (2026-11-30): on
#: a 4,096-token window the planner's request left 599 tokens of room,
#: and 692 of the 700 tokens the model produced were REASONING -- so
#: the answer never arrived, and the job sat in ``coo_assigned`` with no
#: plan.
#:
#: The provider counts its own reasoning tokens, and the kernel reads
#: that number: the reasoning is a fact about the provider, not a
#: guess about it.
_REASONING_COSTS: dict[str, int] = {}


def remember_provider_reasoning(model: str, tokens: int) -> None:
    """What the provider said it spent thinking.

    v2.2.365. Filed under the MODEL, for the same reason the window is:
    how much a model thinks is a fact about that model, not about the
    provider it happens to be served by.
    """
    key = _model_key(model)
    if not key or int(tokens or 0) <= 0:
        return
    known = int(_REASONING_COSTS.get(key) or 0)
    _REASONING_COSTS[key] = (int(tokens) if not known
                             else max(known, int(tokens)))


def provider_reasoning_tokens(model: str) -> int:
    """What the reasoning cost the last time, in tokens.

    ZERO means "nothing is known": the kernel then behaves exactly as
    it did before.
    """
    key = _model_key(model)
    if not key:
        return 0
    return int(_REASONING_COSTS.get(key) or 0)


def answer_room_tokens(model: str, request_tokens: int) -> int:
    """The room the ANSWER has, in tokens.

    The window is the provider's. The request takes what it takes. What
    is left is the answer's room -- and it is the room the plan, or the
    file, has to fit into.

    ZERO means "nothing is known about the window", and then the kernel
    does not guess.
    """
    tokens = provider_window_tokens(model)
    if not tokens:
        return 0
    return max(0, tokens - int(request_tokens or 0))


def prompt_char_budget(model: str, tools_chars: int = 0) -> int:
    """How many CHARACTERS of context this provider can be given.

    ZERO means "no budget": the provider did not say, so the kernel
    keeps its own ceiling and its own behaviour exactly as it was.

    ``tools_chars`` is the size of the tool schema, which goes on the
    wire with the messages and is NOT part of the message list. It has
    to come out of the same window, so it comes out of the budget.
    """
    tokens = provider_window_tokens(model)
    if not tokens:
        return 0
    usable = int(tokens * PROMPT_SHARE)
    chars = int(usable * provider_chars_per_token(model))
    chars -= max(0, int(tools_chars))
    return max(0, chars)
