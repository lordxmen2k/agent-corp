"""TALKING TO A BOT, AND LISTENING TO THE OPERATOR.

WHY (the operator's words, 2026-12-30):

    "once one shows up I can type a message or send him a voice message
    (which is converted to text) for them to understand what I am trying
    to accomplish or bounce ideas for a project."

WHAT THIS IS

Two things the office needs and nothing else:

* ``chat`` -- one turn of conversation with a named Bot, on that Bot's
  OWN system prompt and its OWN model chain. Not a job, not a thread,
  not a deliverable: a conversation.
* ``transcribe`` -- the operator's voice, as text, through MiniMax ASR.

THE THREE RULES THIS MODULE KEEPS

1. **THE BOT ANSWERS AS ITSELF.** The system prompt is the Bot's own
   ``system_prompt``; the models are the Bot's own ``model_chain``,
   filtered by the ONE reader that decides which links this deployment
   can actually call (``agentkernel.provider_chain.effective_chain``).
   A second opinion about which provider serves a model id would drift
   from the kernel's, and drift between two readers is the bug this
   repository keeps paying for.

2. **A FAILURE IS A SENTENCE.** Every link that refuses says what the
   provider said, and the answer carries the attempts -- so "nothing
   came back" is never the whole story. The provider's own message is
   the answer; this module does not paraphrase it into something
   friendlier and does not hide it.

3. **THE KEY NEVER LEAVES THIS PROCESS.** It goes into the
   ``Authorization`` header of the call and nowhere else: not into a
   log, not into an error string, not into the response.

THE MEASURED FACTS THIS CODE IS BUILT ON

* ``max_tokens`` is 32768, not 8192. Measured on the live provider by
  ``auto_brief``: the model thinks for about six thousand tokens on a
  real prompt, and the thinking comes out of the SAME budget as the
  answer. At 8192 the answer was ``finish_reason "length"`` with zero
  characters of content. This module keeps the budget the measurement
  bought.
* THE CALL IS STREAMED. The provider's gateway drops a request that has
  produced nothing for about a minute ("Server disconnected without
  sending a response"), and a thinking model can take longer than that
  before its first token.
* ``-priority`` IS A TIER, NOT A MODEL. MiniMax serves ``MiniMax-M3``;
  the tier is a request parameter. A link that says
  ``MiniMax-M3-priority`` asks for a model the provider does not have
  ("unknown model 'minimax-m3-priority' (2013)"). The kernel resolves
  this in ``RealModelClient._minimax_wire_model``; this module does the
  same, because every Bot chain in the live product carries such a
  link.
* THE ASR MODEL IS ``asr-1.0``. ``app/catalog.py`` lists
  ``speech-2.8-asr``, which is not a model the provider serves: the
  speech-2.8 family is text-to-speech. The ASR endpoint is
  ``POST {base}/speech_to_text``, multipart, at most 50 MB and 500
  seconds per file.
"""
from __future__ import annotations

import json
from typing import Any, Iterable, Mapping, Sequence

from . import connections as connections_mod
from agentkernel import provider_chain

# ---- the shape of a conversation ---------------------------------------

#: How many earlier turns go back with the message. A conversation is
#: not a transcript: the model needs the recent context, not the whole
#: history, and an unbounded history is a prompt that grows until the
#: answer budget is spent on remembering.
MAX_HISTORY_TURNS = 20

#: One message is capped so a paste cannot eat the answer budget.
MAX_MESSAGE_CHARS = 8000

#: The whole prompt is capped for the same reason.
MAX_TOTAL_CHARS = 60000

#: The measured answer budget (see the module docstring).
ANSWER_BUDGET = 32768

#: The one temperature this control plane has measured a written answer
#: at (``auto_brief``). A conversation is not a different kind of call
#: enough to justify a second constant nobody measured.
TEMPERATURE = 0.3

# ---- speech to text ----------------------------------------------------

#: The model the provider actually serves. NOT ``speech-2.8-asr``.
ASR_MODEL = "asr-1.0"

#: The provider's own limits, refused here rather than by a 413 that
#: arrives after the upload.
ASR_MAX_BYTES = 50 * 1024 * 1024

#: Which connection carries speech-to-text. ASR and chat are the same
#: wire and the same key; there is no second credential to manage.
ASR_PROVIDER = "minimax"


# ---- the prompt --------------------------------------------------------

FRAME = (
    "You are talking with the operator, face to face, in the company's "
    "virtual office. This is a CONVERSATION, not a job:\n"
    "  - nobody has assigned you a task, and no deliverable is owed;\n"
    "  - you have no tools here and you have run nothing -- never say "
    "that you wrote, built, checked or shipped something;\n"
    "  - answer in your own voice and in the first person, briefly, and "
    "say plainly when you do not know or would need something you do "
    "not have;\n"
    "  - when the operator is working out what to build, help them "
    "think: ask the question that would change the answer."
)


def guardrail_lines(bot: Mapping[str, Any]) -> list[str]:
    """The Bot's guardrails, as sentences.

    The live payload sends a LIST on eleven of its twelve Bots and a
    STRING on the twelfth ("Never fabricate a claim."). Iterating a
    string yields its characters, so that Bot was told to obey "N",
    "e", "v", "e", "r" ... and the guardrail somebody actually wrote was
    dropped. A string is read here as one guardrail per line.

    Anything that is neither a list nor a string is not a guardrail:
    reading a mapping's keys as rules would be inventing rules nobody
    wrote.
    """
    raw = bot.get("guardrails")
    if isinstance(raw, str):
        items: list[Any] = raw.splitlines()
    elif isinstance(raw, (list, tuple)):
        items = list(raw)
    else:
        return []
    out: list[str] = []
    for item in items:
        text = str(item).strip()
        if text:
            out.append(text)
    return out


def build_system_prompt(bot: Mapping[str, Any]) -> str:
    """The system prompt one conversation turn is asked under.

    The Bot's own prompt comes FIRST and is never rewritten: it is the
    Bot's identity and this module has no business editing it. The
    framing comes after it, because the Bot's prompt was written for job
    work ("You produce: ...") and a conversation is not job work.

    A Bot with no prompt of its own (the live "Local Model Studio" has
    none) is told what the record says about it -- its name and its
    tagline -- and nothing else. Inventing a persona for a Bot that has
    none would be inventing a person.
    """
    name = str(bot.get("name") or "").strip() or "this agent"
    own = str(bot.get("system_prompt") or "").strip()
    parts: list[str] = []
    if own:
        parts.append(own)
    else:
        tagline = str(bot.get("tagline") or "").strip()
        sector = str(bot.get("sector") or "").strip()
        line = f"You are {name}."
        if tagline:
            line += f" {tagline}"
        if sector:
            line += f" You work in {sector}."
        parts.append(line)
    guardrails = guardrail_lines(bot)
    if guardrails:
        parts.append("Always:\n" + "\n".join(f"  - {g}" for g in guardrails))
    parts.append(FRAME)
    return "\n\n".join(parts)


def clean_history(history: Any) -> list[dict[str, str]]:
    """The earlier turns, as messages a provider will accept.

    Only ``user`` and ``assistant`` turns survive: a system message in
    the history would be a second system prompt, and anything else is
    not a turn this conversation ever had. Each turn is trimmed and
    capped, and the newest turns win when the total is too long.
    """
    if not isinstance(history, Sequence) or isinstance(history, (str, bytes)):
        return []
    turns: list[dict[str, str]] = []
    for entry in history:
        if not isinstance(entry, Mapping):
            continue
        role = str(entry.get("role") or "").strip().lower()
        if role not in ("user", "assistant"):
            continue
        content = str(entry.get("content") or "").strip()
        if not content:
            continue
        turns.append({"role": role, "content": content[:MAX_MESSAGE_CHARS]})
    turns = turns[-MAX_HISTORY_TURNS:]
    # Keep the newest turns when the whole thing is too long.
    kept: list[dict[str, str]] = []
    total = 0
    for turn in reversed(turns):
        total += len(turn["content"])
        if total > MAX_TOTAL_CHARS and kept:
            break
        kept.append(turn)
    kept.reverse()
    return kept


def build_messages(bot: Mapping[str, Any], history: Any,
                   message: str) -> list[dict[str, str]]:
    """The messages one turn is asked with: system, history, the message."""
    text = str(message or "").strip()[:MAX_MESSAGE_CHARS]
    out = [{"role": "system", "content": build_system_prompt(bot)}]
    out.extend(clean_history(history))
    out.append({"role": "user", "content": text})
    return out


# ---- the wire ----------------------------------------------------------

def wire_model(model_id: str) -> tuple[str, bool]:
    """The model that goes ON THE WIRE, and whether it asked for the
    priority tier.

    ``MiniMax-M3-priority`` names a service tier, not a model. The
    provider answers ``unknown model 'minimax-m3-priority' (2013)``; the
    tier is the ``service_tier`` request parameter. Every Bot chain in
    the live product carries such a link, so a reader that sends the id
    verbatim answers nothing, ever.
    """
    name = str(model_id or "").strip()
    if name.lower().endswith("-priority"):
        return name[: -len("-priority")], True
    return name, False


def request_body(model_id: str, messages: list[dict[str, str]]) -> dict[str, Any]:
    """The body of one ``/chat/completions`` call.

    ``thinking`` is sent ONLY to the models the kernel sends it to. A
    model that does not reason is refused with a 400 when it receives
    the block, and a model that reasons needs the budget above. The
    M3.1 family takes ``effort``; nothing else is sent a thinking block
    here, because this module has not measured which of the other ids
    accept one.
    """
    wire, priority = wire_model(model_id)
    body: dict[str, Any] = {
        "model": wire,
        "messages": messages,
        "temperature": TEMPERATURE,
        "max_tokens": ANSWER_BUDGET,
        # The gateway drops a request that has produced nothing for
        # about a minute; a stream keeps it alive.
        "stream": True,
        "stream_options": {"include_usage": True},
    }
    if "M3.1" in wire:
        # A conversation is not a planning turn: the lowest effort the
        # provider serves is the right one, and it is what keeps the
        # thinking from eating the answer budget.
        body["thinking"] = {"type": "adaptive", "effort": "low"}
    if priority:
        body["service_tier"] = "priority"
    return body


def _frame_text(payload: Any) -> str:
    """The answer text of ONE frame -- never the reasoning.

    The provider sends the model's thinking on ``reasoning_content`` /
    ``reasoning`` / ``thinking``. Those are not the answer, and a reader
    that concatenates them answers the operator with the model's own
    monologue.
    """
    if not isinstance(payload, Mapping):
        return ""
    choices = payload.get("choices")
    if not isinstance(choices, list) or not choices:
        return ""
    first = choices[0]
    if not isinstance(first, Mapping):
        return ""
    delta = first.get("delta")
    if isinstance(delta, Mapping):
        text = delta.get("content")
        if isinstance(text, str):
            return text
    message = first.get("message")
    if isinstance(message, Mapping):
        text = message.get("content")
        if isinstance(text, str):
            return text
    return ""


def _frame_finish(payload: Any) -> str:
    if not isinstance(payload, Mapping):
        return ""
    choices = payload.get("choices")
    if not isinstance(choices, list) or not choices:
        return ""
    first = choices[0]
    if not isinstance(first, Mapping):
        return ""
    return str(first.get("finish_reason") or "")


def read_stream(lines: Iterable[Any]) -> dict[str, Any]:
    """Assemble a streamed answer.

    Returns the text, the provider's own ``finish_reason``, and how many
    frames could not be parsed -- because "the answer is empty" and "the
    answer is empty AND six frames were unreadable" are different facts,
    and the second one is a bug in this module rather than in the model.
    """
    out: list[str] = []
    finish = ""
    unreadable = 0
    for raw in lines:
        line = raw.decode("utf-8", "replace") if isinstance(raw, bytes) else str(raw)
        line = line.strip()
        if not line or not line.startswith("data:"):
            continue
        data = line[len("data:"):].strip()
        if data == "[DONE]":
            break
        try:
            payload = json.loads(data)
        except ValueError:
            unreadable += 1
            continue
        out.append(_frame_text(payload))
        reason = _frame_finish(payload)
        if reason:
            finish = reason
    return {"text": "".join(out), "finish_reason": finish,
            "unreadable_frames": unreadable}


def read_answer(payload: Any) -> str:
    """The answer of a NON-streamed response."""
    return _frame_text(payload)


# ---- the call ----------------------------------------------------------

def _provider_of(model_id: str) -> str:
    return provider_chain.provider_for_model(model_id)


def _connection_for(provider: str) -> tuple[str, str]:
    """The endpoint and the key for a provider, or ("", "")."""
    try:
        name = connections_mod.validate_provider(provider)
    except Exception:
        return "", ""
    try:
        connection = connections_mod.get_connection(name)
    except Exception:
        return "", ""
    base = str(connection.get("base_url") or "").rstrip("/")
    try:
        key = connections_mod.effective_key(name)
    except Exception:
        key = ""
    return base, str(key or "")


def _refusal(response: Any) -> str:
    """What the provider said when it refused."""
    status = getattr(response, "status_code", None)
    try:
        body = response.read()
    except Exception:
        body = b""
    if isinstance(body, bytes):
        body = body.decode("utf-8", "replace")
    text = str(body or "").strip()
    if len(text) > 400:
        text = text[:400] + "..."
    if not text:
        return f"the provider answered {status} and said nothing"
    return f"the provider answered {status}: {text}"


def chat(bot: Mapping[str, Any], message: str,
         history: Any = None) -> dict[str, Any]:
    """One turn of conversation with a Bot.

    Returns ``{"reply", "error", "model", "provider", "attempts"}``. A
    refusal is never raised: the caller shows the sentence.
    """
    text = str(message or "").strip()
    if not text:
        return {"reply": "", "error": "there is nothing to say",
                "model": "", "provider": "", "attempts": []}
    if not bot.get("enabled", True):
        return {"reply": "",
                "error": f"{bot.get('name') or 'this agent'} is switched off",
                "model": "", "provider": "", "attempts": []}

    try:
        env = connections_mod.spawn_env()
    except Exception as exc:  # noqa: BLE001
        return {"reply": "", "error": f"the connections could not be read: {exc}",
                "model": "", "provider": "", "attempts": []}

    links = provider_chain.effective_chain(bot.get("model_chain") or [], env)
    if not links:
        return {"reply": "",
                "error": ("no model in this agent's chain is wired here: "
                          "the deployment has no key for any of them"),
                "model": "", "provider": "", "attempts": []}

    messages = build_messages(bot, history, text)
    attempts: list[dict[str, str]] = []

    import httpx

    for link in links:
        model_id = str(link.get("model_id") or "").strip()
        if not model_id:
            continue
        provider = _provider_of(model_id)
        base, key = _connection_for(provider)
        if not base or not key:
            attempts.append({"model": model_id, "provider": provider,
                             "error": "there is no key or endpoint for "
                                      f"the {provider} connection"})
            continue
        try:
            with httpx.Client(timeout=180.0) as client:
                with client.stream(
                    "POST", f"{base}/chat/completions",
                    headers={"Authorization": f"Bearer {key}",
                             "Content-Type": "application/json"},
                    json=request_body(model_id, messages),
                ) as response:
                    if response.status_code >= 400:
                        attempts.append({"model": model_id, "provider": provider,
                                         "error": _refusal(response)})
                        continue
                    got = read_stream(response.iter_lines())
        except Exception as exc:  # noqa: BLE001
            attempts.append({"model": model_id, "provider": provider,
                             "error": f"the provider was not reachable: "
                                      f"{type(exc).__name__}"})
            continue

        answer = got["text"].strip()
        if answer:
            return {"reply": answer, "error": "", "model": model_id,
                    "provider": provider, "attempts": attempts}
        if got["finish_reason"] == "length":
            attempts.append({
                "model": model_id, "provider": provider,
                "error": ("the model spent its whole answer budget thinking "
                          "and wrote nothing")})
        elif got["unreadable_frames"]:
            attempts.append({
                "model": model_id, "provider": provider,
                "error": (f"{got['unreadable_frames']} frames could not be "
                          "read, and the answer was empty")})
        else:
            attempts.append({"model": model_id, "provider": provider,
                             "error": "the provider answered with no content"})

    last = attempts[-1]["error"] if attempts else "no link could be called"
    return {"reply": "", "error": last, "model": "", "provider": "",
            "attempts": attempts}


def transcribe(audio: bytes, filename: str = "voice.webm",
               content_type: str = "application/octet-stream") -> dict[str, Any]:
    """The operator's voice, as text.

    Returns ``{"text", "error", "duration"}``. The audio goes to the
    provider's ``/speech_to_text`` on the SAME connection the chat uses:
    there is no second key to manage and no second wire to wire.
    """
    data = bytes(audio or b"")
    if not data:
        return {"text": "", "error": "there is no audio in the request",
                "duration": 0.0}
    if len(data) > ASR_MAX_BYTES:
        return {"text": "",
                "error": (f"that recording is {len(data)} bytes; the provider "
                          f"takes at most {ASR_MAX_BYTES}"),
                "duration": 0.0}

    base, key = _connection_for(ASR_PROVIDER)
    if not base or not key:
        return {"text": "",
                "error": ("there is no key for the minimax connection, so "
                          "speech-to-text cannot be called"),
                "duration": 0.0}

    import httpx

    try:
        with httpx.Client(timeout=180.0) as client:
            response = client.post(
                f"{base}/speech_to_text",
                headers={"Authorization": f"Bearer {key}"},
                data={"model": ASR_MODEL, "response_format": "json"},
                files={"file": (str(filename or "voice.webm"), data,
                                str(content_type or "application/octet-stream"))},
            )
    except Exception as exc:  # noqa: BLE001
        return {"text": "",
                "error": f"the provider was not reachable: {type(exc).__name__}",
                "duration": 0.0}

    if response.status_code >= 400:
        return {"text": "", "error": _refusal(response), "duration": 0.0}
    try:
        payload = response.json()
    except Exception:  # noqa: BLE001
        return {"text": "",
                "error": "the provider's answer could not be read as JSON",
                "duration": 0.0}
    if not isinstance(payload, Mapping):
        return {"text": "", "error": "the provider's answer was not an object",
                "duration": 0.0}
    text = str(payload.get("text") or "").strip()
    try:
        duration = float(payload.get("duration") or 0.0)
    except (TypeError, ValueError):
        duration = 0.0
    if not text:
        return {"text": "",
                "error": "the provider heard nothing it could write down",
                "duration": duration}
    return {"text": text, "error": "", "duration": duration}
