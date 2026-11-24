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


def prompt_char_budget(model: str, tools_chars: int = 0) -> int:
    """How many CHARACTERS of context this provider can be given.

    ZERO means "no budget": the provider did not say, so the kernel
    keeps its own ceiling and its own behaviour exactly as it was.

    ``tools_chars`` is the size of the tool schema, which goes on the
    wire with the messages and is NOT part of the message list. It has
    to come out of the same window, so it comes out of the budget.
    """
    tokens = provider_context_tokens(model)
    if not tokens:
        return 0
    usable = int(tokens * PROMPT_SHARE)
    chars = int(usable * CHARS_PER_TOKEN) - max(0, int(tools_chars))
    return max(0, chars)
