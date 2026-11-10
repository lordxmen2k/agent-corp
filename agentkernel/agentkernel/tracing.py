"""Per-call tracing: what the kernel ACTUALLY did, one span at a time.

v2.2.133. The dashboard could show that a job ran and what it produced.
It could NOT show WHY: there was no record of which model answered, how
many tokens that cost, how long it took, or which tool call failed.
LangSmith has that record. We did not.

This module is that record. A SPAN is one thing that happened:

    model_call   the provider was called
    tool_call    a tool was invoked
    turn         an agent's turn (reserved for the caller that owns it)

A span carries the span kind, the role, the task id, the model name, the
token counts (input/output), the wall-clock duration, whether it failed,
and the error text when it failed.

IT NEVER CARRIES A SECRET. The error text is redacted before it is
written, the attributes are redacted, and the prompt and the completion
are NOT recorded at all: the counts are the fact, the words are the
customer's data.

WHERE THE SPANS LIVE

    <company_dir>/traces/<task_id>/<span_id>.json

One file per span, written to a temp file and renamed onto the target, so
a reader never sees half a span. ``<company_dir>`` is the same folder the
kernel's other per-company files live in -- ``paths.company_root`` -- and
the control plane finds them under any of the layouts it knows
(``thread_activity._resolve_legacy_file``).

A span whose task id is not known yet is filed under ``_unattributed``
rather than being dropped: it is still a fact, and the control plane
labels it as not-yet-attributed instead of pretending it belongs to a job.

THE LIVE TEXT CHANNEL

The same module carries the streamed text of a model call, so the
dashboard can watch an answer being written:

    <company_dir>/streams/<task_id>.jsonl

One JSON line per event (``start`` / ``delta`` / ``end``). It is a
separate file, NOT a new bus message kind, so the existing message kinds
keep meaning exactly what they meant.
"""
from __future__ import annotations

import inspect
import json
import os
import re
import time
import uuid
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterator

from .paths import company_root, data_root

#: The span kinds. A kind is a fact about WHAT happened, not a guess.
SPAN_MODEL_CALL = "model_call"
SPAN_TOOL_CALL = "tool_call"
SPAN_TURN = "turn"

#: The folders, inside the company's own directory.
TRACE_DIRNAME = "traces"
STREAM_DIRNAME = "streams"

#: Where a span goes when the task it belongs to is not known yet.
UNATTRIBUTED = "_unattributed"

#: The live text channel of a task whose id is not known yet.
UNSCOPED_STREAM = "_live"

#: How big the live text channel may grow before it is trimmed.
STREAM_MAX_BYTES = 512 * 1024


# ---- secrets --------------------------------------------------------------
#
# A trace is a log. A log is the one place a secret ends up by accident.
# Everything that is written is redacted first.

_REDACTIONS: tuple[tuple[re.Pattern[str], str], ...] = (
    # An OpenAI-shaped key: sk-..., sk-proj-...
    (re.compile(r"\bsk-[A-Za-z0-9_\-]{8,}"), "[redacted]"),
    # A bearer token.
    (re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._\-]{6,}"), "Bearer [redacted]"),
    # A JSON web token.
    (re.compile(r"\beyJ[A-Za-z0-9_\-]{6,}\.[A-Za-z0-9_\-]{4,}"), "[redacted]"),
    # A key/value pair whose NAME says it is a credential.
    (re.compile(
        r"(?i)([\"']?(?:api[_-]?key|apikey|access[_-]?token|secret|password|"
        r"authorization|credential)[\"']?\s*[:=]\s*[\"']?)([^\"'\s,}]{6,})"),
     r"\1[redacted]"),
)

#: The attribute names that are dropped whatever they hold.
_SECRET_NAME_HINTS = (
    "key", "token", "secret", "password", "authorization", "cookie",
    "credential", "signature",
)


def redact(value: Any) -> str:
    """The text of a value, with anything that looks like a secret removed."""
    if value is None:
        return ""
    out = str(value)
    for pattern, replacement in _REDACTIONS:
        out = pattern.sub(replacement, out)
    return out


def _safe_attributes(attrs: dict[str, Any] | None) -> dict[str, Any]:
    """The attributes that may be written down."""
    out: dict[str, Any] = {}
    for key, value in (attrs or {}).items():
        name = str(key)
        low = name.lower()
        if any(hint in low for hint in _SECRET_NAME_HINTS):
            out[name] = "[redacted]"
            continue
        if isinstance(value, bool) or isinstance(value, (int, float)) or value is None:
            out[name] = value
        elif isinstance(value, str):
            out[name] = redact(value)
        else:
            out[name] = redact(value)[:200]
    return out


# ---- the span -------------------------------------------------------------

@dataclass
class Span:
    """One thing that happened."""

    kind: str
    role: str = ""
    task_id: str = ""
    company_id: str = ""
    model: str = ""
    #: The tool's name, for a tool_call. Empty for a model call.
    name: str = ""
    input_tokens: int = 0
    output_tokens: int = 0
    #: When the span started, as a unix timestamp.
    started_at: float = 0.0
    #: How long it took, in milliseconds.
    duration_ms: float = 0.0
    failed: bool = False
    error: str = ""
    id: str = field(default_factory=lambda: uuid.uuid4().hex)
    attributes: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["error"] = redact(self.error)
        d["attributes"] = _safe_attributes(self.attributes)
        return d


# ---- the context ----------------------------------------------------------
#
# A span belongs to a job and to a company. The model client is told the
# role, and can be told the job and the company; whatever it is NOT told
# comes from the ambient scope, and from the environment the company
# runtime already sets. Nothing is guessed.

@dataclass
class Scope:
    """Where the current work is happening."""

    company_id: str = ""
    task_id: Any = ""       # a string, or a callable that returns one
    role: str = ""

    def current_task_id(self) -> str:
        if callable(self.task_id):
            try:
                return str(self.task_id() or "")
            except Exception:  # noqa: BLE001
                return ""
        return str(self.task_id or "")


_scope: ContextVar[Scope | None] = ContextVar("agentcorp_trace_scope", default=None)


def set_scope(*, task_id: Any = "", company_id: str = "", role: str = "") -> Scope:
    """Set the ambient scope for the current task.

    The task id may be a callable, so a scope stays correct when the
    agent moves from one job to another mid-turn.
    """
    scope_value = Scope(company_id=str(company_id or ""), task_id=task_id,
                        role=str(role or ""))
    _scope.set(scope_value)
    return scope_value


@contextmanager
def scope(*, task_id: Any = "", company_id: str = "", role: str = "") -> Iterator[Scope]:
    """The ambient scope, for the length of a block."""
    previous = _scope.get()
    scope_value = set_scope(task_id=task_id, company_id=company_id, role=role)
    try:
        yield scope_value
    finally:
        _scope.set(previous)


def resolve_context(company_id: str = "", task_id: str = "", role: str = "") -> dict[str, str]:
    """Where the current work is: company, task and role.

    The order is: what the caller said, then the ambient scope, then the
    environment the company runtime sets. The first one that says
    something wins.
    """
    current = _scope.get()

    def pick(explicit: str, from_scope: str, env_name: str) -> str:
        value = str(explicit or "").strip()
        if value:
            return value
        value = str(from_scope or "").strip()
        if value:
            return value
        return str(os.environ.get(env_name, "") or "").strip()

    return {
        "company_id": pick(
            company_id,
            current.company_id if current else "",
            "COMPANY_ID",
        ),
        "task_id": pick(
            task_id,
            current.current_task_id() if current else "",
            "AGENT_CORP_TASK_ID",
        ),
        "role": pick(
            role,
            current.role if current else "",
            "AGENT_CORP_ROLE",
        ),
    }


# ---- where the spans live -------------------------------------------------

def candidate_dirs(company_id: str) -> list[Path]:
    """Every folder a company's files may live in.

    The control plane mounts a company's volume in more than one way
    (see ``thread_activity._resolve_legacy_file``), so a reader looks in
    all of them and a writer writes to the canonical one.
    """
    base = data_root()
    cid = str(company_id or "")
    return [
        base / cid,
        base / "companies" / cid,
        base / "companies" / "companies" / cid,
    ]


def _trace_dir(company_id: str, task_id: str) -> Path:
    return company_root(str(company_id)) / TRACE_DIRNAME / str(task_id)


def record(span: Span) -> None:
    """Write one span down, durably.

    A trace must never break the work it is recording: a failure here is
    logged and swallowed.
    """
    try:
        data = span.to_dict()
        company_id = str(data.get("company_id") or "")
        if not company_id:
            return
        task_id = str(data.get("task_id") or "") or UNATTRIBUTED
        target = _trace_dir(company_id, task_id) / f"{data.get('id')}.json"
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_name(target.name + ".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2),
                       encoding="utf-8")
        tmp.replace(target)
    except Exception:  # noqa: BLE001
        import logging
        logging.getLogger("agent-corp.tracing").exception(
            "could not write the %s span", getattr(span, "kind", "?"))


def save_refused_request(company_id: str, task_id: str,
                         payload: dict[str, Any]) -> str:
    """Keep the request a provider REFUSED, so the refusal is diagnosable.

    v2.2.199. A 400 from a provider is a sentence about a REQUEST, and
    the request is the one thing nobody could see: the call went out,
    the provider said no, and the kernel threw the payload away and kept
    only the sentence. Three hundred refusals later there was no way to
    tell WHICH part of the request the provider objected to.

    What is kept is the SHAPE of the conversation -- every message with
    its role, the tool calls it declares, the tool call it answers --
    because that is where a provider's tool contract is broken. The
    content is kept as a length and a head: this is a diagnostic, not a
    second copy of the company's data.
    """
    try:
        cid = str(company_id or "")
        if not cid:
            return ""
        target = (_trace_dir(cid, str(task_id or "") or UNATTRIBUTED)
                  / ("refused-%d-%s.json" % (int(time.time() * 1000),
                                             uuid.uuid4().hex[:8])))
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_name(target.name + ".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2),
                       encoding="utf-8")
        tmp.replace(target)
        return str(target)
    except Exception:  # noqa: BLE001
        import logging
        logging.getLogger("agent-corp.tracing").exception(
            "could not write the refused request")
        return ""


def spans_for_task(company_id: str, task_id: str) -> list[dict[str, Any]]:
    """Every span of one job, oldest first.

    The spans of a job are spread over whichever company folder the
    runtime wrote them to, so all of them are read and merged.
    """
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for base in candidate_dirs(company_id):
        directory = base / TRACE_DIRNAME / str(task_id)
        if not directory.is_dir():
            continue
        for path in sorted(directory.glob("*.json")):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except Exception:  # noqa: BLE001
                continue
            if not isinstance(data, dict):
                continue
            span_id = str(data.get("id") or "")
            if span_id and span_id in seen:
                continue
            if span_id:
                seen.add(span_id)
            out.append(data)
    out.sort(key=lambda s: (float(s.get("started_at") or 0.0),
                             str(s.get("id") or "")))
    return out


def unattributed_spans(company_id: str) -> list[dict[str, Any]]:
    """The spans of a company whose job is not known yet."""
    return spans_for_task(company_id, UNATTRIBUTED)


# ---- the spans themselves -------------------------------------------------

@contextmanager
def model_span(model: str, *, role: str = "", task_id: str = "",
               company_id: str = "",
               attributes: dict[str, Any] | None = None) -> Iterator[Span]:
    """The span of one model call.

    The caller fills in what only it knows -- the token counts, the
    failure -- and the span is written when the block ends, however it
    ends.
    """
    context = resolve_context(company_id=company_id, task_id=task_id, role=role)
    span = Span(
        kind=SPAN_MODEL_CALL,
        role=context["role"],
        task_id=context["task_id"],
        company_id=context["company_id"],
        model=str(model or ""),
        started_at=time.time(),
        attributes=_safe_attributes(attributes),
    )
    started = time.monotonic()
    try:
        yield span
    except Exception as exc:  # noqa: BLE001
        span.failed = True
        span.error = f"{type(exc).__name__}: {exc}"
        raise
    finally:
        span.duration_ms = round((time.monotonic() - started) * 1000.0, 3)
        record(span)


@contextmanager
def tool_span(name: str, *, role: str = "", task_id: str = "",
              company_id: str = "",
              attributes: dict[str, Any] | None = None) -> Iterator[Span]:
    """The span of one tool call."""
    context = resolve_context(company_id=company_id, task_id=task_id, role=role)
    span = Span(
        kind=SPAN_TOOL_CALL,
        role=context["role"],
        task_id=context["task_id"],
        company_id=context["company_id"],
        name=str(name or ""),
        started_at=time.time(),
        attributes=_safe_attributes(attributes),
    )
    started = time.monotonic()
    try:
        yield span
    except Exception as exc:  # noqa: BLE001
        span.failed = True
        span.error = f"{type(exc).__name__}: {exc}"
        raise
    finally:
        span.duration_ms = round((time.monotonic() - started) * 1000.0, 3)
        record(span)


async def tool_call(name: str, fn: Callable[..., Any], args: Any, ctx: Any,
                    *, role: str = "", task_id: str = "",
                    company_id: str = "") -> Any:
    """Run one tool call, with its span recorded around it.

    This is the hook the agent needs: the tool's own error handling is
    untouched -- an exception still reaches the agent -- and the span
    says the call failed, with the tool's error text when the tool
    returned one.
    """
    with tool_span(name, role=role, task_id=task_id,
                   company_id=company_id) as span:
        result = fn(args, ctx)
        if inspect.isawaitable(result):
            result = await result
        if isinstance(result, dict) and result.get("error"):
            span.failed = True
            span.error = str(result.get("error"))
        return result


# ---- the live text channel ------------------------------------------------

def _stream_path(company_id: str, task_id: str) -> Path:
    name = str(task_id or "") or UNSCOPED_STREAM
    return company_root(str(company_id)) / STREAM_DIRNAME / f"{name}.jsonl"


def append_stream_event(company_id: str, task_id: str, role: str, text: str,
                        *, kind: str = "delta", model: str = "",
                        at: float | None = None) -> None:
    """Write one event of the live text channel.

    The channel is a separate file, so the bus's message kinds keep
    meaning exactly what they meant.
    """
    try:
        if not company_id:
            return
        path = _stream_path(company_id, task_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        line = json.dumps({
            "at": float(at if at is not None else time.time()),
            "kind": str(kind or "delta"),
            "role": str(role or ""),
            "task_id": str(task_id or ""),
            "model": str(model or ""),
            "text": str(text or ""),
        }, ensure_ascii=False)
        with path.open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")
        _trim_stream(path)
    except Exception:  # noqa: BLE001
        import logging
        logging.getLogger("agent-corp.tracing").exception(
            "could not write the streamed text")


def _trim_stream(path: Path) -> None:
    """Keep the live text channel from growing without end."""
    try:
        if path.stat().st_size <= STREAM_MAX_BYTES:
            return
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        kept = lines[-2000:]
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text("\n".join(kept) + "\n", encoding="utf-8")
        tmp.replace(path)
    except Exception:  # noqa: BLE001
        pass


def read_stream(company_id: str, task_id: str) -> dict[str, Any] | None:
    """The text being written right now, for the agent doing the writing.

    The last ``start`` begins the current answer; the deltas after it are
    that answer as it was written. A channel that belongs to another job
    is not read at all.
    """
    path = _stream_path(company_id, task_id)
    if not path.is_file():
        return None
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except Exception:  # noqa: BLE001
        return None
    events: list[dict[str, Any]] = []
    for line in lines[-4000:]:
        try:
            event = json.loads(line)
        except Exception:  # noqa: BLE001
            continue
        if isinstance(event, dict):
            events.append(event)
    if not events:
        return None
    # The last start begins the answer being written now.
    start = 0
    for index, event in enumerate(events):
        if event.get("kind") == "start":
            start = index
    current = events[start:]
    if not current:
        return None
    role = ""
    model = ""
    text_parts: list[str] = []
    at = 0.0
    partial = True
    for event in current:
        kind = str(event.get("kind") or "")
        if kind == "start":
            role = str(event.get("role") or role)
            model = str(event.get("model") or model)
            text_parts = []
            at = float(event.get("at") or 0.0)
            partial = True
            continue
        if kind == "end":
            partial = False
            at = float(event.get("at") or at)
            continue
        text_parts.append(str(event.get("text") or ""))
        if not role:
            role = str(event.get("role") or "")
        if not model:
            model = str(event.get("model") or "")
        at = float(event.get("at") or at)
    return {
        "role": role,
        "text": "".join(text_parts),
        "model": model,
        "at": at,
        "partial": partial,
    }
