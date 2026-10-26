"""The live "who is working on this right now" view of a legacy job.

The v2 dashboard showed a thread as one bot (the Chief of Staff) doing
something opaque. The user asked to see the whole crew: every agent
involved in the task, what each one is doing, and what they are saying
to each other.

The legacy runtime already knows all of that -- it is the bus. Every
message carries ``from_role``, ``to_role``, ``kind`` and ``task_id``, so
the crew and the conversation can be reconstructed exactly, with no
guessing and no second source of truth.

Where the data comes from:

* ``tasks.json``     -- the task, its state, and its subtasks (who was
                        assigned what, and how each one ended).
* ``messages.jsonl`` -- the bus. Filtered to this task's ``task_id``.

``messages.jsonl`` is append-only and reached 1.59 GB on the long-running
company, so it is NEVER read whole. The tail is read (see
``_read_tail_lines``) and filtered. For a task that is still running the
tail is exactly where its messages are; for an old task the window may
not reach back far enough, and the response says so rather than
pretending.
"""
from __future__ import annotations

import json
import logging
import os
from typing import Any

from app.bot_models import Thread, get_bot_session, make_bot_session
from app.db import Company, make_session
from app.log_tail import TAIL_BYTES, TAIL_LINES, read_log_generations

log = logging.getLogger("agent-corp.thread-activity")

# How much of the message log to scan for one task's conversation.
#
# The dashboard polls this endpoint every few seconds for the open
# thread, so the read has to stay bounded. 8000 lines is roughly a
# working day of inter-agent chatter on this company.
#
# v2.2.62: the reader itself lives in ``app.log_tail`` -- there were
# three copies of it and they had already drifted. ``TAIL_LINES`` and
# ``TAIL_BYTES`` are imported from there.

# An agent counts as "active" if it spoke within this many seconds and
# the task has not finished. 120 s is comfortably longer than a model
# call and short enough that the pulse means something.
ACTIVE_WINDOW_S = 120.0

# The message kinds worth showing in a human-facing feed.
#
# ``status`` and ``tool_call`` are the bus's internal telemetry: an agent
# telling the dashboard it called a tool. They are noise in a feed that
# is supposed to read like a team talking to each other. The real
# conversation is in ``request``/``response``, the phase changes are in
# ``task_event``, and the kernel's "this needs a human" is in
# ``ping_user``.
FEED_KINDS = ("request", "response", "task_event", "ping_user",
              "agent_message")

# v2.2.168. HOW MUCH OF THE CONVERSATION IS KEPT.
#
# The panel used to keep the most recent 60 messages and cut the rest
# WITHOUT SAYING SO -- the customer read a conversation that had a
# beginning cut off and did not know it. 200 is enough for a whole job
# and small enough to poll every four seconds.
CONVERSATION_LIMIT = 200

# v2.2.168. HOW MUCH OF ONE MESSAGE IS KEPT.
#
# A message is a model's answer, and an answer can be long. The full
# text is kept -- the customer asked for the conversation NOT to be cut
# off -- up to this many characters. A message longer than this says so
# (``text_truncated``) rather than pretending to be complete.
MESSAGE_TEXT_LIMIT = 16000

# v2.2.168. HOW MANY ENTRIES THE DETAILED LOG CARRIES.
#
# The detailed log is EVERY message on the bus, including the telemetry
# the conversation hides. It is what a person reads when they want to
# know exactly what happened, so it is bounded -- and it says when it
# is bounded.
LOG_LIMIT = 400

# v2.2.168. HOW MUCH OF A TOOL CALL'S ARGUMENTS THE LOG CARRIES.
LOG_ARGS_LIMIT = 400

# Roles that are not people: the kernel, the harness, the dashboard, the
# owner. They are not part of the crew and get no portrait.
NON_AGENT_ROLES = {"kernel", "harness", "dashboard", "owner", "system",
                   "user", "v2-bridge", "barrier"}


def _resolve_legacy_file(legacy_id: str, name: str) -> str:
    """Resolve a legacy company file path. See thread_dispatch's copy --
    kept here so this module has no import cycle with the dispatcher."""
    base = os.environ.get("AGENT_CORP_DATA", "/data")
    candidates = [
        f"{base}/{legacy_id}/{name}",
        f"{base}/companies/{legacy_id}/{name}",
        f"{base}/companies/companies/{legacy_id}/{name}",
    ]
    for p in candidates:
        if os.path.exists(p):
            return p
    return candidates[-1]


def _legacy_dirs(legacy_id: str) -> list[str]:
    """Every folder a legacy company's files may live in.

    A company's volume is mounted in more than one way (``_resolve_legacy_file``
    knows the layouts), so a reader looks in all of them: a trace written
    under one layout must still be found under another.
    """
    base = os.environ.get("AGENT_CORP_DATA", "/data")
    return [
        f"{base}/{legacy_id}",
        f"{base}/companies/{legacy_id}",
        f"{base}/companies/companies/{legacy_id}",
    ]


def attributed_spans(legacy_id: str, task_id: str) -> list[dict[str, Any]]:
    """The trace of one job: one span per model call, one per tool call.

    Oldest first, so the reader can watch the job being worked. The
    spans are the ones the kernel wrote; nothing here is inferred.
    """
    if not legacy_id:
        return []
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for base in _legacy_dirs(legacy_id):
        if not task_id:
            continue
        directory = os.path.join(base, "traces", task_id)
        if not os.path.isdir(directory):
            continue
        for name in sorted(os.listdir(directory)):
            if not name.endswith(".json"):
                continue
            try:
                with open(os.path.join(directory, name), encoding="utf-8") as f:
                    span = json.load(f)
            except (OSError, json.JSONDecodeError):
                continue
            if not isinstance(span, dict):
                continue
            span_id = str(span.get("id") or "")
            if span_id and span_id in seen:
                continue
            if span_id:
                seen.add(span_id)
            out.append(span)
    out.sort(key=lambda s: (float(s.get("started_at") or 0.0),
                             str(s.get("id") or "")))
    return out


def unattributed_spans(legacy_id: str) -> list[dict[str, Any]]:
    """The spans of a company whose job is not known yet.

    They are facts, but they are not attached to a job, so they are
    labelled rather than passed off as part of one.
    """
    if not legacy_id:
        return []
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for base in _legacy_dirs(legacy_id):
        directory = os.path.join(base, "traces", "_unattributed")
        if not os.path.isdir(directory):
            continue
        for name in sorted(os.listdir(directory)):
            if not name.endswith(".json"):
                continue
            try:
                with open(os.path.join(directory, name), encoding="utf-8") as f:
                    span = json.load(f)
            except (OSError, json.JSONDecodeError):
                continue
            if not isinstance(span, dict):
                continue
            span_id = str(span.get("id") or "")
            if span_id and span_id in seen:
                continue
            if span_id:
                seen.add(span_id)
            out.append(span)
    out.sort(key=lambda s: (float(s.get("started_at") or 0.0),
                             str(s.get("id") or "")))
    return out


def find_span(span_id: str, thread_ids: list[str]) -> dict[str, Any] | None:
    """One span, if it belongs to a job the caller may see.

    The search runs over the caller's OWN jobs, so a span that belongs
    to somebody else's job is simply not found.
    """
    if not span_id or not thread_ids:
        return None
    companies: list[str] = []
    for thread_id in thread_ids:
        legacy_id, _task_id = resolve_legacy_binding(thread_id)
        if legacy_id and legacy_id not in companies:
            companies.append(legacy_id)
    for legacy_id in companies:
        for base in _legacy_dirs(legacy_id):
            traces = os.path.join(base, "traces")
            if not os.path.isdir(traces):
                continue
            for task_dir in sorted(os.listdir(traces)):
                candidate = os.path.join(traces, task_dir, f"{span_id}.json")
                if not os.path.isfile(candidate):
                    continue
                try:
                    with open(candidate, encoding="utf-8") as f:
                        span = json.load(f)
                except (OSError, json.JSONDecodeError):
                    continue
                if isinstance(span, dict):
                    return span
    return None


def read_stream(legacy_id: str, task_id: str) -> dict[str, Any] | None:
    """The text being written right now, and who is writing it.

    The kernel writes the streamed text to its own channel, one JSON
    line per event. A channel that belongs to another job is not read.
    """
    if not legacy_id or not task_id:
        return None
    for base in _legacy_dirs(legacy_id):
        path = os.path.join(base, "streams", f"{task_id}.jsonl")
        if not os.path.isfile(path):
            continue
        try:
            with open(path, "rb") as f:
                size = os.path.getsize(path)
                if size > 512 * 1024:
                    f.seek(size - 512 * 1024)
                    f.readline()
                chunk = f.read()
        except OSError:
            continue
        lines = chunk.decode("utf-8", errors="replace").splitlines()
        events: list[dict[str, Any]] = []
        for line in lines[-4000:]:
            try:
                event = json.loads(line)
            except Exception:
                continue
            if isinstance(event, dict):
                events.append(event)
        if not events:
            continue
        # The last start begins the answer being written right now.
        start = 0
        for index, event in enumerate(events):
            if event.get("kind") == "start":
                start = index
        current = events[start:]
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
    return None


def _read_tail_lines(path: str | os.PathLike[str], max_lines: int = TAIL_LINES,
                     max_bytes: int = TAIL_BYTES) -> list[str]:
    """The last ``max_lines`` lines of a possibly huge file, without
    reading the whole thing."""
    try:
        size = os.path.getsize(path)
    except OSError:
        return []
    try:
        with open(path, "rb") as f:
            if size > max_bytes:
                f.seek(size - max_bytes)
                f.readline()  # drop the partial line the seek landed in
            chunk = f.read()
    except OSError:
        return []
    lines = chunk.decode("utf-8", errors="replace").splitlines()
    if len(lines) > max_lines:
        lines = lines[-max_lines:]
    return lines


def _read_log_generations(path: str | os.PathLike[str],
                          max_lines: int = TAIL_LINES,
                          max_bytes: int = TAIL_BYTES) -> list[str]:
    """Read the tail of the message log AND its retained generation.

    v2.2.62. The kernel rotates ``messages.jsonl`` at 64 MB and keeps
    the previous generation as ``messages.jsonl.1``. A reader that opens
    only the live file sees NOTHING for the messages written just before
    the rotation -- so the live work view showed an empty conversation
    and "no activity" for a job that was running fine.

    The retained generation is strictly OLDER than the live file
    (rotation renames the live file onto it), so the order is: retained
    first, live second.
    """
    lines: list[str] = []
    prev = f"{path}.1"
    if os.path.exists(prev):
        lines.extend(_read_tail_lines(prev, max_lines=max_lines,
                                      max_bytes=max_bytes))
    lines.extend(_read_tail_lines(path, max_lines=max_lines,
                                  max_bytes=max_bytes))
    return lines


def resolve_legacy_binding(thread_id: str) -> tuple[str, str]:
    """Return (legacy_company_id, legacy_task_id) for a thread.

    The task id is the one recorded at dispatch time when we have it,
    because that is the only unambiguous link. Threads dispatched before
    the column existed fall back to matching the brief in the task spec.
    """
    with make_bot_session() as s:
        t = s.query(Thread).filter_by(id=thread_id).first()
        if not t:
            return "", ""
        legacy_id = ""
        for b in (t.assigned_bots or []):
            if isinstance(b, str) and b.startswith("legacy:"):
                legacy_id = b[len("legacy:"):]
                break
        recorded_task = (getattr(t, "legacy_job_id", "") or "").strip()
        title = (t.title or "").strip()
        brief = (getattr(t, "brief", "") or "").strip()

    if not legacy_id:
        return "", recorded_task

    tasks_path = _resolve_legacy_file(legacy_id, "tasks.json")
    try:
        with open(tasks_path) as f:
            tk = json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return legacy_id, recorded_task

    if recorded_task:
        return legacy_id, recorded_task

    chosen = None
    candidates = []
    for task in (tk.get("tasks") or []):
        if task.get("created_by") != "v2-bridge":
            continue
        spec = task.get("spec") or {}
        spec_text = ((spec.get("text") or "").strip()
                     if isinstance(spec, dict) else str(spec))
        if brief and brief[:60] in spec_text:
            candidates.append(task)
        elif title and title in spec_text:
            candidates.append(task)
    if candidates:
        chosen = candidates[-1]
    if chosen is not None:
        return legacy_id, str(chosen.get("id") or "")
    return legacy_id, ""


def _summarise(m: dict[str, Any]) -> str:
    """A one-line, human-readable summary of a bus message."""
    kind = m.get("kind")
    body = m.get("body")
    if not isinstance(body, dict):
        body = {}
    if kind == "task_event":
        frm = body.get("from") or "?"
        to = body.get("to") or "?"
        note = str(body.get("note") or "").strip()
        return f"{frm} → {to}" + (f" — {note}" if note else "")
    if kind in ("request", "response", "agent_message"):
        text = str(body.get("text") or "").strip()
        verdict = body.get("verdict")
        # The first non-empty line, with markdown heading marks stripped:
        # "## SALES READ - Acme pricing page" reads better than "## SALES
        # READ - Acme pricing page" with the hashes in it.
        head = ""
        for line in text.splitlines():
            line = line.strip().lstrip("#").strip()
            if line:
                head = line
                break
        if len(head) > 160:
            head = head[:157] + "..."
        if verdict and verdict not in ("ok", "pass"):
            head = f"[{verdict}] {head}"
        return head or f"({kind})"
    if kind == "status":
        action = body.get("action") or ""
        note = str(body.get("note") or "").strip()
        return f"{action}" + (f" — {note}" if note else "")
    if kind == "ping_user":
        reason = str(body.get("reason") or "").strip()
        action = str(body.get("suggested_action") or "").strip()
        return f"{reason}" + (f" — {action}" if action else "")
    if kind == "tool_call":
        tool = body.get("tool") or "tool"
        return f"called {tool}"
    return kind or "message"


def _full_text(m: dict[str, Any]) -> tuple[str, bool]:
    """The WHOLE of what a message said, and whether it was cut.

    v2.2.168. The summary is the FIRST line, cut at 160 characters. That
    is right for a one-line feed and useless for a conversation a person
    has to read: a message that explains what was done is reduced to
    its first sentence and the rest is GONE, silently.

    The customer asked for the conversation to be readable by a human.
    So the whole text comes with it, and a message that is longer than
    the limit says so rather than pretending to be complete.
    """
    kind = m.get("kind")
    body = m.get("body")
    if not isinstance(body, dict):
        body = {}
    text = ""
    if kind in ("request", "response", "agent_message"):
        text = str(body.get("text") or "").strip()
    elif kind == "task_event":
        text = str(body.get("note") or "").strip()
    elif kind == "ping_user":
        reason = str(body.get("reason") or "").strip()
        action = str(body.get("suggested_action") or "").strip()
        text = f"{reason}\n\n{action}" if action else reason
    else:
        text = _summarise(m)
    if len(text) > MESSAGE_TEXT_LIMIT:
        return text[:MESSAGE_TEXT_LIMIT], True
    return text, False


def _log_entry(m: dict[str, Any]) -> dict[str, Any]:
    """One row of the DETAILED LOG: every message, with what it carried.

    v2.2.168. The conversation hides the bus's telemetry -- an agent
    telling the dashboard it called a tool is noise in a feed that is
    supposed to read like a team talking. But a person reading a log
    wants exactly that: which tool, with which arguments, at what
    moment. So the log keeps EVERY message and says what it carried.
    """
    body = m.get("body")
    if not isinstance(body, dict):
        body = {}
    entry: dict[str, Any] = {
        "id": m.get("id"),
        "at": float(m.get("timestamp") or 0),
        "from": str(m.get("from_role") or ""),
        "to": str(m.get("to_role") or ""),
        "kind": str(m.get("kind") or ""),
        "summary": _summarise(m),
    }
    tool = body.get("tool")
    if tool:
        entry["tool"] = str(tool)
    action = body.get("action")
    if action:
        entry["action"] = str(action)
    args = body.get("args")
    if isinstance(args, dict):
        try:
            shown = json.dumps(args, ensure_ascii=False, default=str)
        except Exception:  # noqa: BLE001
            shown = str(args)
        entry["args"] = shown[:LOG_ARGS_LIMIT]
    return entry


def _agent_state(role: str, last_at: float, now: float,
                 task_state: str, subtask_state: str) -> str:
    """idle | working | active | done | blocked."""
    if task_state in ("delivered", "retired", "declined", "failed"):
        return "done" if subtask_state in ("passed", "superseded", "") else "blocked"
    if subtask_state in ("running", "in_qc"):
        return "working"
    if subtask_state == "failed":
        return "blocked"
    if last_at and (now - last_at) <= ACTIVE_WINDOW_S:
        return "active"
    return "idle"


def thread_activity(thread_id: str) -> dict[str, Any]:
    """The live crew and the live conversation for one thread."""
    now = __import__("time").time()

    with get_bot_session() as s:
        t = s.query(Thread).filter_by(id=thread_id).first()
        if not t:
            from fastapi import HTTPException
            raise HTTPException(404, "thread not found")
        thread_state = t.state
        thread_title = t.title

    legacy_id, task_id = resolve_legacy_binding(thread_id)
    if not legacy_id:
        return {
            "thread_id": thread_id, "title": thread_title,
            "legacy_company_id": "", "legacy_task_id": task_id,
            "task_state": None, "thread_state": thread_state,
            "agents": [], "messages": [], "subtasks": [], "log": [],
            "scanned": 0, "matched": 0, "truncated": False,
            "conversation_truncated": False,
            "conversation_limit": CONVERSATION_LIMIT,
            "log_limit": LOG_LIMIT,
            "stream": None,
            "note": "no legacy job dispatched yet",
        }

    # --- the task and its subtasks ---
    #
    # The task and the subtasks live in DIFFERENT files: tasks.json and
    # subtasks.json. Reading subtasks out of tasks.json finds nothing,
    # which is how the crew first shipped with "who owns what" empty.
    task_state = None
    subtasks: list[dict[str, Any]] = []
    try:
        with open(_resolve_legacy_file(legacy_id, "tasks.json")) as f:
            tk = json.load(f)
        for task in (tk.get("tasks") or []):
            if task_id and task.get("id") == task_id:
                task_state = task.get("state")
                break
    except (FileNotFoundError, json.JSONDecodeError):
        tk = {}
    try:
        with open(_resolve_legacy_file(legacy_id, "subtasks.json")) as f:
            sd = json.load(f)
        for sub in (sd.get("subtasks") or []):
            if task_id and sub.get("parent_id") == task_id:
                spec = sub.get("spec") or {}
                subtasks.append({
                    "id": sub.get("id"),
                    "role": sub.get("assigned_to") or "",
                    "state": sub.get("state") or "",
                    "final": bool(sub.get("final")),
                    "revision_count": int(sub.get("revision_count") or 0),
                    "output_path": spec.get("output_path") or "",
                })
    except (FileNotFoundError, json.JSONDecodeError):
        pass

    # --- the conversation ---
    #
    # v2.2.62: the retained generation is read too, so a rotation
    # boundary cannot hide a running job's conversation.
    lines = _read_log_generations(_resolve_legacy_file(legacy_id,
                                                        "messages.jsonl"))
    messages: list[dict[str, Any]] = []
    log: list[dict[str, Any]] = []
    last_by_role: dict[str, float] = {}
    for line in lines:
        try:
            m = json.loads(line)
        except Exception:
            continue
        if task_id and m.get("task_id") != task_id:
            continue
        kind = m.get("kind")
        frm = str(m.get("from_role") or "")
        to = str(m.get("to_role") or "")
        try:
            at = float(m.get("timestamp") or 0)
        except (TypeError, ValueError):
            at = 0.0
        for role in (frm, to):
            if role and role.lower() not in NON_AGENT_ROLES:
                last_by_role[role] = max(last_by_role.get(role, 0.0), at)
        # v2.2.168. The DETAILED LOG keeps EVERY message, including the
        # telemetry the conversation leaves out.
        log.append(_log_entry(m))
        if kind in FEED_KINDS:
            # v2.2.168. The CONVERSATION keeps the WHOLE of what was said,
            # and says so when one message is longer than the limit.
            text, text_cut = _full_text(m)
            messages.append({
                "id": m.get("id"),
                "at": at,
                "from": frm,
                "to": to,
                "kind": kind,
                "summary": _summarise(m),
                "text": text,
                "text_truncated": text_cut,
            })

    # The bus logs both directions, so the feed can be long. Keep the
    # most recent CONVERSATION_LIMIT for the panel -- and SAY SO when
    # the cut bit, because a conversation with its beginning cut off and
    # no mention of it is a conversation the customer cannot trust.
    matched = len(messages)
    conversation_truncated = matched > CONVERSATION_LIMIT
    messages = messages[-CONVERSATION_LIMIT:]
    messages.reverse()
    log = log[-LOG_LIMIT:]
    log.reverse()

    # --- the crew ---
    # A role is on the crew if it spoke on this task OR it was assigned
    # a subtask. Both are facts; neither is guessed.
    roles: dict[str, dict[str, Any]] = {}
    for sub in subtasks:
        role = sub["role"]
        if not role or role.lower() in NON_AGENT_ROLES:
            continue
        entry = roles.setdefault(role, {
            "role": role, "base_role": role.split("-")[0],
            "last_at": 0.0, "subtask_state": "", "subtask_id": "",
            "final": False, "revision_count": 0, "output_path": "",
        })
        entry["subtask_state"] = sub["state"]
        entry["subtask_id"] = sub["id"]
        entry["final"] = entry["final"] or sub["final"]
        entry["revision_count"] = max(entry["revision_count"],
                                      sub["revision_count"])
        entry["output_path"] = sub["output_path"] or entry["output_path"]

    for role, at in last_by_role.items():
        entry = roles.setdefault(role, {
            "role": role, "base_role": role.split("-")[0],
            "last_at": 0.0, "subtask_state": "", "subtask_id": "",
            "final": False, "revision_count": 0, "output_path": "",
        })
        entry["last_at"] = max(entry["last_at"], at)

    agents = []
    for entry in roles.values():
        entry["state"] = _agent_state(
            entry["role"], entry["last_at"], now, task_state or "",
            entry["subtask_state"])
        agents.append(entry)
    agents.sort(key=lambda a: (-(a["last_at"] or 0), a["role"]))

    return {
        "thread_id": thread_id, "title": thread_title,
        "legacy_company_id": legacy_id, "legacy_task_id": task_id,
        "task_state": task_state, "thread_state": thread_state,
        "agents": agents, "messages": messages, "subtasks": subtasks,
        # v2.2.168. The DETAILED LOG: every message on the bus, with
        # what it carried.
        "log": log,
        "scanned": len(lines), "matched": matched,
        # v2.2.168. Both cuts are named, so the panel can say what it is
        # not showing instead of quietly showing less.
        "conversation_truncated": conversation_truncated,
        "conversation_limit": CONVERSATION_LIMIT,
        "log_limit": LOG_LIMIT,
        "truncated": len(lines) >= TAIL_LINES,
        # The text being written right now, and who is writing it.
        "stream": read_stream(legacy_id, task_id),
    }
