"""Model client abstraction.

The whole system goes through one interface so:
- The kernel can run with a mock client (offline tests)
- The kernel can run with a real client (production)
- Every call is metered through Meter
- Provider rotation is a one-line change

RealProvider is the production path. MockProvider is for tests +
local dev when no API key is configured.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import time
from dataclasses import dataclass, field
from typing import Any, AsyncIterator, Awaitable, Callable, Protocol

from . import provider_chain, tracing
from .meter import Usage

log = logging.getLogger("agentkernel.model_client")


@dataclass
class ToolCall:
    name: str
    arguments: dict[str, Any]
    # v2.2.304. THE ARGUMENTS AS THEY ARRIVED.
    #
    # Every parser in this file used to read the provider's arguments
    # string with ``json.loads`` inside a bare ``except: arguments = {}``.
    # A call whose arguments did not survive as JSON -- a truncated plan,
    # a payload too large to arrive whole -- therefore became an EMPTY
    # DICT: indistinguishable from a call that never carried anything,
    # and the raw text was thrown away, so nothing downstream could say
    # what had actually arrived.
    #
    # Live, on the deployed v2.2.303 build: the customer's LumiGreet job
    # (3f32a037). The COO was told to plan twenty-eight files in ONE tool
    # call, each carrying the whole brief -- about 240 KB of JSON. The
    # call came back with no arguments at all, the kernel could not say
    # so, and the refusal told the COO "there is nothing to plan". The
    # job never started.
    raw_arguments: str = ""


@dataclass
class ModelResponse:
    text: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    usage: Usage = field(default_factory=Usage)
    raw: Any = None
    model: str = ""
    finish_reason: str = ""
    # Extra fields the provider returned (reasoning_details, etc.) that
    # the agent loop should carry forward into history to preserve the
    # reasoning chain. Per MiniMax vendor guidance, these must NOT be
    # stripped between turns.
    extra: dict[str, Any] = field(default_factory=dict)
    # v2.2.344. THE TIME THIS CALL SPENT IN THE KERNEL'S OWN QUEUE.
    #
    # The throttle holds a call until the provider has room for it, and
    # that wait is the KERNEL's queue -- not the model's work. The agent's
    # turn budget is the model's time, so the queue wait is reported here
    # and NOT charged to the turn.
    #
    # Live proof -- the neuragreet job (0c84157d) on the v2.2.342 build,
    # 2026-11-23: 195 calls were refused by the throttle ("no concurrency
    # slot was free within 90s") and 103 turns died with "900s of 900s turn
    # budget used" -- while the provider refused NOTHING. The company was
    # queueing behind ITSELF: a job with a dozen agents shares six slots,
    # and the agents that lost the race paid for the losing with their
    # turn's whole budget.
    queued_seconds: float = 0.0
    # v2.2.361. THE TOKENS THE MODEL SPENT THINKING.
    #
    # The reasoning is paid out of the SAME room as the answer: it is
    # output tokens. The provider counts them, and the kernel reads the
    # count -- so a provider that reasons too much for the room it has
    # can be told to stop reasoning.
    reasoning_tokens: int = 0
    # v2.2.361. DID THE MODEL REASON AT ALL?
    #
    # Some servers COUNT the reasoning (llama.cpp with the OpenAI
    # compatibility layer reports ``completion_tokens_details``) and
    # some servers only RETURN it in its own field
    # (``reasoning_content``). Both are the same evidence, so both are
    # read: a provider that reasons is a provider whose reasoning is
    # paid out of the answer's room.
    reasoned: bool = False

    @property
    def has_tool_calls(self) -> bool:
        return bool(self.tool_calls)


@dataclass
class StreamChunk:
    """One piece of a streamed answer.

    A chunk carries the text that arrived, and the last chunk of an
    answer is the one with ``done`` set. A provider that cannot stream
    answers with ONE chunk that holds the whole text -- never an error.
    """

    text: str = ""
    done: bool = False
    model: str = ""
    input_tokens: int = 0
    output_tokens: int = 0
    error: str = ""
    #: The tool calls this chunk carried, in the provider's shape.
    tool_calls: list[dict[str, Any]] = field(default_factory=list)


class _CannotStream(Exception):
    """The provider cannot stream this answer.

    It is NOT an error the caller has to handle: the stream degrades to
    a single final chunk.
    """


class _StreamRefused(Exception):
    """The provider refused the STREAM itself, before any content.

    v2.2.154. This is the ONE case where the chat path falls back to
    the one-shot shape: the provider said no to ``stream=True``. A
    connection error is NOT this -- that is the failure the stream
    exists to survive, and it must reach the caller.
    """


class _ProviderGarbage(Exception):
    """The provider answered with something that is not an answer.

    v2.2.154. The old path got this for free: the SDK parsed the body
    and raised. The stream path reads the body itself, so it has to
    say so -- otherwise a body of garbage would reach the agent as an
    EMPTY ANSWER, which is worse than an error: the turn would carry
    on with nothing, and the job would die quietly instead of loudly.
    """


def _get(obj: Any, key: str, default: Any = None) -> Any:
    """A field of a chunk, whether the chunk is a dict or an object."""
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


def _chunk_text(chunk: Any) -> str:
    """The text of one streamed chunk.

    The OpenAI chat/completions shape carries the text in
    ``choices[0].delta.content``. MiniMax's chatcompletion_v2 carries it
    in the same place for a streamed answer, but its ANSWER shape (and
    some of its streamed frames) carry ``choices[0].message.content``
    instead. Both are read here, so the two shapes do not have to be
    told apart by the caller.
    """
    choices = _get(chunk, "choices") or []
    if not choices:
        return str(_get(chunk, "content") or "")
    first = choices[0]
    delta = _get(first, "delta")
    if delta is not None:
        text = _get(delta, "content")
        if text:
            return str(text)
    message = _get(first, "message")
    if message is not None:
        text = _get(message, "content")
        if text:
            return str(text)
    text = _get(first, "text")
    if text:
        return str(text)
    return ""


def _chunk_usage(chunk: Any) -> tuple[int, int]:
    """The token counts of one streamed chunk, if it carries any."""
    usage = _get(chunk, "usage")
    if usage is None:
        return (0, 0)
    return (
        int(_get(usage, "prompt_tokens") or _get(usage, "input_tokens") or 0),
        int(_get(usage, "completion_tokens") or _get(usage, "output_tokens") or 0),
    )


def _chunk_tool_calls(chunk: Any) -> list[dict[str, Any]]:
    """The tool calls a streamed chunk carries, in the provider's shape."""
    choices = _get(chunk, "choices") or []
    if not choices:
        return []
    delta = _get(choices[0], "delta")
    if delta is None:
        message = _get(choices[0], "message")
        if message is None:
            return []
        delta = message
    calls = _get(delta, "tool_calls") or []
    out: list[dict[str, Any]] = []
    for call in calls:
        function = _get(call, "function") or {}
        out.append({
            "index": int(_get(call, "index") or 0),
            "name": str(_get(function, "name") or ""),
            "arguments": str(_get(function, "arguments") or ""),
        })
    return out


def _chunk_reasoning_details(chunk: Any) -> list[dict[str, Any]]:
    """The reasoning a streamed chunk carries, in the provider's shape.

    v2.2.154. MiniMax's stream splits the thinking across the chunks:
    every chunk carries a ``reasoning_details`` list whose entries share
    the SAME id and index and carry a growing ``text``. The agent loop
    has to carry the reasoning chain forward intact (v2.1.12), so the
    stream path has to rebuild what the one-shot path returned.
    """
    choices = _get(chunk, "choices") or []
    if not choices:
        return []
    first = choices[0]
    delta = _get(first, "delta")
    if delta is None:
        message = _get(first, "message")
        if message is None:
            return []
        delta = message
    details = _get(delta, "reasoning_details") or []
    out: list[dict[str, Any]] = []
    for detail in details:
        if isinstance(detail, dict):
            out.append(dict(detail))
        elif detail is not None:
            out.append({"text": str(detail)})
    return out


def _chunk_reasoning_content(chunk: Any) -> str:
    """The plain-text reasoning a streamed chunk carries, if any.

    v2.2.154. Providers that do not split the reasoning out of the
    answer put it in ``reasoning_content`` instead. The one-shot path
    accepted either shape, so the stream path has to as well.
    """
    choices = _get(chunk, "choices") or []
    if not choices:
        return ""
    first = choices[0]
    delta = _get(first, "delta")
    if delta is None:
        message = _get(first, "message")
        if message is None:
            return ""
        delta = message
    for field in ("reasoning_content", "thinking", "reasoning"):
        value = _get(delta, field)
        if value:
            return str(value)
    return ""


def _merge_reasoning_details(
        merged: dict[str, dict[str, Any]],
        details: list[dict[str, Any]]) -> None:
    """Fold one chunk's reasoning fragments into the accumulated chain.

    v2.2.154. The fragments of ONE reasoning block share an id and an
    index, and each carries the next piece of its text. So the merge
    key is the (id, index) pair, and the texts are CONCATENATED. Two
    blocks (different id) stay two entries, exactly as the one-shot
    path returned them.
    """
    for detail in details:
        key = f"{detail.get('id') or ''}:{detail.get('index') or 0}"
        slot = merged.get(key)
        if slot is None:
            merged[key] = dict(detail)
            continue
        text = str(detail.get("text") or "")
        if text:
            slot["text"] = str(slot.get("text") or "") + text


def _sse_payloads(lines: list[str]) -> list[dict[str, Any]]:
    """The JSON payloads of an SSE stream, in order."""
    out: list[dict[str, Any]] = []
    for line in lines:
        line = line.strip()
        if not line or not line.startswith("data:"):
            continue
        data = line[5:].strip()
        if not data or data == "[DONE]":
            continue
        try:
            payload = json.loads(data)
        except Exception:  # noqa: BLE001
            continue
        if isinstance(payload, dict):
            out.append(payload)
    return out


def _publish_answer(context: dict[str, str], text: str, model: str) -> None:
    """Put a finished answer on the live text channel."""
    if not context.get("company_id") or not text:
        return
    tracing.append_stream_event(context["company_id"], context["task_id"],
                                context["role"], "", kind="start", model=model)
    tracing.append_stream_event(context["company_id"], context["task_id"],
                                context["role"], text, kind="delta", model=model)
    tracing.append_stream_event(context["company_id"], context["task_id"],
                                context["role"], "", kind="end", model=model)


#: The finish reasons that mean "the provider stopped in the middle".
#:
#: v2.2.155. The provider is explicit about it: ``length`` is what it
#: returns when the answer ran into the output cap. The kernel used to
#: treat that as a finished answer.
_TRUNCATED_FINISH_REASONS = ("length", "max_tokens", "max_output_tokens",
                              "incomplete")


def _is_truncated_response(resp: "ModelResponse") -> bool:
    """True when the provider cut the answer off in the middle."""
    reason = str(getattr(resp, "finish_reason", "") or "").strip().lower()
    return reason in _TRUNCATED_FINISH_REASONS


def _arguments_carry_something(raw: Any) -> bool:
    """True when the raw arguments text carries SOMETHING.

    v2.2.304. The text of a tool call's arguments is kept, so the kernel
    can tell "the call carried nothing" apart from "the call carried
    something the kernel could not read".

    But an empty JSON object carries nothing: ``"{}"`` is a call with no
    arguments, exactly like an empty string. So it must NOT count as an
    action -- v2.2.155 says a call whose arguments never arrived is not
    an action, and a cut-off answer that produced one must make the
    chain move on rather than be accepted as an answer.
    """
    text = str(raw or "").strip()
    if not text:
        return False
    return text not in ("{}", "null", "[]", '""', "''")


def _has_usable_action(resp: "ModelResponse") -> bool:
    """True when the response carries an action the kernel can act on.

    v2.2.155. A tool call whose arguments never arrived is NOT an
    action: the cut-off leaves the arguments empty, and an empty call
    is exactly what the kernel used to accept as an answer.
    """
    for tc in getattr(resp, "tool_calls", None) or []:
        if getattr(tc, "arguments", None):
            return True
        # v2.2.304. Arguments that ARRIVED but did not parse are still an
        # ACTION: the model tried to act and the payload did not survive.
        # Treating it as a cut-off answer hides the very fact the refusal
        # needs to name. An empty object still carries nothing, so it does
        # not count.
        if _arguments_carry_something(getattr(tc, "raw_arguments", "")):
            return True
    return False


def _is_empty_answer(resp: "ModelResponse") -> bool:
    """True when the answer carries NEITHER text NOR a call.

    v2.2.157.

    Live, on the deployed v2.2.156 build (task 62bd8d9c, the Drip Dash
    game): the COO's planning turn came back with NOTHING -- no text, no
    tool call, no usage -- after 84 seconds. It was not marked
    ``length``, so the cut-off rule did not fire, and the chain accepted
    it as the answer. The agent read it as a "respond" action, the turn
    ended with no plan, and the job sat in ``coo_assigned`` for 18
    minutes until the stall watchdog re-asked the COO.

    An answer with nothing in it is not an answer: the link did not
    answer, so the chain moves on -- exactly as it moves on from a
    cut-off answer that carries no usable action (v2.2.155).

    A TEXT-ONLY answer is a real answer: the CFO's budget assessment is
    prose and no call, and it is the whole job for that role. So the
    rule is about NOTHING, not about tool calls -- a response that MADE
    a call is never empty, even when the call carries no arguments.
    """
    if (getattr(resp, "text", "") or "").strip():
        return False
    return not (getattr(resp, "tool_calls", None) or [])


def _error_text(exc: Exception) -> str:
    """Everything an exception says about itself, as one string.

    v2.2.361. A provider that refuses a request says WHICH thing it did
    not understand -- in the message, in the body, or in the response.
    """
    parts: list[str] = []
    for attr in ("message", "body", "response", "code"):
        value = getattr(exc, attr, None)
        if value is None:
            continue
        if isinstance(value, (dict, list)):
            try:
                parts.append(json.dumps(value, default=str))
            except Exception:  # noqa: BLE001
                parts.append(str(value))
        else:
            parts.append(str(value))
    parts.append(str(exc))
    return " ".join(parts)


def _refused_this_parameter(exc: Exception, parameter: str) -> bool:
    """Did the provider refuse THIS parameter?

    v2.2.361. A provider that does not know a parameter says so by name
    ("unrecognized request argument supplied: reasoning_effort"). The
    kernel reads the name, drops the parameter, and never sends it
    again: a parameter that is refused on every call costs a turn and
    buys nothing.
    """
    if not parameter:
        return False
    return parameter in _error_text(exc)


def _tool_name(raw: Any) -> str:
    """The tool name, with the provider's decoration removed.

    v2.2.134. A provider -- or a model imitating one -- may return the
    tool name in the LEGACY OpenAI spelling, ``functions.update_task``.
    The kernel matches the name against the tool set EXACTLY, so the
    decorated name matched nothing and the call was refused::

        tool functions.update_task blocked for role Writer: not in
        available set

    The model had asked for the right tool, with the right arguments,
    and the kernel said no because of a prefix.

    So the name is normalized ONCE, here, wherever a provider hands one
    over. The names this platform's tools carry are plain identifiers,
    so stripping a known namespace is safe; an unknown namespace is
    left alone (a tool called ``my.tool`` keeps its name).
    """
    name = str(raw or "").strip()
    for prefix in ("functions.", "tools.", "function:"):
        if name.startswith(prefix):
            name = name[len(prefix):].strip()
            break
    return name


#: v2.2.307. THE PROVIDER'S OWN NAME FOR A LIST.
#:
#: MiniMax writes a list inside a structured tool call as ``{"item": [...]}``
#: -- the same ``item`` convention it uses in the XML it writes into the
#: text. The v2.2.306 inline reader reads that XML into a PLAIN list, so
#: the SAME content arrived in two shapes: a list from the text, and a
#: dict from the structured channel.
#:
#: Live proof -- the customer's LumiGreet job (76197000), measured on the
#: deployed v2.2.306 build. The COO's plan arrived on the STRUCTURED
#: channel and every piece that owned more than one file carried::
#:
#:     spec.output_path = {"item": ["jobs/76197000-.../backend/src/domain.ts",
#:                             "jobs/76197000-.../backend/src/config.ts",
#:                             "jobs/76197000-.../backend/src/db.ts"]}
#:
#: and the piece that owned ONE file carried a list of prose instead::
#:
#:     spec.requirements = {"item": ["package.json AND package-lock.json ..."]}
#:
#: The kernel read ``str(spec.get("output_path"))`` and got the dict's
#: REPR -- ``{'item': [...]}`` -- as the name of a file. So the worker was
#: told to write a file called ``jobs/76197000-.../{'item': [...]}``, and
#: the batch that carried the REST of the plan was refused as a duplicate
#: (the plan lock could not see that its files were still owed), so the
#: job never got past eight of its twenty-eight files.
#:
#: A dict whose ONLY key is ``item`` IS a list. That is the rule, and it
#: is read in ONE place so both channels agree.
_PROVIDER_LIST_KEY = "item"


def _provider_lists(value: Any) -> Any:
    """The provider's list encoding, read. ONE reader.

    v2.2.307. A dict whose only key is ``item`` is a LIST -- unwrapped
    here, and unwrapped AGAIN when its value is another ``{"item": ...}``,
    because the provider nests that marker when the XML it wrote was
    nested, and the reader must not care.

    A list whose only element is a LIST is one list written twice, so it
    is flattened.

    The trade-off, stated plainly: a tool argument that is EXACTLY
    ``{"item": ...}`` and nothing else is read as a list rather than as a
    dict. That is the provider's convention, and the kernel reads the
    provider, not the model.
    """
    if isinstance(value, dict):
        keys = list(value.keys())
        if keys == [_PROVIDER_LIST_KEY]:
            return _provider_lists(value[_PROVIDER_LIST_KEY])
        return {k: _provider_lists(v) for k, v in value.items()}
    if isinstance(value, list):
        out = [_provider_lists(v) for v in value]
        if len(out) == 1 and isinstance(out[0], list):
            return out[0]
        return out
    return value


def _parse_tool_arguments(raw: Any) -> tuple[dict[str, Any], str]:
    """The arguments of a tool call, AND the raw text they arrived as.

    v2.2.304. The raw text is KEPT.

    The old parsers read the provider's arguments string with
    ``json.loads`` inside a bare ``except: arguments = {}``. Two very
    different facts became the same empty dict: "the call carried
    nothing" and "the call carried something the kernel could not read".
    The second one is the one that matters -- it means the model TRIED
    to act and the plan did not fit -- and it was invisible.

    So the parse never throws the text away. A caller that wants to know
    what actually arrived asks for the raw text.

    v2.2.307. The parsed arguments are also READ: the provider's own
    list encoding (``{"item": [...]}``) is a list, and the kernel reads
    one shape on both channels. The RAW text is still the provider's --
    the reader never rewrites what it keeps.
    """
    if raw is None:
        return {}, ""
    text = raw if isinstance(raw, str) else str(raw)
    if not text.strip():
        return {}, ""
    try:
        parsed = json.loads(text)
    except Exception:  # noqa: BLE001 -- malformed JSON is not a crash
        return {}, text
    if not isinstance(parsed, dict):
        # A JSON document that is not an object is not a set of
        # arguments. Keep the text so the refusal can show it.
        return {}, text
    return _provider_lists(parsed), text


# ---------------------------------------------------------------------------
# v2.2.306. A TOOL CALL THAT ARRIVES AS TEXT IS A TOOL CALL.
# ---------------------------------------------------------------------------
#
# Found LIVE, on the customer's own job, on the build that ships.
#
# THE PLAN WAS NEVER WRONG. IT WAS NEVER READ. The COO was asked to plan
# the twenty-eight files of the LumiGreet deliverable. The provider
# answered with a COMPLETE plan -- twenty-four pieces, each with its
# title, its assignment, its requirements, its risks, its inputs, its
# output path, the role that owns it, its dependencies and its final
# flag -- and it wrote it INTO THE TEXT, in the provider's own XML-ish
# shape::
#
#     <invoke name="submit_plan"><task_id>ab67168c-...</task_id>
#     <subtasks><item><title>Scaffold: ...</title><spec>...</spec>
#     <assigned_to>Programmer</assigned_to><final>false</final></item>
#     ...</subtasks></invoke>
#
# with the provider's own marker between every tag::
#
#     ]<]\u200bminimax[>[
#
# The kernel had no reader for that shape. So the whole plan was parsed as
# PROSE, the turn ended, no piece was created, and the job sat at ZERO
# pieces for ever -- the third time this family of defect had cost the
# customer a job (v2.2.304: the plan was too big to arrive; v2.2.305: the
# answer was written instead of sent).
#
# THE RULE. The provider's answer is the truth, and the truth has MANY
# SHAPES. A call that arrives as text is a call.

#: The provider's marker between its inline tags.
#:
#: It is ``]`` + ``<]`` + ``minimax`` + ``[>`` + ``[``, with a ZERO WIDTH
#: SPACE after the second ``]``. The leading ``]`` belongs to the marker:
#: it is what the provider leaves behind when it closes a tag, and leaving
#: it in the text puts a stray bracket between every tag.
_MINIMAX_INLINE_MARKER = re.compile(r"\]?<\]\u200b?minimax\[>\[?")

#: The provider's inline call: <invoke name="TOOL"> ... </invoke>.
#:
#: Only the OPENING tag is matched here. The closing tag is found by
#: scanning for the LAST one, because the provider's own closing tags
#: are not always right and the last one is the end of the call.
_INLINE_INVOKE_OPEN = re.compile(
    r"<invoke\s+name=\"([A-Za-z_][A-Za-z0-9_]*)\"\s*>",
)

#: One tag in the provider's inline text.
#:
#: Only a ``<`` that starts a NAME is a tag. A ``<`` in the model's own
#: words -- "node < 22" -- is prose, and it stays prose.
_INLINE_TAG = re.compile(r"<(/?)([A-Za-z_][A-Za-z0-9_]*)(?:\s[^<>]*)?>")


def _inline_elements(text: str) -> list[dict[str, Any]]:
    """Every element in the provider's inline text.

    LENIENT ON PURPOSE. The provider's own output is not guaranteed to be
    well formed: the live plan (the customer's own job, 2026-11-21) closed
    a ``<requirements>`` element with ``</assignment>``. A strict XML
    parser rejects the WHOLE plan over one mismatched name -- and the
    plan IS the customer's job.

    So the closing tag's NAME is not trusted: a closing tag closes the
    element that is open, whatever it is called. The live plan is read
    the way a person reads it.
    """
    root: list[dict[str, Any]] = []
    stack: list[dict[str, Any]] = []
    pos = 0
    n = len(text)

    def attach(elem: dict[str, Any]) -> None:
        if stack:
            stack[-1]["children"].append(elem)
        else:
            root.append(elem)

    def add_text(chunk: str) -> None:
        if chunk and stack:
            stack[-1]["text"].append(chunk)

    while pos < n:
        m = _INLINE_TAG.search(text, pos)
        if not m:
            add_text(text[pos:])
            break
        add_text(text[pos:m.start()])
        pos = m.end()
        if m.group(1):
            # A closing tag closes whatever is open.
            if stack:
                attach(stack.pop())
        else:
            stack.append({"tag": m.group(2), "text": [], "children": []})
    # Anything still open is closed here: the provider stopped, and the
    # content it wrote is still content.
    while stack:
        attach(stack.pop())
    return root


def _inline_element_to_json(elem: dict[str, Any]) -> Any:
    """One element as the JSON the tool asked for.

    * a leaf is its text;
    * a node whose children are all ``<item>`` is a LIST -- that is how
      the provider writes a list (``<subtasks><item>...</item></subtasks>``
      and ``<depends_on><item>...</item></depends_on>``);
    * anything else is an OBJECT of its children.
    """
    children = elem.get("children") or []
    if not children:
        return "".join(elem.get("text") or []).strip()
    if {c.get("tag") for c in children} == {"item"}:
        return [_inline_element_to_json(c) for c in children]
    out: dict[str, Any] = {}
    for child in children:
        value = _inline_element_to_json(child)
        tag = str(child.get("tag") or "")
        if tag in out:
            if not isinstance(out[tag], list):
                out[tag] = [out[tag]]
            out[tag].append(value)
        else:
            out[tag] = value
    return out


def _coerce_to_schema(value: Any, schema: Any) -> Any:
    """Make a value match the shape the TOOL declared.

    The provider writes everything as text, so ``<final>true</final>``
    arrives as the STRING ``"true"``. The tool's own schema says whether
    a field is a boolean, a number or a string, so the kernel uses that
    and nothing else: a field the schema does not describe is left
    exactly as it arrived.
    """
    if not isinstance(schema, dict):
        return value
    kind = str(schema.get("type") or "")
    if kind == "boolean" and isinstance(value, str):
        low = value.strip().lower()
        if low in ("true", "false"):
            return low == "true"
        return value
    if kind == "integer" and isinstance(value, str):
        try:
            return int(value.strip())
        except ValueError:
            return value
    if kind == "number" and isinstance(value, str):
        try:
            return float(value.strip())
        except ValueError:
            return value
    if kind == "array":
        items = schema.get("items") or {}
        if isinstance(value, list):
            return [_coerce_to_schema(v, items) for v in value]
        return value
    if kind == "object":
        props = schema.get("properties") or {}
        if isinstance(value, dict):
            return {k: _coerce_to_schema(v, props.get(k) or {})
                    for k, v in value.items()}
        return value
    return value


def _tool_parameter_schemas(tools: Any) -> dict[str, dict[str, Any]]:
    """``{tool name: its parameter schema}`` from the OpenAI-shaped list."""
    out: dict[str, dict[str, Any]] = {}
    for entry in (tools or []):
        if not isinstance(entry, dict):
            continue
        fn = entry.get("function")
        fn = fn if isinstance(fn, dict) else entry
        name = str(fn.get("name") or "")
        if not name:
            continue
        params = fn.get("parameters")
        out[name] = params if isinstance(params, dict) else {}
    return out


def _coerce_call_arguments(name: str, arguments: dict[str, Any],
                            tools: Any) -> dict[str, Any]:
    """The tool's OWN schema says what a field is -- on EVERY channel.

    v2.2.307. The coercion (v2.2.306) was wired into the INLINE reader
    only, so the same tool read its arguments two ways: a provider that
    answered on the structured channel got no coercion at all, and one
    that answered in the text did. ``final: "false"`` is a boolean on
    one channel and the STRING ``"false"`` on the other -- and the string
    is truthy, so the kernel read a piece that was NOT shippable as the
    one that was.

    One reader, every channel.
    """
    if not isinstance(arguments, dict) or not arguments:
        return arguments
    schemas = _tool_parameter_schemas(tools)
    if not schemas:
        return arguments
    return _coerce_to_schema(arguments, schemas.get(name) or {})


def _tool_call_from(name: str, raw_arguments: Any,
                    tools: Any) -> "ToolCall":
    """A tool call, with its arguments READ. ONE reader.

    v2.2.307. The arguments arrive as TEXT -- the provider's JSON -- and
    the kernel reads them in one place: the provider's list encoding
    (``{"item": [...]}``) is a list, and the tool's own schema says what
    a field is. Both channels go through HERE, so they cannot disagree
    about what a call carries.
    """
    arguments, raw = _parse_tool_arguments(raw_arguments)
    name = _tool_name(name)
    return ToolCall(
        name=name,
        arguments=_coerce_call_arguments(name, arguments, tools),
        raw_arguments=raw,
    )


def _inline_tool_call(text: str, tools: Any) -> tuple["ToolCall | None", str]:
    """Read a tool call the provider wrote INTO THE TEXT.

    Returns ``(the call, the prose that is left over)``. The call is
    ``None`` when the text carries no inline call -- and also when it
    carries a call to a tool the model was never offered, because a call
    to a tool that does not exist is not a call.
    """
    raw = str(text or "")
    if "<invoke" not in raw:
        return None, raw
    clean = _MINIMAX_INLINE_MARKER.sub("", raw)
    open_m = _INLINE_INVOKE_OPEN.search(clean)
    if not open_m:
        return None, raw
    name = open_m.group(1)
    schemas = _tool_parameter_schemas(tools)
    if schemas and name not in schemas:
        return None, raw
    body = clean[open_m.end():]
    end = body.rfind("</invoke>")
    close_at = open_m.end() + (end if end >= 0 else len(body))
    if end >= 0:
        body = body[:end]
    args: dict[str, Any] = {}
    for child in _inline_elements(body):
        tag = str(child.get("tag") or "")
        if not tag:
            continue
        args[tag] = _inline_element_to_json(child)
    # v2.2.307. The provider's own list encoding is read FIRST, so the
    # schema's coercion sees a real list on this channel exactly as it
    # does on the structured one.
    args = _provider_lists(args)
    args = _coerce_to_schema(args, schemas.get(name) or {})
    tail = close_at + len("</invoke>") if end >= 0 else close_at
    prose = (clean[:open_m.start()] + clean[tail:]).strip()
    return ToolCall(name=name, arguments=args, raw_arguments=raw), prose


# ---------- v2.2.141: the kernel owns the retry policy ----------
#
# The provider SDKs retry by themselves. The OpenAI SDK's default is
# ``max_retries=2`` (Anthropic's is the same), and the kernel retries
# too, on ``AGENT_CALL_RETRIES``. So ONE kernel attempt could put
# THREE requests on the wire, and four attempts could put TWELVE of
# them there.
#
# The live proof that this matters: the OpenAI key depleted mid-job.
# The writer chain went on calling ``api.openai.com`` long after the
# key was dead, because nothing in the kernel could tell "the key is
# dead" from "the network hiccuped". Every one of those requests cost
# the customer money and could not have succeeded -- the provider had
# already said no, and the kernel kept asking.
#
# So the SDKs get ``max_retries=0`` (the kernel decides), and a refusal
# that names the CREDENTIAL is not transient and is never retried.

#: HTTP statuses that mean the CREDENTIAL itself was refused.
#:
#: 401 and 403 say the key is wrong. That is permanent: a key that is
#: wrong does not fix itself, so a job that depends on it is a dead job
#: and it ends (v2.2.144).
#:
#: v2.2.145. 402 (Payment Required) LEFT this list, and that is the
#: whole point of this version. The live proof is MiniMax's own answer
#: when the Token Plan limit is reached -- HTTP 402 with
#: ``{"error": {"type": "insufficient_balance_error", "message": "The
#: Token Plan usage limit has been reached. ... please upgrade your plan
#: or buy credits and turn on auto consumption."}}``.
#:
#: That is not a dead key. It is a WINDOW that is exhausted: the plan
#: resets and the very same key works again. The owner's rule: "some
#: providers have daily weekly and monthly limits so when requests are
#: made if an api key comes back on its own then it should be fine to
#: keep going keep that in mind."
#:
#: v2.2.143 had 402 in this list, which made a periodic limit look like
#: a broken key -- and v2.2.144 then ENDED the job on it. Both halves
#: were right about the wire (do not retry a refused request) and wrong
#: about the JOB (a limit that resets is not a dead job). So 402 is
#: now a PERIODIC limit: the provider is still blocked and the owner is
#: still told once, but the job is parked and resumed by itself.
DEAD_KEY_STATUS = frozenset({401, 403})

#: HTTP statuses that mean the ACCOUNT is out of quota for now.
#:
#: v2.2.145. 402 says "this window is exhausted", not "this key is
#: wrong". A retry cannot succeed inside the window -- so the provider
#: is blocked and the owner is told, exactly as before -- but the limit
#: ends on its own, so the job behind it is parked rather than killed.
PERIODIC_LIMIT_STATUS = frozenset({402})

#: Error codes providers use for "this account cannot pay".
QUOTA_ERROR_CODES = frozenset({
    "insufficient_quota",
    "billing_hard_limit_reached",
    "billing_not_active",
    "credit_exhausted",
    "payment_required",
    # v2.2.143: MiniMax's own code for an exhausted Token Plan. The
    # underscore form matters: the phrase list below has the spaced
    # form, and this is the one the provider actually sends.
    "insufficient_balance",
    "insufficient_balance_error",
})

#: The same thing, in prose, for providers that send no code. These are
#: deliberately about PAYMENT, not about volume: "quota exceeded" is
#: left out on purpose, because a rate limit is worth retrying and a
#: payment failure is not.
QUOTA_PHRASES = (
    "insufficient_quota",
    "insufficient quota",
    "insufficient credit",
    "insufficient balance",
    "balance is insufficient",
    "exceeded your current quota",
    "your account has insufficient credits",
    "billing",
    "payment required",
    "credit balance is too low",
    "out of credits",
    "no credits",
    "account is not active",
    # v2.2.143: the wording MiniMax uses when the Token Plan runs out.
    # Every one of these is about PAYMENT. None of them is about a
    # rate limit -- a rate limit says "requests per min", and that is
    # still transient, because the company runs on ONE provider and a
    # false dead-key reading would block the whole company.
    "insufficient_balance",
    "token plan usage limit",
    "upgrade your plan",
    "buy credits",
    "auto consumption",
)

#: The key itself was rejected.
#:
#: v2.2.161. These are REFUSALS, and a refusal has a shape. The bare
#: word ``authentication`` was here, and httpx's own advice text says
#: "... a secondary request as part of an authentication flow" -- so a
#: TRANSPORT error was read as a refused credential.
#:
#: Live, on the deployed v2.2.160 build: httpx raised "Attempted to
#: read or stream some content, but the content has already been
#: streamed", the phrase ``authentication`` was in the message, and the
#: kernel called it a DEAD KEY. That ended five live jobs in ninety
#: seconds, blocked the provider, and told the operator their key was
#: refused -- while the key was answering a probe in 2.1 seconds.
#:
#: So the phrase list now holds the provider's REFUSAL words, and the
#: classifier asks one more question before it reads one: did the
#: provider REFUSE, or did the request never get that far?
INVALID_KEY_PHRASES = (
    "invalid_api_key",
    "invalid api key",
    "incorrect api key",
    "unauthorized",
    "authentication_error",
    "invalid authentication",
    "permission denied",
    "permissiondenied",
)

#: v2.2.161. The words a LIBRARY uses when the request never reached
#: the provider, or when the answer was already read once. None of them
#: is a refusal, and all of them are worth another try.
_TRANSPORT_ERROR_PHRASES = (
    "already been streamed",
    "has already been read",
    "response content is already read",
    "stream the response content more than once",
    "attempted to read or stream",
    "connection reset",
    "server disconnected",
    "incomplete chunked read",
    "reach the provider",
    "did not reach",
)

#: v2.2.161. httpx's own stream errors are NOT httpx errors -- they are
#: ``RuntimeError`` subclasses -- so they are recognised by NAME.
#:
#: ``StreamConsumed`` is the one the deployed v2.2.160 build hit: "the
#: content has already been streamed". It is a bug in the CALLER (the
#: body was read and then the same stream was iterated), never a word
#: from the provider, and it is worth another try.
_STREAM_ERROR_CLASS_NAMES = (
    "streamconsumed",
    "responsenotread",
    "responseclosed",
    "streamerror",
)


def _is_stream_error(exc: BaseException) -> bool:
    """True when the error is httpx's "you already read this" family."""
    for klass in type(exc).__mro__:
        name = klass.__name__.lower()
        if name in _STREAM_ERROR_CLASS_NAMES:
            return True
    return False

#: Shapes that mean "try again in a moment". Used when the provider
#: sent no status code at all, which is the case for a few SDK errors
#: and for the hand-rolled urllib path.
TRANSIENT_PHRASES = (
    "rate limit",
    "rate_limit",
    "too many requests",
    "overloaded",
    "service unavailable",
    "server error",
    "try again later",
    "temporarily unavailable",
)

#: Anything that looks like a credential, so it never reaches a log or
#: an operator-visible message. A provider's error body sometimes
#: echoes the key it rejected.
_KEY_LIKE = re.compile(
    r"(sk-[A-Za-z0-9_\-]{6,}|Bearer\s+[A-Za-z0-9_\-\.]{6,}|[A-Za-z0-9_\-]{32,})")


def redact_secrets(text: str) -> str:
    """Blank out anything that looks like a credential."""
    return _KEY_LIKE.sub("[redacted]", str(text or ""))


def _status_of(exc: BaseException) -> int | None:
    """The HTTP status the provider answered with, if it sent one."""
    for attr in ("status_code", "status", "http_status"):
        value = getattr(exc, attr, None)
        if isinstance(value, bool):
            continue
        if isinstance(value, int):
            return value
    match = re.search(
        r"(?:error code|status(?:_code)?|http)\s*:?\s*(\d{3})",
        str(exc), re.IGNORECASE)
    if match:
        return int(match.group(1))
    # Last resort: a bare 4xx/5xx in the message. The kernel used to
    # spot these with a substring test, so a provider that answered
    # with a bare number is still read the same way.
    match = re.search(r"\b([45]\d{2})\b", str(exc))
    if match:
        return int(match.group(1))
    return None


def _code_of(exc: BaseException) -> str:
    """The provider's own error code, lower-cased, if it sent one."""
    for attr in ("code", "error_code", "type"):
        value = getattr(exc, attr, None)
        if isinstance(value, str) and value:
            return value.lower()
    body = getattr(exc, "body", None)
    if isinstance(body, dict):
        error = body.get("error")
        if isinstance(error, dict):
            for key in ("code", "type"):
                value = error.get(key)
                if isinstance(value, str) and value:
                    return value.lower()
    return ""


#: Class names the HTTP stack uses for a transport failure. The
#: substring rule below catches "connection" and "timeout" anywhere in
#: the class name; these are the ones that carry neither.
_CONNECTION_CLASS_NAMES = frozenset({
    "connecterror",
    "proxyerror",
    "remoteprotocolerror",
    "networkerror",
})


#: The provider's own words for "this request does not fit my window".
#:
#: v2.2.341. Read off a LIVE answer -- llama.cpp's server says exactly
#: "Context size has been exceeded. Increase the context size or enable
#: context shift". The OpenAI-compatible shape says "maximum context
#: length" or "context_length_exceeded".
#:
#: Why it matters: a request that does not fit is not a hiccup. It is
#: the same mistake four times, and the kernel used to treat it as
#: transient -- four retries of the same too-big prompt, four times the
#: wait, and then a turn that died with no reason anybody could see.
#: The prompt is now trimmed to fit the provider's window before it is
#: sent (see ``agentkernel.context_budget``); this classification is
#: what says so when one still does not fit.
CONTEXT_OVERFLOW_PHRASES = (
    "context size has been exceeded",
    "exceeds the context",
    "maximum context length",
    "context_length_exceeded",
    "context window exceeded",
    "prompt is too long",
    "reduce the length of the messages",
    "too many tokens",
)


#: v2.2.359. THE PROVIDER'S OWN WORDS ABOUT THE SIZE OF ITS WINDOW.
#:
#: Measured on the owner's own server (2026-11-30), the refusal is:
#:
#:   Engine protocol predict request returned 400: {"error":{"code":400,
#:   "message":"request (4410 tokens) exceeds the available context size
#:   (4096 tokens), try increasing it","type":"exceed_context_size_error",
#:   "n_prompt_tokens":4410,"n_ctx":4096}}
#:
#: Two NUMBERS are in there: the size of the request and the size of the
#: window it did not fit. A refusal that carries the window's SIZE is a
#: fact the kernel can ACT on -- the request can be made smaller. A
#: refusal that only says "context size has been exceeded" (the same
#: server, HTTP 500, when its one slot is busy) carries no size and no
#: action, and it stays what v2.2.342 decided it was.
#:
#: The reader is a SEPARATE question from ``classify_provider_error``,
#: exactly like ``is_rate_limit_error``: the classifier's contract is
#: four verdicts and it does not change.
_OVERFLOW_SIZE_PHRASES = (
    "exceeds the available context size",
    "exceed_context_size_error",
    "context size has been exceeded",
    "exceeds the context",
    "maximum context length",
    "context_length_exceeded",
    "context window exceeded",
    "context length exceeded",
    "prompt is too long",
    "reduce the length of the messages",
    "too many tokens",
    "maximum context",
)

#: The window's size, in tokens, as the provider named it.
_WINDOW_NUMBER_PATTERNS = (
    r"n_ctx\"?\s*[:=]\s*(\d+)",
    r"available context size[^0-9]{0,40}(\d+)",
    r"context size[^0-9]{0,40}?\(?(\d+)\s*tokens?",
    r"n_ctx\s*[:=]\s*(\d+)",
)

#: The request's size, in tokens, as the provider named it.
_REQUEST_NUMBER_PATTERNS = (
    r"n_prompt_tokens\"?\s*[:=]\s*(\d+)",
    r"request\s*\(?(\d+)\s*tokens?",
    r"prompt\s*\(?(\d+)\s*tokens?",
)


def _provider_said(exc: BaseException) -> str:
    """Every word the provider said, in one string.

    The OpenAI SDK raises with the body in ``exc.body`` (a dict) and the
    message in the exception text; llama.cpp puts a JSON body INSIDE the
    message. So the text is collected from every place it can be.
    """
    parts: list[str] = []
    try:
        parts.append(str(exc))
    except Exception:  # noqa: BLE001
        pass
    for attr in ("body", "message", "response"):
        value = getattr(exc, attr, None)
        if value is None:
            continue
        if isinstance(value, (dict, list)):
            try:
                parts.append(json.dumps(value, ensure_ascii=False, default=str))
            except Exception:  # noqa: BLE001
                parts.append(str(value))
        else:
            parts.append(str(value))
    return " ".join(parts)


def _first_number(text: str, patterns: tuple[str, ...]) -> int:
    for pattern in patterns:
        match = re.search(pattern, text, re.IGNORECASE)
        if match:
            try:
                return int(match.group(1))
            except (TypeError, ValueError):
                continue
    return 0


def context_overflow_facts(exc: BaseException) -> tuple[int, int]:
    """``(window_tokens, request_tokens)`` the provider NAMED.

    ``(0, 0)`` when the provider did not name them. A refusal with no
    numbers is not a window fact -- it is a state of the server, and the
    server's state is not something the kernel can trim against.
    """
    text = _provider_said(exc)
    if not text:
        return (0, 0)
    lowered = text.lower()
    if not any(phrase in lowered for phrase in _OVERFLOW_SIZE_PHRASES):
        return (0, 0)
    window = _first_number(text, _WINDOW_NUMBER_PATTERNS)
    request = _first_number(text, _REQUEST_NUMBER_PATTERNS)
    return (window, request)


def context_overflow(exc: BaseException) -> bool:
    """True when the provider named the SIZE of its window.

    This is the question the kernel asks when a request comes back
    refused: is this a request that does not fit (and can be made
    smaller), or a server that is busy (and must be retried as it is)?
    """
    window, request = context_overflow_facts(exc)
    return bool(window or request)


#: Message shapes that mean the request never reached the provider.
_TRANSPORT_PHRASES = (
    "no address associated with hostname",
    "name or service not known",
    "connection reset",
    "connection aborted",
    "broken pipe",
    "temporarily unavailable",
    "timed out",
    "timeout",
)


def is_connection_failure(exc: BaseException) -> bool:
    """True when the failure's TYPE says the network broke.

    v2.2.42. The OpenAI SDK raises APIConnectionError for a DNS
    failure, a refused connection, a dropped socket and a timeout.
    Every one of them is worth retrying, and the kernel used to give
    up on the first one -- so a DNS blip in the container silently
    killed a turn, and with it the job.

    Classify by TYPE, walking the MRO, so a wrapped or subclassed
    connection error is still recognised.

    v2.2.141. The rule now lives here, beside the rest of the
    provider-error classification, so there is ONE answer to "what
    does this error mean" and the agent loop and the model client
    cannot disagree.
    """
    for klass in type(exc).__mro__:
        name = klass.__name__.lower()
        if "connection" in name or "timeout" in name:
            return True
        if name in _CONNECTION_CLASS_NAMES:
            return True
    return False


def _transport_shaped(exc: BaseException) -> bool:
    """True when the MESSAGE says the request never reached the provider.

    The container's DNS failure was a plain ``Exception`` with no type
    of its own, so the string forms have to catch it.
    """
    text = str(exc).lower()
    if "connection" in text:
        return True
    return any(phrase in text for phrase in _TRANSPORT_PHRASES)


def classify_provider_error(exc: BaseException) -> str:
    """Classify a provider failure.

    ``dead_key``, ``periodic``, ``transient`` or ``permanent``.

    v2.2.141. The ONE place that decides what a provider error means.
    Before this, the decision was a list of substrings in the agent
    loop, and it had no way to say "the credential is dead" -- so a
    dead key looked like a hiccup and was retried until the cap.

    * ``dead_key`` -- the CREDENTIAL was refused: 401/403, an invalid
      key, a revoked key. A retry cannot succeed. It can only cost the
      customer money, and the key does not fix itself, so the job
      behind it is a dead job and it ENDS (v2.2.144).
    * ``periodic`` -- the ACCOUNT is out of quota for now: 402, out of
      quota, out of credit. A retry cannot succeed either, so the
      provider is blocked and the owner is told -- but this is a
      WINDOW, and the key works again when it resets. So the job is
      PARKED, and the kernel resumes it by itself (v2.2.145).
    * ``transient`` -- the request may still work: a timeout, a
      dropped socket, 408/409/429, a 5xx. Worth retrying.
    * ``permanent`` -- the request itself is wrong (a 400, an unknown
      model). Retrying it repeats the mistake.

    v2.2.145. The split between ``dead_key`` and ``periodic`` is the
    owner's rule about periodic provider limits. Before it there were
    three answers and the third one -- "the account cannot pay" -- was
    filed under "dead key", which killed jobs that had nothing wrong
    with them except a plan window that had not reset yet.
    """
    status = _status_of(exc)
    blob = " ".join([
        str(exc).lower(),
        _code_of(exc),
        type(exc).__name__.lower(),
    ])

    if status in DEAD_KEY_STATUS:
        return "dead_key"
    if status in PERIODIC_LIMIT_STATUS:
        return "periodic"
    # v2.2.161. A request that never reached the provider -- or an
    # answer that was already read once -- is not a refusal, and the
    # provider never said anything about the key. This question comes
    # BEFORE the phrase lists, because a library's advice text can
    # mention "an authentication flow" while the request never left the
    # process.
    if any(phrase in blob for phrase in _TRANSPORT_ERROR_PHRASES):
        return "transient"
    if _is_stream_error(exc):
        return "transient"
    if status is None and (is_connection_failure(exc) or _transport_shaped(exc)):
        return "transient"
    if any(code in blob for code in QUOTA_ERROR_CODES):
        return "periodic"
    if any(phrase in blob for phrase in QUOTA_PHRASES):
        return "periodic"
    if any(phrase in blob for phrase in INVALID_KEY_PHRASES):
        return "dead_key"
    # v2.2.342. THE STATUS DECIDES FIRST; THE PHRASE ONLY FILLS THE GAP.
    #
    # Measured against a live llama.cpp server (the owner's own LM Studio
    # server, 2026-11-24):
    #
    # * a prompt that genuinely does not fit comes back HTTP 400 with a
    #   JSON body -- "request (20452 tokens) exceeds the available
    #   context size (16384 tokens)" -- and the status rule below already
    #   calls that permanent: the request is wrong, and repeating it
    #   repeats the mistake;
    # * the SAME server answers HTTP 500 with the plain-text body
    #   "Context size has been exceeded." when its one context slot is
    #   busy -- and the very same prompt then comes back 200. That 500 is
    #   the server's own STATE, not the request's shape.
    #
    # So the phrase is evidence of WHAT the server said, never a verdict
    # that may overrule a status. v2.2.341 put this check BEFORE the
    # status rule, so a busy slot was filed as a fatal mistake and work
    # that was only waiting for the server to free up was killed. The
    # rule is now split where the CONSEQUENCES split: a 5xx is transient
    # and worth retrying, a 4xx is permanent, and a message with no
    # status at all falls to the phrase.
    if status is not None:
        if status in (408, 409, 429) or status >= 500:
            return "transient"
        return "permanent"
    if any(phrase in blob for phrase in CONTEXT_OVERFLOW_PHRASES):
        return "permanent"
    if any(phrase in blob for phrase in TRANSIENT_PHRASES):
        return "transient"
    if is_connection_failure(exc) or _transport_shaped(exc):
        return "transient"
    return "permanent"


#: The provider's own words for "I do not serve that model".
#:
#: v2.2.154. MiniMax says ``unknown model 'x' (2013)``; the
#: OpenAI-compatible shape says ``model_not_found``. These are the
#: provider's words, read from its live answer -- not a list of codes
#: written from imagination.
_UNKNOWN_MODEL_PHRASES = (
    "unknown model",
    "model_not_found",
    "model not found",
    "does not exist or you do not have access",
)


def _refused_request_payload(model: str, messages: Any, tools: Any,
                             exc: BaseException) -> dict[str, Any]:
    """The SHAPE of a request the provider refused.

    v2.2.199. The provider's complaint is about the CONVERSATION: which
    message declares a tool call, which message answers it, and in what
    order. So that is what is kept. The content is kept as a length and
    a head -- enough to see WHICH message said what, not enough to make
    this a second copy of the company's data.
    """
    kept: list[dict[str, Any]] = []
    for m in list(messages or [])[-80:]:
        if not isinstance(m, dict):
            continue
        role = str(m.get("role") or "")
        item: dict[str, Any] = {"role": role}
        content = m.get("content")
        if isinstance(content, str):
            item["content_len"] = len(content)
            item["content_head"] = content[:160]
        calls = m.get("tool_calls") or []
        if calls:
            item["tool_calls"] = [
                {"id": str(c.get("id") or ""),
                 "name": str((c.get("function") or {}).get("name") or ""),
                 "arguments_len": len(str((c.get("function") or {}).get("arguments") or ""))}
                for c in calls if isinstance(c, dict)
            ]
        if role == "tool":
            item["tool_call_id"] = str(m.get("tool_call_id") or "")
        kept.append(item)
    names: list[str] = []
    for t in list(tools or []):
        fn = (t.get("function") or {}) if isinstance(t, dict) else {}
        names.append(str(fn.get("name") or ""))
    return {
        "model": model,
        "error": "%s: %s" % (type(exc).__name__, exc),
        "message_count": len(list(messages or [])),
        "tool_count": len(list(tools or [])),
        "tool_names": names,
        "messages": kept,
    }


def is_unknown_model_error(exc: BaseException) -> bool:
    """True when the provider says it does not serve that model.

    v2.2.154. This is a fact about the LINK, not about the
    CREDENTIAL: the key is fine, the account is fine, the model id is
    not served. The chain that carries such a link walks into it on
    every call and dies there every time.

    Live evidence on the deployed product: the house chain carried
    ``MiniMax-M3-priority``, which the provider does not serve. It was
    asked 4,303 times over the company's life and failed 4,303 times --
    100 percent, because nothing can make it answer.
    """
    blob = " ".join([
        str(exc).lower(),
        _code_of(exc).lower(),
        type(exc).__name__.lower(),
    ])
    return any(phrase in blob for phrase in _UNKNOWN_MODEL_PHRASES)


class ProviderKeyDead(Exception):
    """The provider refused the request because the API KEY is dead.

    v2.2.141. Not a blip and not a malformed request: the credential
    itself was rejected -- 401/403, out of quota, out of credit. A
    retry against one of these cannot succeed; it can only spend the
    customer's money. So the kernel stops, says so, and lets the chain
    move on to a provider that can still answer.

    v2.2.145. The exception now carries the VERDICT, because there are
    two different facts here and the job's fate depends on which one it
    is:

    * ``dead_key`` -- the key was refused. The job ends (v2.2.144).
    * ``periodic`` -- the account's WINDOW is exhausted. The job is
      parked and resumes when the window resets (v2.2.145).

    The verdict travels with the exception so the caller never has to
    re-classify the error (and cannot classify it differently), and so
    the chain's "this provider is blocked" path can carry the same
    verdict the live call produced.
    """

    def __init__(self, provider: str, model: str = "", detail: str = "",
                 status: int | None = None,
                 verdict: str = "dead_key") -> None:
        self.provider = provider
        self.model = model
        self.detail = redact_secrets(detail)
        self.status = status
        # v2.2.154. "dead_model" is a third verdict: the LINK is dead
        # (the provider does not serve that model id), while the key
        # and the account are fine. It must never be mistaken for a
        # refused credential -- that would end a job that can still run
        # on the next link in the chain.
        self.verdict = (verdict if verdict in ("dead_key", "periodic",
                                               "dead_model")
                        else "dead_key")
        super().__init__(self.describe())

    def describe(self) -> str:
        """One line an operator can act on."""
        if self.verdict == "periodic":
            bits = [f"the {self.provider} account is out of quota for now"]
        elif self.verdict == "dead_model":
            bits = [f"the {self.provider} provider does not serve "
                    f"model {self.model}"]
        else:
            bits = [f"the {self.provider} API key was refused"]
            if self.model:
                bits.append(f"(model {self.model})")
        if self.status:
            bits.append(f"HTTP {self.status}")
        out = " ".join(bits)
        if self.detail:
            out += f": {self.detail}"
        return out


class DeadModelRegistry:
    """The model ids the provider does not serve, so we stop asking.

    v2.2.154. Process-wide on purpose, like the provider registry: a
    link that cannot work is a fact about the PROVIDER'S CATALOG, not
    about the agent that happened to walk into it first. The company
    runs many agents in ONE process, and a link that is dead for one
    of them is dead for all of them.

    The block has a COOLDOWN, not a lifetime: a provider that adds the
    model later should be able to serve it again without a restart of
    the company.
    """

    def __init__(self) -> None:
        self._links: dict[str, dict[str, Any]] = {}

    @staticmethod
    def cooldown() -> float:
        """How long an unserved model id stays skipped, in seconds."""
        var, default = "AGENT_DEAD_MODEL_COOLDOWN", 3600.0
        try:
            return max(0.0, float(os.environ.get(var, str(default))))
        except (TypeError, ValueError):
            return default

    def mark(self, model: str, detail: str,
             status: int | None = None) -> dict[str, Any]:
        """Record that the provider does not serve this model id."""
        now = time.time()
        existing = self._links.get(model)
        if existing is not None:
            existing["last_detail"] = redact_secrets(detail)
            existing["hits"] = int(existing.get("hits", 1)) + 1
            existing["until"] = now + self.cooldown()
            return existing
        episode = {
            "model": model,
            "detail": redact_secrets(detail),
            "status": status,
            "at": now,
            "until": now + self.cooldown(),
            "reported": False,
            "hits": 1,
        }
        self._links[model] = episode
        return episode

    def resolve(self, model: str) -> bool:
        """The model ANSWERED, so the link is alive after all.

        v2.2.154. The same rule as the provider registry: a model that
        works is not dead, and the episode is dropped so a later outage
        is a NEW outage and gets its own report.
        """
        return self._links.pop(model, None) is not None

    def blocked(self, model: str) -> dict[str, Any] | None:
        """The episode skipping this model id, if it is still skipping."""
        episode = self._links.get(model)
        if not episode:
            return None
        if time.time() >= float(episode.get("until") or 0):
            # The cooldown is over: let ONE probe through. If it fails
            # the same way, mark() starts a new episode.
            return None
        return episode

    def unreported(self) -> list[dict[str, Any]]:
        """The episodes the operator has not been told about yet."""
        return [ep for ep in self._links.values() if not ep.get("reported")]

    def claim_report(self, model: str) -> bool:
        """Claim the right to report this episode. True if it was ours."""
        episode = self._links.get(model)
        if not episode:
            return False
        if episode.get("reported"):
            return False
        episode["reported"] = True
        return True

    def snapshot(self) -> list[dict[str, Any]]:
        """Every episode, for the operator's counter dump."""
        return [dict(ep) for ep in self._links.values()]

    def clear(self) -> None:
        """Forget every episode. Used by the tests and by an operator."""
        self._links.clear()


#: One registry for the whole process.
DEAD_MODELS = DeadModelRegistry()


class DeadProviderRegistry:
    """The providers whose key has been refused, so we stop calling them.

    v2.2.141. Process-wide on purpose: the company runs many agents in
    ONE process, and a dead key is a fact about the CREDENTIAL, not
    about the agent that happened to hit it first. If only that agent
    remembered, the next agent would walk straight into the same wall.

    The block has a COOLDOWN, not a lifetime: an operator who fixes
    the key does not have to restart the company to get it back. After
    the cooldown one probe is allowed through; if it fails the same
    way, the cooldown starts again.
    """

    def __init__(self) -> None:
        self._episodes: dict[str, dict[str, Any]] = {}

    @staticmethod
    def cooldown(verdict: str = "dead_key") -> float:
        """How long a refused provider stays blocked, in seconds.

        v2.2.145. The two verdicts get DIFFERENT cooldowns, because
        they are different facts.

        A refused KEY is fixed by a human, and the operator may want
        it back in minutes. A PERIODIC limit resets on its own -- daily,
        weekly, monthly -- so probing it every five minutes is both
        wasteful and pointless: inside the window it can only fail.
        The periodic cooldown is longer on purpose, and the job parked
        behind it waits.
        """
        if verdict == "periodic":
            var, default = "AGENT_PERIODIC_LIMIT_COOLDOWN", 3600.0
        else:
            var, default = "AGENT_DEAD_KEY_COOLDOWN", 300.0
        try:
            return max(0.0, float(os.environ.get(var, str(default))))
        except (TypeError, ValueError):
            return default

    def mark(self, provider: str, model: str, detail: str,
             status: int | None = None,
             verdict: str = "dead_key") -> dict[str, Any]:
        """Record that the provider refused the request.

        The episode is kept for the life of the process: the operator is
        told ONCE per provider. A second agent that walks into the same
        wall must not page the owner again -- and a key that is still
        dead five minutes later must not start a second page either.

        v2.2.145. The episode now carries the VERDICT, because the
        cooldown and the job's fate both depend on which refusal this
        was, and the chain's "this provider is blocked" path has to
        raise the same verdict the live call produced.
        """
        now = time.time()
        verdict = verdict if verdict in ("dead_key", "periodic") else "dead_key"
        existing = self._episodes.get(provider)
        if existing is not None:
            existing["last_detail"] = redact_secrets(detail)
            existing["hits"] = int(existing.get("hits", 1)) + 1
            existing["until"] = now + self.cooldown(verdict)
            existing["verdict"] = verdict
            return existing
        episode = {
            "provider": provider,
            "model": model,
            "detail": redact_secrets(detail),
            "status": status,
            "verdict": verdict,
            "at": now,
            "until": now + self.cooldown(verdict),
            "reported": False,
            "hits": 1,
        }
        self._episodes[provider] = episode
        return episode

    def resolve(self, provider: str) -> bool:
        """The provider ANSWERED again, so the outage is over.

        v2.2.145. The episode is dropped, which means the next outage
        is a NEW outage and gets its own page. Without this, a provider
        that came back and then failed again would never be reported
        twice in the life of the process -- and the operator would
        never hear about the second one.

        It is also the signal a parked job waits for: the job resumes
        because the provider really answered, not because a timer said
        so.
        """
        return self._episodes.pop(provider, None) is not None

    def blocked(self, provider: str) -> dict[str, Any] | None:
        """The episode blocking this provider, if it is still blocked."""
        episode = self._episodes.get(provider)
        if not episode:
            return None
        if time.time() >= float(episode.get("until") or 0):
            # The cooldown is over: let ONE probe through. If it fails
            # the same way, mark() starts a new episode.
            return None
        return episode

    def unreported(self) -> list[dict[str, Any]]:
        """The episodes the operator has not been told about yet."""
        return [ep for ep in self._episodes.values() if not ep.get("reported")]

    def claim_report(self, provider: str) -> bool:
        """Claim the right to report this episode. True if it was ours.

        v2.2.141. The report happens once per episode. Whoever gets
        here first reports; everybody else is told it is already
        reported.
        """
        episode = self._episodes.get(provider)
        if not episode:
            return False
        if episode.get("reported"):
            return False
        episode["reported"] = True
        return True

    def snapshot(self) -> list[dict[str, Any]]:
        """Every episode, for the operator's counter dump."""
        return [dict(ep) for ep in self._episodes.values()]

    def clear(self) -> None:
        """Forget every episode. Used by the tests and by an operator."""
        self._episodes.clear()


#: One registry for the whole process.
DEAD_PROVIDERS = DeadProviderRegistry()


# ---------- v2.2.287: A THROTTLE, NOT A HAMMER ----------
#
# The company runs many agents -- CEO, COO, QC, Programmer, Designer,
# Copywriter -- inside ONE OS process, and every one of them calls the
# SAME provider with the SAME key. So the limit that matters is the
# limit on the KEY, not the limit on one agent's turn. A per-agent
# limiter would let twenty agents each stay inside their own budget
# and the key would still be hammered.
#
# Live, on the deployed product (2026-11-12), MiniMax answered:
#
#     Error code: 429 - Token Plan rate limit reached: Upgrade your
#     Token Plan or switch to pay-as-you-go API usage. (2062)
#
# and the kernel's only answer was to RETRY it -- ``2 ** attempt``
# seconds, four attempts -- which is the one thing the provider said
# not to do. MiniMax's own words for error 2062 are: "Please lower
# your request rate and concurrency and retry, or upgrade your plan
# or switch to pay-as-you-go API usage."
#
# Retrying a rate limit is not retrying. The request was refused
# because the KEY was used too fast, so asking again one second later
# asks the same question the same fast way. Twenty agents doing that
# at once is twenty questions at once -- which is how a company of
# agents turns one key into a 429.
#
# So the CLIENT slows down BEFORE the provider has to refuse:
#
#   * a RATE WINDOW -- at most N requests per 60 seconds, per provider.
#     A call that finds the window full WAITS for a slot. It does not
#     fail, and it does not go looking for another provider.
#   * a CONCURRENCY CAP -- at most N requests in flight, per provider,
#     because the provider's advice names concurrency too.
#
# The limits MiniMax publishes for MiniMax-M3 and MiniMax-M3.1-Flash
# (https://platform.minimax.io/docs/guides/rate-limits, read
# 2026-11-12) are RPM = 200 and TPM = 10,000,000. The kernel counts
# REQUESTS and not TOKENS: the client cannot know a prompt's token
# count before it sends it, so the token ceiling stays with the
# provider and the request ceiling is held here, where it CAN be.
#
# HOW THE THROTTLE IS SWITCHED OFF
#
# ``AGENT_PROVIDER_RPM=0`` (or "off", "none", "disabled") turns the
# RATE WINDOW off; ``AGENT_PROVIDER_MAX_CONCURRENCY=0`` (or the same
# words) turns the CONCURRENCY CAP off. Zero means OFF and not "send
# nothing": the offline runs, the test suite and the operator who
# wants the old behaviour all need a switch that says "do not
# throttle me", and "zero requests a minute" is not that.
#
# A per-provider name wins over the global one:
# ``AGENT_PROVIDER_RPM_MINIMAX`` beats ``AGENT_PROVIDER_RPM``.


#: The requests-per-minute ceiling per provider, when nothing is set.
#:
#: MiniMax's is the published number (200). The others are
#: deliberately conservative: the point of the throttle is to sit
#: UNDER the ceiling, because the ceiling is what the provider
#: enforces by refusing.
PROVIDER_RPM_DEFAULTS: dict[str, int] = {
    "minimax": 200,
    "openai": 300,
    "anthropic": 300,
    "google": 150,
    "custom": 60,
}

#: The cap on requests in flight at once, per provider.
#:
#: Eight is conservative on purpose: the provider's advice for error
#: 2062 is to lower the request rate AND the concurrency, and a cap
#: of eight keeps a dozen agents from holding a dozen sockets open
#: against one key.
PROVIDER_CONCURRENCY_DEFAULTS: dict[str, int] = {
    "minimax": 8,
    "openai": 8,
    "anthropic": 8,
    "google": 6,
    "custom": 4,
}

#: The ceiling for a provider nobody has a number for.
DEFAULT_PROVIDER_RPM = 60
DEFAULT_PROVIDER_CONCURRENCY = 4

#: The width of the rate window, in seconds.
DEFAULT_RATE_WINDOW = 60.0

#: How long a call may WAIT for a slot before the throttle refuses it.
#:
#: The wait is bounded because a turn is bounded: a call that waits
#: for ever is a turn that never ends, and the owner sees a company
#: that stopped. Ninety seconds is longer than the rate window, so a
#: window that is merely full still resolves; a throttle that cannot
#: give a slot in that time is telling the truth about the provider.
DEFAULT_THROTTLE_MAX_WAIT = 90.0

#: How long the company waits after the provider refused the request
#: rate, before that refusal is allowed to reach the agent's retry.
#:
#: The agent's own backoff is ``2 ** attempt`` seconds -- 1, 2, 4 --
#: and a rate limit answered with one second IS the hammer this
#: version is here to stop. Fifteen seconds is long enough for the
#: provider's window to breathe and short enough that a turn
#: survives it.
DEFAULT_RATE_LIMIT_BACKOFF = 15.0

#: The ceiling on that backoff. The wait is bounded on purpose.
RATE_LIMIT_BACKOFF_CAP = 120.0

#: The provider's own words for "you are asking too fast".
RATE_LIMIT_PHRASES = (
    "rate limit",
    "rate_limit",
    "too many requests",
    "too_many_requests",
    "request rate limit",
)

#: The provider's own codes for "you are asking too fast".
#:
#: MiniMax's is 2062: "M Plan rate limit reached ... Please lower
#: your request rate and concurrency and retry".
RATE_LIMIT_ERROR_CODES = frozenset({
    "2062",
    "rate_limit_exceeded",
    "too_many_requests",
    "requests_exceeded",
})


def _env_int(var: str) -> int | None:
    """A limit from the environment. None means "not set".

    The words "off", "none", "disabled", "no" and "false" mean ZERO,
    and for every limit in this file zero means "switched off" (see
    the note above the constants).
    """
    raw = str(os.environ.get(var, "") or "").strip().lower()
    if raw == "":
        return None
    if raw in ("off", "none", "disabled", "no", "false"):
        return 0
    try:
        return int(float(raw))
    except (TypeError, ValueError):
        return None


def _env_float(var: str, default: float) -> float:
    """A number of seconds from the environment. "off" means zero."""
    raw = str(os.environ.get(var, "") or "").strip().lower()
    if raw == "":
        return default
    if raw in ("off", "none", "disabled", "no", "false"):
        return 0.0
    try:
        return float(raw)
    except (TypeError, ValueError):
        return default


def provider_rpm(provider: str) -> int:
    """The requests-per-minute ceiling for this provider. 0 is OFF."""
    specific = _env_int(f"AGENT_PROVIDER_RPM_{provider.upper()}")
    if specific is not None:
        return max(0, specific)
    overall = _env_int("AGENT_PROVIDER_RPM")
    if overall is not None:
        return max(0, overall)
    return PROVIDER_RPM_DEFAULTS.get(provider, DEFAULT_PROVIDER_RPM)


def provider_max_concurrency(provider: str) -> int:
    """The in-flight ceiling for this provider. 0 is OFF."""
    specific = _env_int(f"AGENT_PROVIDER_MAX_CONCURRENCY_{provider.upper()}")
    if specific is not None:
        return max(0, specific)
    overall = _env_int("AGENT_PROVIDER_MAX_CONCURRENCY")
    if overall is not None:
        return max(0, overall)
    return PROVIDER_CONCURRENCY_DEFAULTS.get(provider,
                                             DEFAULT_PROVIDER_CONCURRENCY)


def provider_rate_window() -> float:
    """The width of the rate window, in seconds."""
    return max(0.0, _env_float("AGENT_PROVIDER_RATE_WINDOW",
                               DEFAULT_RATE_WINDOW))


def provider_throttle_max_wait() -> float:
    """How long a call may wait for a slot before it is refused."""
    return max(0.0, _env_float("AGENT_THROTTLE_MAX_WAIT",
                               DEFAULT_THROTTLE_MAX_WAIT))


def provider_rate_limit_backoff() -> float:
    """How long the company waits after the provider refused the rate."""
    value = _env_float("AGENT_RATE_LIMIT_BACKOFF",
                       DEFAULT_RATE_LIMIT_BACKOFF)
    return max(0.0, min(value, RATE_LIMIT_BACKOFF_CAP))


#: What the throttle did, counted.
#:
#: The counters are the operator's evidence that the throttle is
#: doing something: a company that waits is a company that is not
#: being refused. They are process-wide, like the throttle itself.
#:
#: * ``rate_waited`` -- calls that waited for room in the rate window.
#: * ``concurrency_waited`` -- calls that waited for an in-flight slot.
#: * ``refused`` -- calls the throttle could not give a slot to.
#: * ``rate_limited`` -- refusals the provider handed back (a 429).
THROTTLE_COUNTERS: dict[str, int] = {
    "rate_waited": 0,
    "concurrency_waited": 0,
    "refused": 0,
    "rate_limited": 0,
}


def throttle_counters() -> dict[str, int]:
    """What the throttle has done, for the operator's counter dump."""
    return dict(THROTTLE_COUNTERS)


class ProviderThrottleRefused(Exception):
    """The throttle could not get this call a slot in time.

    v2.2.287. The rate window was full (or the concurrency cap was
    saturated) and the bounded wait ran out. This is NOT a provider
    refusal: the provider never saw the request. It carries a 429 so
    the agent's retry loop reads it as TRANSIENT -- worth another try
    in a moment -- and not as a request that would be refused the same
    way again.
    """

    def __init__(self, provider: str, detail: str = "") -> None:
        self.provider = provider
        self.detail = redact_secrets(detail)
        # The status is what makes the agent's classifier call this
        # transient. The kernel's retry loop must not give up on a
        # provider that is merely busy.
        self.status_code = 429
        super().__init__(self.describe())

    def describe(self) -> str:
        """One line an operator can act on."""
        out = (f"the {self.provider} provider is over its request rate and "
               f"the throttle could not get a slot")
        if self.detail:
            out += f": {self.detail}"
        return out


def is_rate_limit_error(exc: BaseException) -> bool:
    """True when the provider refused because the request rate was too
    high.

    v2.2.287. This is a SEPARATE question from
    ``classify_provider_error``, and it is asked separately on
    purpose: the classifier's contract is one of four verdicts and it
    does not change. A rate limit is a TRANSIENT failure that deserves
    a LONG wait, and the classifier cannot say "long" -- so this says
    "rate", and the throttle does the waiting.

    The provider's own words are the evidence: HTTP 429, MiniMax's
    code 2062, and the phrase "Token Plan rate limit reached".
    """
    if isinstance(exc, ProviderThrottleRefused):
        # That is the throttle's own doing, not the provider's. It
        # must not turn into a second penalty on top of the first.
        return False
    if _status_of(exc) == 429:
        return True
    blob = " ".join([
        str(exc).lower(),
        _code_of(exc).lower(),
        type(exc).__name__.lower(),
    ])
    if any(code in blob for code in RATE_LIMIT_ERROR_CODES):
        return True
    return any(phrase in blob for phrase in RATE_LIMIT_PHRASES)


class _ThrottleSlot:
    """What one call holds while its request is on the wire.

    v2.2.287. The slot carries the semaphore it took, so a release
    always goes back to the semaphore the permit came from -- even if
    the limit was changed while the call was running.

    v2.2.344. The slot also carries the time the call spent WAITING for
    the slot. That wait is the kernel's own queue, and the agent's turn
    budget is the model's time -- so the wait is reported, not charged.
    """

    def __init__(self, throttle: "ProviderThrottle",
                 semaphore: asyncio.Semaphore | None,
                 waited: float = 0.0) -> None:
        self._semaphore = semaphore
        self._released = False
        #: How long this call waited for a slot, in seconds.
        self.waited = waited

    def release(self) -> None:
        """Give the concurrency slot back. Safe to call twice."""
        if self._released:
            return
        self._released = True
        if self._semaphore is not None:
            self._semaphore.release()


class ProviderThrottle:
    """One provider's request rate and concurrency, for the process.

    v2.2.287. Process-wide on purpose, like the dead-provider
    registry: the limit belongs to the CREDENTIAL, not to the agent
    that happened to trip over it. If only one agent remembered the
    rate, the next agent would walk straight into the same wall -- and
    the whole company would do it at once.

    The window and the cap are per PROVIDER, so a busy OpenAI never
    slows MiniMax down and one provider's traffic cannot block
    another's.
    """

    def __init__(self, provider: str) -> None:
        self.provider = provider
        # When each request STARTED. A request that started more than
        # one window ago is not in the window any more.
        self._starts: list[float] = []
        # A rate-limit refusal parks the provider for a while: no
        # request goes out until the penalty is over.
        self._penalty_until: float = 0.0
        # An asyncio primitive binds to the loop it is first used in,
        # and a lock that belongs to a closed loop raises "is bound to
        # a different event loop" the moment anybody touches it. So
        # the primitives are made LAZILY, inside the running loop, and
        # made again when the loop changes.
        self._lock: asyncio.Lock | None = None
        self._lock_loop: Any = None
        self._semaphore: asyncio.Semaphore | None = None
        self._semaphore_loop: Any = None
        self._semaphore_limit: int = 0

    # ---- the limits ----

    def rpm(self) -> int:
        """The requests-per-minute ceiling. 0 means the window is OFF."""
        return provider_rpm(self.provider)

    def max_concurrency(self) -> int:
        """The in-flight ceiling. 0 means the cap is OFF."""
        return provider_max_concurrency(self.provider)

    def window(self) -> float:
        """The width of the rate window, in seconds."""
        return provider_rate_window()

    def max_wait(self) -> float:
        """How long a call may wait for a slot before it is refused."""
        return provider_throttle_max_wait()

    # ---- the primitives ----

    def _lock_for(self) -> asyncio.Lock:
        """The lock, made for the loop that is running right now."""
        loop = asyncio.get_running_loop()
        lock = self._lock
        if lock is None or self._lock_loop is not loop:
            lock = asyncio.Lock()
            self._lock = lock
            self._lock_loop = loop
        return lock

    def _semaphore_for(self, limit: int) -> asyncio.Semaphore:
        """The semaphore, made for the loop that is running right now."""
        loop = asyncio.get_running_loop()
        sem = self._semaphore
        if (sem is None or self._semaphore_loop is not loop
                or self._semaphore_limit != limit):
            sem = asyncio.Semaphore(limit)
            self._semaphore = sem
            self._semaphore_loop = loop
            self._semaphore_limit = limit
        return sem

    # ---- taking a slot ----

    async def acquire(self) -> _ThrottleSlot:
        """Take a slot for one request.

        The CONCURRENCY cap is taken first and the rate window
        second, and the order matters. The concurrency cap is what
        keeps the queue for the rate window short -- at most
        ``max_concurrency`` agents waiting -- so when the window opens
        the company does not wake up all at once and blow straight
        through it.

        A call that cannot get a slot within the bounded wait is
        REFUSED, with an error that says so. It is never made to wait
        for ever: a turn that waits for ever is a company that stopped.
        """
        rpm = self.rpm()
        concurrency = self.max_concurrency()
        if rpm <= 0 and concurrency <= 0:
            # The throttle is switched off. Nothing to take, nothing to
            # give back.
            return _ThrottleSlot(self, None)
        deadline = time.monotonic() + self.max_wait()
        semaphore: asyncio.Semaphore | None = None
        # v2.2.344. How long this call stood in the kernel's own queue.
        started = time.monotonic()
        if concurrency > 0:
            semaphore = await self._take_concurrency_slot(concurrency,
                                                          deadline)
        try:
            if rpm > 0:
                await self._take_window_slot(rpm, deadline)
        except BaseException:
            if semaphore is not None:
                semaphore.release()
            raise
        return _ThrottleSlot(self, semaphore, time.monotonic() - started)

    async def _take_concurrency_slot(self, limit: int,
                                     deadline: float) -> asyncio.Semaphore:
        """Wait for one of the in-flight permits."""
        sem = self._semaphore_for(limit)
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            self._refuse("there was no time left to wait for a "
                         "concurrency slot")
        started = time.monotonic()
        try:
            await asyncio.wait_for(sem.acquire(), timeout=remaining)
        except (asyncio.TimeoutError, TimeoutError):
            self._refuse(f"no concurrency slot was free within "
                         f"{self.max_wait():.0f}s")
        # The wait is counted when it was a WAIT: an uncontended
        # permit is taken in microseconds, and a contended one takes
        # milliseconds at the very least.
        if time.monotonic() - started > 0.005:
            THROTTLE_COUNTERS["concurrency_waited"] += 1
        return sem

    async def _take_window_slot(self, rpm: int, deadline: float) -> None:
        """Wait for room in the rate window."""
        window = self.window()
        counted = False
        while True:
            async with self._lock_for():
                now = time.monotonic()
                self._prune(now, window)
                penalty = self._penalty_until
                if now >= penalty and len(self._starts) < rpm:
                    self._starts.append(now)
                    return
                wait = 0.0
                if now < penalty:
                    # A rate-limit refusal is holding the provider.
                    wait = penalty - now
                elif self._starts:
                    # The oldest request in the window leaves it here.
                    wait = (self._starts[0] + window) - now
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                self._refuse(f"the rate window stayed full for "
                             f"{self.max_wait():.0f}s")
            if not counted:
                THROTTLE_COUNTERS["rate_waited"] += 1
                counted = True
            # The sleep is OUTSIDE the lock, so the waiters do not
            # queue up on the lock; they queue up on the window, and
            # the window hands out one slot at a time.
            await asyncio.sleep(min(max(wait, 0.01), remaining))

    def _prune(self, now: float, window: float) -> None:
        """Drop the requests that have left the window."""
        if not self._starts:
            return
        cutoff = now - window
        if self._starts[0] > cutoff:
            return
        self._starts = [s for s in self._starts if s > cutoff]

    def _refuse(self, detail: str) -> None:
        """Refuse the call, and say why."""
        THROTTLE_COUNTERS["refused"] += 1
        raise ProviderThrottleRefused(self.provider, detail)

    # ---- the provider said no ----

    async def back_off_after_rate_limit(self, exc: BaseException) -> None:
        """The provider refused the request rate: slow the company down.

        v2.2.287. The wait happens HERE, inside the client, because
        the agent's retry loop cannot be changed from this file -- and
        because a wait here is a wait for EVERY agent: the penalty
        sits on the shared throttle, so the whole company pauses
        instead of every agent discovering the limit on its own.

        The agent's retry then finds the throttle already satisfied,
        which is the whole point: the refusal is not answered with
        another refusal.
        """
        seconds = provider_rate_limit_backoff()
        THROTTLE_COUNTERS["rate_limited"] += 1
        detail = redact_secrets(str(exc))[:200]
        if seconds <= 0:
            return
        seconds = min(seconds, self.max_wait())
        until = time.monotonic() + seconds
        async with self._lock_for():
            self._penalty_until = max(self._penalty_until, until)
        log.warning(
            "the %s provider refused the request rate (%s); the company "
            "waits %.0fs before it asks again",
            self.provider, detail, seconds)
        await asyncio.sleep(seconds)

    # ---- the operator's view ----

    def snapshot(self) -> dict[str, Any]:
        """What this throttle is doing right now."""
        return {
            "provider": self.provider,
            "rpm": self.rpm(),
            "max_concurrency": self.max_concurrency(),
            "window": self.window(),
            "in_window": len(self._starts),
            "penalized_for": max(0.0, self._penalty_until - time.monotonic()),
        }

    def reset(self) -> None:
        """Forget the window and the penalty. Tests and operators."""
        self._starts = []
        self._penalty_until = 0.0


class ProviderThrottleRegistry:
    """One throttle per provider, for the whole process.

    v2.2.287. The same argument as the dead-provider registry: the
    rate limit belongs to the CREDENTIAL, and the company shares one
    credential. A throttle per agent would be a throttle that does
    not exist.
    """

    def __init__(self) -> None:
        self._throttles: dict[str, ProviderThrottle] = {}

    def for_provider(self, provider: str) -> ProviderThrottle:
        """The throttle for this provider, made on first use."""
        key = str(provider or "openai").strip().lower()
        throttle = self._throttles.get(key)
        if throttle is None:
            throttle = ProviderThrottle(key)
            self._throttles[key] = throttle
        return throttle

    def snapshot(self) -> list[dict[str, Any]]:
        """Every throttle's state, for the operator's counter dump."""
        return [t.snapshot() for t in self._throttles.values()]

    def clear(self) -> None:
        """Forget every window, penalty and counter.

        Used by the tests (one test's window must not be the next
        test's problem) and by an operator who has just changed the
        limits.
        """
        for throttle in self._throttles.values():
            throttle.reset()
        for name in THROTTLE_COUNTERS:
            THROTTLE_COUNTERS[name] = 0


#: One registry for the whole process.
PROVIDER_THROTTLES = ProviderThrottleRegistry()


class ModelClient(Protocol):
    async def call(
        self,
        model: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        temperature: float = 1.0,
        # v2.2.207. THE OUTPUT CAP.
        #
        # It was 16,000, and that is not enough for the work the crew
        # does. The thinking comes out of the SAME budget as the
        # answer: the model thinks for about six thousand tokens on a
        # planning turn, and the COO's plan for a six-file deliverable
        # needs another ten thousand after that. At 16,000 the answer
        # is cut off mid-plan, ``submit_plan`` refuses the half a plan,
        # the model tries again, is cut off again, and the turn dies
        # with NO PLAN -- so no piece is ever created and the job never
        # reaches a worker.
        #
        # Live, 2026-10-27: the LumiGreet job died exactly here ("the
        # model response was cut off by the output limit", then "COO
        # got 4 consecutive error results").
        #
        # The provider serves 32,768: measured on the live provider,
        # 32,768 answers with ``finish_reason "stop"`` and 6,087
        # characters, while 8,192 answers with ``finish_reason
        # "length"`` and nothing at all. And it fits the turn: at about
        # 190 tokens a second, 32,768 tokens is roughly three minutes
        # of the 900-second turn.
        max_tokens: int = 32768,
        *,
        thinking_mode: str = "auto",
        model_chain: list[dict[str, Any]] | None = None,
        role: str = "",
        task_id: str = "",
        company_id: str = "",
        on_provider_dead: Callable[[ProviderKeyDead], Awaitable[None]] | None = None,
    ) -> ModelResponse: ...


# ---------- Mock ----------

def _content_text(content: Any) -> str:
    """The TEXT of a message's content.

    v2.2.92. A message content is normally a string, but a message that
    carries an IMAGE has a list of parts (the shape the model APIs
    accept for a picture). The text of such a message is the text
    parts joined -- the image part has no text to read.
    """
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        out: list[str] = []
        for part in content:
            if isinstance(part, dict):
                if str(part.get("type") or "") == "text":
                    out.append(str(part.get("text") or ""))
            elif isinstance(part, str):
                out.append(part)
        return "\n".join(out)
    return ""


class MockModelClient:
    """Deterministic mock for offline tests.

    A small built-in scenario library keyed on prompt content. Tests
    can register more scenarios; the default is a generic helpful
    "I'll do the next thing" responder.
    """

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.scenarios: list[dict[str, Any]] = []

    def register(self, match: str, response: ModelResponse) -> None:
        self.scenarios.append({"match": match, "response": response})

    def register_for_role(self, role: str, match: str, response: ModelResponse) -> None:
        """Register a scenario that only fires for the given agent role."""
        self.scenarios.append({"match": match, "response": response, "role": role})

    async def call(
        self,
        model: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        temperature: float = 1.0,
        # v2.2.207. THE OUTPUT CAP.
        #
        # It was 16,000, and that is not enough for the work the crew
        # does. The thinking comes out of the SAME budget as the
        # answer: the model thinks for about six thousand tokens on a
        # planning turn, and the COO's plan for a six-file deliverable
        # needs another ten thousand after that. At 16,000 the answer
        # is cut off mid-plan, ``submit_plan`` refuses the half a plan,
        # the model tries again, is cut off again, and the turn dies
        # with NO PLAN -- so no piece is ever created and the job never
        # reaches a worker.
        #
        # Live, 2026-10-27: the LumiGreet job died exactly here ("the
        # model response was cut off by the output limit", then "COO
        # got 4 consecutive error results").
        #
        # The provider serves 32,768: measured on the live provider,
        # 32,768 answers with ``finish_reason "stop"`` and 6,087
        # characters, while 8,192 answers with ``finish_reason
        # "length"`` and nothing at all. And it fits the turn: at about
        # 190 tokens a second, 32,768 tokens is roughly three minutes
        # of the 900-second turn.
        max_tokens: int = 32768,
        thinking_mode: str = "auto",
        model_chain: list[dict[str, Any]] | None = None,
        role: str | None = None,
        on_provider_dead: Callable[[ProviderKeyDead], Awaitable[None]] | None = None,
        **kwargs: Any,
    ) -> ModelResponse:
        # v2.2.4: the agent now passes thinking_mode / model_chain / role.
        # Accept them here (and ignore them) so the offline mock keeps
        # working against the current agent call signature. Before this,
        # MockModelClient.call raised TypeError on the extra kwargs, which
        # broke every offline test that used it.
        self.calls.append({"model": model, "messages": messages, "tools": tools})
        # The agent's system prompt contains "# Company context" + role-specific
        # prompt. Detect which role this is by matching the role-specific
        # opener phrases in ROLE_PROMPTS.
        system_msg = next(
            (_content_text(m.get("content")) for m in messages
             if m.get("role") == "system"),
            "",
        )
        role = "unknown"
        # Match the specific opener phrases used in agentkernel.prompts
        # and the role-card renderer. v3.7: workers use "You are a {role}"
        # (from the generic worker template), orchestrators use
        # "You are the {role}" (from prompts.py).
        OPENERS = [
            ("CEO", "You are the CEO"),
            ("CFO", "You are the CFO"),
            ("COO", "You are the COO"),
            ("Integrator", "You are an Integrator"),
            ("QC", "You are the QC"),
            ("Sales", "You are the Sales"),
            # Workers (role cards)
            ("Copywriter", "You are a Copywriter"),
            ("Designer", "You are a Designer"),
            ("Categorizer", "You are a Categorizer"),
            ("Reconciler", "You are a Reconciler"),
            ("Report Writer", "You are a Report Writer"),
        ]
        for r, opener in OPENERS:
            if opener in (system_msg or ""):
                role = r
                break
        # Combine ALL user messages + system so scenario matches can fire
        # on any context content (history is included in the prompt).
        all_user = "\n".join(
            _content_text(m.get("content")) for m in messages
            if m.get("role") == "user"
        )
        # The most recent user message is the one the agent is reacting to.
        # We match scenarios in REVERSE registration order (most recent first)
        # so the scenario that explicitly handles the newest inbound message
        # wins, instead of FIFO matching the wrong inbound.
        last_user = next(
            (_content_text(m.get("content")) for m in reversed(messages)
             if m.get("role") == "user"),
            "",
        )
        # Candidates: scenarios for this role whose match appears in the
        # all_user blob. Prefer ones that match in last_user; fall back
        # to the all_user blob.
        candidates = []
        for sc in self.scenarios:
            if sc.get("role") and sc["role"] != role:
                continue
            if sc["match"] in all_user:
                in_last = sc["match"] in last_user
                candidates.append((in_last, sc))
        if candidates:
            # prefer the one matching last_user; among those, FIFO
            candidates.sort(key=lambda x: (not x[0], self.scenarios.index(x[1])))
            chosen = candidates[0][1]
            self.scenarios.remove(chosen)
            return chosen["response"]
        # default: emit a no-tool text response that the kernel can parse
        return ModelResponse(
            text=json.dumps({
                "action": "respond",
                "message": "Acknowledged. Proceeding with the next step.",
                "next_role": "",
            }),
            usage=Usage(input_tokens=120, output_tokens=24),
            model=model,
            finish_reason="stop",
        )

    async def stream(
        self,
        model: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        temperature: float = 1.0,
        # v2.2.207. THE OUTPUT CAP.
        #
        # It was 16,000, and that is not enough for the work the crew
        # does. The thinking comes out of the SAME budget as the
        # answer: the model thinks for about six thousand tokens on a
        # planning turn, and the COO's plan for a six-file deliverable
        # needs another ten thousand after that. At 16,000 the answer
        # is cut off mid-plan, ``submit_plan`` refuses the half a plan,
        # the model tries again, is cut off again, and the turn dies
        # with NO PLAN -- so no piece is ever created and the job never
        # reaches a worker.
        #
        # Live, 2026-10-27: the LumiGreet job died exactly here ("the
        # model response was cut off by the output limit", then "COO
        # got 4 consecutive error results").
        #
        # The provider serves 32,768: measured on the live provider,
        # 32,768 answers with ``finish_reason "stop"`` and 6,087
        # characters, while 8,192 answers with ``finish_reason
        # "length"`` and nothing at all. And it fits the turn: at about
        # 190 tokens a second, 32,768 tokens is roughly three minutes
        # of the 900-second turn.
        max_tokens: int = 32768,
        **kwargs: Any,
    ) -> AsyncIterator[StreamChunk]:
        """The mocked answer, as ONE chunk.

        The mock has no provider, so it cannot stream: the answer
        arrives as the single final chunk, exactly like a provider that
        cannot stream.
        """
        resp = await self.call(model, messages, tools, temperature,
                                max_tokens, **kwargs)
        yield StreamChunk(
            text=resp.text,
            done=True,
            model=resp.model or model,
            input_tokens=resp.usage.input_tokens,
            output_tokens=resp.usage.output_tokens,
        )


# ---------- Real ----------

class RealModelClient:
    """Routes to OpenAI, Anthropic, Google, or MiniMax based on model name.

    API keys come from the env-var-per-provider convention:
        OPENAI_API_KEY, ANTHROPIC_API_KEY, GOOGLE_API_KEY, MINIMAX_API_KEY
    """

    # v2.2.355. THE PREFIX TABLES MOVED to ``agentkernel.provider_chain``.
    #
    # The chain composer -- which decides what a role may talk to -- and
    # this client -- which does the talking -- have to agree about which
    # provider serves a model id. Two copies of the tables would be two
    # answers to one question, so there is ONE list and these names
    # point at it.
    OPENAI_PREFIXES = provider_chain.OPENAI_PREFIXES
    ANTHROPIC_PREFIXES = provider_chain.ANTHROPIC_PREFIXES
    GOOGLE_PREFIXES = provider_chain.GOOGLE_PREFIXES
    MINIMAX_PREFIXES = provider_chain.MINIMAX_PREFIXES
    OPENAI_COMPAT_PREFIXES = provider_chain.OPENAI_COMPAT_PREFIXES

    def __init__(self) -> None:
        self._cache_keys: dict[str, str] = {}
        # v2.2.361. THE PARAMETERS THIS PROVIDER REFUSED.
        #
        # A provider that does not know a parameter says so with a 400
        # and the parameter's name. The kernel is told ONCE and never
        # sends it again: a request that is refused on every call is a
        # request that costs a turn and buys nothing.
        self._custom_refused_params: set[str] = set()

    def _key(self, provider: str) -> str | None:
        """The provider's key, or None when there is none.

        v2.2.355. The env-var map moved to ``agentkernel.provider_chain``
        with the rest of the provider facts, so the key a provider is
        read from and the wire it is read over are ONE contract.
        """
        if provider in self._cache_keys:
            return self._cache_keys[provider]
        v = provider_chain.key_for(provider)
        self._cache_keys[provider] = v or ""
        return v

    def _classify(self, model: str) -> str:
        """The provider that serves this model.

        v2.2.355. ONE reader of the prefix tables: this delegates to
        ``agentkernel.provider_chain``, which is where the chain
        composer reads them too.
        """
        return provider_chain.provider_for_model(model)

    def _model_supports_reasoning(self, model: str) -> bool:
        """Return True if the named model has a separate reasoning pass.

        Uses the control-plane catalog when available (it carries an
        explicit `reasoning_supported` flag). Falls back to a small
        allowlist for the M-series models we know about.
        """
        try:
            from ._catalog_compat import supports_reasoning as _cat_supports  # type: ignore
            if _cat_supports(model):
                return True
        except Exception:
            pass
        # Fallback: legacy hard-coded knowledge for MiniMax models.
        m = model.lower()
        if m.startswith("minimax-m3"):
            return True
        if m.startswith("minimax-m2"):
            return False  # M2.x are non-reasoning workhorses
        # Unknown provider / model — be safe and assume no thinking.
        return False

    def _resolve_thinking_mode(self, thinking_mode: str, model: str) -> str:
        """Resolve "auto" against the model's reasoning_default_on flag.

        Returns "always" / "off" / "adaptive" (caller maps adaptive/always
        to the wire format). Pure "auto" is replaced by "always" or "off"
        depending on whether the model's reasoning_default is on.
        """
        if thinking_mode in ("always", "off", "enabled", "disabled", "adaptive"):
            return thinking_mode
        # thinking_mode == "auto"
        try:
            from ._catalog_compat import reasoning_default_on as _cat_def  # type: ignore
            if _cat_def(model):
                return "always"
        except Exception:
            pass
        # Default: M3 has reasoning on, M2.x has it off.
        m = model.lower()
        if m.startswith("minimax-m3"):
            return "always"
        return "off"

    async def call(
        self,
        model: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        temperature: float = 1.0,
        # v2.2.207. THE OUTPUT CAP.
        #
        # It was 16,000, and that is not enough for the work the crew
        # does. The thinking comes out of the SAME budget as the
        # answer: the model thinks for about six thousand tokens on a
        # planning turn, and the COO's plan for a six-file deliverable
        # needs another ten thousand after that. At 16,000 the answer
        # is cut off mid-plan, ``submit_plan`` refuses the half a plan,
        # the model tries again, is cut off again, and the turn dies
        # with NO PLAN -- so no piece is ever created and the job never
        # reaches a worker.
        #
        # Live, 2026-10-27: the LumiGreet job died exactly here ("the
        # model response was cut off by the output limit", then "COO
        # got 4 consecutive error results").
        #
        # The provider serves 32,768: measured on the live provider,
        # 32,768 answers with ``finish_reason "stop"`` and 6,087
        # characters, while 8,192 answers with ``finish_reason
        # "length"`` and nothing at all. And it fits the turn: at about
        # 190 tokens a second, 32,768 tokens is roughly three minutes
        # of the 900-second turn.
        max_tokens: int = 32768,
        *,
        thinking_mode: str = "auto",
        reasoning_effort: str = "",
        model_chain: list[dict[str, Any]] | None = None,
        role: str = "",
        task_id: str = "",
        company_id: str = "",
        on_provider_dead: Callable[[ProviderKeyDead], Awaitable[None]] | None = None,
    ) -> ModelResponse:
        """Call a model, with optional fallback to a model chain on failure.

        ``task_id`` and ``company_id`` say which job the call belongs to.
        They do NOT change the answer: they say where the call's TRACE
        belongs, so the dashboard can show which model did what, for which
        job, at what cost.

        ``thinking_mode`` is "auto" | "always" | "off". It is honored by the
        MiniMax adapter today; other providers currently ignore it (they each
        have their own reasoning conventions).

        ``model_chain`` is an ordered list of {"model_id": str,
        "prefer": "thinking"|"no_thinking"|"auto", "max_thinking_tokens":
        int|None}. When the primary ``model`` fails with a transient or
        HTTP error, the chain is tried in order. The chain's ``prefer`` field
        overrides the top-level ``thinking_mode`` for that entry.

        v2.2.141. ``on_provider_dead`` is called ONCE per outage when a
        provider refuses the CREDENTIAL itself (401/403, out of quota,
        out of credit). The kernel then stops calling that provider
        instead of retrying it, and the operator is told. A dead key is
        not a hiccup: a retry cannot succeed, it can only spend the
        customer's money.
        """
        provider = self._classify(model)
        chain = list(model_chain or [])
        # If the primary model is also the first entry in the chain, dedupe.
        if chain and chain[0].get("model_id") == model:
            chain = chain[1:]
        # v2.2.355. THE CHAIN FOLLOWS THE WIRING.
        #
        # A link whose provider is not wired is DROPPED: there is no
        # key for it, so the call could only come back "missing key",
        # and the company would spend a turn learning what the
        # operator already said.
        #
        # v2.2.356. AND THE LOCAL WIRE IS A REPLACEMENT, NOT A
        # FALLBACK.
        #
        # The PRIMARY goes into the rule with the chain, because the
        # primary is what the role talks to first: when the role has a
        # wired provider -- the primary, or a link that survived -- the
        # local wire is NOT added. While the cloud is enabled it is the
        # only provider, and a cloud failure reaches the operator
        # (parked on a limit that resets, ended on a refused key,
        # retried and then failed on a transient error) instead of
        # being answered by a quieter model on the operator's own
        # machine.
        chain = provider_chain.effective_chain(chain, primary=model)
        last_err_resp: ModelResponse | None = None
        # The most recent failure that arrived as an EXCEPTION, across
        # the whole chain. It is handed to the caller once the chain is
        # exhausted, because the kernel's retry loop only fires on a
        # raised exception. It is deliberately NOT reset per entry: if
        # the primary raised a 500 and the fallback had no key, the
        # primary's failure is still the one worth retrying.
        last_exc: Exception | None = None
        # v2.2.141. The refusal that names the CREDENTIAL. It is kept
        # separately so a chain that was SKIPPED (the provider is known
        # to be dead) still reaches the caller: skipping is not an
        # answer, and the kernel has to hear why.
        dead_exc: ProviderKeyDead | None = None
        # v2.2.141. Somebody may have found the dead key on a call
        # site that had no reporter (a capability tool, say). Say it
        # here, so the operator always hears about it.
        await self._report_dead_providers(on_provider_dead)
        context = tracing.resolve_context(company_id=company_id,
                                           task_id=task_id, role=role)
        for attempt, entry in enumerate([{"model_id": model, "prefer": thinking_mode}] + chain):
            m_id = entry.get("model_id") or model
            m_think = entry.get("prefer") or thinking_mode
            prov = self._classify(m_id)
            # v2.2.199. Did this attempt end in a REFUSED REQUEST? The
            # chain must not walk the other links with a request the
            # provider has already refused.
            request_rejected = False
            # v2.2.154. A LINK the provider does not serve is dead:
            # do not put a request on the wire for it. The chain moves
            # on. (The dead CREDENTIAL is the next check.)
            dead_link = DEAD_MODELS.blocked(m_id)
            if dead_link is not None:
                log.warning(
                    "skipping %s: the provider does not serve this model",
                    m_id,
                )
                if last_err_resp is None:
                    last_err_resp = ModelResponse(
                        text=(f"the {prov} provider does not serve model "
                              f"{m_id}"),
                        finish_reason="error",
                        model=m_id,
                    )
                continue
            # v2.2.141. Do NOT put a request on the wire for a provider
            # whose key we already know is dead. The chain moves on.
            blocked = DEAD_PROVIDERS.blocked(prov)
            if blocked is not None:
                log.warning(
                    "skipping %s: %s (blocked for another %.0fs)",
                    m_id, blocked.get("detail") or "the key was refused",
                    float(blocked.get("until") or 0) - time.time(),
                )
                # v2.2.145. The SKIP carries the verdict the live call
                # produced. A provider blocked by a PERIODIC limit must
                # not come back as a dead key, or the job behind it
                # would be killed by a limit that was always going to
                # end on its own.
                dead_exc = ProviderKeyDead(
                    prov, m_id,
                    detail=str(blocked.get("detail") or ""),
                    status=blocked.get("status"),
                    verdict=str(blocked.get("verdict") or "dead_key"),
                )
                continue
            # Every provider call is a SPAN: what ran, on which model, for
            # how long, with how many tokens, and whether it failed.
            with tracing.model_span(m_id, role=role, task_id=task_id,
                                    company_id=company_id,
                                    attributes={"provider": prov,
                                                "attempt": attempt}) as span:
                # v2.2.287. The throttle is bound BEFORE the try, so the
                # handler below always knows WHICH provider's throttle it
                # is talking to -- even when the failure came from the
                # throttle itself.
                throttle = PROVIDER_THROTTLES.for_provider(prov)
                # v2.2.344. THE TIME THIS CALL SPENT IN THE KERNEL'S OWN
                # QUEUE. It is reported to the agent -- the turn's budget
                # is the model's time, and the queue is not the model's
                # work -- and it is reported on BOTH paths: the call that
                # succeeded, and the call that was refused before it ever
                # reached the provider.
                _queued: float | None = None
                _queue_started = time.monotonic()
                try:
                    # v2.2.287. THE THROTTLE GOES IN HERE, AROUND THE
                    # PROVIDER CALL AND NOT AROUND THE CHAIN.
                    #
                    # The window and the cap are per PROVIDER, so a
                    # chain that walks from MiniMax to OpenAI is not
                    # throttled twice for one request, and a busy
                    # OpenAI never slows MiniMax down.
                    slot = await throttle.acquire()
                    _queued = slot.waited
                    try:
                        if prov == "openai":
                            resp = await self._call_openai(m_id, messages, tools, temperature, max_tokens)
                        elif prov == "anthropic":
                            resp = await self._call_anthropic(m_id, messages, tools, temperature, max_tokens)
                        elif prov == "google":
                            resp = await self._call_google(m_id, messages, tools, temperature, max_tokens)
                        elif prov == "minimax":
                            resp = await self._call_minimax(m_id, messages, tools, temperature, max_tokens, thinking_mode=m_think, role=role)
                        elif prov == "custom":
                            resp = await self._call_custom(m_id, messages, tools,
                                                      temperature, max_tokens,
                                                      reasoning_effort=reasoning_effort)
                        else:
                            raise RuntimeError(f"Unknown provider for model {m_id!r}")
                    finally:
                        slot.release()
                    if _queued:
                        try:
                            resp.queued_seconds = _queued
                        except Exception:  # noqa: BLE001
                            pass
                except Exception as e:
                    if _queued is None:
                        # The acquire itself was refused: the whole wait
                        # was the queue, and the provider never saw the
                        # request.
                        _queued = time.monotonic() - _queue_started
                    try:
                        e.queued_seconds = _queued
                    except Exception:  # noqa: BLE001
                        pass
                    # v2.2.287. A RATE LIMIT IS A SIGNAL TO SLOW DOWN,
                    # NOT A HICCUP TO ANSWER IN A SECOND.
                    #
                    # The wait happens HERE, inside the client, so the
                    # agent's own retry loop -- which cannot be edited
                    # from this file -- finds the throttle already
                    # satisfied when it fires again. Before this, a 429
                    # was retried with ``2 ** attempt`` seconds, which
                    # is the hammer the provider's own error 2062
                    # asks the company not to swing.
                    if is_rate_limit_error(e):
                        await throttle.back_off_after_rate_limit(e)
                    # v2.2.141. A refusal that names the CREDENTIAL is
                    # not a blip. Say so, block the provider, and let the
                    # chain move on -- instead of spending the customer's
                    # money on a key that has already said no.
                    #
                    # v2.2.145. There are TWO refusals now and they mean
                    # different things: a refused KEY (the job is dead)
                    # and an exhausted WINDOW (the job is parked until
                    # the window resets). Both block the provider and
                    # both are reported once -- the difference is what
                    # happens to the JOB, and the verdict travels with
                    # the exception so the caller cannot get it wrong.
                    verdict = classify_provider_error(e)
                    # v2.2.203. AN UNKNOWN MODEL IS A DEAD LINK, NOT A
                    # REFUSED REQUEST.
                    #
                    # The provider answers 400 for two different things:
                    # "this request is wrong" and "I do not serve that
                    # model". The first stops the chain (the next model
                    # would refuse it the same way); the second is the
                    # v2.2.154 dead link, and the chain MUST move on --
                    # the next model can answer.
                    request_rejected = (
                        _status_of(e) == 400 and not is_unknown_model_error(e))
                    if request_rejected:
                        # v2.2.199. A 400 IS A BAD REQUEST, NOT A BAD
                        # LINK.
                        #
                        # The chain used to walk every link on a 400:
                        # the same conversation went to MiniMax-M3, then
                        # MiniMax-M2.7, then a model the provider does
                        # not serve -- three more billed requests to be
                        # told the same thing.
                        #
                        # The customer asked twice for this system to
                        # stop burning tokens. A 400 is the provider
                        # saying "this request is wrong", not "this model
                        # is wrong", so the chain stops here and the
                        # request is kept where it can be read.
                        kept_at = tracing.save_refused_request(
                            company_id, task_id,
                            _refused_request_payload(m_id, messages, tools, e))
                        log.warning(
                            "%s refused the request (400); the chain stops "
                            "here and the request was kept at %s",
                            m_id, kept_at or "(it could not be written)")
                    if is_unknown_model_error(e):
                        # v2.2.154. The LINK is dead, not the key and
                        # not the account. Mark the model id, tell the
                        # operator ONCE, and let the chain move on to a
                        # model that can answer. The credential is
                        # untouched -- this is not a dead key.
                        detail = redact_secrets(str(e))
                        DEAD_MODELS.mark(m_id, detail, _status_of(e))
                        await self._report_dead_models(on_provider_dead)
                    elif verdict in ("dead_key", "periodic"):
                        detail = redact_secrets(str(e))
                        DEAD_PROVIDERS.mark(prov, m_id, detail, _status_of(e),
                                           verdict=verdict)
                        e = ProviderKeyDead(prov, m_id, detail=detail,
                                             status=_status_of(e),
                                             verdict=verdict)
                        await self._report_dead_providers(on_provider_dead)
                    # Don't swallow — surface via ModelResponse, but remember we tried.
                    resp = ModelResponse(
                        text=f"model call exception: {e}",
                        finish_reason="error",
                        model=m_id,
                    )
                    last_exc = e
                    span.failed = True
                    span.error = f"{type(e).__name__}: {e}"
                else:
                    span.input_tokens = resp.usage.input_tokens
                    span.output_tokens = resp.usage.output_tokens
                    if resp.finish_reason in ("error", "missing_key"):
                        span.failed = True
                        span.error = resp.text[:500]
            # v2.2.199. A REFUSED REQUEST STOPS THE CHAIN.
            #
            # The other links are the same conversation on the same
            # provider: they will refuse it the same way. Sending it
            # again is the customer's money for the same sentence.
            if request_rejected:
                last_err_resp = resp
                break
            # If the response is a hard failure, try the next chain entry.
            if resp.finish_reason in ("error", "missing_key"):
                last_err_resp = resp
                continue
            # v2.2.155. A response the provider CUT OFF is not an answer.
            #
            # The cut lands in the middle of the model's output, so a
            # tool call inside it arrives with its arguments EMPTY: the
            # plan the COO was submitting never reached the kernel. The
            # chain used to accept that as the answer, so the job sat
            # there with an empty plan while every other model in the
            # chain was healthy.
            #
            # Live: the COO's planning turn spent ~15,800 tokens
            # THINKING (43,599 characters of reasoning) to produce a
            # 152-character answer, ran into the 16,000-token cap, and
            # the submit_plan arguments arrived as "{}". The plan never
            # landed, and the turn went looking for files instead.
            #
            # A cut-off answer that carries NO usable action is a FAILED
            # attempt on this link, exactly like an exception: the chain
            # moves on to a model that can finish the job. Two things can
            # be true of a cut-off answer, and they are told apart by
            # what it carries:
            #
            # * it made a USABLE CALL (a worker whose file was written):
            #   the work happened, so the answer is KEPT and the agent
            #   continues the turn (v2.2.52).
            # * it carries no usable action -- the model burned the whole
            #   budget THINKING and never got to the call, or the call's
            #   arguments never arrived: nothing happened, and the link
            #   has not done the job.
            #
            # And if NO link can answer, the cut-off response comes back
            # to the agent as it was: the turn continues (v2.2.52), the
            # worker is told it was cut off, and the continuation is
            # capped. The chain never turns an incomplete answer into a
            # fake one.
            if _is_truncated_response(resp) and not _has_usable_action(resp):
                span.failed = True
                span.error = ("the response was cut off by the output limit "
                              "before it made a usable call")
                last_err_resp = resp
                continue
            # v2.2.157: AN EMPTY ANSWER IS NOT AN ANSWER.
            #
            # Live, on the deployed v2.2.156 build (task 62bd8d9c): the
            # COO's planning turn came back with NOTHING -- no text, no
            # tool call, no usage -- after 84 seconds. It was not marked
            # "length", so the rule above did not fire, and the chain
            # accepted it as the answer. The agent read it as a "respond"
            # action, the turn ended with no plan, and the job sat in
            # coo_assigned for 18 minutes until the stall watchdog
            # re-asked the COO.
            #
            # An answer with nothing in it is not an answer: the link did
            # not answer, so the chain moves on -- the same rule as the
            # cut-off answer that carries no usable action (v2.2.155).
            if _is_empty_answer(resp):
                span.failed = True
                span.error = ("the model answered with nothing: no text "
                              "and no call")
                last_err_resp = resp
                continue
            # The answer landed: put it on the live text channel, so the
            # dashboard can show what this agent just said.
            #
            # v2.2.145. The provider ANSWERED: the outage is over, so
            # the episode is dropped. The next outage is a new outage
            # and gets its own page -- a provider that came back and
            # then failed again must not be silent the second time.
            # It is also the signal a parked job waits for: the job
            # resumes because the provider really answered.
            DEAD_PROVIDERS.resolve(prov)
            # v2.2.154. The model ANSWERED, so the link is alive: drop
            # the episode, so a later outage is a NEW outage and gets
            # its own report.
            DEAD_MODELS.resolve(m_id)
            _publish_answer(context, resp.text, resp.model or m_id)
            return resp
        # All chain entries failed.
        #
        # A provider error has to REACH the caller. The kernel's retry
        # loop (agent.py) only fires on a raised exception, so returning
        # the error as a ModelResponse left the documented retry on
        # 429/5xx (AGENT_CALL_RETRIES) dead: the turn took the error
        # text for the model's answer and carried on as if the model
        # had replied.
        #
        # The chain still gets its turn above -- what is raised is the
        # most recent failure that arrived as an EXCEPTION, from any
        # entry. If the primary was down and the fallback merely had no
        # key, the primary's failure is the one worth retrying.
        if last_exc is not None:
            raise last_exc
        # v2.2.141. The chain had nothing to work with because a
        # provider was SKIPPED -- its key is dead. That has to reach the
        # caller as a refusal, not as a generic "chain exhausted": the
        # kernel needs to know not to retry.
        if dead_exc is not None:
            raise dead_exc
        return last_err_resp or ModelResponse(
            text=f"model chain exhausted for {model}",
            finish_reason="error",
            model=model,
        )

    async def _report_dead_providers(
        self,
        on_provider_dead: Callable[[ProviderKeyDead], Awaitable[None]] | None,
    ) -> None:
        """Hand the operator a provider whose key is not usable.

        v2.2.141. The report happens ONCE per outage. The model client
        knows WHEN; the reporter decides whether this is the first
        time it has been said -- so the client does NOT claim the
        report itself, it hands the episode over and lets the reporter
        claim it. Without this, a dead key would page the operator
        once per agent, per job, per turn -- which is its own kind of
        flood.
        """
        if on_provider_dead is None:
            return
        for episode in DEAD_PROVIDERS.unreported():
            provider = str(episode.get("provider") or "")
            # v2.2.145. The episode carries the VERDICT, and it has to
            # travel with the report. Without it the operator is told
            # "your key is broken" about a provider whose plan window
            # simply has not reset yet -- which sends them to fix
            # something that is not broken, and makes the job behind it
            # look dead when it is only waiting.
            dead = ProviderKeyDead(
                provider,
                str(episode.get("model") or ""),
                detail=str(episode.get("detail") or ""),
                status=episode.get("status"),
                verdict=str(episode.get("verdict") or "dead_key"),
            )
            try:
                result = on_provider_dead(dead)
                if hasattr(result, "__await__"):
                    await result
            except Exception:  # noqa: BLE001
                log.exception("could not report the dead %s API key",
                              provider or "provider")

    async def _report_dead_models(
        self,
        on_provider_dead: Callable[[ProviderKeyDead], Awaitable[None]] | None,
    ) -> None:
        """Hand the operator a model the provider does not serve.

        v2.2.154. Reported ONCE per link, exactly like the dead
        provider: the first agent to walk into it says so, and the rest
        of the company does not repeat it. The report is NOT a refusal
        of the credential -- the key works, the account pays -- so it
        must not end the job behind it. The kernel skips the link and
        carries on with the next one.
        """
        if on_provider_dead is None:
            return
        for episode in DEAD_MODELS.unreported():
            model = str(episode.get("model") or "")
            dead = ProviderKeyDead(
                self._classify(model),
                model,
                detail=str(episode.get("detail") or ""),
                status=episode.get("status"),
                verdict="dead_model",
            )
            try:
                result = on_provider_dead(dead)
                if hasattr(result, "__await__"):
                    await result
            except Exception:  # noqa: BLE001
                log.exception("could not report the dead model link %s",
                              model)

    # ---- per-provider adapters ----

    async def _call_openai(self, model, messages, tools, temperature, max_tokens) -> ModelResponse:
        key = self._key("openai")
        if not key:
            return self._unauthorized("openai", model)
        try:
            from openai import AsyncOpenAI
        except ImportError:
            return self._unauthorized("openai (SDK not installed)", model)
        # v2.2.141. max_retries=0: the KERNEL owns the retry policy.
        # The SDK's own default is 2, so one kernel attempt could put
        # three requests on the wire -- against a key that had already
        # said no. The kernel can read the error; the SDK cannot.
        client = AsyncOpenAI(api_key=key, max_retries=0)
        kwargs = self._openai_kwargs(model, messages, tools, temperature, max_tokens)
        r = await client.chat.completions.create(**kwargs)
        choice = r.choices[0]
        tool_calls: list[ToolCall] = []
        if getattr(choice.message, "tool_calls", None):
            for tc in choice.message.tool_calls:
                args, raw = _parse_tool_arguments(
                    getattr(tc.function, "arguments", None))
                tool_calls.append(ToolCall(name=_tool_name(tc.function.name),
                                           arguments=args,
                                           raw_arguments=raw))
        return ModelResponse(
            text=choice.message.content or "",
            tool_calls=tool_calls,
            usage=Usage(
                input_tokens=getattr(r.usage, "prompt_tokens", 0) or 0,
                output_tokens=getattr(r.usage, "completion_tokens", 0) or 0,
            ),
            model=model,
            finish_reason=choice.finish_reason or "",
        )

    async def _call_anthropic(self, model, messages, tools, temperature, max_tokens) -> ModelResponse:
        key = self._key("anthropic")
        if not key:
            return self._unauthorized("anthropic", model)
        try:
            from anthropic import AsyncAnthropic
        except ImportError:
            return self._unauthorized("anthropic (SDK not installed)", model)
        # v2.2.141. max_retries=0: the kernel owns the retry policy.
        client = AsyncAnthropic(api_key=key, max_retries=0)
        sys = next((m["content"] for m in messages if m.get("role") == "system"), "")
        rest = [m for m in messages if m.get("role") != "system"]
        kwargs: dict[str, Any] = {
            "model": model,
            "messages": rest,
            "system": sys,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        if tools:
            kwargs["tools"] = tools
        r = await client.messages.create(**kwargs)
        tool_calls: list[ToolCall] = []
        text_parts: list[str] = []
        for block in r.content:
            if block.type == "text":
                text_parts.append(block.text)
            elif block.type == "tool_use":
                _args = block.input if isinstance(block.input, dict) else {}
                try:
                    _raw = json.dumps(block.input, default=str)
                except Exception:  # noqa: BLE001
                    _raw = ""
                tool_calls.append(ToolCall(name=_tool_name(block.name),
                                           arguments=_args,
                                           raw_arguments=_raw))
        return ModelResponse(
            text="\n".join(text_parts),
            tool_calls=tool_calls,
            usage=Usage(
                input_tokens=getattr(r.usage, "input_tokens", 0) or 0,
                output_tokens=getattr(r.usage, "output_tokens", 0) or 0,
            ),
            model=model,
            finish_reason=getattr(r, "stop_reason", "") or "",
        )

    async def _call_google(self, model, messages, tools, temperature, max_tokens) -> ModelResponse:
        # Use google-genai SDK if available; else HTTP fallback
        try:
            from google import genai  # type: ignore
        except Exception:
            genai = None  # type: ignore
        key = self._key("google")
        if not key:
            return self._unauthorized("google", model)
        if genai is not None:
            client = genai.Client(api_key=key)
            sys = next((m["content"] for m in messages if m.get("role") == "system"), "")
            rest = [m for m in messages if m.get("role") != "system"]
            config = {
                "temperature": temperature,
                "max_output_tokens": max_tokens,
                "system_instruction": sys or None,
            }
            r = client.models.generate_content(model=model, contents=rest, config=config)
            text = getattr(r, "text", "") or ""
            usage = Usage(
                input_tokens=getattr(getattr(r, "usage_metadata", None), "prompt_token_count", 0) or 0,
                output_tokens=getattr(getattr(r, "usage_metadata", None), "candidates_token_count", 0) or 0,
            )
            return ModelResponse(text=text, usage=usage, model=model, finish_reason="stop")
        # HTTP fallback not implemented in v0; surface clean error
        return self._unauthorized("google (no SDK)", model)

    # ---- the request bodies ----
    #
    # The streaming path must send the SAME request as the non-streaming
    # one, or the two answers are not comparable and "streaming does not
    # change the answer" is not a thing that can be true. The bodies
    # live here and both paths use them.

    def _openai_kwargs(self, model, messages, tools, temperature,
                       max_tokens) -> dict[str, Any]:
        kwargs: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        if tools:
            kwargs["tools"] = tools
        return kwargs

    def _custom_kwargs(self, model, messages, tools, temperature,
                       max_tokens, reasoning_effort: str = "") -> dict[str, Any]:
        # model arrives as "custom:<user_model_id>"; strip prefix
        actual_model = model.split(":", 1)[1] if ":" in model else model
        kwargs: dict[str, Any] = {
            "model": actual_model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        if tools:
            kwargs["tools"] = tools
        # v2.2.361. THE REASONING IS PAID FOR OUT OF THE ROOM.
        #
        # A reasoning model spends the answer's room on thinking. When
        # the room cannot afford the thinking, the thinking is what has
        # to go -- and this parameter is how the provider is told.
        # (It is sent only when the provider is known to accept it: see
        # ``_custom_refused_params``.)
        if reasoning_effort and "reasoning_effort" not in self._custom_refused_params:
            kwargs["reasoning_effort"] = reasoning_effort
        return kwargs

    @staticmethod
    def _minimax_wire_model(model: str) -> tuple[str, bool]:
        """The model id MiniMax is asked for, and whether the link wants
        the priority tier.

        v2.2.346. MiniMax serves ``MiniMax-M3`` at two service tiers. The
        priority tier is a REQUEST PARAMETER (``service_tier: priority``,
        1.5x the standard rate), not a model: asking for
        ``model=MiniMax-M3-priority`` comes back HTTP 400 "unknown model".

        The chain's convention -- an id that says "priority" means the
        priority tier -- is KEPT: the convention is about the LINK, and the
        decoration is a property of the link, not of the model the vendor
        serves. So the decoration is stripped before the id goes on the
        wire, and the tier it means is kept.
        """
        name = str(model or "")
        if "priority" not in name.lower():
            return name, False
        if name.lower().endswith("-priority"):
            name = name[: -len("-priority")]
        return name, True

    def _minimax_kwargs(self, model, messages, tools, temperature,
                         max_tokens, *, thinking_mode: str = "auto",
                         role: str = "") -> dict[str, Any]:
        # v2.2.346. THE DECORATED ID MUST NOT GO ON THE WIRE.
        #
        # "priority" names a SERVICE TIER. MiniMax serves ``MiniMax-M3``,
        # and the tier is a request parameter. Live, on the deployed build,
        # 2026-11-25, the eval company's own log:
        #
        #     provider does not serve model MiniMax-M3-priority:
        #     Error code: 400 - invalid params, unknown model
        #     'minimax-m3-priority' (2013)
        #
        # So the link's decoration is resolved HERE, and the model that
        # goes on the wire is the one the provider serves.
        wire_model, priority_tier = self._minimax_wire_model(model)
        kwargs: dict[str, Any] = {
            "model": wire_model,
            "messages": messages,
            "temperature": temperature,
            "top_p": 0.95,
            "max_tokens": max_tokens,
        }
        # Decide whether this model supports thinking and whether we want
        # to enable it. Models without reasoning_supported (e.g. M2.x)
        # MUST NOT receive the extra_body — the vendor returns 400.
        supports_thinking = self._model_supports_reasoning(wire_model)
        want_thinking = self._resolve_thinking_mode(thinking_mode, wire_model)
        # v2.1.12: MiniMax-M3.1-Flash accepts an `effort` parameter
        # ("low" | "medium" | "high" | "xhigh" | "max") to tune
        # thinking depth. Orchestrator roles (CEO/CFO/Sales/COO/QC)
        # don't need max-depth reasoning for fan-out/quote/verdict
        # work — low/medium is plenty. Worker roles (Copywriter/
        # Designer/Engineer/etc.) need max for the actual deliverable.
        # The agent passes its config.role as `role`; we use that to
        # pick the default effort. AGENT_THINKING_EFFORT env var is the
        # per-process override.
        if "M3.1-Flash" in wire_model or "M3.1" in wire_model:
            role_lower = (role or "").lower()
            # v2.1.14: workers default to medium so the model actually
            # writes a file rather than reading messages for an entire
            # turn. max was too slow with the rate-limited API.
            default_effort = (
                "low" if role_lower in {"ceo", "cfo", "sales", "coo", "qc", "chief_of_staff"}
                else "medium"
            )
            effort = os.environ.get("AGENT_THINKING_EFFORT", default_effort)
            if effort not in {"low", "medium", "high", "xhigh", "max"}:
                effort = "max"
            kwargs["extra_body"] = kwargs.get("extra_body", {})
            # v2.2.199. THE THINKING SHAPE THE PROVIDER SERVES.
            #
            # The provider's allowed set is "adaptive" | "disabled".
            # "enabled" is not in it, so every call on this link came
            # back 400: "invalid params, invalid thinking.type:
            # 'enabled' (allowed: adaptive, disabled) (2013)".
            #
            # The customer asked twice for this system to stop burning
            # tokens on calls that cannot work. A shape the provider
            # refuses is not a retry question -- it is a wrong constant.
            kwargs["extra_body"]["thinking"] = {"type": "adaptive", "effort": effort}
        elif supports_thinking and want_thinking != "off":
            # v2.2.199: "always" maps to "adaptive" as well. "enabled"
            # is not a shape this provider serves on any link.
            t = "adaptive"
            kwargs["extra_body"] = {
                "thinking": {"type": t},
                "reasoning_split": True,
            }
        # v2.1.11: a link that names the priority tier gets that tier, so
        # the vendor queue-prioritizes it. Without this the standard tier
        # is rate-limited and 6 sequential orchestrator jobs back up into
        # 429-stall territory. We forward service_tier in extra_body.
        #
        # v2.2.346: the tier comes from the LINK, and the model on the
        # wire is the one the provider serves.
        #
        # AND THE TIER IS SET LAST. The thinking block above REPLACES
        # extra_body wholesale, so a tier set before it was silently
        # thrown away. That is why the M3 links never got the priority
        # admission this rule was written to buy them: the rule ran, and
        # then the next line undid it.
        if priority_tier:
            kwargs["extra_body"] = kwargs.get("extra_body", {})
            kwargs["extra_body"]["service_tier"] = "priority"
        if tools:
            kwargs["tools"] = tools
        return kwargs

    @staticmethod
    async def _read_stream_frames(stream: Any) -> list[Any]:
        """The frames of a streamed answer, whatever shape they arrive in.

        v2.2.154. Two shapes are legal here:

        * SSE -- what the provider sends when it honours ``stream``;
        * a normal one-shot completion body -- what a provider that
          IGNORES ``stream`` sends.

        Both are read from the SAME request. The fallback never asks the
        provider twice: a second question about the same answer is a
        second bill for the customer, and it is the thing that made the
        old path lose the race with the gateway.

        v2.2.161. The body and the SDK's iterator are MUTUALLY
        EXCLUSIVE. httpx refuses to read a response it has already
        streamed, and it says so: "Attempted to read or stream some
        content, but the content has already been streamed". The old
        code read the body AND, when that came back empty, went on to
        iterate the same stream -- so the second read raised the error
        that the first read had swallowed.

        Live, on the deployed v2.2.160 build: that error was then read
        as a REFUSED CREDENTIAL, and five live jobs died in ninety
        seconds while the key was answering a probe in 2.1 seconds.
        """
        response = getattr(stream, "response", None)
        if response is not None:
            body = ""
            read_failed = False
            read_error: Exception | None = None
            try:
                raw = await response.aread()
                body = raw.decode("utf-8", errors="replace") if raw else ""
            except Exception as e:  # noqa: BLE001
                # v2.2.161: the body could not be read directly. That is
                # NOT the same as "the body is empty" -- a response that
                # was already streamed cannot be read again -- and the
                # two cases must not fall through the same way.
                #
                # v2.2.306. AND THE FIRST ERROR IS THE ONE THAT HAPPENED.
                #
                # The read failed because the connection dropped after
                # 280 seconds of generation. httpx had already marked
                # the response as consumed, so the OLD fallback --
                # iterate the same stream -- raised a SECOND error
                # ("the content has already been streamed"), and THAT
                # second error is what the kernel reported. The real
                # failure -- the connection that died -- was swallowed.
                #
                # So the first error is raised, and the chain sees the
                # truth: this link could not answer.
                read_failed = True
                read_error = e
            if body:
                if "data:" in body:
                    return _sse_payloads(body.splitlines())
                try:
                    payload = json.loads(body)
                except Exception:  # noqa: BLE001
                    payload = None
                if isinstance(payload, dict):
                    return [payload]
            if not read_failed:
                # The body WAS read and it was empty: the response is
                # consumed. Iterating it now asks httpx for content it
                # has already given, and that raises.
                return []
            # v2.2.306. The body could not be read. The SDK's iterator
            # is still the way out (v2.2.161) -- and if IT fails too,
            # the error it raises hides the first one, so the first one
            # is what is reported. See below.
        # The SDK's own SSE decoder, as a fallback for a response whose
        # body could not be read directly.
        #
        # v2.2.306. AND THE FIRST ERROR IS THE ONE THAT HAPPENED.
        #
        # The iterator is still the way out (v2.2.161): a response the
        # SDK is streaming can be READ through the SDK even when its body
        # cannot be read directly.
        #
        # But when the iterator fails TOO -- and that is the live case:
        # the connection dropped after 280 seconds of generation, httpx
        # had marked the response consumed, and the iterator raises
        # "the content has already been streamed" -- then the second
        # error HIDES the first. The first error is the truth (the
        # connection died), so that is what is raised.
        frames: list[Any] = []
        try:
            async for frame in stream:
                frames.append(frame)
        except Exception:  # noqa: BLE001
            if read_error is not None:
                raise read_error
            raise
        return frames

    async def _minimax_stream_response(
            self, model: str, kwargs: dict[str, Any], client: Any,
    ) -> ModelResponse:
        """One MiniMax answer, assembled from the STREAM.

        v2.2.154. The one-shot chat call has a fatal flaw against this
        provider: the gateway drops a request that has not produced its
        whole answer within about sixty seconds, and the kernel's calls
        routinely take longer than that (thinking mode, a big prompt,
        16k tokens of headroom).

        Measured live on the deployed product: 72 dropped calls in 90
        minutes, EVERY one of them at 60.3-60.5 seconds, on models that
        answer perfectly well from the same container. The same heavy
        request replayed by hand: one-shot FAILS at 60.2s, streamed
        returns the whole answer in 172.4s.

        The stream carries the same answer, but it keeps the connection
        ALIVE with data, so the gateway never sees an idle socket.

        What the assembly has to rebuild, so that the rest of the
        kernel cannot tell the difference:
          * the TEXT (the chunks' ``delta.content``);
          * the TOOL CALLS (the chunks' ``delta.tool_calls``, whose name
            and arguments arrive in fragments and are joined by index);
          * the REASONING CHAIN (``delta.reasoning_details``), which the
            agent carries forward so the thinking stays intact (v2.1.12);
          * the USAGE -- only the last chunk carries it, and only when
            the request asks for it (``stream_options.include_usage``),
            so the meter keeps counting what it spends;
          * the FINISH REASON, which the agent reads to notice a
            truncated answer.
        """
        text_parts: list[str] = []
        reasoning: dict[str, dict[str, Any]] = {}
        reasoning_text: list[str] = []
        calls: dict[int, dict[str, str]] = {}
        usage = Usage(input_tokens=0, output_tokens=0)
        finish = ""
        chunk_model = model
        received = False

        try:
            stream = await client.chat.completions.create(**kwargs)
            frames = await self._read_stream_frames(stream)
        except Exception as e:  # noqa: BLE001
            if (classify_provider_error(e) == "permanent"
                    and not is_unknown_model_error(e)):
                # The provider refused the STREAM itself (a 400 on
                # ``stream=True`` or on ``stream_options``). The caller
                # falls back to the one-shot shape.
                raise _StreamRefused(str(e)) from e
            raise
        if not frames:
            raise _ProviderGarbage(
                "the provider answered with a body that is not an answer")
        for raw in frames:
            received = True
            chunk_model = str(_get(raw, "model") or chunk_model)
            piece = _chunk_text(raw)
            if piece:
                text_parts.append(piece)
            _merge_reasoning_details(reasoning,
                                     _chunk_reasoning_details(raw))
            extra_text = _chunk_reasoning_content(raw)
            if extra_text:
                reasoning_text.append(extra_text)
            for call in _chunk_tool_calls(raw):
                index = int(call.get("index") or 0)
                slot = calls.setdefault(index, {"name": "", "arguments": ""})
                slot["name"] += str(call.get("name") or "")
                slot["arguments"] += str(call.get("arguments") or "")
            in_tok, out_tok = _chunk_usage(raw)
            if in_tok or out_tok:
                usage = Usage(input_tokens=in_tok, output_tokens=out_tok)
            choices = _get(raw, "choices") or []
            if choices:
                reason = _get(choices[0], "finish_reason")
                if reason:
                    finish = str(reason)

        text = "".join(text_parts)
        if "</think>" in text:
            text = text.split("</think>", 1)[1].lstrip()
        # v2.2.319. A STREAM THAT ENDS WITHOUT A FINISH REASON DID NOT
        # ARRIVE WHOLE.
        #
        # The provider's OpenAI-compatible protocol ends every stream with a
        # chunk carrying ``choices[0].finish_reason``. So a stream that
        # produced an answer and NO finish reason was cut off -- the
        # connection died, the gateway closed the body, the output cap was
        # hit without the reason arriving.
        #
        # Live proof, 2026-11-22, on the customer's own LumiGreet job
        # (44c4247c): the Programmer's ``write_file`` carried 35 648 bytes
        # of ``tests/e2e/flows.spec.ts`` and stopped in the middle of a
        # line -- "const pwned = await page.evaluate(() => (window as
        # unknown as Record<string," -- and the kernel WROTE IT, because
        # the provider never said the answer was cut off. The company's own
        # log covers 00:47 to 10:45 and holds exactly ONE truncation event,
        # for a different call. The customer's file did not compile.
        #
        # So the kernel now says what it knows: the answer is incomplete.
        # Without this the cut-off is invisible, and a file that stops in
        # the middle of a line is the deliverable the customer receives.
        if not finish and (text_parts or calls):
            finish = "incomplete"
        tool_calls: list[ToolCall] = []
        for index in sorted(calls):
            slot = calls[index]
            tool_calls.append(_tool_call_from(
                slot["name"], slot["arguments"], kwargs.get("tools")))
        if not tool_calls:
            # v2.2.306. THE PROVIDER WROTE THE CALL INTO THE TEXT.
            #
            # The structured channel came back empty, and the answer
            # carried the call in the provider's own inline shape. That
            # IS a call: the COO's twenty-four-piece plan was in it,
            # complete, and the kernel was about to read it as prose.
            inline, prose = _inline_tool_call(text, kwargs.get("tools"))
            if inline is not None:
                tool_calls = [inline]
                text = prose
        extra: dict[str, Any] = {}
        if reasoning:
            extra["reasoning_details"] = [reasoning[k] for k in sorted(reasoning)]
        elif reasoning_text:
            extra["reasoning_content"] = "".join(reasoning_text)
        return ModelResponse(
            text=text,
            tool_calls=tool_calls,
            usage=usage,
            model=chunk_model or model,
            finish_reason=finish,
            extra=extra,
        )

    async def _call_minimax(self, model, messages, tools, temperature, max_tokens, *, thinking_mode: str = "auto", role: str = "") -> ModelResponse:
        """MiniMax uses an OpenAI-compatible API at https://api.minimax.io/v1.

        We use the OpenAI SDK with the MiniMax base URL so we get retries,
        streaming, and tool-call parsing for free.

        Per MiniMax vendor docs (Oct 2026):
          - temperature: 1.0 (API rejects 0.0)
          - top_p: 0.95
          - thinking: {type: "adaptive"|"enabled"|"disabled"} controls the
            reasoning pass. Adaptive lets the model decide; enabled forces
            it on; disabled forces it off. Per the vendor, models that don't
            support thinking (M2.x) should NOT receive the field — sending
            extra_body to those returns 400.
          - reasoning_split: True puts thinking into a separate
            reasoning_details field that the agent loop MUST preserve
            across turns so the reasoning chain stays intact
          - max_tokens: leave headroom for thinking + tool call output
            (vendor recommends 16k+ for agentic flows)

        ``thinking_mode`` mapping:
          - "always" → enabled (forces reasoning on every call)
          - "off"    → disabled (cheap classifier-style calls)
          - "auto"   → adaptive (default; recommended for agentic flows)
        """
        key = self._key("minimax")
        if not key:
            return self._unauthorized("minimax", model)
        base_url = os.environ.get("MINIMAX_BASE_URL", "https://api.minimax.io/v1")

        # Try the openai SDK first; fall back to a urllib-based path if
        # the SDK is not installed in this environment.
        try:
            from openai import AsyncOpenAI
            # v2.2.141. max_retries=0: the kernel owns the retry policy.
            client = AsyncOpenAI(api_key=key, base_url=base_url, max_retries=0)
            use_sdk = True
        except ImportError:
            use_sdk = False
            client = None  # type: ignore[assignment]

        kwargs = self._minimax_kwargs(model, messages, tools, temperature,
                                       max_tokens, thinking_mode=thinking_mode,
                                       role=role)

        if use_sdk:
            # v2.2.154. The chat path rides the STREAM.
            #
            # The one-shot call waits for the whole answer before the
            # provider sends a byte, and this provider's gateway drops
            # a request that takes longer than about sixty seconds to
            # answer. The kernel's calls are exactly that long: thinking
            # mode, a real prompt, 16k tokens of headroom. The stream
            # sends the answer as it is produced, so the connection is
            # never idle and the answer arrives whole.
            stream_kwargs = dict(kwargs)
            stream_kwargs["stream"] = True
            # Without this the provider sends no usage at all, and the
            # meter would stop counting what the company spends.
            stream_kwargs["stream_options"] = {"include_usage": True}
            try:
                return await self._minimax_stream_response(
                    model, stream_kwargs, client)
            except _StreamRefused as e:
                # The provider does not serve a stream. Fall back to the
                # one-shot shape so the old case still works.
                log.warning(
                    "minimax refused the stream (%s); using the one-shot call",
                    e)
            r = await client.chat.completions.create(**kwargs)
            choice = r.choices[0]
            text = choice.message.content or ""
            extra: dict[str, Any] = {}
            if "</think>" in text:
                text = text.split("</think>", 1)[1].lstrip()
            for rd_field in ("reasoning_details", "reasoning", "thinking", "reasoning_content"):
                if hasattr(choice.message, rd_field):
                    val = getattr(choice.message, rd_field)
                    if val:
                        extra[rd_field] = val
                        break
            tool_calls: list[ToolCall] = []
            if getattr(choice.message, "tool_calls", None):
                for tc in choice.message.tool_calls:
                    tool_calls.append(_tool_call_from(
                        tc.function.name,
                        getattr(tc.function, "arguments", None),
                        kwargs.get("tools")))
            if not tool_calls:
                # v2.2.306. The one-shot shape carries the call in the
                # text too, when the provider writes it there.
                inline, prose = _inline_tool_call(text, kwargs.get("tools"))
                if inline is not None:
                    tool_calls = [inline]
                    text = prose
            return ModelResponse(
                text=text,
                tool_calls=tool_calls,
                usage=Usage(
                    input_tokens=getattr(r.usage, "prompt_tokens", 0) or 0,
                    output_tokens=getattr(r.usage, "completion_tokens", 0) or 0,
                ),
                model=model,
                # v2.2.319. The same rule as the stream: an answer with no
                # finish reason did not arrive whole.
                finish_reason=(choice.finish_reason
                               or ("incomplete" if (text or tool_calls) else "")),
                extra=extra,
            )

        # ---- urllib fallback (no openai SDK) ----
        import urllib.request
        import urllib.error
        import ssl
        ssl_ctx = ssl.create_default_context()
        if os.environ.get("MINIMAX_INSECURE", "0") == "1":
            ssl_ctx.check_hostname = False
            ssl_ctx.verify_mode = ssl.CERT_NONE
        body = json.dumps(kwargs, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(
            f"{base_url}/chat/completions",
            method="POST",
            headers={
                "Authorization": f"Bearer {key}",
                "Content-Type": "application/json",
            },
            data=body,
        )
        # v3.7: run the synchronous urlopen in a thread so the event
        # loop isn't blocked. Without this, a model call freezes ALL
        # other agents' coroutines (including their wait_for timers).
        try:
            def _do_request():
                with urllib.request.urlopen(req, context=ssl_ctx, timeout=120) as resp:
                    return json.loads(resp.read().decode("utf-8"))
            raw = await asyncio.to_thread(_do_request)
        except urllib.error.HTTPError as e:
            err_body = e.read().decode("utf-8", errors="replace")[:500]
            return ModelResponse(
                text=f"minimax HTTP {e.code}: {err_body}",
                finish_reason="error",
            )
        except Exception as e:
            return ModelResponse(
                text=f"minimax urllib error: {e}",
                finish_reason="error",
            )

        choices = raw.get("choices") or []
        if not choices:
            return ModelResponse(
                text=f"minimax: no choices in response: {json.dumps(raw)[:200]}",
                finish_reason="error",
            )
        choice = choices[0]
        msg = choice.get("message") or {}
        text = msg.get("content") or ""
        extra = {}
        if "</think>" in text:
            text = text.split("</think>", 1)[1].lstrip()
        for rd_field in ("reasoning_details", "reasoning", "thinking", "reasoning_content"):
            if msg.get(rd_field):
                extra[rd_field] = msg[rd_field]
                break
        tool_calls = []
        for tc in msg.get("tool_calls") or []:
            args, raw = _parse_tool_arguments(
                (tc.get("function") or {}).get("arguments"))
            tool_calls.append(ToolCall(
                name=_tool_name(tc.get("function", {}).get("name", "")),
                arguments=args,
                raw_arguments=raw,
            ))
        usage = raw.get("usage") or {}
        return ModelResponse(
            text=text,
            tool_calls=tool_calls,
            usage=Usage(
                input_tokens=usage.get("prompt_tokens") or 0,
                output_tokens=usage.get("completion_tokens") or 0,
            ),
            model=model,
            finish_reason=choice.get("finish_reason", "") or "",
            extra=extra,
        )

    async def _call_custom(self, model, messages, tools, temperature,
                           max_tokens, reasoning_effort: str = "") -> ModelResponse:
        key = self._key("custom")
        base_url = os.environ.get("CUSTOM_BASE_URL")
        if not key or not base_url:
            return self._unauthorized("custom (no key or base URL)", model)
        try:
            from openai import AsyncOpenAI
        except ImportError:
            return self._unauthorized("custom (SDK not installed)", model)
        # v2.2.141. max_retries=0: the kernel owns the retry policy.
        client = AsyncOpenAI(api_key=key, base_url=base_url, max_retries=0)
        kwargs = self._custom_kwargs(model, messages, tools, temperature,
                                      max_tokens,
                                      reasoning_effort=reasoning_effort)
        try:
            r = await client.chat.completions.create(**kwargs)
        except Exception as exc:  # noqa: BLE001
            # v2.2.361. A PROVIDER THAT REFUSES A PARAMETER IS TOLD ONCE.
            #
            # The parameter is not the provider's to have: the provider
            # says it does not know it, and the kernel goes on without
            # it. The parameter is then never sent again.
            if (reasoning_effort
                    and "reasoning_effort" not in self._custom_refused_params
                    and _refused_this_parameter(exc, "reasoning_effort")):
                self._custom_refused_params.add("reasoning_effort")
                kwargs.pop("reasoning_effort", None)
                log.warning(
                    "the custom provider refused the reasoning_effort "
                    "parameter; the call goes on without it and the "
                    "parameter is not sent again")
                r = await client.chat.completions.create(**kwargs)
            else:
                raise
        choice = r.choices[0]
        tool_calls: list[ToolCall] = []
        if getattr(choice.message, "tool_calls", None):
            for tc in choice.message.tool_calls:
                args, raw = _parse_tool_arguments(
                    getattr(tc.function, "arguments", None))
                tool_calls.append(ToolCall(name=_tool_name(tc.function.name),
                                           arguments=args,
                                           raw_arguments=raw))
        # v2.2.361. THE TOKENS THE MODEL SPENT THINKING.
        reasoning_tokens = 0
        details = getattr(r.usage, "completion_tokens_details", None)
        if details is not None:
            try:
                reasoning_tokens = int(
                    getattr(details, "reasoning_tokens", 0) or 0)
            except (TypeError, ValueError):
                reasoning_tokens = 0
        # Some servers do not COUNT the reasoning and only RETURN it.
        reasoning_text = str(
            getattr(choice.message, "reasoning_content", "") or "")
        reasoned = bool(reasoning_tokens) or bool(reasoning_text.strip())
        return ModelResponse(
            text=choice.message.content or "",
            tool_calls=tool_calls,
            usage=Usage(
                input_tokens=getattr(r.usage, "prompt_tokens", 0) or 0,
                output_tokens=getattr(r.usage, "completion_tokens", 0) or 0,
            ),
            model=model,
            finish_reason=choice.finish_reason or "",
            reasoning_tokens=reasoning_tokens,
            reasoned=reasoned,
        )

    # ---- streaming ----

    async def stream(
        self,
        model: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        temperature: float = 1.0,
        # v2.2.207. THE OUTPUT CAP.
        #
        # It was 16,000, and that is not enough for the work the crew
        # does. The thinking comes out of the SAME budget as the
        # answer: the model thinks for about six thousand tokens on a
        # planning turn, and the COO's plan for a six-file deliverable
        # needs another ten thousand after that. At 16,000 the answer
        # is cut off mid-plan, ``submit_plan`` refuses the half a plan,
        # the model tries again, is cut off again, and the turn dies
        # with NO PLAN -- so no piece is ever created and the job never
        # reaches a worker.
        #
        # Live, 2026-10-27: the LumiGreet job died exactly here ("the
        # model response was cut off by the output limit", then "COO
        # got 4 consecutive error results").
        #
        # The provider serves 32,768: measured on the live provider,
        # 32,768 answers with ``finish_reason "stop"`` and 6,087
        # characters, while 8,192 answers with ``finish_reason
        # "length"`` and nothing at all. And it fits the turn: at about
        # 190 tokens a second, 32,768 tokens is roughly three minutes
        # of the 900-second turn.
        max_tokens: int = 32768,
        *,
        thinking_mode: str = "auto",
        model_chain: list[dict[str, Any]] | None = None,
        role: str = "",
        task_id: str = "",
        company_id: str = "",
    ) -> AsyncIterator[StreamChunk]:
        """The answer, as it is written.

        The chunks carry the text as it arrives, so the dashboard can
        watch an agent write. The LAST chunk has ``done`` set.

        A provider that cannot stream is NOT an error: the stream
        degrades to ONE chunk that holds the whole answer, exactly the
        text the non-streaming call would have returned.
        """
        context = tracing.resolve_context(company_id=company_id,
                                           task_id=task_id, role=role)
        provider = self._classify(model)
        answered = False
        started = False
        try:
            async for chunk in self._stream_provider(
                    provider, model, messages, tools, temperature, max_tokens,
                    thinking_mode=thinking_mode, role=role):
                if not started:
                    tracing.append_stream_event(
                        context["company_id"], context["task_id"],
                        context["role"], "", kind="start",
                        model=chunk.model or model)
                    started = True
                if chunk.text:
                    tracing.append_stream_event(
                        context["company_id"], context["task_id"],
                        context["role"], chunk.text, kind="delta",
                        model=chunk.model or model)
                answered = True
                yield chunk
        except Exception as exc:  # noqa: BLE001
            if answered:
                # The provider stopped mid-answer. Say so; do not start
                # the answer again -- the half-answer is the truth.
                yield StreamChunk(text="", done=True, model=model,
                                  error=f"{type(exc).__name__}: {exc}")
                return
            # The provider cannot stream: the answer still arrives, as
            # ONE final chunk.
            resp = await self.call(
                model, messages, tools, temperature, max_tokens,
                thinking_mode=thinking_mode, model_chain=model_chain,
                role=role, task_id=context["task_id"],
                company_id=context["company_id"])
            yield StreamChunk(
                text=resp.text,
                done=True,
                model=resp.model or model,
                input_tokens=resp.usage.input_tokens,
                output_tokens=resp.usage.output_tokens,
                error=resp.text if resp.finish_reason in ("error", "missing_key") else "",
            )
        finally:
            if started:
                tracing.append_stream_event(
                    context["company_id"], context["task_id"],
                    context["role"], "", kind="end", model=model)

    async def _stream_provider(self, provider, model, messages, tools,
                               temperature, max_tokens, *,
                               thinking_mode: str = "auto",
                               role: str = "") -> AsyncIterator[StreamChunk]:
        """The provider's own stream, or a refusal to stream."""
        if provider in ("openai", "minimax", "custom"):
            async for chunk in self._stream_openai_compat(
                    provider, model, messages, tools, temperature, max_tokens,
                    thinking_mode=thinking_mode, role=role):
                yield chunk
            return
        if provider == "anthropic":
            async for chunk in self._stream_anthropic(
                    model, messages, tools, temperature, max_tokens):
                yield chunk
            return
        # Google (and anything else) has no streaming path here.
        raise _CannotStream(f"{provider} cannot stream")

    async def _stream_openai_compat(self, provider, model, messages, tools,
                                    temperature, max_tokens, *,
                                    thinking_mode: str = "auto",
                                    role: str = "") -> AsyncIterator[StreamChunk]:
        """The OpenAI-compatible stream: OpenAI, MiniMax and custom.

        The SAME request the non-streaming call sends, plus
        ``stream=True``. The chunk shapes differ between the providers,
        so the text is read out of them by ``_chunk_text``, which knows
        both the OpenAI ``delta.content`` shape and MiniMax's
        ``message.content`` shape.
        """
        key = self._key(provider)
        if not key:
            raise _CannotStream(f"{provider} has no key")
        if provider == "minimax":
            kwargs = self._minimax_kwargs(model, messages, tools, temperature,
                                           max_tokens,
                                           thinking_mode=thinking_mode,
                                           role=role)
            base_url = os.environ.get("MINIMAX_BASE_URL",
                                      "https://api.minimax.io/v1")
        elif provider == "custom":
            kwargs = self._custom_kwargs(model, messages, tools, temperature,
                                          max_tokens)
            base_url = os.environ.get("CUSTOM_BASE_URL", "")
            if not base_url:
                raise _CannotStream("custom has no base URL")
        else:
            kwargs = self._openai_kwargs(model, messages, tools, temperature,
                                          max_tokens)
            base_url = None

        try:
            from openai import AsyncOpenAI
        except ImportError:
            async for chunk in self._stream_openai_compat_urllib(
                    base_url, key, kwargs, model):
                yield chunk
            return

        # v2.2.141. max_retries=0: the kernel owns the retry policy.
        client = (AsyncOpenAI(api_key=key, base_url=base_url, max_retries=0)
                  if base_url
                  else AsyncOpenAI(api_key=key, max_retries=0))
        stream = await client.chat.completions.create(**kwargs, stream=True)
        in_tok = 0
        out_tok = 0
        async for raw in stream:
            text = _chunk_text(raw)
            chunk_in, chunk_out = _chunk_usage(raw)
            if chunk_in or chunk_out:
                in_tok, out_tok = chunk_in, chunk_out
            chunk_model = str(_get(raw, "model") or model)
            yield StreamChunk(text=text, done=False, model=chunk_model,
                              input_tokens=in_tok, output_tokens=out_tok,
                              tool_calls=_chunk_tool_calls(raw))
        yield StreamChunk(text="", done=True, model=model,
                          input_tokens=in_tok, output_tokens=out_tok)

    async def _stream_openai_compat_urllib(self, base_url, key, kwargs,
                                            model) -> AsyncIterator[StreamChunk]:
        """The SSE path, for an environment without the OpenAI SDK."""
        import urllib.request

        url = f"{str(base_url or '').rstrip('/')}/chat/completions"
        body = json.dumps(kwargs, ensure_ascii=False).encode("utf-8")
        request = urllib.request.Request(
            url, method="POST", data=body,
            headers={"Authorization": f"Bearer {key}",
                     "Content-Type": "application/json"},
        )
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[Any] = asyncio.Queue()

        def _pump() -> None:
            try:
                with urllib.request.urlopen(request, timeout=120) as resp:
                    for raw in resp:
                        loop.call_soon_threadsafe(
                            queue.put_nowait,
                            raw.decode("utf-8", errors="replace"),
                        )
            except Exception as exc:  # noqa: BLE001
                loop.call_soon_threadsafe(queue.put_nowait, exc)
            else:
                loop.call_soon_threadsafe(queue.put_nowait, None)

        pump = asyncio.to_thread(_pump)
        in_tok = 0
        out_tok = 0
        try:
            while True:
                item = await queue.get()
                if item is None:
                    break
                if isinstance(item, Exception):
                    raise item
                for payload in _sse_payloads([str(item)]):
                    text = _chunk_text(payload)
                    chunk_in, chunk_out = _chunk_usage(payload)
                    if chunk_in or chunk_out:
                        in_tok, out_tok = chunk_in, chunk_out
                    yield StreamChunk(text=text, done=False, model=model,
                                      input_tokens=in_tok,
                                      output_tokens=out_tok)
            yield StreamChunk(text="", done=True, model=model,
                              input_tokens=in_tok, output_tokens=out_tok)
        finally:
            await pump

    async def _stream_anthropic(self, model, messages, tools, temperature,
                                 max_tokens) -> AsyncIterator[StreamChunk]:
        """Anthropic's stream, which carries the text as its own events."""
        key = self._key("anthropic")
        if not key:
            raise _CannotStream("anthropic has no key")
        try:
            from anthropic import AsyncAnthropic
        except ImportError:
            raise _CannotStream("the anthropic SDK is not installed")
        # v2.2.141. max_retries=0: the kernel owns the retry policy.
        client = AsyncAnthropic(api_key=key, max_retries=0)
        system = next((m["content"] for m in messages
                       if m.get("role") == "system"), "")
        rest = [m for m in messages if m.get("role") != "system"]
        kwargs: dict[str, Any] = {
            "model": model,
            "messages": rest,
            "system": system,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        if tools:
            kwargs["tools"] = tools
        async with client.messages.stream(**kwargs) as stream:
            async for text in stream.text_stream:
                yield StreamChunk(text=str(text or ""), done=False, model=model)
        yield StreamChunk(text="", done=True, model=model)

    async def call_streaming(
        self,
        model: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        temperature: float = 1.0,
        # v2.2.207. THE OUTPUT CAP.
        #
        # It was 16,000, and that is not enough for the work the crew
        # does. The thinking comes out of the SAME budget as the
        # answer: the model thinks for about six thousand tokens on a
        # planning turn, and the COO's plan for a six-file deliverable
        # needs another ten thousand after that. At 16,000 the answer
        # is cut off mid-plan, ``submit_plan`` refuses the half a plan,
        # the model tries again, is cut off again, and the turn dies
        # with NO PLAN -- so no piece is ever created and the job never
        # reaches a worker.
        #
        # Live, 2026-10-27: the LumiGreet job died exactly here ("the
        # model response was cut off by the output limit", then "COO
        # got 4 consecutive error results").
        #
        # The provider serves 32,768: measured on the live provider,
        # 32,768 answers with ``finish_reason "stop"`` and 6,087
        # characters, while 8,192 answers with ``finish_reason
        # "length"`` and nothing at all. And it fits the turn: at about
        # 190 tokens a second, 32,768 tokens is roughly three minutes
        # of the 900-second turn.
        max_tokens: int = 32768,
        *,
        thinking_mode: str = "auto",
        model_chain: list[dict[str, Any]] | None = None,
        role: str = "",
        task_id: str = "",
        company_id: str = "",
    ) -> ModelResponse:
        """The answer, assembled from the stream.

        The same answer the non-streaming call returns -- that is the
        invariant -- except that the text was published as it was
        written. A provider that cannot stream degrades to the ordinary
        call, so this never fails where the ordinary call succeeds.
        """
        parts: list[str] = []
        tool_calls: dict[int, dict[str, Any]] = {}
        model_used = model
        in_tok = 0
        out_tok = 0
        error = ""
        async for chunk in self.stream(
                model, messages, tools, temperature, max_tokens,
                thinking_mode=thinking_mode, model_chain=model_chain,
                role=role, task_id=task_id, company_id=company_id):
            parts.append(chunk.text)
            if chunk.model:
                model_used = chunk.model
            if chunk.input_tokens:
                in_tok = chunk.input_tokens
            if chunk.output_tokens:
                out_tok = chunk.output_tokens
            if chunk.error:
                error = chunk.error
            for call in chunk.tool_calls:
                index = int(call.get("index") or 0)
                slot = tool_calls.setdefault(index, {"name": "", "arguments": ""})
                if call.get("name"):
                    slot["name"] = str(call["name"])
                slot["arguments"] += str(call.get("arguments") or "")
        text = "".join(parts)
        # The same cleanup the non-streaming MiniMax path does, so the
        # two answers are the same answer.
        if "</think>" in text:
            text = text.split("</think>", 1)[1].lstrip()
        calls: list[ToolCall] = []
        for index in sorted(tool_calls):
            call = tool_calls[index]
            try:
                arguments = json.loads(call.get("arguments") or "{}")
            except Exception:  # noqa: BLE001
                arguments = {}
            calls.append(ToolCall(name=_tool_name(call.get("name", "")),
                                  arguments=arguments))
        return ModelResponse(
            text=text,
            tool_calls=calls,
            usage=Usage(input_tokens=in_tok, output_tokens=out_tok),
            model=model_used,
            finish_reason="error" if error else "stop",
        )

    # ---- image generation ----

    async def image_generate(
        self,
        model: str,
        prompt: str,
        size: str = "1024x1024",
        n: int = 1,
    ) -> dict[str, Any]:
        """Generate an image and return {"url": ..., "b64_json": ..., "model": ...}.

        The minimax image API at https://api.minimax.io/v1/image_generation
        accepts {model, prompt, size, n, response_format}. The response
        shape is:

          {
            "id": "...",
            "data": {"image_urls": ["https://...signed-url..."]},
            "base_resp": {"status_code": 0, "status_msg": "success"}
          }

        Older versions (or some providers) may use the OpenAI shape:

          {"data": [{"url": "...", "b64_json": "..."}]}

        This method handles BOTH. The OpenAI SDK path also returns the
        OpenAI shape, so we fall back to urllib for the minimax-specific
        shape.

        Result fields:
          - url: temporary hosted URL (preferred; the agent should download
            and write it to its workspace).
          - b64_json: base64-encoded PNG body. Only set if the API didn't
            return a hosted URL.
          - model: the actual model id that ran.
          - error: present when the call failed.
        """
        prov = self._classify(model)
        if prov != "minimax":
            return {"error": f"image_generate: model {model!r} not on the supported list (minimax image-01 etc.)", "url": None, "b64_json": None, "model": model}
        key = self._key("minimax")
        if not key:
            return {"error": "minimax API key missing", "url": None, "b64_json": None, "model": model}
        base_url = os.environ.get("MINIMAX_BASE_URL", "https://api.minimax.io/v1").rstrip("/")
        url = f"{base_url}/image_generation"
        body = {"model": model, "prompt": prompt, "size": size, "n": n,
                "response_format": "url"}
        # Direct urllib path — minimax's image API uses its own response
        # shape (data.image_urls) which the OpenAI SDK doesn't know about.
        #
        # v2.2.125: the call is RETRIED. Measured on the live deployment:
        # four calls to the image API from inside the container, two of
        # them died on "No address associated with hostname" -- the
        # container's resolver is flaky. A call that dies on the network
        # has not failed: the provider was never reached, so nothing was
        # generated and the customer paid for nothing. Asking again is
        # free; giving up loses the render.
        #
        # Only a NETWORK-level failure is retried. An HTTP error is the
        # provider's own answer (a bad prompt, a bad model) and asking
        # again will not change it.
        def _post() -> dict[str, Any]:
            import urllib.request
            import urllib.error
            last = ""
            for attempt in range(3):
                try:
                    req = urllib.request.Request(
                        url,
                        data=json.dumps(body).encode("utf-8"),
                        headers={"Content-Type": "application/json",
                                 "Authorization": f"Bearer {key}"},
                        method="POST",
                    )
                    with urllib.request.urlopen(req, timeout=120) as resp:
                        return json.loads(resp.read().decode("utf-8"))
                except urllib.error.HTTPError as e:
                    return {"_http_error": (
                        f"HTTP {e.code}: "
                        f"{e.read().decode('utf-8', errors='replace')[:200]}")}
                except Exception as e:  # noqa: BLE001
                    last = f"{type(e).__name__}: {e}"
                    if attempt < 2:
                        import time as _time
                        _time.sleep(2.0 * (attempt + 1))
            raise RuntimeError(last or "the image API could not be reached")

        try:
            import urllib.request
            import urllib.error
            payload = _post()
            if isinstance(payload, dict) and payload.get("_http_error"):
                return {"error": payload["_http_error"],
                        "url": None, "b64_json": None, "model": model}
            # base_resp.status_code 0 == success
            base_resp = payload.get("base_resp") or {}
            if base_resp.get("status_code", 0) != 0:
                return {"error": f"API error: {base_resp.get('status_msg', payload)}",
                        "url": None, "b64_json": None, "model": model}
            data_field = payload.get("data")
            if isinstance(data_field, dict):
                # minimax shape: {"image_urls": [...]}
                urls = data_field.get("image_urls") or []
                if urls:
                    return {"url": urls[0], "b64_json": None, "model": model, "error": None}
                # alt: {"b64_json": "..."}
                if data_field.get("b64_json"):
                    return {"url": None, "b64_json": data_field["b64_json"], "model": model, "error": None}
            elif isinstance(data_field, list) and data_field:
                # OpenAI shape: [{"url": "...", "b64_json": "..."}]
                d0 = data_field[0]
                return {
                    "url": d0.get("url"),
                    "b64_json": d0.get("b64_json"),
                    "model": model,
                    "error": None,
                }
            return {"error": f"no image_urls or b64_json in response: {payload!r}",
                    "url": None, "b64_json": None, "model": model}
        except urllib.error.HTTPError as e:
            return {"error": f"HTTP {e.code}: {e.read().decode('utf-8', errors='replace')[:200]}",
                    "url": None, "b64_json": None, "model": model}
        except Exception as e:
            return {"error": f"{type(e).__name__}: {e}", "url": None, "b64_json": None, "model": model}

    async def video_generate(
        self,
        model: str,
        prompt: str,
        duration: int = 6,
        resolution: str = "768P",
        task_id: str = "",
        timeout: float = 300.0,
    ) -> dict[str, Any]:
        """Generate a video and return the finished file's download URL.

        v2.2.60. The platform catalog has a video capability (Sora 2,
        Veo 3.1, Runway Gen-4.5, Grok Imagine Video, Seedance 2.0, Kling
        3.0, MiniMax H3/Hailuo) and the kernel could only generate
        IMAGES -- so a company configured with a video model had a
        capability it could never use.

        The MiniMax video API is asynchronous, in three steps:

          1. POST /v1/video_generation
             {"model", "prompt", "duration", "resolution"}
             -> {"task_id": "..."}
          2. GET /v1/query/video_generation?task_id=...
             -> {"status": "Preparing|Queueing|Processing|Success|Fail",
                "file_id": "..."}
          3. GET /v1/files/retrieve?file_id=...
             -> {"file": {"download_url": "..."}}

        So the method creates the task, polls step 2 until it is
        Success or Fail (bounded by ``timeout``), and resolves the
        download URL through step 3.

        ``task_id`` skips step 1, so a worker can collect a video that
        was still rendering when the tool call ran out of time.

        Result fields:
          - url: the download URL of the finished video.
          - task_id: the provider's task id (always present on success).
          - status: "Success" | "Fail" | "processing".
          - width / height: the video's dimensions, when the provider
            reported them.
          - error: present when the call failed.
        """
        prov = self._classify(model)
        if prov != "minimax":
            return {"error": (f"video_generate: model {model!r} is not a "
                              "MiniMax video model (MiniMax-Hailuo-2.3, "
                              "MiniMax-Hailuo-02, T2V-01)"),
                    "url": None, "task_id": task_id, "model": model}
        key = self._key("minimax")
        if not key:
            return {"error": "minimax API key missing", "url": None,
                    "task_id": task_id, "model": model}
        base_url = os.environ.get(
            "MINIMAX_BASE_URL", "https://api.minimax.io/v1").rstrip("/")
        headers = {"Content-Type": "application/json",
                   "Authorization": f"Bearer {key}"}

        def _post(url: str, payload: dict[str, Any],
                  timeout_s: float = 60.0) -> dict[str, Any]:
            import urllib.request
            import urllib.error
            req = urllib.request.Request(
                url, data=json.dumps(payload).encode("utf-8"),
                headers=headers, method="POST")
            with urllib.request.urlopen(req, timeout=timeout_s) as resp:
                return json.loads(resp.read().decode("utf-8"))

        def _get(url: str, timeout_s: float = 60.0) -> dict[str, Any]:
            import urllib.request
            import urllib.error
            req = urllib.request.Request(url, headers=headers, method="GET")
            with urllib.request.urlopen(req, timeout=timeout_s) as resp:
                return json.loads(resp.read().decode("utf-8"))

        # ---- step 1: create the task ----
        if not task_id:
            body = {"model": model, "prompt": prompt,
                    "duration": int(duration), "resolution": resolution}
            try:
                payload = _post(f"{base_url}/video_generation", body)
            except Exception as e:  # noqa: BLE001
                return {"error": f"{type(e).__name__}: {e}", "url": None,
                        "task_id": "", "model": model}
            base_resp = payload.get("base_resp") or {}
            if base_resp.get("status_code", 0) != 0:
                return {"error": f"API error: {base_resp.get('status_msg', payload)}",
                        "url": None, "task_id": "", "model": model}
            task_id = str(payload.get("task_id") or "")
            if not task_id:
                return {"error": f"no task_id in response: {payload!r}",
                        "url": None, "task_id": "", "model": model}

        # ---- step 2: poll ----
        import time as _time
        deadline = _time.monotonic() + max(5.0, float(timeout))
        status = ""
        file_id = ""
        width = 0
        height = 0
        while True:
            try:
                q = _get(f"{base_url}/query/video_generation?task_id={task_id}")
            except Exception as e:  # noqa: BLE001
                return {"error": f"{type(e).__name__}: {e}", "url": None,
                        "task_id": task_id, "model": model, "status": "error"}
            base_resp = q.get("base_resp") or {}
            if base_resp.get("status_code", 0) != 0:
                return {"error": f"API error: {base_resp.get('status_msg', q)}",
                        "url": None, "task_id": task_id, "model": model}
            status = str(q.get("status") or "")
            file_id = str(q.get("file_id") or "")
            try:
                width = int(q.get("video_width") or 0)
                height = int(q.get("video_height") or 0)
            except (TypeError, ValueError):
                width = height = 0
            if status == "Success" and file_id:
                break
            if status == "Fail":
                return {"error": "the video generation task failed",
                        "url": None, "task_id": task_id, "model": model,
                        "status": "Fail"}
            if _time.monotonic() >= deadline:
                # Still rendering. The worker can call again with this
                # task_id to collect it -- so the task id is returned
                # rather than lost.
                return {"error": None, "url": None, "task_id": task_id,
                        "model": model, "status": "processing",
                        "note": ("the video is still rendering; call "
                                 f"video_generate(task_id={task_id!r}) again "
                                 "to collect it")}
            await asyncio.sleep(5.0)

        # ---- step 3: the download URL ----
        try:
            f = _get(f"{base_url}/files/retrieve?file_id={file_id}")
        except Exception as e:  # noqa: BLE001
            return {"error": f"{type(e).__name__}: {e}", "url": None,
                    "task_id": task_id, "model": model, "status": "Success"}
        file_obj = f.get("file") or {}
        url = str(file_obj.get("download_url") or "")
        if not url:
            return {"error": f"no download_url in file response: {f!r}",
                    "url": None, "task_id": task_id, "model": model,
                    "status": "Success"}
        return {"error": None, "url": url, "task_id": task_id,
                "model": model, "status": "Success",
                "filename": str(file_obj.get("filename") or ""),
                "bytes": int(file_obj.get("bytes") or 0),
                "width": width, "height": height}

    async def tts_generate(
        self,
        model: str,
        text: str,
        voice: str = "English_Graceful_Lady",
        speed: float = 1.0,
        vol: float = 1.0,
        pitch: int = 0,
    ) -> dict[str, Any]:
        """Synthesize speech and return the audio bytes.

        v2.2.60. The tool used to be a STUB that returned
        ``{"status": "queued", "note": "stub in v0"}`` -- so a model that
        called it believed it had made a voice-over and handed the
        customer nothing. A tool that cannot do the thing is worse than
        no tool: it is a lie the model repeats.

        The MiniMax T2A API (POST /v1/t2a_v2, non-streaming) returns the
        audio as hex, or as a download URL with ``output_format: "url"``.
        The URL is preferred (no hex round-trip), and the hex form is
        decoded when that is what comes back.

        Result fields:
          - audio: the raw bytes.
          - url: the hosted URL, when the provider gave one.
          - duration_ms: the audio's length.
          - error: present when the call failed.
        """
        prov = self._classify(model)
        if prov != "minimax":
            return {"error": (f"tts_generate: model {model!r} is not a "
                              "MiniMax speech model (speech-2.8-hd, "
                              "speech-2.8-turbo)"),
                    "audio": None, "url": None, "model": model}
        key = self._key("minimax")
        if not key:
            return {"error": "minimax API key missing", "audio": None,
                    "url": None, "model": model}
        base_url = os.environ.get(
            "MINIMAX_BASE_URL", "https://api.minimax.io/v1").rstrip("/")
        body = {
            "model": model,
            "text": text,
            "stream": False,
            "output_format": "url",
            "voice_setting": {
                "voice_id": voice or "English_Graceful_Lady",
                "speed": float(speed),
                "vol": float(vol),
                "pitch": int(pitch),
            },
            "audio_setting": {"format": "mp3", "sample_rate": 32000,
                               "bitrate": 128000, "channel": 1},
        }
        try:
            import urllib.request
            import urllib.error
            req = urllib.request.Request(
                f"{base_url}/t2a_v2",
                data=json.dumps(body).encode("utf-8"),
                headers={"Content-Type": "application/json",
                         "Authorization": f"Bearer {key}"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=180) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            return {"error": f"HTTP {e.code}: {e.read().decode('utf-8', errors='replace')[:200]}",
                    "audio": None, "url": None, "model": model}
        except Exception as e:  # noqa: BLE001
            return {"error": f"{type(e).__name__}: {e}", "audio": None,
                    "url": None, "model": model}
        base_resp = payload.get("base_resp") or {}
        if base_resp.get("status_code", 0) != 0:
            return {"error": f"API error: {base_resp.get('status_msg', payload)}",
                    "audio": None, "url": None, "model": model}
        data = payload.get("data") or {}
        if not isinstance(data, dict):
            return {"error": f"no data in response: {payload!r}",
                    "audio": None, "url": None, "model": model}
        blob = str(data.get("audio") or "")
        extra = payload.get("extra_info") or {}
        duration = int(extra.get("audio_length") or 0)
        if not blob:
            return {"error": f"no audio in response: {payload!r}",
                    "audio": None, "url": None, "model": model}
        if blob.startswith("http://") or blob.startswith("https://"):
            try:
                import urllib.request
                with urllib.request.urlopen(blob, timeout=120) as r:
                    raw = r.read()
            except Exception as e:  # noqa: BLE001
                return {"error": f"could not download the audio: {e}",
                        "audio": None, "url": blob, "model": model}
            return {"error": None, "audio": raw, "url": blob,
                    "duration_ms": duration, "model": model}
        try:
            raw = bytes.fromhex(blob)
        except ValueError as e:
            return {"error": f"the audio was neither a URL nor hex: {e}",
                    "audio": None, "url": None, "model": model}
        return {"error": None, "audio": raw, "url": None,
                "duration_ms": duration, "model": model}

    async def download_to_file(self, url: str, dest_path: str) -> dict[str, Any]:
        """Download a URL to a local file. Used by image_generate to
        persist the temp image to the agent's workspace. Returns
        {"path": str, "bytes": int, "error": str|None}.

        A download that fails ONCE is not a failed download.

        The image host is a CDN behind a name that does not always
        resolve from the container: the Docker resolver forwards to the
        host's resolver, which occasionally answers "temporary failure in
        name resolution". Measured on the live deployment: five
        resolutions, one failure, and a rendered image that had already
        been PAID for lost to a DNS blip -- so the customer either pays
        twice for the same picture or gets nothing at all.

        So the download is retried, a capped number of times, with a
        short pause between attempts. Only a NETWORK-level failure is
        retried: a 404 means the file is not there, and asking again
        will not make it appear.
        """
        import asyncio
        from pathlib import Path
        import urllib.error
        import urllib.request

        attempts = 3
        last = "download failed"
        for attempt in range(1, attempts + 1):
            try:
                with urllib.request.urlopen(url, timeout=60) as r:
                    body = r.read()
                p = Path(dest_path)
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(body)
                return {"path": str(p), "bytes": len(body), "error": None}
            except urllib.error.HTTPError as e:
                last = f"{type(e).__name__}: {e}"
                if e.code < 500:
                    # The file is not there. Retrying will not make it
                    # appear, and a paid render is not worth a loop.
                    break
            except Exception as e:  # noqa: BLE001
                last = f"{type(e).__name__}: {e}"
            if attempt < attempts:
                await asyncio.sleep(1.5 * attempt)
        return {"path": None, "bytes": 0, "error": last}

    # ---- error helpers ----

    def _unauthorized(self, provider: str, model: str) -> ModelResponse:
        # We don't raise here because the kernel handles "no key" as a
        # recoverable condition: it pings the user to add a key rather
        # than crashing the company.
        # `provider` may be a short tag like "openai", "minimax", or a longer
        # tag like "minimax (SDK not installed)". Distinguish the two cases
        # so the user can tell whether the SDK is missing or the key is bad.
        if "SDK not installed" in provider:
            reason = f"{provider} for {model} — install the provider SDK to enable this integration"
            suggested = (
                f"pip install openai    # for openai / minimax / custom providers\n"
                f"pip install anthropic  # for anthropic"
            )
        else:
            clean = provider.split(" ", 1)[0]
            env_var = f"{clean.upper()}_API_KEY"
            reason = f"{provider} API key missing or invalid for {model}"
            suggested = f"Set the {env_var} env var or add the key in the company settings."
        return ModelResponse(
            text=json.dumps({
                "action": "ping_user",
                "reason": reason,
                "suggested_action": suggested,
            }),
            usage=Usage(),
            model=model,
            finish_reason="missing_key",
        )
