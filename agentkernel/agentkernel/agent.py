"""The agent loop and the Agent dataclass.

This is the heart of the kernel. Every agent in every company runs
the same `run()` loop, configured by AgentConfig.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import time
import traceback
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .bus import MessageBus
from .drafts import BINARY_FILE_SUFFIXES, is_binary_path
from .prompts import ROLE_TOOL_ALLOWLIST
from .message import Message, MessageKind, OWNER
from .meter import Meter, Usage
from . import set_nudges
from .model_client import (
    DEAD_MODELS,
    DEAD_PROVIDERS,
    ModelClient,
    ModelResponse,
    MockModelClient,
    ProviderKeyDead,
    RealModelClient,
    ToolCall,
    _has_usable_action,
    classify_provider_error,
    context_overflow,
    context_overflow_facts,
    is_connection_failure,
)
from . import context_budget
from .prompts import build_system_prompt
from .state import StateStore
from .task_store import TaskStore
from .task import TaskState
from .tools import (
    BUILTIN_TOOLS, Tool, ToolContext, capability_tools_for,
    declared_output_path, job_declares_a_package, piece_output_path,
    to_openai_tool_schema,
    # v2.2.279: the hand-over gate's constants and its readers live in
    # tools.py, because that is where the hand-over is. They are imported
    # under their old names here so the two hand-over paths -- this file's
    # AUTO hand-off and the MESSAGE path in tools.py -- cannot disagree.
    REVISION_HANDOFF_REFUSAL_MAX as _REVISION_HANDOFF_REFUSAL_MAX,
    REVISION_REFUSAL_WINDOW as _REVISION_REFUSAL_WINDOW,
)
from . import tools as tools_mod
from . import task_flow
# The ONE resolver for "where does this company live". The kernel used
# to keep a second, hard-coded copy of the data root in this file, and
# in the deployed product it pointed at a folder that holds nothing --
# so every agent ran with an EMPTY company context. Same alias as
# tools.py, so there is one name for the one resolver.
from . import paths as job_paths
# v2.2.357: THE COMPANY'S STANDING POLICY. The agent asks it what a
# deadline means for a company that never declines: a job that ran out
# of time FAILED; it was not refused.
from . import company_policy


log = logging.getLogger("agentkernel")

# v2.2.14: the largest event body rendered into a prompt. A worker's
# assignment (title + spec + subtask id) routinely runs past 4000
# chars, and truncating it cut the subtask id -- the one field the
# worker needs to update its own subtask instead of the parent task.
#
# v2.2.150: the number now lives in ``budgets.py``, next to the
# attachment budget in tools.py, because the WINDOW and what is put IN
# the window have to be sized against each other. See
# ``budgets.MAX_EVENT_CHARS`` and ``budgets.MAX_REVIEW_EVENT_CHARS``.
_MAX_EVENT_CHARS = 24000

# v3.9: how many times ONE turn may tell the model to stop re-reading
# a file whose content is already in its assignment.
#
# The guidance is a CORRECTION. A correction the model ignores twice
# is not information any more -- it is a loop, and the kernel has
# better things to do with the turn than repeat itself.
#
# Live proof: the Tico Coffee landing-page revision (task fd52ea79,
# piece bb885f64). The worker re-read ``styles.css`` 15 times in 18
# model iterations; the repeat guard fired SIX times and each time
# only said "do NOT call read_file again", so the turn ran on to the
# tool cap (30) with the change made on disk and never handed over.
_INLINE_READ_GUIDANCE_MAX = 2

# v2.2.162: the tools that RECORD a role's contribution.
#
# The turn-stop guard rejects every tool call once the turn has stopped,
# and it stops a turn when the role SENDS its contribution: a
# ``send_message(kind="response")`` to the CEO, or the COO's reply. That
# is right -- a role that has answered must not keep working.
#
# But the tool that RECORDS that contribution is not another
# contribution. It is the contribution being put on the board, and the
# guard threw it away.
#
# Live proof: the Tico Coffee brew calculator (job ``122636d1``) on the
# deployed v2.2.161 build. The QC called ``qc_verdict(verdict="pass")``
# for the piece -- and the kernel answered::
#
#     turn already stopped (role contribution sent (response -> CEO));
#     you must end your turn NOW. Do not call more tools.
#
# because the QC had ALSO sent a ``send_message`` to the CEO first. So
# the verdict was announced to the CEO and never recorded on the piece:
# the piece stayed ``in_qc`` with no verdict, and the job sat for 16.6
# minutes until the stall watchdog re-asked the QC. The eval gave up on
# it at its 2400 s budget with a complete, correct deliverable on disk.
#
# The same shape cost the COO its plan: ``submit_plan`` is the tool that
# records the plan, and the guard rejects it too.
#
# Both are safe to let through. ``qc_verdict`` is idempotent -- the
# kernel refuses a second verdict on unchanged content
# (``duplicate_qc_verdict_blocked``) -- and ``submit_plan`` is
# idempotent per task id (``already_submitted``). Letting the recording
# tool run cannot produce a double verdict or a double plan.
_RECORDING_TOOLS = frozenset({"qc_verdict", "submit_plan"})

#: v2.2.308. THE FORMATS THE KERNEL'S OWN DRAFT MAY BE WRITTEN TO.
#:
#: When a worker stalls, the kernel can compose a SPECULATIVE deliverable
#: from the brief. What it composes is MARKDOWN -- so markdown is an
#: honest deliverable for PROSE and a lie for everything else.
#:
#: Live proof -- the customer's LumiGreet job (44c4247c), measured on
#: the deployed v2.2.307 build. The Integrator stalled, the force-progress
#: gate took over, and the kernel wrote this into ``compose.yaml``::
#:
#:     > **Kernel note:** the Integrator iterated without producing a
#:     > deliverable, so the orchestrator's force-progress gate composed
#:     > this structured draft from the brief. ...
#:     ## Draft
#:     <Draft the integrator deliverable here. ...>
#:
#: A file whose NAME promises a format it does not have. The job's entry
#: was a markdown draft, the brief's own acceptance criteria were never
#: met, and nothing in the set checked the bytes.
#:
#: So the fallback writes prose, and only prose.
_PROSE_DELIVERABLE_EXTENSIONS = frozenset({"md", "markdown", "txt", "text"})


def _may_fabricate_a_deliverable(path: Any) -> bool:
    """True when the kernel's markdown draft is an HONEST deliverable here.

    v2.2.308. The kernel composes MARKDOWN. It may write that into a
    PROSE deliverable (``.md``, ``.txt``) and into nothing else: a
    markdown draft written into ``compose.yaml``, ``server.ts``,
    ``index.html`` or ``001_initial.sql`` is a file whose name promises
    a format it does not have, and a fake deliverable is worse than no
    deliverable, because it ships (v2.2.70).

    A path with NO extension is not prose either -- it may be a
    ``Makefile`` or a ``Dockerfile`` -- and a FOLDER is not a deliverable
    file at all.
    """
    text = str(path or "").strip()
    if not text:
        return False
    if text.endswith("/"):
        return False
    name = text.replace("\\", "/").rsplit("/", 1)[-1]
    if "." not in name:
        return False
    return name.rsplit(".", 1)[-1].lower() in _PROSE_DELIVERABLE_EXTENSIONS


# v2.2.133: how many times, in ONE turn, the kernel may tell a worker
# that its piece is not done because the model answered with prose.
#
# The correction is the same kind of thing as the inline-read guidance
# above: one clear sentence, said once or twice, and then the kernel
# stops saying it. A correction the model ignores twice is not
# information; it is a loop.
_PIECE_CORRECTION_MAX = 2

# v2.2.246: how many times, in ONE turn, the kernel may tell a worker
# that its file is still not on disk.
#
# "jobs need to finnish there is no getting stuck unless its something
# like the API key stops working bots dont get to decide the completion
# of the job."
#
# The kernel used to count a SUCCESSFUL tool call as progress
# (v2.2.9), and ``run_python`` succeeds every single time -- so a
# worker that ran a script fifty times and wrote NOTHING was a worker
# making progress, and nothing ever said "the file is still not
# there". The script's output is not the deliverable; the FILE is.
#
# Three is enough: once to say it, once to be sure, and once to close
# the loop. A fourth is noise.
_PIECE_FILE_NAG_MAX = 3

#: v2.2.264. HOW MANY FILES A WORKER MAY READ BEFORE IT WRITES ITS OWN.
#:
#: The worker gets the project's context, then it writes the file it
#: owes. A read is how it gets the context; a script is how it wastes
#: the turn. The reads are budgeted so that the budget is spent on the
#: FILE.
#:
#: Live proof -- the LumiGreet job (8d350c8a), 2026-10-29: in five
#: minutes the Programmer called read_file 65 times, run_python 21 times
#: and write_file 4 times, and every piece it owned was still empty.
_PIECE_FILE_LOOK_MAX = 4

#: v2.2.330. How many times a worker may read THE FILE ITS OWN PIECE OWES.
#:
#: The look budget is for the PROJECT (v2.2.264: 65 reads and 4 writes).
#: The piece's own file is not the project -- but a worker can still burn
#: a turn on it, so the own-file read has its own small cap. Two is
#: enough to read the file and to read it again after a write.
_PIECE_FILE_OWN_READ_MAX = 2


def _file_incomplete_reason(path: Any) -> str:
    """Why the file on disk is not a WHOLE file, or "" when it is.

    v2.2.334. ONE reader of "is this file whole":
    ``complete.file_incomplete_reason`` -- the same reader the delivery
    gate, the write gate and the owed-file reader ask.

    The reader is imported HERE, not at the top of the module, because
    ``complete`` and this module sit next to each other; a check must
    never be the thing that crashes a turn.
    """
    if not path:
        return ""
    try:
        from . import complete as _complete
        return str(_complete.file_incomplete_reason(str(path)) or "")
    except Exception:  # noqa: BLE001 -- a check must never crash
        return ""


# v2.2.133: how many times the kernel may RE-DISPATCH one piece that a
# worker keeps leaving unfinished.
#
# This is a LOOP GUARD, not a spend cap: the thing being bounded is the
# number of times the kernel asks the same worker to do the same piece.
# It lives on the PIECE (the piece's own notes), because the piece is
# the thing that is being asked again -- the agent is recreated per
# turn, the piece is not.
_PIECE_REDISPATCH_MAX = 2

# v2.2.173: how many times the kernel may REFUSE to hand over the file the
# QC already rejected, for ONE revision piece.
#
# The refusal is right: the hand-over may not ship the rejected bytes.
# But a refusal that is not capped is a loop, and this one was a loop on
# the live product. The gate refused 734 times for one job (cf04de83,
# 09:54:46 -> 10:32:26, 599 different minutes) and 121 times for another
# (be537754, 13:27:45 -> 13:50:12). Every refusal is a turn, a model
# call and a message, and the worker was not changing its mind.
#
# Three chances: the worker is told to redo the work three times, and
# then the piece fails so the COO re-plans it. A failure is a plan the
# COO can see; a refusal that repeats for ever is a job nobody is
# steering.
#
# v2.2.279: the constant itself now lives in tools.py, next to the
# hand-over it caps, and is imported at the top of this file. It is
# still named here, so every reader of this file finds it where it was.

# v2.2.146: how many times the kernel may ask for ONE missing file of a
# set before it stops asking.
#
# This is a LOOP GUARD, and it is counted PER FILE rather than per job:
# a five-file set needs one ask per file, and a guard that counted asks
# would fail every legitimate multi-file deliverable. The live proof
# that it is needed: the Tico Coffee brew calculator job was told, 229
# times, to write a file whose NAME WAS A SENTENCE -- a name no write
# can produce -- while the three real files sat on disk, complete.
#
# v2.2.147: the constant lives in ``set_nudges`` now, because the ask
# that reaches the WORKER is published by the BUS, and the bus must be
# bounded by the SAME number as the agent -- two publishers, one cap.
_SET_NUDGE_MAX = set_nudges.MAX_SET_NUDGES

# v2.2.292: how many times the kernel may tell a worker that its
# deliverable does not hang together.
#
# The "which file is owed" ask above has a cap, and the "write it again"
# ask (the redo) has one. The THIRD ask -- "your deliverable does not
# hang together" -- had NONE, and it was the one that spun: the
# customer's LumiGreet job (8d350c8a) was told the same sentence about
# the same set every two seconds for nine hours, and the company log
# grew to 416,606 lines without the job moving.
#
# It is the same kind of thing as the other two -- an instruction to a
# worker, a turn, and the customer's money -- so it is counted the same
# way, by the same module, on the same job.
_CONSISTENCY_NUDGE_MAX = set_nudges.MAX_CONSISTENCY_NUDGES


def _same_call(a, b) -> bool:
    """Do two tool-call entries describe the same call?"""
    return a[0] == b[0] and a[1] == b[1]


def _tool_call_id(iteration: int, index: int) -> str:
    """The id of one tool call, in ONE place.

    v2.2.165. The assistant message NAMES its tool calls
    ``call_{iteration}_{index}`` and the tool result has to answer with
    the SAME id, or the provider refuses the whole history:

        invalid params, tool call result does not follow tool call (2013)

    The id used to be found with ``resp.tool_calls.index(tc)``, which
    returns the FIRST index of an EQUAL tool call. ``ToolCall`` is a
    dataclass, so two calls with the same name and the same arguments
    compare equal -- and MiniMax DOES return three IDENTICAL
    ``read_file`` calls in one response (see ``_repeat_call_detected``).
    Every one of those results was labelled ``call_{i}_0``, while the
    assistant message declared ``call_{i}_0``, ``call_{i}_1`` and
    ``call_{i}_2``. The provider then read the second result as the
    answer to the first call and refused the request.

    The index is the POSITION in the response, so it is counted, never
    searched for. One name, one answer.
    """
    return f"call_{iteration}_{index}"


def _repeat_call_detected(entries, names: set[str], times: int) -> bool:
    """True when the same call repeated across SEPARATE model iterations.

    v2.2.14. ``entries`` is a list of ``(tool_name, args_json, iteration)``.

    The distinction matters: a single model response can contain several
    tool calls, and MiniMax sometimes returns three IDENTICAL
    ``read_file`` calls in one response. That is redundancy, not a loop.
    The old guard did not carry the iteration, so it counted them as
    three repeats and ended the turn -- before the QC could send its
    verdict, so the job could never ship.

    A real loop is the same call coming back iteration after iteration
    (the CFO called read_file("meter.json") 423 times that way). Only
    that must trip the guard.
    """
    if len(entries) < times:
        return False
    window = entries[-times:]
    if window[0][0] not in names:
        return False
    for a, b in zip(window, window[1:]):
        if not _same_call(a, b):
            return False
    # Every repeat must come from its own model iteration.
    return len({e[2] for e in window}) == len(window)


def _the_json_cost(text: str) -> int:
    """What a string costs in the JSON that carries it.

    v2.2.377. The window is counted in the characters of the REQUEST, and
    the request is JSON: every newline in a file costs two characters
    there. So the room is spent in JSON characters, not in file
    characters -- otherwise a file of 9,261 characters arrives as 9,631
    and the request goes over the window it was cut for.
    """
    try:
        return max(0, len(json.dumps(text, ensure_ascii=False, default=str)) - 2)
    except Exception:  # noqa: BLE001
        return len(text)


def _the_text_that_fits(text: str, room: int) -> int:
    """The longest prefix of ``text`` that fits in ``room`` JSON characters."""
    if room <= 0:
        return 0
    if _the_json_cost(text) <= room:
        return len(text)
    lo, hi = 0, len(text)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if _the_json_cost(text[:mid]) <= room:
            lo = mid
        else:
            hi = mid - 1
    return lo


def _the_map_entry_overhead(key: str) -> int:
    """What a map entry costs in the JSON, besides its value.

    v2.2.377. ``{"a": "x"}`` -- the key, the colon, the comma and the
    braces are all room the request spends. The first entry carries the
    braces and the later ones the comma, which come to the same thing.
    """
    try:
        return len(json.dumps(str(key), ensure_ascii=False, default=str)) + 4
    except Exception:  # noqa: BLE001
        return len(str(key)) + 4


def _history_chars(history: list[dict[str, Any]]) -> int:
    """Rough size of a history list, in characters."""
    total = 0
    for h in history or []:
        try:
            total += len(json.dumps(h, ensure_ascii=False, default=str))
        except Exception:  # noqa: BLE001
            total += 500
    return total


def _tools_schema_chars(tools_schema: Any) -> int:
    """The size of the tool schema, in characters.

    v2.2.341. The schema goes on the wire WITH the messages, but it is
    not part of the message list, so a budget that only counted the
    messages would promise the provider room it does not have. The
    COO's schema alone is 2,863 characters -- about 700 tokens -- and
    on a 16k window that is room the prompt has to give up.
    """
    if not tools_schema:
        return 0
    try:
        return len(json.dumps(tools_schema, ensure_ascii=False, default=str))
    except Exception:  # noqa: BLE001
        return 0


def max_history_chars() -> int:
    """How much history the kernel is willing to carry, in characters.

    v2.2.131. Every model call re-sends the WHOLE history. That is
    required -- the provider needs the assistant messages intact so the
    reasoning chain survives -- but it means the cost of a turn grows
    with the length of the turn. A turn that makes 30 tool calls sends
    30 tool results, plus every one of them again on the next call.

    Measured on the live company: 187.5 MILLION input tokens against
    17.5 MILLION output tokens -- a ratio of 10.7 to 1. The output is
    the model's own work; the input is mostly the kernel re-sending
    what it already sent. And the wall clock follows the tokens: the
    median gap between two tool calls inside a task is 8 s, but the
    99th percentile is 550 s, because the longer the context grows, the
    slower every call after it gets.

    So the history has a CEILING. Above it, the oldest part is dropped
    and the model is told that it was dropped.
    """
    raw = os.environ.get("AGENT_MAX_HISTORY_CHARS", "").strip()
    if raw:
        try:
            return max(4000, int(raw))
        except ValueError:
            pass
    # ~24k tokens of history at roughly 2.5 chars per token. The
    # MiniMax context is 512k, so this is a small fraction of it -- the
    # point is the COST of re-sending, not the limit of the provider.
    return 60000


def _history_groups(history: list[dict[str, Any]]
                    ) -> list[tuple[int, list[dict[str, Any]]]]:
    """Split the history into the groups that must travel together.

    v2.2.163. An assistant message that ASKED for a tool call and the
    tool results that ANSWER it are ONE group. The provider's contract
    says a tool result answers an assistant message that asked for it,
    and it enforces that: a tool result whose assistant message is gone
    is refused outright, and so is an assistant message whose tool
    result is gone.

    Returns ``(start_index, messages)`` pairs, so the caller can say
    which part of the history it kept.
    """
    groups: list[tuple[int, list[dict[str, Any]]]] = []
    pending_start = 0
    pending: list[dict[str, Any]] = []
    for idx, m in enumerate(history):
        role = str(m.get("role") or "")
        if role == "tool":
            if pending:
                # This tool result answers the assistant message before it.
                pending.append(m)
                continue
            # A tool result with no assistant message before it. Keep it
            # on its own; the caller must not start the kept history
            # with it.
            groups.append((idx, [m]))
            continue
        if pending:
            groups.append((pending_start, pending))
        pending_start = idx
        pending = [m]
    if pending:
        groups.append((pending_start, pending))
    return groups


def _repair_tool_calls(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """ANSWER EVERY TOOL CALL THE MODEL DECLARED.

    v2.2.236. THE PROVIDER'S CONTRACT IS "A TOOL RESULT FOLLOWS THE TOOL
    CALL", AND THE KERNEL WAS BREAKING IT.

    The model asks for a tool with an assistant message that NAMES the
    call (``call_3_0``). The kernel runs the tool and answers with a
    tool message that carries the SAME id. That is the whole contract.

    But the kernel has several ways to end a turn, and most of them end
    it BETWEEN the assistant message and the tool result:

      * the stuck guard ("the same tool call 3x in a row") breaks the
        turn while the call is still standing;
      * the repeat guard does the same for a read the model keeps making;
      * the truncation cap breaks the turn after a cut-off answer;
      * the hand-off in the middle of the tool loop breaks it with the
        remaining calls of that answer unrun;
      * the tool cap ends the turn the same way;
      * a model call that raises returns out of the loop entirely.

    Every one of those leaves an assistant message that DECLARED a call
    and NO ANSWER to it. The provider reads the WHOLE history, sees the
    call with no result, and refuses the request:

        invalid params, tool call result does not follow tool call (2013)

    Live proof: the customer's Neuragreet job (13f6a6c9). The Programmer
    made 1,718 calls, wrote nothing, and the job sat in ``qc_review``
    for fifteen hours. Sixty-eight refused requests, every one of them
    this error, and all of them from the SAME dangling assistant
    message: the history had been compacted down to a marker and one
    unanswered call, so every model call after that was dead on arrival.

    So the answer is NOT "do not end the turn" -- the guards are right and
    they stay. The answer is that an unanswered call is ANSWERED, with
    the truth: the kernel did not run it. The model is told, the
    protocol holds, and the turn can carry on.

    The answer goes IMMEDIATELY after the assistant message that asked
    for it, in the order the calls were declared, because that is where
    the provider looks for it. A tool result that answers no call is
    dropped: the provider refuses an orphan just as firmly.
    """
    if not messages:
        return messages
    answers: dict[str, dict[str, Any]] = {}
    for m in messages:
        if str(m.get("role") or "") == "tool":
            tid = str(m.get("tool_call_id") or "")
            if tid and tid not in answers:
                answers[tid] = m
    out: list[dict[str, Any]] = []
    for m in messages:
        role = str(m.get("role") or "")
        if role == "tool":
            # Emitted by the assistant message that asked for it.
            continue
        out.append(m)
        if role != "assistant":
            continue
        calls = m.get("tool_calls") or []
        if not calls:
            continue
        for c in calls:
            tid = str((c or {}).get("id") or "")
            if not tid:
                continue
            answer = answers.get(tid)
            if answer is not None:
                out.append(answer)
            else:
                out.append({
                    "role": "tool",
                    "tool_call_id": tid,
                    "content": json.dumps({
                        "error": ("this call was not executed: the turn "
                                  "ended before the kernel ran it"),
                        "not_executed": True,
                    }, ensure_ascii=False)[:8000],
                })
    return out


def _compact_history(history: list[dict[str, Any]],
                     max_chars: int | None = None) -> list[dict[str, Any]]:
    """Drop the OLDEST history so the context stays affordable.

    v2.2.131. The design said the history is "compacted at ~50-60%
    context fill (see _compact)" -- and ``_compact`` was never written.
    The history therefore grew without bound, and every model call
    paid for all of it.

    The rules of a safe compaction:

    1. Drop from the FRONT. The newest messages are the ones the model
       is working on; the oldest are the ones it has already used.
    2. Never start the kept history with a ``tool`` message. A tool
       result without the assistant message that asked for it is a
       protocol error, and the provider rejects it.
    3. Keep the groups intact: an assistant message and the tool
       results that answer it travel together.
    4. Say what happened. A model that finds its context has changed
       needs to know that something was dropped, or it treats the gap
       as the conversation never happening.
    """
    # v2.2.236: EVERY DECLARED TOOL CALL GETS AN ANSWER, BEFORE THE SIZE
    # IS EVEN LOOKED AT. See ``_repair_tool_calls``: an unanswered call is
    # a PROTOCOL break, and the provider refuses the whole request.
    history = _repair_tool_calls(history)
    if not history:
        return history
    limit = max_history_chars() if max_chars is None else max_chars
    if _history_chars(history) <= limit:
        return history

    # v2.2.341. THE ROLE PROMPT IS NOT CONTEXT.
    #
    # The compaction drops from the FRONT, and the system message IS the
    # front: it is the role prompt -- what this agent IS. The compaction
    # was measured dropping it: a context over the ceiling kept only a
    # "context compacted" marker and the last message, and the model was
    # left with no role at all.
    #
    # That was survivable on the cloud provider, where the ceiling is
    # 60,000 characters and the context rarely reaches it. It is NOT
    # survivable on a small local server, where the ceiling is reached
    # on the very first long turn -- and there the model would be told
    # to be the COO by a user message that says "context compacted".
    #
    # So the system message is taken OUT of the compaction: it is the
    # one message that is never dropped, and it comes back out in front
    # of whatever survives.
    head: list[dict[str, Any]] = []
    body = history
    if str(history[0].get("role") or "") == "system":
        head = [history[0]]
        body = history[1:]
    body_limit = max(0, limit - _history_chars(head))

    # v2.2.163. Rule 3 above ("keep the groups intact") was in the
    # DOCSTRING for a long time and not in the CODE. The code walked the
    # history message by message, so it could keep a tool result and
    # drop the assistant message that asked for it.
    #
    # That is not a cheaper context -- it is a BROKEN one, and the
    # provider refuses it:
    #
    #   invalid params, tool result's tool id(call_0_0) not found (2013)
    #
    # Live proof: the user's Neuragreet job (7104eb60), on the deployed
    # v2.2.161 build. The COO wrote a plan of 42,583 characters -- it had
    # repeated the whole brief into every piece -- and the kernel
    # refused the plan ("subtasks[3] requires 'assigned_to'"). That
    # refusal was a tool result. The context was over the ceiling, the
    # compaction kept only the LAST message -- the tool result -- and
    # the assistant message that had declared `call_0_0` was dropped.
    # The next model call sent a tool result nobody had asked for, and
    # the provider refused the request five times. The COO's turn died,
    # the four-consecutive-errors guard fired, the job auto-failed, and
    # it has sat in `coo_assigned` with no pieces ever since.
    #
    # So the compaction now works in GROUPS: an assistant message and
    # the tool results that answer it travel together, and a group is
    # never split.
    groups = _history_groups(body)

    keep_from: int | None = None
    for gi, (start, group) in enumerate(groups):
        suffix = [m for _, g in groups[gi:] for m in g]
        if suffix and str(suffix[0].get("role") or "") == "tool":
            # An orphaned tool result: skip past it.
            continue
        if _history_chars(suffix) <= body_limit:
            keep_from = start
            break
    if keep_from is None:
        # Even the last GROUP is too big. Keep it WHOLE and overshoot the
        # ceiling.
        #
        # The ceiling is a COST target, not a protocol limit: MiniMax's
        # context is 512k tokens, so an overshoot of a few tens of
        # kilobytes is affordable, while a split group is not affordable
        # at ANY price -- it ends the turn. The old code kept the last
        # MESSAGE, which is how a tool result ended up on its own.
        keep_from = groups[-1][0] if groups else len(body)

    dropped = body[:keep_from]
    kept = body[keep_from:]
    if not dropped:
        return head + kept
    marker = {
        "role": "user",
        "content": (
            f"[context compacted: {len(dropped)} earlier message(s) of this "
            "task were removed to keep the context affordable. The "
            "task-scoped replay below still carries what the other agents "
            "said. The deliverable, the brief and the current assignment "
            "are unchanged.]"
        ),
    }
    return head + [marker] + kept


def _refusal_action_key(tc: Any, out: Any) -> str:
    """The key of the action a tool result REFUSED. "" when it did not.

    v2.2.105. A refusal is the kernel saying "I am not doing that": the
    result carries a refusal marker (``refused``) or says the file was
    already written (``already_written``). A plain failure is not a
    refusal -- a failure says "that did not work", and the
    4-consecutive-errors tripwire already covers a model that keeps
    failing the same way.

    The action is the tool plus the PATH. A ``write_file`` to the same
    path twice is the same action; a ``write_file`` to a DIFFERENT path
    is a different action, because it is the work the kernel asked for.
    """
    if not isinstance(out, dict):
        return ""
    if not out.get("refused") and not out.get("already_written"):
        return ""
    args = getattr(tc, "arguments", None) or {}
    name = str(getattr(tc, "name", "") or "")
    path = str(args.get("path") or "")
    if path:
        return f"{name} {path}"
    # A tool with no path argument is keyed by its arguments, so two
    # DIFFERENT calls to it are not mistaken for one action.
    try:
        blob = json.dumps(args, sort_keys=True)[:200]
    except Exception:  # noqa: BLE001
        blob = ""
    return f"{name} {blob}".strip()


def _read_is_inline_draft(entries, inline_paths: set[str]) -> bool:
    """Is the repeated read of a file the kernel already put inline?

    v2.2.30. The kernel hands a revising worker the previous draft in
    the assignment (``previous_draft`` / ``previous_draft_path``). A
    read of that exact file is provably pointless: the content is
    already in the agent's context.

    Such a read must NOT end the turn -- that is what stranded the
    Tico logo revision (the Designer read the draft three times, the
    turn ended, nothing was written, and the job could neither finish
    nor fail). A read of anything else still ends the turn, because
    that is what stopped the CFO from calling read_file("meter.json")
    423 times.
    """
    if not inline_paths:
        return False
    if not entries:
        return False
    name, args_json = entries[-1][0], entries[-1][1]
    if name != "read_file":
        return False
    try:
        args = json.loads(args_json) if isinstance(args_json, str) else {}
    except Exception:  # noqa: BLE001
        return False
    path = str(args.get("path") or "").strip()
    if not path:
        return False
    base = path.replace("\\", "/").split("/")[-1]
    for inline in inline_paths:
        inl = str(inline).replace("\\", "/")
        if path == inl or inl.split("/")[-1] == base:
            return True
    return False

# v2.2.2: per-role budgets live in .budgets so that agent.py (enforcement)
# and tools.py (request_budget_extension) share one table. Previously the
# table was duplicated here, and tools.py referenced _role_budget without
# it being in scope -> NameError on every extension request.
from .budgets import (  # noqa: E402
    AUTO_EXTEND as BUDGET_AUTO_EXTEND,
    HARD_CAP as BUDGET_HARD_CAP,
    MAX_EVENT_CHARS,
    MAX_REVIEW_EVENT_CHARS,
    add_task_extra,
    effective_cap,
    job_render_cap_reached,
    max_job_takeovers,
    role_budget,
    role_max_iterations,
    task_extra,
    turn_model_budget,
)


def _is_connection_error(e: Exception) -> bool:
    """True when the failure was the NETWORK, not the request.

    v2.2.42. The OpenAI SDK raises APIConnectionError for a DNS
    failure, a refused connection, a dropped socket and a timeout.
    Every one of them is worth retrying, and the kernel used to give
    up on the first one -- so a DNS blip in the container silently
    killed a turn, and with it the job.

    Classify by TYPE, walking the MRO, so a wrapped or subclassed
    connection error is still recognised.

    v2.2.141. The rule itself now lives in the model client, beside
    the rest of the provider-error classification, so there is ONE
    answer to "what does this error mean" and the agent loop and the
    model client cannot disagree. This stays as the name the rest of
    the kernel (and its tests) already use.
    """
    return is_connection_failure(e)


async def _sleep_against_budget(seconds: float, turn_budget: float,
                                spent: float) -> float:
    """Sleep for a retry backoff, but never past the turn's model budget.

    v2.2.33. The backoff between retries is part of the time the turn
    spends waiting on the model, so it is charged to the same budget.
    Returns the time actually spent.
    """
    """Sleep for a retry backoff, but never past the turn's model budget.

    v2.2.33. The backoff between retries is part of the time the turn
    spends waiting on the model, so it is charged to the same budget.
    Returns the time actually spent.
    """
    left = max(0.0, turn_budget - spent)
    nap = max(0.0, min(float(seconds), left))
    if nap <= 0:
        return 0.0
    started = time.monotonic()
    await asyncio.sleep(nap)
    return time.monotonic() - started


def _crutch_scoped(fn):
    """Charge every kernel intervention inside a turn to that turn's job.

    v2.2.35. The kernel counts every time it has to cover for the model.
    Those counts are only useful per JOB: a job that needed 40
    interventions is a different job from one that needed 2, and only the
    first one should be looked at.

    The scope is a ContextVar, so two agents running concurrently never
    charge each other's interventions to the wrong job.
    """
    import functools

    @functools.wraps(fn)
    async def wrapper(self, *args, **kwargs):
        bus = getattr(self, "bus", None)
        scope = getattr(bus, "crutch_scope", None)
        if scope is None:
            return await fn(self, *args, **kwargs)
        task_id = getattr(self, "current_task_id", None)
        if not task_id:
            for arg in args:
                candidate = getattr(arg, "task_id", None)
                if candidate:
                    task_id = str(candidate)
                    break
                body = getattr(arg, "body", None)
                if isinstance(body, dict) and body.get("task_id"):
                    task_id = str(body["task_id"])
                    break
        with scope(task_id):
            return await fn(self, *args, **kwargs)

    return wrapper


def resolve_turn_scope(current_task_id: str | None,
                       current_subtask_id: str | None,
                       event: Any) -> tuple[str | None, str | None, bool]:
    """Decide which task and which subtask this turn belongs to.

    Returns ``(task_id, subtask_id, switched)``.

    The task rule is old and correct: adopt the event's task, and switch
    when it differs from the one being worked on.

    The subtask rule is v2.2.44, and it exists because of a live
    corruption. One agent instance serves every task in the company, so
    the Copywriter that just finished the FlowSync brief is the same
    Copywriter that picks up the Bolt brief. The subtask id travelled in
    the event body, and the old code kept the PREVIOUS value whenever
    the new event carried none::

        self.current_subtask_id = event.body.get("subtask_id") or self.current_subtask_id

    So the Bolt turn was still pinned to the FlowSync subtask, and the
    deliverable contract rewrote the Bolt worker's path into the already
    shipped FlowSync landing page. The kernel said so itself and did it
    anyway::

        "You asked for jobs/<bolt>/bolt-brand-voice.md, but this
         subtask's deliverable must be jobs/<flowsync>/flowsync-
         landing-page.md. It was written there."

    A stale subtask id is a cross-job pointer, and the contract must
    never follow one. So:

    * an event that names a subtask wins;
    * an event for a DIFFERENT task drops the previous subtask;
    * an event for the SAME task keeps it -- a wake-up barrier carries
      no subtask id, and that turn is still the same subtask.
    """
    body = getattr(event, "body", None)
    event_task = getattr(event, "task_id", "") or (
        body.get("task_id") if isinstance(body, dict) else None)

    task_id = current_task_id
    switched = False
    if not task_id:
        if event_task:
            task_id = event_task
            switched = True
    elif event_task and event_task != task_id:
        task_id = event_task
        switched = True

    event_sub = body.get("subtask_id") if isinstance(body, dict) else None
    if event_sub:
        subtask_id: str | None = event_sub
    elif switched:
        subtask_id = None
    else:
        subtask_id = current_subtask_id
    return task_id, subtask_id, switched


@dataclass
class AgentConfig:
    role: str
    company_id: str
    system_prompt: str
    inbox: asyncio.Queue[Message]
    outbox_targets: list[str] = field(default_factory=list)   # other agents it talks to
    preferred_model: str = "minimax-MiniMax-M3"
    # v2.0 Bot config: model chain (ordered list of {model_id, prefer,
    # max_thinking_tokens}) and thinking_mode_override ("auto"|"always"|"off").
    # The kernel tries preferred_model first, then iterates model_chain on
    # transient/hard failures. ``thinking_mode_override`` is honored per-entry
    # via the entry's ``prefer`` field.
    model_chain: list[dict[str, Any]] = field(default_factory=list)
    thinking_mode_override: str = "auto"
    capabilities: dict[str, list[str]] = field(default_factory=dict)
    max_iterations: int | None = None  # max think-act-respond cycles per wakeup.
    # None means "use the per-role table" (budgets.role_max_iterations):
    # orchestrators 80, workers 60, overridable with AGENT_MAX_IT_<ROLE>.
    # Set it to an int to pin the cap for this agent (offline tests do
    # this to keep a turn short). v2.2.4: this field used to be ignored
    # entirely — the loop always used the role table.
    # v2.2.209. The cap is 50, not 30.
    #
    # The comment below already said the range: "30-50 is the
    # recommended range for production agent loops with a 1M-context
    # MoE model ... real multi-step jobs can need 30+ tool calls when
    # the model has to read brief -> decompose -> dispatch -> collect ->
    # write -> ship."
    #
    # Live proof: the LumiGreet job (8205de8f), 2026-10-27. The
    # Engineer hit the 30-call cap and the turn was forcibly ended --
    # with five of the six deliverable files already on disk and
    # ``app.js`` written as two parts waiting to be joined. The piece
    # was left running and the job could not ship.
    #
    # Thirty is the BOTTOM of the recommended range and it was not
    # enough for a six-file build. Fifty is inside it, and the loop
    # risk is still bounded by the repeat guard: three identical calls
    # in a row end the turn.
    max_tool_calls_per_turn: int = 50  # hard cap on tool calls per turn.
    # Stops the model from looping on create_subtask / send_message
    # when the tool is idempotent but the model keeps trying. After
    # this many tool calls, the turn is forcibly ended.
    # 30 is per the vendor guidance (Vision Agents defaults to 3; 30-50
    # is the recommended range for production agent loops with a 1M-
    # context MoE model). The previous 32 was OK for small flows; real
    # multi-step jobs can need 30+ tool calls when the model has to
    # read brief → decompose → dispatch → collect → write → ship.
    #
    # v2.2.4: the live cap was 12, which was NOT enough for a real
    # orchestrator turn and was the reason the CFO hit "tool cap hit
    # (12)" before it could send its quote. The comment above already
    # said 30-50 is the recommended range; the default now matches it.
    # Loop risk is bounded by the repeat guard: 3 identical read calls
    # in a row end the turn.
    tick_seconds: float = 0.5  # how often the loop checks for new events


def _declared_names(tasks: Any, task_id: str) -> list[str]:
    """The file names the job's contract declares."""
    try:
        task = tasks.get(task_id)
    except Exception:  # noqa: BLE001
        return []
    spec = getattr(task, "spec", None)
    if not isinstance(spec, dict):
        return []
    declared = ((spec.get("deliverable_spec") or {}).get("required_files")
                or [])
    out: list[str] = []
    for raw in declared:
        name = str(raw or "").strip()
        if name and name not in out:
            out.append(name)
    return out


def _file_the_piece_names(tasks: Any, task_id: str, title: str,
                          fallback: str) -> str:
    """The declared file this piece is ABOUT.

    v2.2.195. A PIECE IS PLANNED FOR THE FILE IT NAMES.

    The plan's output path is the plan's GUESS. The piece's own name
    says what the piece is: "index.html + app.js", "Fix app.js <->
    index.html cross-file contract mismatches", "manifest.webmanifest +
    sw.js", "Write README.md ...". So the file a piece is planned for is
    the declared file its TITLE names FIRST -- the file the COO put in
    the name when it named the piece.

    Live proof -- the Neuragreet web-app job (13f6a6c9), deployed
    2026-10-27: the live job had three pieces with the output path
    "jobs/<task>/index.html" and titles that name three different
    files. Two of them carried a reviewer's notes about a different
    file, so a worker would have written the script over the page.
    """
    best_at = -1
    best_name = ""
    for name in _declared_names(tasks, task_id):
        at = title.find(name)
        if at < 0:
            continue
        if best_at < 0 or at < best_at:
            best_at = at
            best_name = name
    if not best_name:
        return fallback
    return "jobs/%s/%s" % (task_id, best_name)


def _role_for_an_owed_file(name: str, last_role: str) -> str:
    """WHO builds an owed file.

    v2.2.232. A PLAN IS THE CREW'S WORK DIVIDED UP.

    Live proof -- the LumiGreet job (69d124c5), re-briefed on
    2026-10-28: the brief declares TWENTY-EIGHT files -- the whole
    product -- and the rescue plan handed every one of them to the
    Programmer, because that is the role the file was last written by
    (or the fallback). One role, twenty-eight pieces, a pool of two: the
    job would crawl.

    So the file says who does it: the documentation goes to the Writer,
    the code and the configuration go to the Programmer. The role that
    last wrote the file still wins when it is a real role -- the
    customer knows who did that work.
    """
    role = str(last_role or "").strip()
    if role and role not in ("Programmer", "Writer", "Designer", "Engineer",
                              "Integrator", "Copywriter", "Researcher"):
        role = ""
    text = str(name or "").lower()
    if not role:
        if (text.endswith(".md") or text.endswith(".markdown")
                or text.startswith("docs/") or text.startswith("prompts/")):
            role = "Writer"
        else:
            role = "Programmer"
    return role


#: The suffixes of the files whose bytes are NOT text. ``write_file``
#: writes text, so a brief that says "write it with write_file" is a lie
#: for one of these -- and a worker that believes it produces a file with
#: the right NAME and the wrong bytes.
#:
#: v2.2.330. The list MOVED to ``drafts`` and this is an import, not a
#: second copy: "which files are binary" is ONE fact, and the agent
#: module and the content-check module both need it.


def _is_a_binary_file(name: str) -> bool:
    """True when the file's bytes are NOT text.

    v2.2.318. ``write_file`` writes UTF-8 text, so it cannot produce a
    PNG, a font or an archive: the bytes it would write are not the
    bytes the file claims to hold. A file with the right NAME and the
    wrong bytes is worse than a missing file, because the package check
    cannot see it -- the file IS there.
    """
    text = str(name or "").lower()
    return is_binary_path(text)


def _is_a_lockfile(name: str) -> bool:
    """True when the file is one of npm's lockfiles.

    v2.2.318. ONE reader: ``npmlock.is_a_lockfile``. The kernel asks
    "is this a lockfile" in three places -- the guidance, the owed-file
    brief and the write gate -- and they must not drift, so they all ask
    the same module.
    """
    from . import npmlock
    return npmlock.is_a_lockfile(name)


def _script_relative_path(path: str) -> str:
    """The path a SCRIPT uses for a file -- relative to the job folder.

    v2.2.321. A script runs with the JOB FOLDER as its working directory,
    so the path inside it is the job-relative one. The canonical path the
    kernel names everywhere else ("jobs/<id>/<rel>") is a path from the
    COMPANY root, and a script that uses it writes the file into a nested
    folder named "jobs".

    Live proof -- the customer's LumiGreet job (44c4247c), measured on the
    deployed v2.2.320 build, 2026-11-22. The owed-file brief said "write the
    real bytes to that exact path", and "that exact path" was
    ``jobs/44c4247c-.../frontend/public/icons/icon-512.png``. The Programmer
    put that string in its script, and the script ran with the job folder as
    its CWD -- so the icon landed at::

        <job folder>/jobs/44c4247c-.../frontend/public/icons/icon-512.png

    A path that names the job folder twice. The customer got a package whose
    icon was inside a nested ``jobs/`` tree, and the declared file was not
    there at all.
    """
    text = str(path or "").replace("\\", "/").strip()
    parts = text.split("/")
    if len(parts) >= 3 and parts[0] == "jobs" and parts[1]:
        return "/".join(parts[2:])
    return text


def _how_to_write_the_file(rel: str) -> str:
    """The one sentence that says HOW to write this file.

    v2.2.318. ``write_file`` writes TEXT. For a binary deliverable it
    cannot produce the file at all, so a sentence that says "write it with
    write_file" sends the worker to a tool that cannot do the job -- and
    the file it produces has the right NAME and the wrong bytes, which
    is worse than a missing file because nothing can see it.

    So the sentence names the tool that CAN write it: ``run_python``,
    which runs in the job's own folder.

    v2.2.318. And for a LOCKFILE there is a third answer, because a
    lockfile's content is not authored at all: it is the resolver's
    output. The QC's own verdict on the customer's lockfile said it
    lists only the direct deps, with no transitive closure and no
    integrity hashes, so ``npm ci`` aborts -- and the full closure of
    this project's dependencies is 382 packages and 184 893 bytes of
    real integrity hashes. No model types that, and a model that tries
    produces a lockfile that does not install.
    """
    target = str(rel or "")
    if _is_a_binary_file(target):
        return (
            " Write the file NOW: write the real BYTES with run_python -- it "
            "runs in this job's own folder -- and INSIDE THE SCRIPT the path "
            f"is {_script_relative_path(target)}, RELATIVE TO THAT FOLDER. "
            "The jobs/... path would put the file in a nested folder named "
            "jobs, and the customer would not receive it. write_file writes "
            f"TEXT and cannot produce a {target.rsplit('.', 1)[-1]} file."
        )
    if _is_a_lockfile(target):
        return (
            f" Write the file NOW: call npm_lockfile(path=\"{target}\") -- "
            "it runs the REAL npm over this job's own package.json and "
            "writes the lockfile npm produces (the whole transitive "
            "closure, with the registry's integrity hashes). You cannot "
            "type this file: a hand-written lockfile does not install."
        )
    # v2.2.325. THE TEXT FILE IS WRITTEN IN PARTS WHEN IT IS LONGER THAN
    # ONE MESSAGE.
    #
    # This sentence used to say "in ONE call", and it is the sentence the
    # worker reads at the moment the kernel refuses its read -- the one
    # moment the worker has to decide what to do. A 96 KB file does not
    # fit in one call: the worker wrote it, the provider cut the answer
    # off, the kernel refused the cut-off write, the worker tried again,
    # and the piece died. So this sentence now says what the tool can
    # actually do, and it is the ONE builder (paths.write_it_in_parts),
    # so it cannot disagree with the redo notes or the briefs.
    return (
        f" Write the file NOW: write_file(path=\"{target}\", "
        f"content=...) with the finished file."
        + job_paths.write_it_in_parts(target)
    )


def _binary_file_note(name: str) -> str:
    """How to write a file whose bytes are not text.

    v2.2.318. The owed-file brief tells the worker to write the file with
    ``write_file``. That is true for a source file and FALSE for a PNG:
    ``write_file`` writes text, so a worker that follows the brief
    produces a file named ``icon-192.png`` whose bytes are not a PNG, and
    the package check -- which asks whether the file is THERE -- passes a
    broken image to the customer.

    So the brief says what is true for a binary file: ``run_python``
    runs in the job's own folder, and the real bytes are written with it.
    """
    text = str(name or "").lower()
    if not text.endswith(BINARY_FILE_SUFFIXES):
        return ""
    return (
        " This file is BINARY: write_file writes text, so it cannot produce"
        " this file. Use run_python -- it runs in this job's own folder --"
        " to write the real bytes, and make them the real thing the file"
        " claims to be (a real PNG, a real font, a real archive). A file with"
        " the right NAME and the wrong bytes is a broken deliverable."
        f" INSIDE THE SCRIPT the path is {name}, RELATIVE TO THIS JOB'S OWN"
        " FOLDER, because that is where run_python runs. Do NOT use the"
        " jobs/... path the brief names: that would put the file in a nested"
        " folder named jobs, and the customer would not receive it."
    )


def _lockfile_note(name: str) -> str:
    """How to write a file whose content is the RESOLVER'S OUTPUT.

    v2.2.318. A lockfile is not authored: it is what npm writes when it
    resolves a dependency tree. The owed-file brief used to tell the
    worker to write it with ``write_file``, and that instruction is a
    dead end -- the content is 382 packages of transitive closure with
    the registry's own integrity hashes, so the worker's best effort is
    a lockfile that ``npm ci`` refuses.

    So the brief names the resolver: one call, and the file npm itself
    produces lands on disk.
    """
    if not _is_a_lockfile(name):
        return ""
    return (
        " This file is a LOCKFILE: its content is not yours to write -- it"
        " is the npm resolver's output (the whole transitive closure of"
        " package.json, with the registry's integrity hashes). Call"
        " npm_lockfile(path=...) with the exact path and the real"
        " lockfile is written there. A hand-written lockfile does not"
        " install, and the QC will reject it."
    )


def _owed_file_plan_items(tasks: Any, task_id: str,
                          company_id: str = "") -> list[dict[str, Any]]:
    """The plan items for the DECLARED files that no piece owns.

    v2.2.225. THE JOB OWES FILES NOBODY IS WORKING ON.

    The rescue plan replaces the pieces that FAILED. A declared file whose
    every piece was SUPERSEDED is owed too, and nothing in the rescue
    covered it.

    Live proof -- the LumiGreet job (69d124c5), measured on the v2.2.223
    build: ``app.js`` had seventeen pieces over the job's life and every
    one of them was superseded, so the rescue plan never named it, the
    file was never written, and the customer's set was missing a file
    with nobody on the hook for it.

    Each item carries ``spec.revision_of`` -- the piece it replaces -- so
    the plan lock knows it is a REVISION and not a duplicate of the plan
    that is already locked. Without it the rescue produced a plan the
    lock refused, which is what the kernel's own first rescue did
    (v2.2.176).

    v2.2.318. THE OWED SET IS CLOSED UNDER THE DELIVERABLE'S OWN
    REFERENCES. The declared files are what the customer named; the
    assets the job's own manifests name are files the job owes as well,
    and without them there is no plan item and no piece -- so the icon a
    web manifest points at was owed by nobody and could not be written
    even if somebody had tried.
    """
    try:
        from . import brief as brief_contract
        from .paths import job_rel_path, owed_declared_files
        parent = tasks.get(str(task_id or "")) if tasks is not None else None
        contract = brief_contract.contract_for(
            getattr(parent, "spec", None) or {})
        declared = list(contract.get("required_files") or [])
    except Exception:  # noqa: BLE001
        log.exception("could not read the declared files of %s",
                      str(task_id or "")[:8])
        return []
    # v2.2.320: the files the job's own manifests name and the config files
    # its own files point at -- ONE reader, so the plan and the write gate
    # cannot disagree about what the job owes.
    try:
        from .paths import closure_owed_files
        declared += closure_owed_files(company_id, str(task_id or ""),
                                       declared)
    except Exception:  # noqa: BLE001
        log.exception("could not read the closure of %s",
                      str(task_id or "")[:8])
    if not declared:
        return []
    try:
        # v2.2.322. The company id: a declared file whose bytes on disk are
        # not a whole file is still owed, and the reader has to be able to
        # LOOK at the bytes to say so.
        owed = owed_declared_files(tasks, task_id, declared, company_id)
    except Exception:  # noqa: BLE001
        log.exception("could not read the owed files of %s",
                      str(task_id or "")[:8])
        return []
    items: list[dict[str, Any]] = []
    for entry in owed:
        name = str(entry.get("file") or "").strip()
        if not name:
            continue
        role = _role_for_an_owed_file(name, str(entry.get("role") or ""))
        path = job_rel_path(task_id, name)
        # v2.2.379. THE RESCUE PIECE CARRIES THE CONTRACT OF THE FILE IT
        # REBUILDS.
        #
        # The rescue used to carry the PLACEHOLDER ("<file> produced") and
        # a brief that says "build it to the job's own requirements" --
        # and gave the worker NONE of them. So the worker built the file
        # blind.
        #
        # Live proof -- the operator's own Northwind Labs job (0e411279),
        # round 4, 2026-12-01: the job's server file was owned by a piece
        # whose requirements were the contract ("Exposes
        # /api/quote/{symbol} returning {...}"). Every rescue after it
        # carried the placeholder, so the worker that rebuilt the file
        # wrote a server with no /api/quote/{symbol} at all -- and the
        # reviewer passed it, because the reviewer judges its own piece.
        # The customer's package answers 404 for the quote route.
        #
        # So the contract is recovered -- ONE reader, through the chain of
        # revision_of -- and it goes into the piece's requirements AND
        # into its brief, because a brief that names a contract and does
        # not show it names nothing.
        contract = job_paths.the_contract_of_a_file(tasks, task_id, name)
        contract_text = ""
        if contract:
            contract_text = (
                "\n\nWHAT THIS FILE IS -- the contract it has to meet (the "
                "job's own requirements for this file):\n\n"
                + "\n".join("- " + str(c) for c in contract) + "\n")
        ispec: dict[str, Any] = {
            "output_path": path,
            # v2.2.227. The marker that says this piece is NEW WORK, so
            # the rescue that carries it refreshes the job's rescue
            # budget instead of spending it on the same work twice.
            "owed_by_job": True,
            "requirements": list(contract) if contract
            else [f"{name} produced"],
            # v2.2.245. THE BRIEF NAMES THE PATH.
            #
            # The brief said "write it into the job folder" and never said
            # where the job folder IS, so the worker had to guess -- and it
            # guessed the short job id ("jobs/8d350c8a/..."), which the
            # kernel refuses as another job's folder. The live log has
            # 684 such refusals, and a worker that cannot address a file
            # cannot write one.
            "brief": (
                f"Write {name} to {path}. The job declared this file and no "
                f"piece of the job owns it any more, so it is OWED and it "
                f"is yours. Build it to the job's own requirements -- the "
                f"brief, the acceptance rules and the other files of the "
                f"set -- and write it to that exact path with write_file. "
                + contract_text
                # v2.2.334. THE BRIEF MUST SAY WHAT THE FILE IS.
                #
                # The old sentence was "The file may not exist yet: that
                # is why you are writing it, so do not read it first" --
                # true for a file that is not there and FALSE for a file
                # that was cut off in the middle of an expression. A
                # worker that is told the file does not exist has no way
                # to know it is holding a fragment, so it goes looking for
                # what to fix and never writes.
                #
                # Live proof -- the customer's LumiGreet job (44c4247c),
                # measured on the deployed v2.2.333 build:
                # ``tests/e2e/flows.spec.ts`` was 35,672 bytes with 8
                # unclosed brackets and 51 pieces claimed it. Not one of
                # them wrote it, and this brief is what all 51 read.
                + job_paths.owed_file_state_sentence(
                    company_id, str(task_id or ""), name, path)
                + " A file that is missing is a deliverable that failed."
                + job_paths.write_it_in_parts(path)
                + _binary_file_note(name) + _lockfile_note(name)
            ),
        }
        if entry.get("subtask_id"):
            ispec["revision_of"] = str(entry.get("subtask_id"))
        items.append({
            "title": f"{name} -- owed by the job (no owner)",
            "assigned_to": role,
            "final": False,
            "output_path": path,
            "spec": ispec,
        })
    return items


def _task_spec_dict(t: Any) -> dict[str, Any]:
    """The job's spec, as a dict -- and never a crash.

    v2.2.238. THE TAKEOVER MUST NOT CRASH ON A JOB THAT IS NOT IN THE
    STORE.

    The force-progress takeover reads the job's spec to find the brief it
    has to plan against. The old line read ``t.spec`` in its ELSE branch,
    so a ``t`` of None -- a job the store does not have -- raised
    AttributeError and killed the very turn that exists to take the job
    over. The takeover is the LAST thing standing between a stuck job and
    a customer waiting for it, and it crashed on the way in.

    Live proof -- the Neuragreet web-app job (13f6a6c9), measured on the
    v2.2.237 build: "agent Copywriter loop error ... AttributeError:
    'NoneType' object has no attribute 'spec'".
    """
    if t is None:
        return {"brief": ""}
    spec = getattr(t, "spec", None)
    if isinstance(spec, dict):
        return spec
    return {"brief": str(spec or "")}


def _hash_reader_for(company_id: str, task_id: str) -> Any:
    """The reader that answers "are these the same bytes?" for a job.

    v2.2.237. ``tools`` is imported lazily inside, because ``tools``
    imports ``bus`` and ``bus`` imports this module.
    """
    cid = str(company_id or "")
    tid = str(task_id or "")

    def _reader(rel_path: str) -> str:
        if not cid or not rel_path:
            return ""
        try:
            from .tools import _file_content_hash
            return _file_content_hash(cid, tid, str(rel_path))
        except Exception:  # noqa: BLE001
            return ""

    return _reader


def _the_path_is_a_folder(company_id: str, task_id: str, path: str) -> bool:
    """True when a piece's path names a FOLDER, not a file.

    v2.2.323. A FILE WITH NO EXTENSION IS STILL A FILE.

    The old test was "the last segment of the path has no dot in it",
    which was a PROXY for "this is a folder". It caught the job folder --
    and it caught ``Dockerfile`` and ``infra/Caddyfile``, two of the thirty
    files the customer's brief names. Every replacement plan dropped those
    two pieces, so a defect in either file could never be fixed: the plan
    could not plan for it, and the file stayed owed for ever.

    Live proof -- the customer's LumiGreet job (44c4247c), measured on the
    deployed v2.2.322 build, 2026-11-22::

        the replacement plan drops the piece infra/Caddyfile -- owed by the
        job (no owner): it owns jobs/44c4247c-.../infra/Caddyfile, which no
        worker can write

        the replacement plan drops the piece Dockerfile -- owed by the job
        (no owner): it owns jobs/44c4247c-.../Dockerfile, which no worker
        can write

    So the rule is now the TRUTH: a path is a folder when it ends with a
    separator, when it IS the job folder, or when it names a directory
    that is on disk. Everything else is a file, whatever it is called.
    """
    # v2.2.350. ONE READER. The rule is ``paths.piece_owns_a_folder``,
    # and the bus asks the same one, so the two doors cannot disagree
    # about which pieces own a folder.
    return job_paths.piece_owns_a_folder(
        {"output_path": str(path or "")}, "", company_id, task_id)


def _replacement_rescue_plan(tasks: Any, task_id: str,
                             company_id: str = "") -> list[dict[str, Any]]:
    """The rescue plan that REPLACES a job's failed pieces.

    v2.2.176. ONE place that builds it, so the rescue and its test cannot
    disagree.

    WHY THIS EXISTS

    The kernel's rescue for a job whose planning did not go through used
    to submit ONE piece: the role the brief names, writing the file the
    brief declares. That is right for a job whose pieces were never
    created, and WRONG for a job whose pieces FAILED: the work is the
    files the failed pieces own, and the reviewer has already said what
    is wrong with each of them.

    Live proof -- the Neuragreet web-app job (13f6a6c9), deployed
    2026-10-27. Three pieces failed (the stylesheet, the script and the
    packaging), the COO could not plan a revision (it spent thirty tool
    calls and hit the cap), and the kernel's rescue submitted a one-piece
    plan for the brief's first file. The plan lock refused it -- a
    one-piece default plan is not a revision -- so the rescue produced
    nothing at all and still spent the job's rescue budget.

    So the rescue submits the plan the kernel ALREADY knows how to build:
    the failed piece's role, its own FILE and the notes that killed it
    (``failed_piece_replacements``, the ONE reader). Every piece carries
    ``spec.revision_of``, so the plan is a revision, the plan lock
    accepts it, and the failed pieces are superseded.
    """
    try:
        from .paths import (failed_piece_replacements,
                            job_relative_name,
                            live_piece_files,
                            replacement_plan_payload)
        replacements = failed_piece_replacements(
            tasks, task_id, hash_reader=_hash_reader_for(company_id, task_id),
            company_id=company_id)
    except Exception:  # noqa: BLE001
        log.exception("could not read the failed pieces of %s",
                      str(task_id or "")[:8])
        return []
    # v2.2.225. THE FILES NO PIECE OWNS GO IN THE PLAN TOO -- EVEN WHEN
    # NOTHING FAILED.
    #
    # The rescue replaces the pieces that FAILED, so the plan used to be
    # empty when nothing had failed -- and a declared file that no piece
    # owned was then never planned at all.
    #
    # Live proof -- the LumiGreet job (69d124c5), measured on the
    # v2.2.223 build: ``app.js`` had seventeen pieces over the job's life
    # and every one of them was superseded. Nothing failed, the plan was
    # empty, and the file was never written.
    owed_items = _owed_file_plan_items(tasks, task_id, company_id)
    if not replacements:
        return owed_items
    # v2.2.202. A FILE A RUNNING PIECE OWNS IS NOT OWED WORK.
    #
    # The rescue replaces the pieces that FAILED. When a worker is
    # already writing that file, the job does not owe it again -- and a
    # replacement for it would be a second owner for one file, which is
    # how the plan lock ended a live worker's turn with "your subtask is
    # superseded; ending turn".
    #
    # Live proof -- the Neuragreet web-app job (13f6a6c9), deployed
    # 2026-10-27: 412 pieces in one afternoon, six new pieces every
    # thirty seconds, and not one file changed.
    live = live_piece_files(tasks, task_id)
    plan: list[dict[str, Any]] = []
    # v2.2.243. WHERE EACH FILE'S ITEM SITS IN THE PLAN.
    _plan_slots: dict[str, int] = {}
    for item in replacement_plan_payload(replacements):
        ispec = item.get("spec")
        # v2.2.195. A PIECE IS PLANNED FOR THE FILE IT NAMES.
        #
        # The plan's output path is the plan's GUESS, and the COO's plan
        # put the same path on three pieces of the Neuragreet job: the
        # one that writes the page, the one that fixes the script and
        # the one that writes the manifest. Two of them carried a
        # reviewer's notes about a different file, so a worker would
        # have written the script over the page.
        #
        # The piece's own TITLE says what the piece is, so the file it
        # is planned for is the declared file its title names first.
        _named = _file_the_piece_names(
            tasks, task_id, str(item.get("title") or ""),
            str(item.get("output_path") or ""))
        if _named:
            item["output_path"] = _named
            if isinstance(ispec, dict):
                ispec["output_path"] = _named
        if not isinstance(ispec, dict):
            ispec = {}
            item["spec"] = ispec
        path = str(item.get("output_path") or "")
        # v2.2.181. A PIECE THAT OWNS THE FOLDER IS NOT A PIECE A WORKER
        # CAN DO.
        #
        # The packaging piece owns the JOB FOLDER: there is no file to
        # write, and the kernel builds the package itself when the job
        # ships. Handing it to a worker produced a piece that could only
        # fail -- "file not found: jobs/<task>/" -- and a replacement for
        # it produced the same piece again.
        #
        # Live proof -- the Neuragreet web-app job (13f6a6c9), deployed
        # 2026-10-27: the replacement the kernel itself planned for the
        # packaging piece was handed to the Integrator, the worker tried
        # to write the folder, and the piece failed on "file not found:
        # jobs/13f6a6c9-28f1-4211-82da-9377e943441a/". A piece nobody can
        # do is not a piece.
        if (not path
                or path.endswith("/")
                or _the_path_is_a_folder(company_id, task_id, path)):
            # A piece that owns a FOLDER, or no file at all, is not a
            # piece a worker can do -- and a replacement for it is not
            # a piece a worker can do either.
            #
            # v2.2.181 (the folder) -- the packaging piece owns the JOB
            # FOLDER: there is no file to write, and the kernel builds
            # the package itself when the job ships. Handed to a worker
            # it could only fail -- "file not found: jobs/<task>/" --
            # and the replacement the kernel planned for it was the
            # SAME impossible piece.
            #
            # Live proof -- the Neuragreet web-app job (13f6a6c9),
            # deployed 2026-10-27: the replacement the kernel itself
            # planned for the packaging piece was handed to the
            # Integrator, the worker tried to write the folder, and the
            # piece failed on "file not found:
            # jobs/13f6a6c9-28f1-4211-82da-9377e943441a/". A piece
            # nobody can do is not a piece.
            #
            # v2.2.181 (no file) -- the piece that CHECKS the set owns
            # no file, so its replacement would have been "Redo ." with
            # no path at all: a piece with nothing to write.
            #
            # v2.2.181b. THE ITEM LEAVES THE PLAN.
            # Skipping the rest of the loop body left the item in the
            # plan, so the plan still asked a worker to write a folder
            # -- the very thing the rule exists to stop. The item has
            # to go, not just its enrichment.
            #
            # v2.2.323. THE TEST IS THE TRUTH, NOT A PROXY.
            #
            # The test used to be "the last segment of the path has no dot
            # in it", which was a proxy for "this is a folder" -- and it
            # caught ``Dockerfile`` and ``infra/Caddyfile``, two of the
            # thirty files the customer's brief names. Every replacement
            # plan dropped those two pieces, so a defect in either file
            # could never be fixed.
            #
            # Live proof -- the customer's LumiGreet job (44c4247c),
            # measured on the deployed v2.2.322 build, 2026-11-22: "the
            # replacement plan drops the piece Dockerfile -- owed by the
            # job (no owner): it owns jobs/44c4247c-.../Dockerfile, which
            # no worker can write".
            log.info(
                "the replacement plan drops the piece %s: it owns %s, "
                "which no worker can write",
                str(item.get("title") or "")[:40], path or "no file")
            continue
        # v2.2.242. The comparison is on the PATH inside the job
        # folder, the same key ``live_piece_files`` reads.
        name = job_relative_name(path, task_id) if path else ""
        if name.lower() in live:
            # v2.2.202: the work is IN FLIGHT. The job does not owe this
            # file again, so the replacement leaves the plan.
            log.info(
                "the replacement plan drops the piece %s: the file %s is "
                "already being worked on by the live piece %s",
                str(item.get("title") or "")[:40], name, live[name.lower()][:8])
            continue
        # The path goes in the spec too: the ONE reader
        # (``piece_output_path``) reads the spec first, and the ship gate
        # reads the spec -- a piece whose path only lives on the plan item
        # owns nothing.
        ispec["output_path"] = path
        # v2.2.204. THE BRIEF CARRIES THE NOTES.
        #
        # The brief promised "the notes below say why" and carried no
        # notes, so the worker had nothing to act on. The notes are the
        # ones the replacement was planned with (read down the whole
        # revision chain by the ONE reader).
        # v2.2.204b. THE NOTES ARE IN THE ITEM'S SPEC.
        #
        # ``replacement_plan_payload`` writes them to
        # ``spec.qc_feedback`` -- that is the shape the plan lock reads
        # to know the plan is a revision. The item's top level has no
        # notes at all, so reading it there found nothing while the
        # notes were sitting in the spec next to it.
        # v2.2.258. THE BRIEF CARRIES THE REVIEWER'S NOTES.
        #
        # The feedback the plan carries was the kernel's own sentence
        # wrapped around the reviewer's notes, one wrapper per round, so
        # the brief said "the notes below say why" and then showed the
        # kernel talking to itself.
        from .paths import reviewer_notes_only as _reviewer_notes_only
        from .verdicts import actionable_notes as _actionable_notes
        # v2.2.316. THE BRIEF NEVER ASSERTS A REJECTION THAT DID NOT
        # HAPPEN.
        #
        # The notes that arrive here are whatever the plan carried:
        # ``spec.qc_feedback`` from the kernel's own replacement payload,
        # or the notes the COO copied VERBATIM out of the qc_fail event.
        # Either way they can be a verdict that names no defect -- a
        # hollow review ("placeholder - not a real review", "Not a
        # deliverable review -- placeholder pending file write.").
        #
        # The v2.2.312 reader refuses such a verdict where it is
        # RECORDED, but the notes a worker is finally handed are not the
        # notes the reviewer wrote: they are the kernel's own sentence
        # with the reviewer's notes under it, and the hollow verdict came
        # BACK, wrapped.
        #
        # Live proof -- the customer's LumiGreet job (44c4247c), measured
        # on the deployed v2.2.315 build, 2026-11-22: three of the seven
        # failed pieces were told to redo a file against feedback that
        # named no defect. The worker rewrote the file, the kernel saw
        # the same bytes, refused the hand-off ("the worker wrote nothing
        # this turn"), and the piece failed. Three failures for a file
        # no reviewer had ever ruled on.
        #
        # So the reader is applied HERE, to the note the WORKER gets,
        # and not only to the raw verdict. When there is no defect named
        # the answer is "" -- and the brief below takes the branch that
        # says what is TRUE: the file is OWED, there is no verdict on it
        # that names a defect, and the work is to write it from the
        # deliverable's own requirements.
        _notes = _actionable_notes(_reviewer_notes_only(str(
            (ispec.get("qc_feedback") if isinstance(ispec, dict) else "")
            or item.get("qc_feedback") or "")))
        # v2.2.332. THE NOTES MUST BE ABOUT THIS PIECE'S FILE.
        #
        # The notes are real and the reviewer's -- but they are real about
        # SOMETHING ELSE. A piece owns ONE file, so a verdict that names
        # other files is not this piece's verdict, and the brief must not
        # tell the worker to "address EVERY point in the QC feedback" when
        # the points are about files it cannot write.
        #
        # Live proof -- the customer's LumiGreet job (44c4247c), measured
        # on the deployed v2.2.331 build, 2026-11-22. The piece for
        # ``tests/e2e/flows.spec.ts`` was handed this:
        #
        #     THE REVIEWER'S NOTES:
        #     FAIL -- 2 must-fix defects in the delivered file set for job
        #     44c4247c. (1) frontend/vite.config.ts DOES NOT EXIST on disk
        #     ...
        #
        # ``frontend/vite.config.ts`` DOES exist (7,610 bytes, verified on
        # the same build), and the worker owns ``flows.spec.ts``. So the
        # worker went to read the file the note named, the kernel refused
        # the read ("a read cannot produce your file"), the worker found
        # nothing it could write, and the piece died with the file
        # unchanged -- so the hand-over was refused for an unchanged hash,
        # the cap was spent, and the job never came back to the one file
        # the customer was waiting for.
        #
        # So the notes go in only when they name THIS file. Otherwise the
        # brief takes the branch that says what is TRUE: there are no
        # reviewer notes for this file, and the work is to redo it from
        # the deliverable's own requirements.
        if _notes:
            from .paths import notes_are_about_this_file as _about
            # The JOB-relative name of the file this piece owns. This is
            # a MODULE-level function, so the job id is the argument --
            # there is no ``self`` here to ask.
            _rel = job_paths.job_relative_name(
                str(path or ""), str(task_id or "")) or str(path or "")
            if not _about(_notes, _rel):
                _notes = ""
        # v2.2.239. THE BRIEF MUST NOT SAY SOMETHING THAT IS NOT TRUE.
        #
        # The brief used to end with "The file on disk is the version that
        # was rejected" -- unconditionally. When the file has been
        # rewritten since the reviewer wrote the notes, that sentence is a
        # lie, and a worker that believes it either re-fixes what is
        # already fixed or concludes that the file on disk is not the file
        # it was asked about. The notes now say when the file has moved
        # on, so the brief says it too.
        #
        # Live proof -- the Neuragreet web-app job (13f6a6c9), measured
        # on the v2.2.237 build: the replacement piece carried the
        # reviewer's real verdict ("four defects remain") and told the
        # worker "the file on disk is the version that was rejected", which
        # it was not -- all four defects were already fixed in the file on
        # disk, and the worker could not write a version that was already
        # there.
        from .paths import _STALE_NOTES_HEAD
        _stale = _notes.startswith(_STALE_NOTES_HEAD)
        _close = (
            "The file on disk has been rewritten since the reviewer wrote "
            "these notes -- read it first, fix what is still broken in "
            "the file you are about to write, then write it and hand it "
            "to the QC."
            if _stale else
            "The file on disk is the version that was rejected."
        )
        # v2.2.258. THE BRIEF PROMISES NOTHING IT DOES NOT HAVE.
        #
        # The brief said "the notes below say why" and then, in the same
        # paragraph, "There are no reviewer notes for this file". A worker
        # that reads both does not know which one to believe.
        _has_notes = bool(_notes)
        if _has_notes:
            ispec["brief"] = (
                f"Redo {name} at {path}. The reviewer rejected the last "
                "version of this file and the notes below say why. Address "
                "EVERY point in the QC feedback"
                f", write the file again to that exact path with write_file, "
                f"and only then hand it to the QC. {_close}"
                # v2.2.334. AND WHAT THE FILE ON DISK IS RIGHT NOW.
                #
                # A file that was cut off is not "the version that was
                # rejected" -- it is a FRAGMENT, and the worker has to
                # write it WHOLE. The brief has to say which one it is.
                + job_paths.owed_file_state_sentence(
                    company_id, str(task_id or ""), name, path)
                # v2.2.324. A FILE LONGER THAN ONE MESSAGE IS WRITTEN IN
                # PARTS -- and the brief is the FIRST thing the worker
                # reads, so it is the first place it has to be said.
                + job_paths.write_it_in_parts(path)
                + f"\n\nTHE REVIEWER'S NOTES:\n{_notes}")
        else:
            # v2.2.312. A BRIEF NEVER ASSERTS A REJECTION THAT DID NOT
            # HAPPEN.
            #
            # The brief used to open with "Redo <file>. The reviewer
            # rejected the last version of this file" and then admit, in
            # the same paragraph, "There are no reviewer notes for it".
            # Both sentences cannot be true: a file the reviewer never
            # ruled on was not rejected.
            #
            # The worker that reads it is told to REPAIR a rejection that
            # does not exist, with no notes to repair it with -- so it
            # rewrites the file, the reviewer cannot say what is wrong
            # with it, and the job walks in a circle.
            #
            # Live proof -- the customer's LumiGreet job (44c4247c),
            # measured on the v2.2.311 build, 2026-11-22: seventeen of
            # the twenty running revisions carried NO feedback, and every
            # one of them opened with that lie. The job ended FAILED with
            # 18 of 28 files and 217 superseded pieces.
            #
            # So the brief says what is TRUE: the file is OWED, no
            # verdict names a defect, and the work is to write it from
            # the deliverable's own requirements.
            ispec["brief"] = (
                f"Write {name} at {path}. This file is OWED by the job and "
                "there is no reviewer's verdict on it that names a defect, "
                "so there is nothing to answer and no notes to follow: "
                "write it from the deliverable's own requirements"
                f", write the file to that exact path with write_file, and "
                f"only then hand it to the QC."
                # v2.2.334. AND WHAT THE FILE ON DISK IS RIGHT NOW.
                #
                # "There is no verdict on it that names a defect" and
                # "the file on disk is a fragment that was cut off" are
                # both true of the customer's LumiGreet job -- and the
                # brief used to say only the first, so the worker had no
                # way to know it had to write the file WHOLE.
                + job_paths.owed_file_state_sentence(
                    company_id, str(task_id or ""), name, path)
                # v2.2.324. A FILE LONGER THAN ONE MESSAGE IS WRITTEN IN
                # PARTS -- and the brief is the FIRST thing the worker
                # reads, so it is the first place it has to be said.
                + job_paths.write_it_in_parts(path))
        # v2.2.243. ONE FILE, ONE PIECE IN THE PLAN.
        #
        # The same file is failed by piece after piece -- a rescue piece
        # that failed, its own replacement that failed -- and the plan
        # named EVERY one of them. Then the plan named the file AGAIN
        # as an owed file, because a file whose pieces have all failed
        # is owed. So the plan carried twenty-five owed files TWICE, the
        # title counter gave both copies the same "(2)" title, and the
        # planner refused the WHOLE plan ("duplicate title"): the
        # rescue produced nothing at all and the stall watchdog gave up
        # on the job a minute later.
        #
        # Live proof -- the LumiGreet job (8d350c8a), measured on the
        # v2.2.242 build::
        #
        #     the kernel could not plan the replacement for 8d350c8a:
        #     duplicate title 'frontend/src/App.tsx -- owed by the job
        #     (no owner) (2)' in plan (also at index 2)
        #     stall watchdog: giving up on task 8d350c8a -- the piece(s)
        #     514482dd (...) failed and no replacement was planned
        #
        # So the plan names a FILE once. The newest failed piece for
        # the file is the one the plan replaces -- its notes are the
        # reviewer's last verdict on that FILE (v2.2.237), which is the
        # same verdict every failed piece for that file carries -- and
        # the older ones are already terminal.
        _key = str(item.get("output_path") or "")
        if _key and _key in _plan_slots:
            plan[_plan_slots[_key]] = item
            continue
        if _key:
            _plan_slots[_key] = len(plan)
        plan.append(item)
    # v2.2.225. THE FILES NO PIECE OWNS GO IN THE PLAN TOO.
    #
    # The loop above replaces the pieces that FAILED. A declared file
    # whose every piece was SUPERSEDED is owed as well, and nothing else
    # in the kernel covered it: the file was never written and the
    # customer saw a set with a hole in it.
    #
    # v2.2.243. A FILE THE PLAN ALREADY NAMES IS NOT OWED AGAIN. The
    # loop above named it (it is the replacement of a failed piece) and
    # the owed reader names it too, because a file whose pieces have
    # all failed has no live owner. It is ONE piece of work, so it is
    # ONE item in the plan.
    _planned = {str(_it.get("output_path") or "") for _it in plan}
    for _owed in owed_items:
        if str(_owed.get("output_path") or "") in _planned:
            continue
        plan.append(_owed)
    # v2.2.194. EVERY ITEM GETS A TITLE OF ITS OWN.
    #
    # A plan may not name two pieces with the same title: the planner
    # refuses it ("duplicate title ... each subtask must have a unique
    # title"), and a refused plan is a job that cannot move.
    #
    # Live proof -- the Neuragreet web-app job (13f6a6c9), deployed
    # 2026-10-27: the rescue plan named the rejected piece and its own
    # failed replacement, both titled "index.html + app.js", and the
    # whole resume was refused.
    seen_titles: dict[str, int] = {}
    for item in plan:
        title = str(item.get("title") or "")
        if not title:
            continue
        count = seen_titles.get(title, 0) + 1
        seen_titles[title] = count
        if count > 1:
            item["title"] = "%s (%d)" % (title, count)
    return plan


@dataclass
class Agent:
    config: AgentConfig
    bus: MessageBus
    tasks: TaskStore
    meter: Meter
    model_client: ModelClient
    state: dict[str, Any] = field(default_factory=dict)
    last_action: str = "idle"
    last_active_at: float = 0.0
    current_task_id: str | None = None
    # v2.2.13: the subtask the agent is currently working on. A worker
    # is dispatched with the PARENT task id and its own subtask id; the
    # kernel needs the subtask id to enforce the deliverable contract
    # (write to the pinned output path, hand the file to QC, update the
    # right task). Live bug: the assignment was truncated, the worker
    # never saw its subtask id, and it updated the PARENT task instead
    # -- which delivered the job without QC ever ruling on it.
    current_subtask_id: str | None = None
    _stopped: bool = False
    # Per-agent OpenAI-style history. The MiniMax API needs the full
    # assistant message preserved across turns (including reasoning_details
    # and tool_calls) so the reasoning chain stays intact. We keep the
    # full message objects here, not flattened text. Append-only during
    # think_and_act, and compacted by ``_compact_history`` so the
    # context stays affordable.
    history: list[dict[str, Any]] = field(default_factory=list)
    # Per-task state for the CEO. Keyed by task_id. Each entry is a
    # dict with: step (1-7), revision_count, deliverables_expected (int),
    # and verdicts (dict of subtask_id -> "pass"|"fail"). Injected
    # into the system prompt on every wake-up so the CEO can resume.
    _task_state: dict[str, dict[str, Any]] = field(default_factory=dict)
    # Stuck detection: track the last N (tool_name, json(args), iteration)
    # tuples so we can break the loop if the model is calling the same
    # tool with the same args 3 times in a row.
    #
    # v2.2.14: the iteration is part of the key. A single model response
    # can contain several tool calls, and MiniMax does sometimes return
    # three IDENTICAL read_file calls in one response. That is
    # redundancy, not a loop -- and the old key counted it as one, so
    # the guard killed the turn before the QC could send its verdict.
    # The guard must only fire when the same call comes back across
    # SEPARATE model iterations.
    _recent_tool_calls: list[tuple[str, str, int]] = field(default_factory=list)
    # v3 stuck-on-errors: track consecutive tool calls that returned an
    # `error` result. If 3 in a row have the same (tool, args) signature,
    # break the loop — the model isn't reading the error and won't stop
    # on its own. This is the v3 case where the model is stuck in a
    # re-fan-out loop and ignores the kernel's phase errors.
    _consecutive_errors: list[tuple[str, str]] = field(default_factory=list)
    # v2.2.5: advisors the CEO has already asked in the current turn.
    # When it covers Sales+CFO the fan-out is complete and the turn ends.
    _turn_fanout_targets: set[str] = field(default_factory=set)
    # v2.2.79: the ONE pending inbox get for this agent.
    #
    # It exists because of a message-loss race. The wait used to be
    # `await asyncio.wait_for(self.config.inbox.get(), timeout=d)`.
    # When the timeout fired at the same moment a message arrived, the
    # cancellation landed on the `get()` AFTER it had already taken the
    # item off the queue -- and the message was gone. Not logged, not
    # counted, never delivered.
    #
    # Live proof: the Verdem Coffee job (83f44f0f), 23:19:34. The
    # Programmer wrote index.html; the kernel asked it to write the two
    # remaining files of the set ("asked Programmer to finish the
    # deliverable set -- missing: styles.css, app.js"); the message was
    # put on the Programmer's queue (qsize 0 -> 1); and one second later
    # the agent's wait timed out with qsize=0. The message had been
    # swallowed by the cancelled get(). The Programmer has been idle
    # ever since and the job could never finish.
    #
    # The fix: the pending get is NEVER cancelled. It is shielded from
    # the wait's timeout and reused by the next wait, so a message that
    # arrives during the timeout window is still there when the agent
    # looks again.
    _pending_inbox_get: Any = None
    # The same for the wake-up queue: a barrier wake-up that is lost is
    # a CEO that never wakes up.
    _pending_wakeup_get: Any = None
    # v2.2.9: files already written in the current turn. A worker drafts
    # its deliverable once; a same-turn re-draft of the same path is
    # refused.
    _turn_written_paths: set[str] = field(default_factory=set)
    # v2.2.130: how many times THIS JOB's deliverable has been replaced.
    # It belongs to the JOB, not to the agent: the agent is recreated
    # per turn and the task is not. A cap that resets each turn is not
    # a cap -- the live run bought 24 paid renders for one cover.
    _deliverable_replacements: int = 0
    # v2.2.32: keep-the-best state for the current turn. A path may be
    # drafted again only if the previous candidate was rejected as worse
    # than the draft already on disk.
    _turn_draft_attempts: dict[str, int] = field(default_factory=dict)
    _turn_draft_rejected: set[str] = field(default_factory=set)
    # v2.2.147: the ROUND. One id for one turn of this agent, and it is
    # what makes "one ask per file" mean one ask per TURN.
    #
    # Two publishers send the "which file is owed" message -- the agent's
    # force-progress gate and the bus -- and both can fire in the SAME
    # turn. The live job got five messages and only three rounds, so a
    # counter that counted messages charged the worker twice for one
    # piece of information. The round id travels with the ask, so the
    # second publisher in that round is recognised as the same ask.
    _turn_round: str = ""
    # v2.2.105. The actions the kernel REFUSED in this turn, and how many
    # times each one was refused.
    #
    # A refusal the model REPEATS is not information -- it is a loop.
    # The live job (c2dc804d) shows the cost: the worker wrote
    # index.html four times, the kernel refused it three times, and
    # every refusal was a whole document generation (a 6 KB HTML page)
    # spent on an action that had already been refused. The
    # missing-files message sat in the worker's inbox, unread, for the
    # whole turn.
    #
    # So the SECOND refusal of the SAME action ends the turn, and the
    # next wake-up -- the queued missing-files message -- drives a
    # DIFFERENT action. The FIRST refusal does not: one correction is a
    # correction, not a loop.
    _turn_refusals: dict[str, int] = field(default_factory=dict)
    # Cumulative token spend for this agent's current run (used by the
    # budget guard in think_and_act).
    _run_input_tokens: int = 0
    _run_output_tokens: int = 0
    # v2.2.30: the files whose content the kernel put into THIS
    # assignment inline (the previous draft of a revision). A read of
    # one of these is pointless, so the repeat guard guides the model
    # instead of ending the turn.
    _inline_draft_paths: set[str] = field(default_factory=set)
    # v2.2.343. THE TURN'S INPUT, and where it starts in the context.
    #
    # The input is the request that woke the agent plus everything the
    # kernel adds for this turn: the piece's assignment, the job's
    # requirement, the deliverable's images and the human's answer. It
    # is not MEMORY, and the compaction must never drop it -- the review
    # request that carries the deliverable is exactly the message the
    # compaction used to throw away.
    _turn_input_start: int | None = None
    _turn_event: Any = None
    # v2.2.343. THE MESSAGE THAT OPENED THE TURN'S INPUT.
    #
    # The boundary between the memory and the input is located by THIS
    # message, not by a remembered index: the compaction rebuilds the
    # context on every model call, so an index goes stale and a stale
    # boundary points at the wrong message -- which is how the review
    # request was classified as memory and compacted away.
    _turn_input_anchor: Any = None
    # v2.2.246: THE FILE THIS PIECE OWNS, and how it looked before the
    # turn started. A tool call that leaves the file exactly as it was
    # has delivered nothing: the turn must end with its file.
    _piece_file_rel: str = ""
    _piece_file_abs: Any = None
    _piece_file_start: tuple[Any, ...] | None = None
    _piece_file_piece: Any = None
    _piece_file_written: bool = False
    _piece_file_nags: int = 0
    # v2.2.264. The reads this turn has spent.
    _piece_file_reads: int = 0
    # v2.2.330. The reads of THE FILE THIS PIECE OWES -- the ones that
    # are not exploring the project.
    _piece_file_own_reads: int = 0
    # v2.2.247: the scripts the kernel REFUSED in this turn, because a
    # script cannot produce the file the piece owes.
    _piece_explore_refusals: int = 0
    # v2.2.255: the refusals in the CURRENT model response, and whether the
    # PREVIOUS response had any. The turn ends when the model has had a
    # response in which it saw a refusal and still ran a script.
    _piece_explore_refusals_in_response: int = 0
    _piece_explore_prev_response_refused: bool = False
    # v2.2.250: the last refused hand-over, and the note that tells the
    # MODEL why it was refused (the message to the worker's own inbox
    # only reaches it in the NEXT turn).
    _handoff_refusal_note: str = ""

    # ---- public ----

    def __post_init__(self) -> None:
        """v2.2.389. THE LADDER STARTS WHERE THE PROVIDER LEFT IT.

        The room ladder (``self._room_sacrifice``) used to be seeded
        INSIDE ``think_and_act`` -- so an agent that had not taken a turn
        yet had no ladder at all, and the FIRST answer of the FIRST turn
        was asked with the FULL reasoning room.

        That is where the live job died.  The Engineer's answer was cut
        off after 8,847 tokens of reasoning and never reached the call
        (Northwind Labs job 48f3ba8f, round 3, 2026-12-01).

        So the ladder is seeded at CONSTRUCTION, from the ONE reader that
        already knows what this model spends on reasoning
        (``context_budget.provider_reasoning_tokens``).
        """
        self._the_ladder_gave_the_room_back(
            self._the_room_the_provider_leaves_behind())

    async def run(self) -> None:
        # v2.2.102: the inbox is released when the LOOP ends -- not after
        # every turn. The cleanup belongs to the loop, not to the try
        # inside it: a `finally` on the inner try would run after every
        # single turn and unsubscribe the agent from the bus while it
        # was still working.
        try:
            await self._run_forever()
        finally:
            await self._release_inbox()

    async def _run_forever(self) -> None:
        log.info("agent %s started", self.config.role)
        while not self._stopped:
            try:
                log.info("run[%s]: waiting for event", self.config.role)
                event = await self._wait_for_event()
                if event is None:
                    continue
                # v0.8.17: drop events on terminal-state tasks. The
                # task has reached delivered/failed/retired/declined
                # so any further work for it is no-op. This stops the
                # agent from processing post-delivery chatter (billing
                # reconciliation, log traffic routed via task_id, etc.)
                # and matches what the user sees in the dashboard: a
                # delivered job should not have agents still running.
                # System-wide events (no task_id) always pass through.
                if event.task_id and self.tasks:
                    t = self.tasks.get(event.task_id)
                    if t and t.state in TaskState.terminal():
                        log.info(
                            "run[%s]: dropping event for terminal task %s (state=%s)",
                            self.config.role, event.task_id, t.state.value,
                        )
                        self._set_state("idle", f"task {event.task_id[:8]} {t.state.value}")
                        continue
                self._set_state("thinking", "received event")
                result = await self.think_and_act(event)
                if result.new_messages:
                    for m in result.new_messages:
                        await self.bus.publish(m)
                # v3: if the agent's think_and_act exited via stuck
                # (task_complete=False, no new_messages, but the agent
                # received a REQUEST) — auto-publish a "stuck" RESPONSE
                # back to the originator so any open barrier can
                # complete. Without this, the barrier times out and
                # the CEO sits idle for the full timeout.
                #
                # v2.2.9: this must NOT fire when the turn actually
                # succeeded. The COO's submit_plan dispatches the
                # workers directly (no new messages) and then force-ends
                # the turn, so the old condition published a false
                # "COO could not make progress / auto-fail" to the CEO
                # on a perfectly good plan. The CEO would then escalate
                # a healthy job to the OWNER.
                if (not result.task_complete
                        and not result.new_messages
                        and not result.made_progress
                        and event.kind.value == "request"
                        and str(event.from_role or "").upper()
                        in ("CEO", "COO", "HARNESS", "OWNER")):
                    # v2.2.80: the comparison is CASE-INSENSITIVE.
                    #
                    # The kernel dispatches with ``from_role="harness"``
                    # (lower case) and the run loop compared against
                    # "HARNESS" (upper case). So the escalation below
                    # NEVER fired for a dispatched worker: a worker whose
                    # turn gave up told nobody, and the job sat with a
                    # subtask that would never be finished and never
                    # failed.
                    #
                    # Live proof: the Verdem Coffee job (83f44f0f). The
                    # Programmer's turn burned its model budget in a
                    # probe/rewrite loop and exited with no progress.
                    # The "could not make progress" response was
                    # suppressed by the case mismatch, so no one was
                    # told. The subtask was failed later by the COO, with
                    # no QC verdict, and the stall watchdog's
                    # "the COO owes a revision" rule did not fire
                    # either -- the job hung in in_progress for ever.
                    #
                    # A role is a role, whatever case it is written in.
                    #
                    # v2.2.262. A TURN THE KERNEL ENDED ON PURPOSE IS
                    # NOT A STUCK TURN. The body says what happened.
                    _body = _unfinished_request_body(
                        self.config.role, result.turn_stop_reason,
                        result.turn_outcome)
                    stuck_resp = Message.new(
                        from_role=self.config.role,
                        to_role=event.from_role,
                        kind=MessageKind.RESPONSE,
                        body=_body,
                        task_id=self.current_task_id,
                        company_id=self.config.company_id,
                    )
                    await self.bus.publish(stuck_resp)
                if result.task_complete:
                    self.current_task_id = None
                self.checkpoint()
            except asyncio.CancelledError:
                # v2.2.102: a cancelled TURN is not a dead agent.
                #
                # The old code treated every CancelledError as "the agent
                # is done" and BROKE out of the loop. But a
                # CancelledError raised INSIDE the turn -- by an inner
                # wait, by a model client that gave up, by a child task
                # that was cancelled -- means this turn ended and
                # nothing more. The agent loop was ending anyway.
                #
                # And that was fatal, because the agent's inbox stayed
                # SUBSCRIBED with the bus. The bus's pool dispatch keeps
                # one queue per agent instance and hands the next
                # message to the first IDLE queue -- a dead agent's queue
                # is idle, so it kept winning. The message was then
                # swallowed by the orphaned pending get: never logged,
                # never counted, never delivered.
                #
                # Live proof: the Verdem Coffee job (dc1c9104). The
                # Programmer wrote index.html, its turn raised a
                # CancelledError, and the agent died with its queue
                # still subscribed. The kernel's message to write the
                # remaining two files was put on that dead queue
                # (qsize 0 -> 1) and 286 ms later the queue was empty
                # again -- the message was GONE. The job sat with nobody
                # working on it for ever, and so did the Tico Coffee
                # revision.
                #
                # The distinction is exact: `Task.cancelling()` is > 0
                # when the agent's OWN task is being cancelled (the
                # company is shutting down), and 0 when a CancelledError
                # merely travelled up from inside the turn.
                current = asyncio.current_task()
                if self._stopped or (current is not None
                                     and current.cancelling()):
                    self._stopped = True
                    raise
                log.info("agent %s: the turn was cancelled; going back to "
                         "waiting", self.config.role)
                continue
            except Exception as e:
                log.exception("agent %s loop error", self.config.role)
                self._set_state("waiting", f"error: {e}")
                # brief backoff so we don't spin on persistent errors
                await asyncio.sleep(1.0)

    def stop(self) -> None:
        self._stopped = True

    async def _release_inbox(self) -> None:
        """Give the inbox back to the bus, and let no message die here.

        v2.2.102. Called when the agent's loop ends.
        """
        pending = self._pending_inbox_get
        self._pending_inbox_get = None
        held: Message | None = None
        if pending is not None:
            if pending.done() and not pending.cancelled():
                try:
                    got = pending.result()
                except Exception:  # noqa: BLE001
                    got = None
                if isinstance(got, Message):
                    held = got
            else:
                pending.cancel()
        try:
            self.bus.unsubscribe(self.config.role, self.config.inbox)
        except Exception:  # noqa: BLE001
            pass
        if held is not None:
            try:
                await self.bus.publish(held)
                log.info("agent %s: re-published the message it was holding",
                         self.config.role)
            except Exception:  # noqa: BLE001
                log.exception("agent %s: could not re-publish the held "
                              "message", self.config.role)

    def checkpoint(self) -> None:
        # callers can persist via the state store if they want;
        # the default is in-memory only + log
        self.last_active_at = time.time()
        # lightweight disk write of role state for crash recovery
        try:
            from .state import StateStore as _SS
            # The role state belongs to the company's OWN folder -- the
            # one the resolver says holds this company's files. The old
            # hard-coded root pointed at an empty tree nobody reads.
            base = job_paths.resolve_company_root(self.config.company_id) / "agents"
            base.mkdir(parents=True, exist_ok=True)
            (base / f"{self.config.role}.json").write_text(
                json.dumps({
                    "last_action": self.last_action,
                    "last_active_at": self.last_active_at,
                    "current_task_id": self.current_task_id,
                    "state": self.state,
                }, indent=2),
                encoding="utf-8",
            )
        except Exception as e:
            log.warning("checkpoint write failed: %s\n%s", e, traceback.format_exc())

    # ---- internals ----

    def _meter_snapshot(self) -> str:
        """Return a compact meter summary for the CFO's system prompt.

        v2.2.4: the CFO used to call read_file("meter.json") to get this.
        The model kept re-reading the same file (423 identical calls in
        the live trace), burned its whole tool budget, and never sent its
        quote — which timed out the CEO's barrier and got the job
        abandoned. Handing it over in the context removes the failure
        mode entirely.
        """
        lines: list[str] = []
        try:
            meter = getattr(self, "meter", None)
            if meter is not None:
                snap = meter.snapshot()
                for key in ("input_tokens", "output_tokens", "total_tokens",
                            "credits", "cost_credits", "credits_to_usd"):
                    if key in snap and snap[key] is not None:
                        lines.append(f"{key}={snap[key]}")
        except Exception as e:
            log.warning("meter snapshot failed: %s", e)
        # The on-disk meter.json carries the credits-to-USD rate that the
        # in-memory snapshot does not. Read it once here, in Python — the
        # model never needs a tool call for it.
        try:
            base = job_paths.resolve_company_root(self.config.company_id)
            for cand in (base / "meter.json", base / "company" / "meter.json"):
                if cand.exists():
                    data = json.loads(cand.read_text(encoding="utf-8"))
                    rate = data.get("credits_to_usd") or data.get("usd_per_credit")
                    if rate:
                        lines.append(f"credits_to_usd={rate}")
                    break
        except Exception as e:
            log.warning("meter.json read failed: %s", e)
        return "\n".join(lines)

    async def _wait_for_event(self) -> Message | None:
        # Wait for an inbox message OR a wake-up event (v3) OR a periodic tick.
        # The wake-up queue is per-agent on the bus, so any future role
        # can use barriers without further wiring.
        wakeup_q = self.bus.get_wakeup_queue(self.config.role)
        deadline = self.config.tick_seconds * 10
        import logging
        log = logging.getLogger("agentkernel")
        try:
            # v2.2.79: the pending get is NEVER cancelled.
            #
            # The old code was:
            #
            #     msg = self.config.inbox.get_nowait()      # fast path
            #     msg = await asyncio.wait_for(
            #         self.config.inbox.get(), timeout=deadline)
            #
            # The fast path was added to dodge a cancellation race, but
            # it only dodged HALF of it. When the timeout fired at the
            # same moment a message arrived, the cancellation landed on
            # the `get()` AFTER it had already taken the item off the
            # queue. The message was gone -- not logged, not counted,
            # never delivered -- and the agent went back to sleep on an
            # empty inbox.
            #
            # Live proof: the Verdem Coffee job (83f44f0f), 23:19:34.
            # The kernel asked the Programmer to write the two missing
            # files of the set; the message was put on its queue
            # (qsize 0 -> 1); one second later the agent's wait timed
            # out with qsize=0. The message had been swallowed by the
            # cancelled get(), and the job could never finish.
            #
            # Now there is ONE pending get per agent. It is shielded
            # from the wait's timeout and reused by the next wait, so a
            # message that arrives during the timeout window is still
            # there when the agent looks again.
            if self._pending_inbox_get is None:
                self._pending_inbox_get = asyncio.ensure_future(
                    self.config.inbox.get())
            try:
                # v2.2.102: asyncio.wait NEVER cancels what it waits for.
                #
                # `wait_for` cancels the future it is waiting on when the
                # deadline passes, and `asyncio.Queue.get()` loses the
                # item it had already taken off the queue when it is
                # cancelled. The shield was meant to protect the pending
                # get from that, and mostly did -- but a CancelledError
                # that came from INSIDE the wait left the pending get
                # alive with nobody left to read it, and it swallowed
                # the next message for ever.
                #
                # `asyncio.wait` returns (done, pending) and leaves the
                # pending future ALIVE. So the pending get is never
                # cancelled, and a message that arrives during the
                # window is still there when the agent looks again.
                #
                # The wait is done in SLICES, so a STOPPED agent notices
                # promptly: the company shuts down by setting the flag,
                # and an agent that only looks at the flag every five
                # seconds is an agent that holds the shutdown up.
                until = time.monotonic() + deadline
                msg = None
                while True:
                    remaining = until - time.monotonic()
                    if remaining <= 0:
                        break
                    done, _still = await asyncio.wait(
                        {self._pending_inbox_get},
                        timeout=min(remaining, 0.5))
                    if self._pending_inbox_get in done:
                        try:
                            msg = self._pending_inbox_get.result()
                        except Exception:  # noqa: BLE001
                            msg = None
                        break
                    if self._stopped:
                        break
            except asyncio.TimeoutError:
                msg = None
            except asyncio.CancelledError:
                # The agent itself is being cancelled. The pending get is
                # released by `_release_inbox` when the loop ends.
                raise
            if isinstance(msg, Message):
                self._pending_inbox_get = None
                log.info("_wait[%s]: got msg from inbox", self.config.role)
                return msg
            log.info("_wait[%s]: inbox timeout (qsize=%d)", self.config.role,
                     self.config.inbox.qsize())
            # No inbox message; try wakeup. The wake-up queue gets the
            # SAME treatment: a lost barrier wake-up is a CEO that never
            # wakes up, which is a job that never finishes.
            if wakeup_q is not None:
                if self._pending_wakeup_get is None:
                    self._pending_wakeup_get = asyncio.ensure_future(
                        wakeup_q.get())
                try:
                    # v2.2.102: the same rule as the inbox -- a wake-up
                    # that is never cancelled is a wake-up that cannot be
                    # lost. `asyncio.wait` never cancels what it waits
                    # for.
                    done, _still = await asyncio.wait(
                        {self._pending_wakeup_get}, timeout=0.1)
                    if self._pending_wakeup_get in done:
                        try:
                            evt = self._pending_wakeup_get.result()
                        except Exception:  # noqa: BLE001
                            evt = None
                    else:
                        evt = None
                except asyncio.TimeoutError:
                    evt = None
                if isinstance(evt, dict):
                    self._pending_wakeup_get = None
                    return self._wakeup_to_message(evt)
            return None
        except Exception as e:
            log.warning("_wait[%s]: error: %s", self.config.role, e)
            return None

    def _wakeup_to_message(self, event: dict[str, Any]) -> Message:
        """Turn a barrier wake-up event into a Message the CEO can
        consume. The body is the event payload."""
        body = dict(event)
        body["_is_wakeup"] = True
        return Message(
            id=event.get("barrier_id", str(uuid.uuid4())),
            timestamp=time.time(),
            from_role="HARNESS",
            to_role="CEO",
            kind=MessageKind.STATUS,
            body=body,
            task_id=event.get("task_id"),
            company_id=self.config.company_id,
        )

    def _drain_wakeup(self) -> Message | None:
        """Pop one wake-up event from this agent's wakeup queue, if any.
        Returns the synthesized Message or None."""
        wakeup_q = self.bus.get_wakeup_queue(self.config.role)
        try:
            event = wakeup_q.get_nowait()
        except Exception:
            return None
        if not isinstance(event, dict):
            return None
        return self._wakeup_to_message(event)

    def _set_state(self, action: str, note: str = "") -> None:
        self.last_action = action
        self.state["last_note"] = note
        self.state["updated_at"] = time.time()
        # Status updates are published to the bus log (so the dashboard
        # can replay them) AND dropped onto the DASHBOARD queue specifically.
        # They are NOT broadcast to other agents — that would flood their
        # inboxes with internal state noise.
        try:
            msg = Message.new(
                from_role=self.config.role,
                to_role="DASHBOARD",
                kind=MessageKind.STATUS,
                body={"action": action, "note": note, "task_id": self.current_task_id},
                task_id=self.current_task_id,
                company_id=self.config.company_id,
            )
            self.bus._log_fp.write(msg.to_jsonl() + "\n")
            for q in self.bus._subscribers.get("DASHBOARD", []):
                try:
                    q.put_nowait(msg)
                except Exception:
                    pass
        except Exception:
            pass

    @_crutch_scoped
    async def think_and_act(self, event: Message | None = None) -> "_ActResult":
        """Run a think-act loop on the given event until the model
        either emits a tool call (we execute it and loop), or returns
        a non-tool text response (we return it as the final action).

        Maintains a per-agent `history` (OpenAI-style message list) so
        the full assistant message — including reasoning_details and
        tool_calls — is preserved across turns. This is required by the
        MiniMax API: stripping the reasoning to save tokens degrades
        multi-step tool use over long runs.

        Loop safety:
          - iteration cap (config.max_iterations, default 32)
          - stuck detection: same (tool, args) 3x in a row → break
          - budget guard: abort if cumulative tokens > AGENT_RUN_TOKEN_BUDGET
          - per-call timeout + retry on 429/5xx
          - checkpoint after every round (resume on crash)
          - watchdog auto-delivers if max_iters hit on a task with
            real work AND the model never called update_task(delivered)
        """
        new_messages: list[Message] = []
        task_complete = False
        last_text = ""
        # v2.2.9: did any tool call in this turn succeed? Used to decide
        # whether the run loop should auto-publish a "stuck" response.
        made_progress = False
        REAL_WORK_TOOLS = {"write_file", "run_python", "send_message", "update_task", "create_subtask"}
        real_work_done = 0
        # v2.1.6: per-task iteration tracking. The model is supposed to do
        # its work in a handful of iterations; if it iterates without
        # making real progress the kernel FORCE-PROGRESSES by calling the
        # right tool on its behalf. This stops the "model loops on
        # read_messages" / "model says respond without sending" failure
        # modes that otherwise leave tasks stuck in submitted forever.
        if not hasattr(self, "_per_task_iterations"):
            self._per_task_iterations = {}
            self._per_task_write_count = {}
            # v2.2.361. HOW MUCH OF THE ROOM THIS AGENT HAS GIVEN UP.
            #
            # The ladder of sacrifices, and it STICKS: the agent lives
            # for the role, so a job that was too big for the room does
            # not pay for the discovery again on every wake-up.
            #
            # v2.2.389. AND IT STARTS WHERE THE PROVIDER LEFT IT.
            #
            # The kernel REMEMBERS what this model's reasoning cost
            # (``context_budget.provider_reasoning_tokens``) -- and it
            # never READ it. So the first answer of every turn was asked
            # with the FULL reasoning room, and a model that reasons was
            # cut off every time before it got to the call.
            #
            # Live proof -- the operator's own Northwind Labs job
            # (48f3ba8f), round 3, measured on the deployed v2.2.387
            # build, 2026-12-01. The Engineer's answer was cut off after
            # 8,847 tokens of reasoning and never reached the call; the
            # answer that came next wrote the file byte for byte as it
            # already was; the hand-over was refused; the file's rework
            # was ENDED; and the job shipped the broken file.
            #
            # So the ladder starts at step 1 -- the reasoning goes -- when
            # the provider has been SEEN to reason. The reasoning is paid
            # out of the same room as the answer, and the kernel already
            # knows this model reasons.
            # v2.2.389. AND THE LADDER ONLY EVER GOES UP: a provider
            # that reasoned between the agent's construction and its
            # first turn raises the seed, and a ladder that has already
            # given something up is never given back.
            self._the_ladder_gave_the_room_back(max(
                int(getattr(self, "_room_sacrifice", 0) or 0),
                self._the_room_the_provider_leaves_behind()))
        # v2.1.9: track MODEL iterations across all think_and_act() calls
        # for the same task. The model can iterate up to max_iters inside
        # ONE think_and_act; the per-call counter would never reach the
        # force-progress threshold because most calls end at the tool-cap
        # (12) without making progress. The per-task dict accumulates
        # ALL inner-loop iterations across turns so a worker that loops
        # on read_messages hits the gate even if every turn resets to 0.
        # Track writes per task so the kernel knows when the worker has
        # actually produced a deliverable file.
        if not hasattr(self, "_model_iters_on_task"):
            self._model_iters_on_task = 0
        if self.current_task_id:
            self._per_task_iterations[self.current_task_id] = \
                self._per_task_iterations.get(self.current_task_id, 0) + 1
            self._model_iters_on_task += 1
        iters_on_this_task = self._per_task_iterations.get(self.current_task_id, 0) \
            if self.current_task_id else 0
        # v3.6: "make stop real" — after a successful submit_plan or
        # after the COO sends its reply to the CEO, no more tool
        # calls are accepted in this turn. The model is told it must
        # end the turn. This stops the COO from looping "plan, send
        # reply, plan again, send reply, ...".
        self._turn_stopped = False
        self._turn_stop_reason: str | None = None
        # v2.2.267. WHAT HAPPENS TO THE REQUEST NOW THAT THE TURN ENDED.
        self._turn_outcome: str | None = None
        # v2.2.286. DID THE PROVIDER REFUSE THIS TURN?
        #
        # A turn whose model call was refused is a turn the worker never
        # really got: it had no chance to write the file it owns. So when
        # the hand-over gate refuses the hand-over, the refusal must not
        # be charged to the worker -- it did not refuse to do anything.
        #
        # The flag is PER TURN (it is set in the model-call handler and
        # read by the hand-over gate) and it is handed down to the tools
        # through the ToolContext, so the MESSAGE path and the AUTO
        # hand-off path read the SAME fact.
        self._turn_provider_refused = False
        # v2.2.139: did a submit_plan in THIS turn fail? A plan that did
        # not go through is not a plan, and the job must not be orphaned
        # by it.
        self._submit_plan_failed = False
        # v2.2.27: the consecutive-error counter is PER TURN.
        #
        # It was only ever cleared when a tool call SUCCEEDED, so an
        # agent that ended a previous turn on a bad streak stayed
        # poisoned forever: the next event's first tool call pushed the
        # count to 4 and the guard broke the turn immediately, so the
        # event was consumed and dropped without the work being done.
        #
        # Live symptom: the Designer received the Tico logo REVISION
        # dispatch at 02:45:19 and the log read
        #   "v3 stuck-on-errors: Designer got 4 consecutive error
        #    results. Breaking the loop"
        # one second later. The revision subtask was left "running"
        # forever and the job could neither finish nor fail.
        #
        # The counter measures "the model is not reading the errors",
        # which is a statement about THIS turn. A new event is a new
        # turn, so the counter starts empty.
        self._consecutive_errors = []
        # v2.2.52: the truncation counter is PER TURN, for the same
        # reason the error counter is. A turn that was cut off twice is
        # a fact about THIS turn.
        self._truncations = 0
        # v2.2.30: remember the file the kernel handed this agent
        # inline, so a pointless re-read of it is guided rather than
        # fatal.
        self._inline_draft_paths = set()
        # v3.9: how many times THIS TURN has already told the model to
        # stop re-reading that inline file. The guidance is capped (see
        # ``_INLINE_READ_GUIDANCE_MAX``): the third time the guard
        # fires on the inline path, the turn ENDS.
        self._inline_read_guidance = 0
        # v2.2.133: how many times THIS TURN has already told the model
        # that its piece is not done (it answered with prose instead of
        # writing the file). Capped -- see ``_PIECE_CORRECTION_MAX``.
        self._piece_correction = 0
        # v2.2.246: THE TURN MUST END WITH ITS FILE.
        #
        # The file this piece owns, how it looked before this turn's
        # first tool call, and whether it has moved since. A tool call
        # that leaves the file exactly as it was has delivered nothing.
        self._piece_file_rel: str = ""
        self._piece_file_abs: Any = None
        self._piece_file_start: tuple[Any, ...] | None = None
        self._piece_file_piece: Any = None
        self._piece_file_written = False
        self._piece_file_nags = 0
        # v2.2.264. The reads this turn has spent.
        self._piece_file_reads = 0
        # v2.2.330. The reads of the file this piece owes.
        self._piece_file_own_reads = 0
        try:
            _body = getattr(event, "body", None)
            if isinstance(_body, dict):
                _inline = str(_body.get("previous_draft_path") or "")
                if _inline:
                    self._inline_draft_paths.add(_inline)
        except Exception:  # noqa: BLE001
            pass
        # v3.6: per-turn tool call counter (for the hard cap)
        self._tool_calls_this_turn = 0
        # v2.2.126: the per-turn watch on the DECLARED deliverable.
        # "Stopped changing" is measured against the file's own bytes, so
        # it starts empty for every turn.
        self._deliverable_settled: tuple[int, int] | None = None
        # v2.2.130: the in-memory replacement counter is SEEDED FROM THE
        # JOB, not from zero. The old code reset it to 0 every turn,
        # which made the cap a per-turn cap -- and a per-turn cap does
        # not bound what the customer pays for. The JOB's counter is
        # the truth; this one is the agent's view of it.
        self._deliverable_replacements = self._job_replacements_so_far()
        # v2.2.126: the hand-over may happen MID-turn, as soon as the
        # deliverable stops changing. This flag remembers that it did.
        self._handed_mid_turn = False
        # v2.2.2 per-run budgets. These are MODULE-LEVEL helpers from
        # .budgets, not Agent methods — calling them as self._role_budget(...)
        # raised AttributeError on every think_and_act() call, which silently
        # killed every agent turn.
        # v2.2.4: pass the explicit config override through. Before this,
        # AgentConfig.max_iterations was DEAD CONFIG — the loop always
        # used the role table (80 for orchestrators), so a caller that
        # asked for max_iterations=2 still got 80 iterations.
        max_iters = role_max_iterations(self.config.role, self.config.max_iterations)
        token_budget = role_budget(self.config.role)
        # v2.2.33: the per-ATTEMPT timeout, clamped below to what is left
        # of the turn budget.
        #
        # It was 240 s, and a live job showed that is a coin flip for a
        # long deliverable: the Copywriter's first two calls for a
        # pricing page both exceeded it, and the third succeeded in
        # under two minutes. A raw call for the same prompt takes ~20 s,
        # so the time is the agentic turn -- adaptive thinking, the tool
        # schema, and a ~1700-token document coming out -- not the
        # model being slow. 420 s gives one call the room it needs.
        per_call_timeout = float(os.environ.get("AGENT_CALL_TIMEOUT", "420"))
        max_retries = int(os.environ.get("AGENT_CALL_RETRIES", "4"))
        # v2.2.33: bound the TURN, not the attempt.
        #
        # The per-attempt timeout was 240 s and the retries were 4, so one
        # stuck model call could block a role for 4 x 240 + (1+2+4) ~= 967 s
        # -- sixteen minutes -- while the stall watchdog could not fire
        # (it was blocked behind the very turn that was stuck).
        #
        # ``turn_budget`` is the total wall-clock time this turn may spend
        # in model calls, across every iteration and every retry,
        # backoff included. The per-attempt timeout is clamped to what is
        # left, so the last attempt of a turn can never overshoot.
        turn_budget = turn_model_budget()
        model_time_spent = 0.0

        # v3.1: deadline check. If the task has a deadline_at and it's
        # in the past, auto-decline and end the loop. The CEO is the
        # only role that should care, but every agent must respect it
        # because they all might be in the loop when the deadline hits.
        #
        # v2.2.16: a job that has already produced something is NOT
        # declined. The FlowSync landing page (1ebf26ea) was written,
        # QC-passed and shipped by the CEO, and then this watchdog
        # declined it because the default 30-minute deadline had passed
        # while the job waited its turn in the QC queue. The task ended
        # "declined" with a finished, reviewed deliverable on disk.
        if self.current_task_id and self.config.role == "CEO":
            cur = self.tasks.get(self.current_task_id)
            if (cur and cur.deadline_at and cur.deadline_at < time.time()
                    and cur.state not in TaskState.terminal()
                    and not task_flow.has_progress(self.tasks, cur.id)):
                reason = f"deadline reached at {cur.deadline_at:.0f} (now={time.time():.0f})"
                # v2.2.357. "declined" means THE COMPANY WILL NOT
                # DO IT. A company whose policy forbids declining
                # does not refuse a job that ran out of time -- the
                # attempt FAILED, and the customer can see that it
                # was tried.
                end_state = TaskState.DECLINED
                if company_policy.company_never_declines(
                        self.config.company_id):
                    end_state = TaskState.FAILED
                    reason += ("; the company's policy forbids "
                               "refusing a job, so the attempt failed")
                log.warning("deadline watchdog: ending %s as %s — %s", cur.id, end_state.value, reason)
                cur.transition(end_state, by="deadline-watchdog", note=reason)
                self.tasks.save(cur)
                # Send a STATUS to OWNER so they know
                try:
                    msg = Message.new(
                        from_role="harness", to_role=OWNER, kind=MessageKind.PING_USER,
                        body={"reason": "deadline reached", "task_id": cur.id,
                              "note": reason},
                        task_id=cur.id, company_id=self.config.company_id,
                    )
                    new_messages.append(msg)
                except Exception:
                    pass
                return _ActResult(new_messages=new_messages, task_complete=True)
        self._run_input_tokens = 0
        self._run_output_tokens = 0
        self._recent_tool_calls = []
        self._recent_idempotent_returns = []
        # v2.2.305: who this role has already answered IN THIS TURN. The
        # send_message tool publishes its own message, so this is the
        # only place that knows it.
        self._responses_sent_this_turn = []
        # v2.2.5: which advisors the CEO has already asked THIS turn.
        # When the set covers Sales+CFO the fan-out is done and the turn
        # ends (see the ceo_fanout_turn_end check in the tool loop).
        self._turn_fanout_targets: set[str] = set()
        # v2.2.9: files written in THIS turn. A worker drafts its
        # deliverable once; re-drafting the same path in the same turn
        # is refused. Reset per turn so a revision (new turn, new
        # qc_feedback) can rewrite the file.
        self._turn_written_paths: set[str] = set()
        # v2.2.32: keep-the-best. How many times each path was drafted in
        # this turn, and which drafts were rejected because they were
        # worse than the draft already on disk. A rejected draft may be
        # rewritten (the model was told what was wrong); a draft that was
        # accepted may not.
        self._turn_draft_attempts: dict[str, int] = {}
        self._turn_draft_rejected: set[str] = set()
        # v2.2.147: THIS turn's round id. A new one every turn, so the
        # ask counter can tell "the same turn" from "a later turn" --
        # and it is a uuid, so a company restart cannot make two turns
        # look like one.
        self._turn_round = uuid.uuid4().hex
        # v2.2.105. The refusals of THIS turn. Reset per turn, because
        # the turn is the unit: a refusal in the last turn is history,
        # and the model may act on it again after it has read the
        # message that explains it.
        self._turn_refusals: dict[str, int] = {}
        # v2.2.247: the count of refused scripts starts again with the
        # turn. A refusal in the last turn is history: the model may
        # have acted on it since.
        self._piece_explore_refusals = 0
        # v2.2.255: the per-response counters start again with the turn.
        self._piece_explore_refusals_in_response = 0
        self._piece_explore_prev_response_refused = False
        # v2.2.250: a refusal from the last turn is history.
        self._handoff_refusal_note = ""
        # v3: track fan-out requests the CEO is making this turn. When
        # the turn ends with >1 outstanding request, we open a barrier.
        self._fan_out_reqs: list[tuple[str, str, str]] = []  # (barrier_id, recipient, task_id)

        # Build context: full agent history (preserved across turns) +
        # the new event as the latest user message.
        # v3: if no event was supplied, drain a wake-up event (the
        # run() loop uses this path when the wakeup wins the race
        # against the inbox). If neither an event nor a wakeup is
        # available, return early.
        if event is None:
            event = self._drain_wakeup()
            if event is None:
                return _ActResult(new_messages=[], task_complete=False)
        ctx = self._build_context(event)
        # v2.2.246: look at the piece's file BEFORE the turn does
        # anything, so the kernel can tell "the file moved" from "the
        # file is still not there".
        (self._piece_file_rel, self._piece_file_abs,
         self._piece_file_start) = self._piece_file_snapshot()
        self._piece_file_piece = self._piece_file_piece_of(
            self._piece_file_rel)

        for i in range(max_iters):
            # v2.2.71: a worker whose subtask is SETTLED has nothing left
            # to do on it. The check is BEFORE the model call, so a
            # finished job costs no tokens and no worker time.
            #
            # Live proof: job 690829a3 shipped at 20:51:27 and the
            # Programmer kept writing until 20:54:52, overwriting the
            # shipped styles.css and app.js.
            settled = self._current_subtask_settled()
            if settled:
                log.info(
                    "turn complete: %s's subtask %s is %s; ending turn.",
                    self.config.role, (self.current_subtask_id or "")[:8],
                    settled,
                )
                self.bus.crutch_counters["subtask_settled_turn_end"] = (
                    self.bus.crutch_counters.get(
                        "subtask_settled_turn_end", 0) + 1
                )
                self._turn_stopped = True
                self._turn_stop_reason = (
                    f"your subtask is {settled}; there is nothing left to do "
                    f"on it"
                )
                break
            # v2.1.9: track the MODEL's inner-loop iteration count for
            # this task. Multiple think_and_act calls may run, and each
            # one resets the local `i` — accumulating at this point lets
            # the force-progress gate fire even when the model iterates
            # inside a single turn and resets `i` to 0 on the next turn.
            self._model_iters_on_task = getattr(self, "_model_iters_on_task", 0) + 1
            self._set_state("calling_tool" if i > 0 else "thinking", f"iteration {i}")
            # v2.2.361. THE CONTRACT STAYS, THE TEACHING GOES.
            tools_schema = self._tool_schema_for_this_room()

            # Per-call timeout + retry on 429/5xx
            resp: ModelResponse | None = None
            last_err: Exception | None = None
            budget_exhausted = False
            # v2.2.359. Did the provider refuse the request for SIZE?
            # The window it named is the window the request has to fit.
            _overflow_window = 0
            _overflow_request = 0
            # v2.2.131: keep the live context under the ceiling before
            # the call. The context grows inside a turn as the model
            # works, and every call re-sends all of it.
            self._compact_context(ctx, tools_schema)
            for attempt in range(max_retries):
                # v2.2.33: never start an attempt the turn cannot afford.
                remaining = turn_budget - model_time_spent
                if remaining <= 0:
                    budget_exhausted = True
                    log.warning(
                        "model time budget exhausted after %d attempt(s): "
                        "%.0fs of %.0fs used",
                        attempt, model_time_spent, turn_budget,
                    )
                    break
                attempt_timeout = min(per_call_timeout, remaining)
                # v2.2.344. WHY THE QUEUE DOES NOT STARVE THE ATTEMPT.
                #
                # The attempt's timeout stays clamped to what is left of
                # the turn's budget -- that is the shipped contract
                # (v2.2.33) and this does not touch it. The queue is not
                # charged to the budget any more (below), so ``remaining``
                # stays LARGE: the attempt's timeout is the full
                # ``per_call_timeout`` (420 s), which comfortably holds a
                # bounded queue wait (90 s) plus the call itself.
                #
                # The one case where the queue can still cut an attempt
                # short is a turn that has genuinely spent its MODEL
                # budget -- and then the turn is nearly over anyway.
                _call_started = time.monotonic()
                try:
                    resp = await asyncio.wait_for(
                        self.model_client.call(
                            model=self.config.preferred_model,
                            messages=ctx,
                            tools=tools_schema if tools_schema else None,
                            thinking_mode=self.config.thinking_mode_override,
                            # v2.2.361. THE REASONING IS PAID FOR OUT OF
                            # THE ROOM. The kernel only asks for no
                            # reasoning once the provider has shown
                            # that it reasons.
                            reasoning_effort=self._reasoning_effort_for_this_room(),
                            model_chain=self.config.model_chain or None,
                            role=self.config.role,
                            # v2.2.133: the model span needs to know
                            # WHICH JOB it belongs to. Without these
                            # two the span lands in the
                            # ``_unattributed`` folder -- labelled, but
                            # not attached to the job a customer is
                            # looking at.
                            task_id=self.current_task_id,
                            company_id=self.config.company_id,
                            # v2.2.141. When a provider refuses the
                            # CREDENTIAL, the kernel is told at once --
                            # so it can stop calling that provider and
                            # tell the operator, instead of spending
                            # the customer's money on retries.
                            on_provider_dead=self._flag_dead_provider,
                        ),
                        timeout=attempt_timeout,
                    )
                    model_time_spent += time.monotonic() - _call_started
                    # v2.2.344. THE KERNEL'S OWN QUEUE IS NOT THE TURN'S
                    # WORK.
                    #
                    # The turn's budget is the MODEL's time: it bounds
                    # what the turn costs the provider and the wall
                    # clock. The time the call spent in the kernel's own
                    # throttle queue is not the model's time -- it is this
                    # company waiting for itself.
                    #
                    # Live proof -- the neuragreet job (0c84157d) on the
                    # v2.2.342 build, 2026-11-23: 195 calls were refused
                    # by the throttle ("no concurrency slot was free
                    # within 90s") and 103 turns died with "900s of 900s
                    # turn budget used", while the provider refused
                    # NOTHING. A job with a dozen agents shares six
                    # slots, and the agents that lost the race paid for
                    # the losing with their turn's WHOLE budget -- so the
                    # job starved itself to death.
                    queued = float(getattr(resp, "queued_seconds", 0.0) or 0.0)
                    if queued > 0:
                        model_time_spent = max(0.0, model_time_spent - queued)
                    break
                except asyncio.TimeoutError as e:
                    model_time_spent += time.monotonic() - _call_started
                    last_err = e
                    log.warning(
                        "model call timeout (attempt %d/%d, %.0fs of %.0fs "
                        "turn budget used): %s",
                        attempt + 1, max_retries, model_time_spent,
                        turn_budget, e,
                    )
                    if attempt < max_retries - 1:
                        model_time_spent += await _sleep_against_budget(
                            2 ** attempt, turn_budget, model_time_spent)
                        continue
                except Exception as e:
                    model_time_spent += time.monotonic() - _call_started
                    # v2.2.344. The same rule on the failure path: the
                    # queue wait is not the turn's work. A call refused by
                    # the THROTTLE never reached the provider at all.
                    queued = float(getattr(e, "queued_seconds", 0.0) or 0.0)
                    if queued > 0:
                        model_time_spent = max(0.0, model_time_spent - queued)
                    last_err = e
                    # v2.2.359. THE REQUEST DID NOT FIT THE PROVIDER.
                    #
                    # The provider refused the request because the request
                    # was BIGGER than its window, and it said how big both
                    # were. That is not an invalid request: it is a
                    # request that can be made smaller, and the kernel
                    # now knows by how much.
                    #
                    # Live proof -- the owner's own server, 2026-11-30:
                    #
                    #   request (4410 tokens) exceeds the available
                    #   context size (4096 tokens)
                    #
                    # The COO's request was 4,410 tokens against a
                    # 4,096-token window. The refusal was classed "invalid
                    # request", the turn ended, the auto-delegation woke
                    # the COO again, and the job sat in coo_assigned for
                    # hours -- putting the same 4,410 tokens on the wire
                    # every fifteen seconds.
                    #
                    # So the window the provider NAMED becomes the budget,
                    # the prompt is built again to fit it, and the call is
                    # retried.
                    if context_overflow(e):
                        _overflow_window, _overflow_request = context_overflow_facts(e)
                        context_budget.remember_provider_window(
                            self.config.preferred_model, _overflow_window,
                            _history_chars(ctx) + _tools_schema_chars(tools_schema),
                            _overflow_request)
                        self._compact_context(ctx, tools_schema)
                        if attempt < max_retries - 1:
                            self._turn_provider_refused = False
                            log.warning(
                                "the request did not fit the provider's "
                                "%s-token window (it was %s tokens); the "
                                "prompt was refitted and the call retried",
                                _overflow_window, _overflow_request)
                            continue
                    # v2.2.286. THE PROVIDER REFUSED THIS TURN.
                    #
                    # Every exception out of the model call is the
                    # provider refusing the request -- a dead key, an
                    # exhausted window, a rate limit, a 500. The worker
                    # did not get its turn, so the hand-over gate must
                    # not charge the worker for the file it never had a
                    # chance to rewrite.
                    #
                    # The flag is set HERE (the one place that talks to
                    # the provider) and read by the hand-over gate, so
                    # there is ONE answer to "did the provider refuse
                    # this turn".
                    self._turn_provider_refused = True
                    # v2.2.141. A DEAD KEY is not a blip.
                    #
                    # The live proof: the OpenAI key depleted mid-job
                    # and the kernel kept calling the provider, because
                    # nothing here could tell "the credential is dead"
                    # from "the network hiccuped". Every retry was
                    # money spent on a key the provider had already
                    # refused.
                    #
                    # So: a refusal that names the CREDENTIAL stops the
                    # turn. It is not retried, and it is flagged.
                    #
                    # v2.2.145. There are TWO refusals now, and they do
                    # different things to the JOB. A refused KEY is
                    # permanent: the key does not fix itself, so the job
                    # behind it is dead and it ENDS (v2.2.144). An
                    # exhausted WINDOW is periodic: the key comes back
                    # on its own, so the job is PARKED and the kernel
                    # resumes it when the provider answers again.
                    #
                    # The verdict is read off the exception when there
                    # is one, so this loop never re-classifies the
                    # error and cannot classify it differently from the
                    # model client that produced it.
                    verdict = ""
                    if isinstance(e, ProviderKeyDead):
                        verdict = str(getattr(e, "verdict", "") or "dead_key")
                    else:
                        verdict = classify_provider_error(e)
                    if verdict in ("dead_key", "periodic"):
                        self._set_state("waiting", f"provider key refused: {e}")
                        await self._flag_dead_provider(e)
                        if verdict == "periodic":
                            # v2.2.145: a limit that resets is not a
                            # dead job. Park it and let it resume.
                            self._park_task_for_periodic_limit(e)
                            _outcome = ("the job is parked and the kernel "
                                        "resumes it by itself when the "
                                        "provider answers again")
                        else:
                            # v2.2.144: a job that cannot even ASK the
                            # provider is DEAD, and a dead job ends.
                            self._fail_task_for_dead_provider(e)
                            _outcome = ("the job ends, because the "
                                        "provider cannot be asked any more")
                        # v2.2.267. A PROVIDER THAT REFUSED IS NOT A
                        # STUCK TURN. The reason and the outcome say
                        # what happened; the run loop does NOT fall
                        # back to "could not make progress ... Auto-
                        # failing the request".
                        return self._end_turn_with_reason(
                            _provider_refusal_reason(e, verdict), _outcome)
                    # Retry on 429/5xx; surface other errors immediately.
                    #
                    # v2.2.141. The classification lives in ONE place
                    # now -- ``model_client.classify_provider_error`` --
                    # so the model client and the agent loop cannot
                    # disagree about what a provider error means.
                    # (It used to be a list of substrings here, and it
                    # had no way to say "the key is dead".)
                    transient = classify_provider_error(e) == "transient"
                    if transient and attempt < max_retries - 1:
                        log.warning("model call transient error (attempt %d/%d): %s", attempt+1, max_retries, e)
                        model_time_spent += await _sleep_against_budget(
                            2 ** attempt, turn_budget, model_time_spent)
                        continue
                    # v2.2.362. THE RETRIES ARE SPENT, BUT THE ERROR IS
                    # STILL WHAT IT WAS.
                    #
                    # The last attempt used to fall through to the
                    # permanent path, which said "the provider refused
                    # the request as invalid; retrying it would repeat
                    # the mistake". That was a statement about a
                    # request the provider NEVER SAW.
                    #
                    # Live proof -- the live company, 2026-11-30, on the
                    # deployed v2.2.361 build: the planner's turn ended
                    # with
                    #
                    #   the provider refused the request as invalid (the
                    #   custom provider is over its request rate and the
                    #   throttle could not get a slot: no concurrency
                    #   slot was free within 90s); retrying it would
                    #   repeat the mistake
                    #
                    # The provider refused NOTHING. The kernel's own
                    # throttle -- the company waiting for itself -- ran
                    # out of time waiting for a concurrency slot, and
                    # that refusal is ALREADY a transient one
                    # (``ProviderThrottleRefused`` carries a 429). It was
                    # retried; the retries ran out; and the turn blamed
                    # the provider for a queue the provider never saw.
                    #
                    # So a transient error that runs out of retries is
                    # still a hiccup, and the turn says THAT: the next
                    # turn picks it up, and the operator is told the
                    # truth about what is slow.
                    if transient:
                        self._set_state("waiting", f"model call failed: {e}")
                        await self._ping_user(
                            f"model call failed for {self.config.role}",
                            str(e)[:200])
                        return self._end_turn_with_reason(
                            f"the provider was busy and the retries are "
                            f"spent ({e}); the next turn picks it up",
                            "the next turn picks it up")
                    # Non-transient: surface to user
                    self._set_state("waiting", f"model call failed: {e}")
                    await self._ping_user(f"model call failed for {self.config.role}", str(e)[:200])
                    # v2.2.267. The turn ended for a reason the kernel
                    # can name, so it names it.
                    return self._end_turn_with_reason(
                        f"the provider refused the request as invalid "
                        f"({e}); retrying it would repeat the mistake")
            if resp is None:
                # v2.2.359. THE REQUEST DID NOT FIT, AND THE JOB SAYS SO.
                #
                # The prompt was refitted as many times as the provider
                # asked, and the request still does not fit. That is a
                # fact about the provider's window -- and a job that
                # cannot be planned is PARKED with the reason, not left
                # to spin on a request that will never fit.
                if _overflow_window:
                    _window_reason = (
                        f"the provider's window is {_overflow_window} tokens and "
                        f"this role's request does not fit it even after the "
                        f"prompt was trimmed to fit")
                    self._park_task_for_a_window_too_small(
                        _overflow_window, _overflow_request)
                    return self._end_turn_with_reason(
                        _window_reason,
                        "the job is parked, and it resumes when the "
                        "provider's window is big enough for the request")
                # v2.2.33: the turn ran out of model time. Say so plainly
                # instead of reporting a generic failure, and tell the
                # owner -- a turn that silently gives up strands the job.
                if budget_exhausted or model_time_spent >= turn_budget:
                    self.bus.crutch_counters["model_time_budget_exhausted"] = (
                        self.bus.crutch_counters.get("model_time_budget_exhausted", 0) + 1
                    )
                    self._set_state("waiting", "model time budget exhausted")
                    await self._ping_user(
                        f"model time budget exhausted for {self.config.role}",
                        f"the turn used its whole {turn_budget:.0f}s model "
                        f"budget ({max_retries} attempts).",
                    )
                    # v2.2.267. The turn ran out of TIME, not out of
                    # ideas, and it says so.
                    _budget_reason = (
                        f"the turn used its whole {turn_budget:.0f}s model "
                        f"budget ({max_retries} attempts)")
                    # v2.2.345. A TURN THAT ENDS MUST NOT LEAVE ITS PIECE
                    # RUNNING.
                    #
                    # The turn ran out of TIME and returned from inside the
                    # model loop -- so it never reached the end-of-turn
                    # gates below (the hand-over gate, the force-progress
                    # gate, the piece recovery). The piece it was working
                    # on stayed `running`, and a piece in `running` means
                    # "a worker is on it".
                    #
                    # Live proof -- the Beacon & Form eval job (c7bee7d6),
                    # measured 2026-11-24: the Programmer's turn ran out
                    # of its 900 s budget, its piece stayed `running`, and
                    # the job sat in qc_review for 55 minutes. The
                    # delivery gate refused to ship (a piece QC has not
                    # ruled on) and the stall watchdog saw nothing to do
                    # (a running piece with no file and no declared path),
                    # so nothing moved -- with a complete, QC-passed
                    # deliverable sitting on disk.
                    #
                    # So the turn ends the SAME way a normal turn ends:
                    # the work is on disk -> the kernel hands it to the
                    # reviewer; the work is NOT on disk -> the piece is
                    # failed with the reason, so the COO re-plans it.
                    try:
                        _handed = await self._hand_off_code_deliverable(event)
                    except Exception:  # noqa: BLE001
                        log.exception("could not hand over the deliverable "
                                      "of %s after the budget ran out",
                                      str(self.current_subtask_id or "")[:8])
                        _handed = False
                    if not _handed:
                        try:
                            await self._settle_a_piece_left_running(
                                _budget_reason, new_messages)
                        except Exception:  # noqa: BLE001
                            log.exception("could not settle the piece %s left "
                                          "running by the budget",
                                          str(self.current_subtask_id or "")[:8])
                    return self._end_turn_with_reason(
                        _budget_reason, new_messages=new_messages)
                # All retries exhausted
                self._set_state("waiting", f"model call failed after {max_retries} attempts: {last_err}")
                await self._ping_user(f"model call failed for {self.config.role} after retries", str(last_err)[:200] if last_err else "")
                # v2.2.267. The provider did not answer. It says so.
                return self._end_turn_with_reason(
                    f"the provider did not answer after {max_retries} "
                    f"attempts ({last_err})")

            # Track budget
            self._run_input_tokens += resp.usage.input_tokens
            self._run_output_tokens += resp.usage.output_tokens
            _spend = self._run_input_tokens + self._run_output_tokens
            _rb_base = role_budget(self.config.role)
            _cap = effective_cap(self.bus, self.config.role, self.current_task_id)
            if _spend > _cap:
                # v2.2.2b auto-extension: don't kill a job just because of cost.
                # If the agent is making real progress, bump the per-task
                # budget and continue. Only break when it has truly stalled.
                _results = getattr(self, "_recent_tool_call_results", None) or []
                _has_progress = any(
                    isinstance(r, dict) and "error" not in r for r in _results[-6:]
                )
                _room = BUDGET_HARD_CAP - (_rb_base + task_extra(
                    self.bus, self.config.role, self.current_task_id))
                if _has_progress and _room >= BUDGET_AUTO_EXTEND:
                    add_task_extra(
                        self.bus, self.config.role, self.current_task_id, BUDGET_AUTO_EXTEND)
                    self.bus.crutch_counters["budget_auto_extend"] = (
                        self.bus.crutch_counters.get("budget_auto_extend", 0) + 1
                    )
                    log.info(
                        "v2.2.2b auto-extension: role=%s task=%s +%d (progress, spend=%d)",
                        self.config.role, (self.current_task_id or "?")[:8],
                        BUDGET_AUTO_EXTEND, _spend,
                    )
                    continue
                log.warning(
                    "v2.2.2 budget guard break: role=%s iter=%d in=%d out=%d "
                    "base=%d cap=%d hardcap=%d progress=%s",
                    self.config.role, i, self._run_input_tokens,
                    self._run_output_tokens, _rb_base, _cap, BUDGET_HARD_CAP,
                    _has_progress,
                )
                self._set_state(
                    "waiting",
                    f"role budget guard: spent {_spend} of {_cap} tokens "
                    f"(role={self.config.role}, progress={_has_progress})",
                )
                break
                self._set_state("waiting", f"role budget guard: hit {_cap} tokens for role {self.config.role}")
                break

            self.meter.record(
                self.config.role,
                resp.model or self.config.preferred_model,
                resp.usage,
                cost_credits=_credits_for(resp.usage),
            )

            # v2.2.385. THE PROVIDER COUNTED THE REQUEST. THAT IS THE RATIO.
            #
            # The kernel's own constant (2.0 chars per token) is a guess,
            # and a guess that is half the truth costs the product half of
            # the provider's window: on the operator's own round-3 job the
            # reviewer was shown 7,245 of a file's 16,858 characters and
            # refused to rule on a CORRECT deliverable.
            #
            # The provider reports the token count of every request it
            # takes, and the kernel knows how many characters it sent. So
            # the ratio is measured instead of guessed -- the same
            # principle as v2.2.359: the provider is the authority on its
            # own window, and on how it counts.
            try:
                _prompt_tokens = int(
                    getattr(getattr(resp, "usage", None), "input_tokens", 0)
                    or 0)
                if _prompt_tokens > 0:
                    context_budget.remember_provider_ratio(
                        self.config.preferred_model,
                        _history_chars(ctx) + _tools_schema_chars(tools_schema),
                        _prompt_tokens)
            except Exception:  # noqa: BLE001 -- a fact is never a crash
                pass

            # CRITICAL: append the FULL assistant message to history.
            # Preserve reasoning_details and tool_calls so the reasoning
            # chain stays intact across turns.
            assistant_msg: dict[str, Any] = {"role": "assistant"}
            if resp.text:
                assistant_msg["content"] = resp.text
            else:
                assistant_msg["content"] = ""
            if resp.tool_calls:
                assistant_msg["tool_calls"] = [
                    {
                        "id": _tool_call_id(i, idx),
                        "type": "function",
                        "function": {
                            "name": tc.name,
                            "arguments": json.dumps(tc.arguments, ensure_ascii=False),
                        },
                    }
                    for idx, tc in enumerate(resp.tool_calls)
                ]
            # Carry any extra fields the provider returned (reasoning_details, etc.)
            for k, v in (resp.extra or {}).items():
                assistant_msg[k] = v
            self._append_history(ctx, assistant_msg)

            # v2.2.52: a response the provider CUT OFF is not a finished
            # turn. The provider says so in ``finish_reason`` and the
            # loop used to ignore it: the worker believed it had
            # finished, wrote a file that stopped mid-sentence, and
            # handed it over. Nobody noticed until a human read the
            # document.
            #
            # Live symptom: the BlueWave API client stopped mid-table
            # in "## Configuration" -- 23 KB of good document and then
            # nothing. The QC caught it only after the hand-off, and by
            # then the job had burned two and a half hours.
            #
            # This is a MODEL behaviour, not kernel bookkeeping, so it
            # counts against the quality budget like one.
            # v2.2.156: A CUT-OFF ANSWER THAT CARRIES A USABLE CALL IS
            # NOT THROWN AWAY.
            #
            # Live, on the deployed v2.2.155 build (task 9707f4b6, the
            # Tico Coffee brew calculator): the COO's planning response
            # ran into the provider's 16,000-token output cap and came
            # back TRUNCATED -- and it carried a COMPLETE submit_plan
            # call. (The v2.2.155 chain keeps a cut-off answer exactly
            # when it carries a usable action, and this one was kept:
            # it is this branch that fired, not the chain.)
            #
            # The agent threw that call away: this branch ended the
            # model iteration with ``continue``, BEFORE the block that
            # executes tool calls. So the plan never landed. The turn
            # then went looking for files it had never been given
            # (read_file "README.md" -> not found, "jobs/" -> is a
            # directory, twice), hit the four-consecutive-errors guard,
            # and the job died in "coo_assigned" with no pieces at all.
            #
            # A CALL IS NOT HALF A CALL. When the cut-off answer carries
            # one, the kernel executes it FIRST and asks for the rest of
            # the answer AFTER the tool result -- so the message order
            # stays the one the provider's contract requires:
            # assistant(tool_calls) -> tool(result) -> user(continuation).
            #
            # When the cut-off answer carries NO usable call (the v2.2.52
            # case: the model burned the budget THINKING and never got to
            # the call), nothing happened, and the agent keeps telling the
            # worker it was cut off. That path is UNCHANGED.
            cut_off_with_action = False
            if _is_truncated(getattr(resp, "finish_reason", "")):
                self._truncations = getattr(self, "_truncations", 0) + 1
                self.bus.crutch_counters["model_response_truncated"] = (
                    self.bus.crutch_counters.get("model_response_truncated", 0) + 1
                )
                log.warning(
                    "%s: the model response was cut off by %s (truncation %d)",
                    self.config.role,
                    _cut_off_cause(getattr(resp, "finish_reason", "")),
                    self._truncations,
                )
                if self._truncations > MAX_TURN_TRUNCATIONS:
                    # The model keeps getting cut off. End the turn with
                    # a reason instead of looping, and let the QC judge
                    # what is on disk.
                    self._turn_stopped = True
                    self._turn_stop_reason = (
                        f"the model response was cut off by "
                        f"{_cut_off_cause(getattr(resp, 'finish_reason', ''))} "
                        f"{self._truncations} times")
                    self._set_state("waiting", self._turn_stop_reason)
                    break
                # v2.2.361. THE ANSWER GETS THE ROOM.
                #
                # The answer was cut off: the room was too small for the
                # work. The kernel gives up the TEACHING -- one step at
                # a time -- and the next attempt gets the room back.
                # The reasoning goes first: it is the biggest thing in
                # the room, and it is not the work.
                self._give_the_room_back(resp)
                if _has_usable_action(resp):
                    # The call is GOOD. Run it before asking for the rest
                    # of the answer.
                    cut_off_with_action = True
                    self.bus.crutch_counters["cut_off_action_executed"] = (
                        self.bus.crutch_counters.get("cut_off_action_executed", 0) + 1
                    )
                    log.warning(
                        "%s: the cut-off response carried a usable call (%s); "
                        "executing it before asking for a continuation",
                        self.config.role,
                        ", ".join(tc.name for tc in (resp.tool_calls or [])),
                    )
                else:
                    self._append_history(ctx, {
                        "role": "user",
                        "content": _CUT_OFF_CONTINUATION.format(
                            cause=_cut_off_cause(
                                getattr(resp, "finish_reason", ""))),
                    })
                    self._set_state(
                        "talking", "response cut off by " + _cut_off_cause(
                            getattr(resp, "finish_reason", "")))
                    continue

            # Stuck detection
            if resp.has_tool_calls:
                for tc in resp.tool_calls:
                    self._recent_tool_calls.append(
                        (tc.name, json.dumps(tc.arguments, sort_keys=True), i))
                if len(self._recent_tool_calls) > 8:
                    self._recent_tool_calls = self._recent_tool_calls[-8:]
                # v2.2.14: a repeat only counts when the calls come from
                # SEPARATE model iterations.
                #
                # A single model response can contain several tool calls,
                # and MiniMax does sometimes return three IDENTICAL
                # read_file calls in one response. That is redundancy,
                # not a loop. The old key did not carry the iteration, so
                # the guard counted them as three repeats and ended the
                # turn -- before the QC could send its verdict, so the
                # job could never ship. Live failure: the QC read the
                # Bolt brand voice file three times in one response and
                # the turn was killed with no verdict.
                # v3.8: read_file and run_python are LEGITIMATELY re-callable
                # (re-read after a write, re-run after a state change).
                # Don't trip the stuck detector on them. Only fire on
                # tools that should be one-shot (write_file, update_task,
                # send_message).
                non_repeatable = {"write_file", "update_task", "send_message",
                                  "submit_plan", "create_subtask", "ping_user"}
                if _repeat_call_detected(self._recent_tool_calls,
                                          non_repeatable, 2):
                    log.warning("stuck detection: %s called the same tool 3x in a row: %s",
                                self.config.role, self._recent_tool_calls[-1][0])
                    self._set_state("waiting", f"stuck: same tool call 3x ({self._recent_tool_calls[-1][0]})")
                    break
                # v2.2.4: repeat guard for the loop-prone read tools.
                # read_file / read_messages / run_python are excluded from
                # the rule ABOVE because re-reading after a write is legal.
                # But re-reading the SAME path with the SAME args N times
                # IN A ROW is never legal: a legitimate re-read is always
                # separated by a different call (the write that changed
                # the file). Live bug this fixes: the CFO called
                # read_file("meter.json") 423 times with identical args on
                # task b1314651, burning the whole 12-call tool budget
                # without ever sending its quote — the CEO's barrier then
                # timed out 3x and the job was ABANDONED.
                repeat_prone = {"read_file", "read_messages", "run_python"}
                if _repeat_call_detected(self._recent_tool_calls,
                                          repeat_prone, 3):
                    log.warning("stuck detection: %s called the same read tool 3x in a row: %s",
                                self.config.role, self._recent_tool_calls[-1][0])
                    self.bus.crutch_counters["repeat_prone_guard"] = (
                        self.bus.crutch_counters.get("repeat_prone_guard", 0) + 1
                    )
                    # v2.2.30: a read of a file the kernel ALREADY put
                    # into the assignment is provably pointless, and
                    # ending the turn there strands the job.
                    #
                    # Live symptom: the Tico logo revision. The Designer
                    # read the draft three times, the guard fired, the
                    # turn ended, and the subtask stayed "running"
                    # forever -- the job could neither finish nor fail.
                    #
                    # But the guard is also what stopped the CFO from
                    # calling read_file("meter.json") 423 times, so it
                    # must still end the turn for a read the agent
                    # actually NEEDS. The difference is knowable: the
                    # kernel knows which file it handed the agent
                    # inline.
                    if _read_is_inline_draft(self._recent_tool_calls,
                                             self._inline_draft_paths):
                        # v3.9: THE GUIDANCE IS CAPPED.
                        #
                        # The guidance below is a correction, and the
                        # model may need one. But a correction the
                        # model IGNORES is not information: the guard
                        # used to fire as often as the model repeated
                        # itself, and each firing only repeated the
                        # same sentence.
                        #
                        # Live proof: the Tico Coffee revision (task
                        # fd52ea79, piece bb885f64). The worker read
                        # styles.css 15 times in 18 model iterations,
                        # the guard fired SIX times, and the turn ran
                        # to the tool cap (30) with the change made on
                        # disk and never handed over.
                        #
                        # So the guidance is given AT MOST TWICE in one
                        # turn. The THIRD time the guard fires on the
                        # inline path, the turn ENDS -- with a reason,
                        # so the log says WHY it ended.
                        #
                        # The turn that ends this way is NOT a model
                        # failure: it adds nothing to the error counter
                        # and it does not trip the consecutive-error
                        # wire -- the same rule the other turn-stop
                        # reasons follow.
                        if self._inline_read_guidance >= _INLINE_READ_GUIDANCE_MAX:
                            log.warning(
                                "turn ended after stop reason: %s (%s)",
                                "repeat guard: the model kept re-reading a "
                                "file whose content is already in its "
                                "assignment", self.config.role,
                            )
                            self._turn_stopped = True
                            self._turn_stop_reason = (
                                "repeat guard: the model kept re-reading a "
                                "file whose content is already in its "
                                "assignment"
                            )
                            self._set_state("waiting", self._turn_stop_reason)
                            break
                        self._inline_read_guidance += 1
                        try:
                            self._append_history(ctx, {
                                "role": "user",
                                "content": (
                                    "Do NOT call read_file again -- that file's "
                                    "content is already in your context (the "
                                    "assignment carries the previous draft "
                                    "inline). Your next tool call must be "
                                    "write_file, writing the deliverable to the "
                                    "pinned output_path. Then update_task("
                                    "subtask_id, \"delivered\") and "
                                    "send_message(to=\"QC\", kind=\"request\", "
                                    "body={\"deliverable_path\": <that path>})."
                                ),
                            })
                        except Exception:  # noqa: BLE001
                            pass
                        # Reset the window so the guard needs three NEW
                        # repeats before it speaks again.
                        self._recent_tool_calls = []
                        continue
                    self._turn_stopped = True
                    self._turn_stop_reason = (
                        f"repeat guard: same {self._recent_tool_calls[-1][0]} call 3x in a row"
                    )
                    self._set_state("waiting", self._turn_stop_reason)
                    break

            if resp.has_tool_calls:
                # v3.6: hard cap on tool calls per turn. Counts across
                # all model iterations in this turn. Stops a runaway
                # model from looping on the same tool.
                tool_calls_this_turn = getattr(self, "_tool_calls_this_turn", 0)
                max_tc = self.config.max_tool_calls_per_turn
                # v2.2.165: the POSITION of the call in the response, so
                # two identical calls in one response keep DIFFERENT ids.
                for tc_idx, tc in enumerate(resp.tool_calls):
                    # v3.6: "make stop real" — if this turn is already
                    # stopped (e.g. after submit_plan or after the COO
                    # sent its reply), reject any further tool calls.
                    #
                    # v2.2.162: EXCEPT the tool that records the role's
                    # contribution. The QC sends its verdict to the CEO
                    # and calls ``qc_verdict`` in the same turn; the
                    # send ends the turn, and the guard then threw the
                    # recording away -- so the piece never got a
                    # verdict and the job waited 16.6 minutes for the
                    # stall watchdog to ask again. Live proof: the Tico
                    # Coffee job ``122636d1`` on the v2.2.161 build.
                    #
                    # Both recording tools are idempotent, so letting
                    # them through cannot double a verdict or a plan.
                    if self._turn_stopped and tc.name not in _RECORDING_TOOLS:
                        out = {
                            "error": (
                                f"turn already stopped ({self._turn_stop_reason}); "
                                f"you must end your turn NOW. Do not call more tools."
                            )
                        }
                        tool_result_content = json.dumps(out)[:8000]
                        self._append_history(ctx, {
                            "role": "tool",
                            "tool_call_id": _tool_call_id(i, tc_idx),
                            "content": tool_result_content,
                        })
                        # Also surface to DASHBOARD for visibility
                        try:
                            await self.bus.publish(Message.new(
                                from_role=self.config.role,
                                to_role="DASHBOARD",
                                kind=MessageKind.TOOL_CALL,
                                body={"tool": tc.name, "args": tc.arguments,
                                      "result": _safe(out), "rejected": True},
                                task_id=self.current_task_id,
                                company_id=self.config.company_id,
                            ))
                        except Exception:
                            pass
                        continue
                    # v2.2.71: a worker whose subtask is SETTLED has
                    # nothing left to do on it.
                    #
                    # The subtask is settled when the QC has ruled on it
                    # (passed, failed) or it was replaced by a revision
                    # (superseded). A worker that keeps working after
                    # that is not doing the job -- it is rewriting files
                    # nobody will read, burning the shared worker pool,
                    # and, worst of all, writing into a job that has
                    # ALREADY SHIPPED.
                    #
                    # Live proof: job 690829a3. The QC passed the
                    # Programmer's file at 20:51:16 and the job shipped
                    # at 20:51:27. The Programmer kept writing until
                    # 20:54:52 -- it overwrote styles.css and app.js
                    # AFTER the customer had been told "Shipped", and the
                    # archive stopped matching the files on disk.
                    #
                    # The check is on the SUBTASK, not on the task: the
                    # CEO ships a task and then sends the owner the
                    # "Shipped" message, and a task-level check would
                    # stop that message from ever being sent.
                    settled = self._current_subtask_settled()
                    if settled:
                        log.info(
                            "turn complete: %s's subtask %s is %s; ending turn.",
                            self.config.role, (self.current_subtask_id or "")[:8],
                            settled,
                        )
                        self.bus.crutch_counters["subtask_settled_turn_end"] = (
                            self.bus.crutch_counters.get(
                                "subtask_settled_turn_end", 0) + 1
                        )
                        self._turn_stopped = True
                        self._turn_stop_reason = (
                            f"your subtask is {settled}; there is nothing left "
                            f"to do on it"
                        )
                        break
                    self._set_state("calling_tool", f"tool: {tc.name}")
                    if tc.name in REAL_WORK_TOOLS:
                        real_work_done += 1
                    # v2.2.247: THE WORKER MAY NOT EXPLORE INSTEAD OF
                    # WRITING. A script cannot produce the file the piece
                    # owes, so once the kernel has said "your file is not
                    # there", running another script is REFUSED -- with
                    # the one thing to do instead.
                    _explore_refusal = await self._piece_file_explore_refusal(tc)
                    if _explore_refusal is not None:
                        out = _explore_refusal
                        # v2.2.255. THE MODEL MUST SEE THE REFUSAL BEFORE
                        # THE TURN ENDS.
                        #
                        # The turn used to end HERE -- inside the tool loop,
                        # before the refusal was appended to the history --
                        # so the model saw the first refusal and never got
                        # to act on it, and the second refusal was never in
                        # its context at all.
                        #
                        # The kernel already knows this rule: v2.2.153, on
                        # the plan-lock refusal -- "ending the turn on the
                        # same tool call that delivered it means the model
                        # never gets to act on it."
                        #
                        # Live proof -- the LumiGreet job (8d350c8a), the
                        # piece for tests/integration/api.test.ts: four
                        # refusals in one turn, no write_file, and the
                        # worker's turn ended with the refusal in the
                        # kernel's hand and not in the model's.
                        #
                        # So the refusal is counted and the turn CONTINUES:
                        # the model gets the refusal in its context, and the
                        # turn ends later -- after a whole RESPONSE in which
                        # the model saw a refusal and still ran a script.
                        self._piece_explore_refusals += 1
                        self._piece_explore_refusals_in_response += 1
                    else:
                        # v2.2.319. A CUT-OFF RESPONSE MAY NOT WRITE THE
                        # DELIVERABLE.
                        #
                        # The response was cut off, so the ARGUMENTS of the
                        # call are what the cut damaged: the provider closed
                        # the JSON, so a half-written file arrives as a
                        # valid string that stops in the middle of a line.
                        # Writing it would put a broken file where the
                        # customer expects a finished one -- and NOTHING
                        # can see it, because the package check asks
                        # whether the file is THERE, and it IS there.
                        #
                        # So the write is REFUSED and the refusal names the
                        # one thing to do instead. A READ is still allowed
                        # (v2.2.156): a half-read file is still the file.
                        if (cut_off_with_action
                                and tc.name in _CUT_OFF_WRITE_TOOLS):
                            out = _cut_off_write_refusal(
                                tc, _cut_off_cause(
                                    getattr(resp, "finish_reason", "")))
                        else:
                            out = await self._execute_tool(tc, event)
                    # v2.2.246: THE TURN MUST END WITH ITS FILE.
                    #
                    # A successful tool call is not PROGRESS when the
                    # file this piece owns did not move. The worker used
                    # to spend a whole turn running scripts and printing
                    # their output -- 385 run_python calls and NOT ONE
                    # write_file on the LumiGreet job -- and the kernel
                    # counted every one of them as progress (v2.2.9), so
                    # nothing ever said "the file is still not there".
                    #
                    # So the kernel measures the FILE, and says so IN THE
                    # TOOL RESULT, where the model is already reading.
                    out, _file_moved = await self._apply_piece_file_note(out)
                    if isinstance(out, dict) and out.get("note"):
                        try:
                            self.bus.crutch_counters["piece_file_missing"] = (
                                self.bus.crutch_counters.get(
                                    "piece_file_missing", 0) + 1)
                        except Exception:  # noqa: BLE001
                            pass
                    # v2.2.9: a successful tool call means the turn made
                    # progress, even if the turn is force-ended afterwards
                    # (submit_plan ends the turn without new messages).
                    #
                    # v2.2.246: ...unless the piece's file did not move.
                    if not (isinstance(out, dict) and out.get("error")):
                        made_progress = made_progress or _file_moved
                    # v2.2.126: A DELIVERABLE IS WRITTEN, THEN DELIVERED.
                    #
                    # The hand-over waited for the END of the turn, so a
                    # worker that had already produced its artifact kept
                    # producing: the Marigold Press cover job generated
                    # TWENTY-EIGHT renders for one cover -- twenty-eight
                    # paid-for images, one of them delivered -- and only
                    # the tool cap ended the turn.
                    #
                    # So the kernel watches the DECLARED deliverable
                    # between tool calls. When the file has STOPPED
                    # CHANGING, the worker has finished with it and the
                    # reviewer is asked to look NOW. And the number of
                    # times the worker may REPLACE it is capped, because
                    # every replacement is another artifact the customer
                    # is paying for.
                    if (self.config.role in self._DELIVERABLE_ROLES
                            and self.current_task_id
                            and not self._handed_mid_turn
                            and not (isinstance(out, dict) and out.get("error"))):
                        settled, replaced = await self._watch_deliverable()
                        # v2.2.130: the cap that bounds the customer's
                        # money is read from the JOB, not from this
                        # turn's counter. The turn counter is what the
                        # worker did in THIS turn; the job counter is
                        # what the customer has paid for so far.
                        _job_renders = replaced
                        _store = getattr(self, "tasks", None)
                        if _store is not None and self.current_task_id:
                            try:
                                _job_renders = _store.job_render_count(
                                    self.current_task_id)
                            except Exception:  # noqa: BLE001
                                _job_renders = replaced
                        if settled or job_render_cap_reached(_job_renders):
                            if await self._hand_off_deliverable_on_disk(event):
                                self._handed_mid_turn = True
                                self._turn_stopped = True
                                self._turn_stop_reason = (
                                    "the deliverable is on disk and no longer "
                                    "changing; handing it to the reviewer")
                                break
                            # v2.2.250: the hand-over was REFUSED. The model
                            # is right there -- it must be told WHY, in the
                            # tool result it is about to read. The note to
                            # the worker's inbox only reaches it in the NEXT
                            # turn, and in this turn the model just saw a
                            # tool call that did nothing.
                            if self._handoff_refusal_note:
                                out = {"note": self._handoff_refusal_note, **out}
                                self._handoff_refusal_note = ""
                    # v3.6: increment per-turn tool call counter
                    tool_calls_this_turn += 1
                    self._tool_calls_this_turn = tool_calls_this_turn
                    if tool_calls_this_turn > max_tc:
                        log.warning(
                            "tool cap: %s hit %d tool calls in this turn (cap=%d); "
                            "forcibly ending the turn to prevent a loop.",
                            self.config.role, tool_calls_this_turn, max_tc,
                        )
                        self.bus.crutch_counters["max_tool_calls_cap"] += 1
                        self._turn_stopped = True
                        self._turn_stop_reason = f"tool cap hit ({max_tc})"
                    # v2.2.5: the CEO's fan-out is a ONE-SHOT step in the
                    # v3 workflow ("FAN OUT ... make both calls ... Then
                    # END TURN"). The model was not ending the turn: it
                    # re-sent to Sales and CFO over and over, so Sales
                    # produced three conflicting verdicts for one brief
                    # (YELLOW, GREEN, YELLOW) and the winner of that race
                    # decided the job. Enforce the contract structurally
                    # instead of hoping the prompt is followed: once the
                    # CEO has asked BOTH Sales and CFO for this task, the
                    # turn ends and the harness wakes the CEO with
                    # barrier_complete.
                    if (self.config.role == "CEO"
                            and tc.name == "send_message"
                            and isinstance(out, dict) and out.get("sent")
                            and not out.get("error")):
                        target = str(tc.arguments.get("to", "")).title()
                        if target in ("Sales", "CFO"):
                            self._turn_fanout_targets.add(target)
                            # v2.2.125: the fan-out is complete when the CEO
                            # has asked EVERY advisor this company STAFFS --
                            # not a hardcoded Sales+CFO. A company that staffs
                            # no Sales agent used to wait for a ghost: the
                            # turn burned its iteration cap and the job
                            # stalled in "quoting" with the customer's money
                            # already spent on a quote that arrived late.
                            wanted = set(self.bus.advisor_roles())
                            if wanted and wanted <= self._turn_fanout_targets:
                                asked = ", ".join(sorted(wanted))
                                log.warning(
                                    "CEO fan-out complete for task %s "
                                    "(asked %s); ending the turn so the "
                                    "barrier can collect the replies.",
                                    (self.current_task_id or "")[:8],
                                    asked,
                                )
                                self.bus.crutch_counters["ceo_fanout_turn_end"] = (
                                    self.bus.crutch_counters.get(
                                        "ceo_fanout_turn_end", 0) + 1
                                )
                                self._turn_stopped = True
                                self._turn_stop_reason = (
                                    f"CEO fan-out complete (asked {asked})"
                                )
                    # v2.2.5: a turn ends when the agent sends the message
                    # that completes its role's contribution.
                    #
                    # Every role prompt already says "End your turn. Do not
                    # iterate." The model did not comply. Live trace on
                    # task d299559c: the CFO sent a NEW quote on every
                    # iteration -- $450, $305, $450, $395, $430, $650 --
                    # nine quotes for one request, each with a different
                    # price. The CEO could not tell which one was real.
                    #
                    # Two send shapes end a turn:
                    #   * kind="response"  -- the agent's verdict/quote/
                    #     summary back to the CEO or OWNER (Sales, CFO, QC,
                    #     and the COO's "I cannot plan this" error).
                    #   * to="QC"          -- the worker's deliverable
                    #     report, always the last step of a worker's flow.
                    #
                    # The CEO is unaffected: its fan-out is kind="request"
                    # to Sales/CFO and is handled by the rule above.
                    # v2.2.15: qc_verdict is the QC's contribution, so it
                    # ends the QC's turn the same way a response does.
                    # Without this the QC called qc_verdict three times
                    # in a row (each with slightly different notes) and
                    # the CEO got three verdicts for one deliverable.
                    if (tc.name == "qc_verdict"
                            and isinstance(out, dict)
                            and not out.get("error")
                            and out.get("verdict")):
                        if os.environ.get("AGENT_TURN_END_ON_SEND", "1") != "0":
                            log.info("turn complete: %s recorded a verdict; ending turn.",
                                     self.config.role)
                            self.bus.crutch_counters["role_turn_end_on_send"] = (
                                self.bus.crutch_counters.get(
                                    "role_turn_end_on_send", 0) + 1
                            )
                            self._turn_stopped = True
                            self._turn_stop_reason = "role contribution sent (verdict -> CEO)"
                    # v2.2.305: DID THIS ROLE ALREADY ANSWER, IN THIS TURN?
                    #
                    # The send_message tool publishes its message to the
                    # bus ITSELF (tools.py::_send_message), so that message
                    # never appears in ``new_messages`` -- the kernel has
                    # to REMEMBER that it was sent, or a later prose answer
                    # would be published as a SECOND answer to the same
                    # requester. That is the conflicting-verdict bug
                    # v2.2.5 was built to kill.
                    if (tc.name == "send_message"
                            and isinstance(out, dict) and out.get("sent")
                            and not out.get("error")
                            and str(tc.arguments.get("kind", "")).lower()
                            == "response"):
                        self._responses_sent_this_turn.append(
                            str(tc.arguments.get("to", "")))
                    if (tc.name == "send_message"
                            and isinstance(out, dict) and out.get("sent")
                            and not out.get("error")
                            and os.environ.get("AGENT_TURN_END_ON_SEND", "1") != "0"):
                        send_kind = str(tc.arguments.get("kind", "request")).lower()
                        send_to = str(tc.arguments.get("to", "")).title()
                        if send_kind == "response" or send_to == "QC":
                            log.info(
                                "turn complete: %s sent %s to %s; ending turn.",
                                self.config.role, send_kind, send_to,
                            )
                            self.bus.crutch_counters["role_turn_end_on_send"] = (
                                self.bus.crutch_counters.get(
                                    "role_turn_end_on_send", 0) + 1
                            )
                            self._turn_stopped = True
                            self._turn_stop_reason = (
                                f"role contribution sent ({send_kind} -> {send_to})"
                            )
                    # v2.2.76: a refusal that says "stop and wait" is a
                    # CORRECTION, not a model failure.
                    #
                    # Two kernel refusals say it: the open BARRIER ("you
                    # already sent to Sales in this turn") and the
                    # worker-GUIDANCE cap ("you have already sent 7
                    # instructions to COO"). Both used to come back as
                    # errors, and an error counts toward the
                    # 4-consecutive-errors tripwire -- so a CEO that
                    # re-fanned out, or an orchestrator that kept
                    # correcting its worker, collected four refusals and
                    # the tripwire killed its turn.
                    #
                    # Live proof: the Verdem Coffee job. The CEO's
                    # fan-out refusals at 22:09:01 and the guidance-cap
                    # refusals at 22:17:48 - 22:20:16 each killed a turn,
                    # and the job stalled in "quoting" and then in
                    # "in_progress".
                    #
                    # So the refusal ends the turn (the harness wakes the
                    # agent when the replies land) and it does NOT count
                    # toward the tripwire.
                    if isinstance(out, dict) and out.get("stop_and_wait"):
                        self.bus.crutch_counters["stop_and_wait_turn_end"] = (
                            self.bus.crutch_counters.get(
                                "stop_and_wait_turn_end", 0) + 1
                        )
                        self._turn_stopped = True
                        self._turn_stop_reason = (
                            f"waiting on {out.get('waiting_on') or 'a reply'}"
                        )
                    # v2.2.105. A REFUSAL THE MODEL REPEATS IS NOT
                    # INFORMATION.
                    #
                    # Live proof: the landing-page job c2dc804d. The
                    # worker wrote index.html and then wrote it again,
                    # three more times; the kernel refused it three more
                    # times; and every refusal was a whole document
                    # generation (a 6 KB HTML page) spent on an action
                    # the kernel had already refused. The missing-files
                    # message sat in the worker's inbox, unread, for the
                    # whole turn, so nothing in the turn ever pointed at
                    # the file that did not exist yet.
                    #
                    # The 4-consecutive-errors tripwire is too slow for
                    # this: it lets the model burn four whole documents
                    # on one action it has already been told to stop
                    # doing. So the SECOND refusal of the SAME action
                    # ends the turn NOW, and the next wake-up -- the
                    # queued missing-files message -- drives a DIFFERENT
                    # action.
                    #
                    # The FIRST refusal does NOT end the turn. One
                    # correction is a correction, not a loop: the model
                    # may simply have got the path slightly wrong, and
                    # a turn that ends on the first refusal would kill
                    # the worker that is one edit away from finishing.
                    #
                    # The action is the tool plus the PATH. A write_file
                    # to the same path twice is the same action; a
                    # write_file to a DIFFERENT path is progress -- a
                    # worker that writes the stylesheet after being
                    # refused for the page is doing the job, and it is
                    # allowed to continue.
                    _refused_key = _refusal_action_key(tc, out)
                    if _refused_key:
                        _refusals = getattr(self, "_turn_refusals", None)
                        if _refusals is None:
                            _refusals = {}
                            self._turn_refusals = _refusals
                        _refusals[_refused_key] = (
                            _refusals.get(_refused_key, 0) + 1)
                        if _refusals[_refused_key] >= 2:
                            log.warning(
                                "turn ended after stop reason: the same "
                                "action was refused twice (%s) (%s)",
                                _refused_key, self.config.role,
                            )
                            # No crutch counter here: the counter registry
                            # is a fixed list (an unregistered counter is
                            # dropped on restart, and a NEW key would
                            # change that list), and this rule is already
                            # visible in the log line above.
                            self._turn_stopped = True
                            self._turn_stop_reason = (
                                f"the same action was refused twice "
                                f"({_refused_key})")
                            break
                    # v3.8: stall detection. If the same tool + same
                    # idempotent return fires 2x in a row, the model is
                    # in a "I don't know what to do" loop. Force turn
                    # stop.
                    if (isinstance(out, dict)
                            and (out.get("already_submitted")
                                 or out.get("already_exists"))):
                        recent = getattr(self, "_recent_idempotent_returns", None)
                        if recent is None:
                            recent = []
                            self._recent_idempotent_returns = recent
                        recent.append((tc.name, json.dumps(out, sort_keys=True)[:200]))
                        if len(recent) >= 2 and recent[-1] == recent[-2]:
                            log.warning(
                                "stall detection: %s got the same idempotent "
                                "result from %s twice in a row; forcing turn stop.",
                                self.config.role, tc.name,
                            )
                            self.bus.crutch_counters["stall_detection_force_stop"] = (
                                self.bus.crutch_counters.get(
                                    "stall_detection_force_stop", 0
                                ) + 1
                            )
                            self._turn_stopped = True
                            self._turn_stop_reason = (
                                f"stall: same idempotent {tc.name} return 2x"
                            )
                    # v3.6: after submit_plan succeeds, the turn must
                    # end. The model may not call more tools.
                    #
                    # v2.2.304. UNLESS THE PLAN IS NOT FINISHED. A plan
                    # that leaves files the brief still owes is a BATCH,
                    # and the COO has to come back for the rest: the
                    # customer's LumiGreet job (3f32a037) declares
                    # twenty-eight files, and one tool call could not
                    # carry them all.
                    if (tc.name == "submit_plan" and isinstance(out, dict)
                            and out.get("submitted")
                            and out.get("plan_complete", True)):
                        self.bus.crutch_counters["turn_stopped_forced"] += 1
                        self._turn_stopped = True
                        self._turn_stop_reason = "submit_plan succeeded"
                    # v2.2.139. A submit_plan that FAILED has not planned.
                    #
                    # Live, on the deployed product: the COO called
                    # submit_plan three times with no subtasks, every call
                    # errored, the stuck detector ended the turn -- and
                    # NOTHING re-planned the job. It sat with no pieces
                    # and no deliverable for ever, and the auto-deliver
                    # watchdog logged "no subtasks and no workspace files;
                    # skipping" every fifteen seconds until the job was
                    # killed by the eval timeout.
                    #
                    # So the kernel now REMEMBERS that the plan did not
                    # go through, and the force-progress gate treats it
                    # as a stuck planner: the job gets its default plan
                    # instead of an orphan.
                    #
                    # v2.2.351. AND THE REMEMBERING IS OF THE LATEST
                    # OUTCOME, NOT OF THE FIRST FAILURE.
                    #
                    # The flag used to record "a submit_plan call in THIS
                    # turn FAILED" and the force-progress gate read it as
                    # "the job's plan did not go through". Those are two
                    # different facts, and only the second one is the one
                    # the gate needs.
                    #
                    # Live proof -- the Bolt brand-voice eval job
                    # (18b30851), measured on the deployed v2.2.349 build,
                    # 2026-11-25. The SAME MILLISECOND::
                    #
                    #   17:32:51,087 INFO  turn ended after stop reason:
                    #                      submit_plan succeeded (COO)
                    #   17:32:51,087 WARN  force-progress: COO on task
                    #                      18b30851 -- the PLAN DID NOT GO
                    #                      THROUGH (submit_plan failed), so
                    #                      the kernel is planning the job
                    #                      itself
                    #
                    # The plan HAD gone through. A submit_plan call had
                    # failed earlier in the same turn, the flag was set,
                    # and NOTHING ever cleared it -- so the kernel planned
                    # the job a SECOND time, on a job that already had a
                    # plan, and the job reached EIGHT pieces for ONE
                    # file.
                    #
                    # So a submit_plan that goes through clears the flag,
                    # and so does an idempotent "already_submitted": the
                    # plan went through on the earlier call.
                    if tc.name == "submit_plan" and isinstance(out, dict):
                        if out.get("error"):
                            self._submit_plan_failed = True
                            try:
                                self.bus.crutch_counters["submit_plan_failed"] = (
                                    self.bus.crutch_counters.get("submit_plan_failed", 0) + 1)
                            except Exception:  # noqa: BLE001
                                pass
                        elif out.get("submitted") or out.get("already_submitted"):
                            self._submit_plan_failed = False
                    # v3.8: idempotent tool returns MUST end the turn.
                    # If submit_plan / create_subtask returned
                    # `already_submitted` or `already_exists`, the model
                    # should NOT keep calling the tool. Force turn stop
                    # and counter the crutch.
                    #
                    # v2.2.153: EXCEPT a refusal that says HOW TO FIX IT.
                    #
                    # The plan-lock refusal tells the model exactly what
                    # a revision plan must carry (spec.revision_of,
                    # spec.qc_feedback, the output_path to reuse) and
                    # names the file. That is a CORRECTION, and ending
                    # the turn on the same tool call that delivered it
                    # means the model never gets to act on it.
                    #
                    # Live, on the deployed product (task cfc2db7b): the
                    # COO's replacement plan was refused with
                    # "already_submitted", the turn ended on the spot,
                    # the replacement piece was never created, and the
                    # job died at the re-ask cap with a complete
                    # deliverable on disk.
                    #
                    # The loop is still bounded: the stall rule above
                    # ends a turn that gets the SAME idempotent answer
                    # twice in a row, so a model that repeats itself is
                    # stopped, and a model that FIXES its plan is not.
                    if (isinstance(out, dict)
                            and (out.get("already_submitted")
                                 or out.get("already_exists"))
                            and not out.get("correctable")):
                        self.bus.crutch_counters["turn_stopped_forced"] += 1
                        self._turn_stopped = True
                        self._turn_stop_reason = (
                            f"idempotent return from {tc.name} "
                            f"({'already_submitted' if out.get('already_submitted') else 'already_exists'}); "
                            f"turn ended to prevent re-call loop"
                        )
                    # v3.6: after the COO sends its reply to the CEO
                    # (send_message(CEO, kind=response)), the turn
                    # must end. The COO is done.
                    if (tc.name == "send_message"
                            and self.config.role == "COO"
                            and isinstance(out, dict) and out.get("sent")
                            and tc.arguments.get("to", "").upper() == "CEO"
                            and tc.arguments.get("kind") == "response"):
                        self.bus.crutch_counters["turn_stopped_forced"] += 1
                        self._turn_stopped = True
                        self._turn_stop_reason = "COO sent reply to CEO"
                    # log the tool call to the bus (audit only)
                    await self.bus.publish(Message.new(
                        from_role=self.config.role,
                        to_role="DASHBOARD",
                        kind=MessageKind.TOOL_CALL,
                        body={"tool": tc.name, "args": tc.arguments, "result": _safe(out)},
                        task_id=self.current_task_id,
                        company_id=self.config.company_id,
                    ))
                    # tool result message for the next model call
                    tool_result_content = json.dumps(_safe(out), ensure_ascii=False)[:8000]
                    self._append_history(ctx, {
                        "role": "tool",
                        "tool_call_id": _tool_call_id(i, tc_idx),
                        "content": tool_result_content,
                    })
                    if isinstance(out, dict) and out.get("new_message"):
                        new_messages.append(Message.new(
                            from_role=self.config.role,
                            to_role=out["new_message"]["to"],
                            kind=MessageKind(out["new_message"]["kind"]),
                            body=out["new_message"]["body"],
                            task_id=self.current_task_id,
                            company_id=self.config.company_id,
                        ))
                    # v3: track consecutive error results. If the model
                    # keeps calling tools and getting errors back, the
                    # model isn't reading the errors — break the loop
                    # and let the next wakeup drive a different action.
                    # We use a soft count: if the last 4 tool calls
                    # all returned errors, break (catches the alternating
                    # Sales/CFO fan-out loop too).
                    #
                    # v2.2.161. A REFUSAL IS NOT A FAILURE.
                    #
                    # The kernel refuses things, and a refusal carries an
                    # INSTRUCTION: "your deliverable is a SET of 6 files
                    # and it is not finished -- write THIS file". The
                    # result says "error" because the write did not
                    # happen, and it used to count toward this counter.
                    #
                    # Live proof: the Neuragreet web app (task f5c61893,
                    # 2026-10-27). The Engineer wrote five of the six
                    # declared files and then tried to refine one of
                    # them. The write was refused with the note naming
                    # the file that was still owed; the refusal counted
                    # as an error; and the worker -- which was being
                    # REDIRECTED by that refusal -- was killed by this
                    # guard after four refusals. Twenty-four turns then
                    # ended "could not make progress: think_and_act
                    # exited via stuck detection with no tool calls
                    # completed", the piece failed, and the job parked
                    # with five of six files on disk and no way to
                    # finish.
                    #
                    # So a refusal RESETS the counter instead of
                    # counting against it: the worker read the refusal
                    # and was doing the next thing, which is progress,
                    # not a failure. A worker that refuses the same
                    # thing over and over is caught by the other guard
                    # -- the same tool with the same arguments, which is
                    # the one that is actually about looping.
                    if isinstance(out, dict) and out.get("error"):
                        if not _counts_as_stuck_error(out):
                            self._consecutive_errors = []
                        else:
                            self._consecutive_errors.append(True)
                            if len(self._consecutive_errors) > 8:
                                self._consecutive_errors = self._consecutive_errors[-8:]
                            if len(self._consecutive_errors) >= 4 and all(self._consecutive_errors[-4:]):
                                log.warning(
                                    "v3 stuck-on-errors: %s got 4 consecutive error "
                                    "results. Breaking the loop so the next wakeup "
                                    "can drive a different action.",
                                    self.config.role,
                                )
                                self._set_state(
                                    "waiting",
                                    "v3 stuck-on-errors: 4 consecutive error results",
                                )
                                return _ActResult(
                                    new_messages=new_messages,
                                    task_complete=False,
                                    made_progress=made_progress,
                                )
                    else:
                        self._consecutive_errors = []
                # v2.2.255. THE TURN ENDS AFTER THE MODEL HAS SEEN THE
                # REFUSAL.
                #
                # Two consecutive RESPONSES of refused scripts: the model
                # had a whole response in which it could read "a script
                # cannot produce your file" and write the file instead,
                # and it did not.
                #
                # The refusal itself stays in the context: the model sees
                # what it did wrong and what to do about it.
                if self._piece_explore_response_end():
                    log.warning(
                        "turn ended after stop reason: the worker ran "
                        "scripts instead of writing its file, after the "
                        "kernel refused them once (%s)",
                        self.config.role,
                    )
                    self._turn_stopped = True
                    self._turn_stop_reason = (
                        "the worker ran scripts instead of writing its "
                        "file, after the kernel refused them once")
                # v2.2.4: if the turn was stopped during this response
                # (tool cap hit, stall detected, submit_plan succeeded,
                # idempotent return, COO replied to CEO) then END THE TURN
                # now. The old code fell through to `continue`, which fed
                # the model another iteration; the model then called more
                # tools, every one of which was rejected with
                # "turn already stopped ... you must end your turn NOW".
                # Live trace: the CFO produced 292 such rejected calls
                # (one per model iteration) before the turn finally
                # ended, burning the whole token budget for nothing.
                if self._turn_stopped:
                    log.info(
                        "turn ended after stop reason: %s (%s)",
                        self._turn_stop_reason, self.config.role,
                    )
                    self._set_state("waiting", f"turn stopped: {self._turn_stop_reason}")
                    break
                # v2.2.156: the cut-off answer's call has been executed and
                # its result is in the context. NOW the worker is told it
                # was cut off -- AFTER the tool result, so the provider's
                # message order holds: assistant(tool_calls), then
                # tool(result), then the continuation.
                if cut_off_with_action:
                    self._append_history(ctx, {
                        "role": "user",
                        "content": _CUT_OFF_CONTINUATION.format(
                            cause=_cut_off_cause(
                                getattr(resp, "finish_reason", ""))),
                    })
                    self._set_state(
                        "talking", "response cut off by " + _cut_off_cause(
                            getattr(resp, "finish_reason", "")))
                # Checkpoint after every round
                self.checkpoint()
                continue

            # No tool call: parse the text and decide what to do
            last_text = resp.text or ""
            action = _parse_action(last_text)
            self._set_state("talking", f"action: {action.get('action', 'respond')}")

            if action["action"] == "ping_user":
                await self._ping_user(action.get("reason", ""), action.get("suggested_action", ""))
                new_messages.append(Message.new(
                    from_role=self.config.role,
                    to_role="OWNER",
                    kind=MessageKind.PING_USER,
                    body={"reason": action.get("reason", ""), "suggested_action": action.get("suggested_action", "")},
                    company_id=self.config.company_id,
                ))
                task_complete = True
                break

            if action["action"] == "tool":
                try:
                    if action["name"] in REAL_WORK_TOOLS:
                        real_work_done += 1
                    out = await self._execute_tool(
                        ToolCall(name=action["name"], arguments=action.get("args", {})),
                        event,
                    )
                    if not (isinstance(out, dict) and out.get("error")):
                        made_progress = True
                    # v2.2.305: the manual-tool path sends too, and the
                    # message it publishes never reaches new_messages.
                    if (action.get("name") == "send_message"
                            and isinstance(out, dict) and out.get("sent")
                            and not out.get("error")
                            and str((action.get("args") or {}).get(
                                "kind", "")).lower() == "response"):
                        self._responses_sent_this_turn.append(
                            str((action.get("args") or {}).get("to", "")))
                    if isinstance(out, dict) and out.get("new_message"):
                        new_messages.append(Message.new(
                            from_role=self.config.role,
                            to_role=out["new_message"]["to"],
                            kind=MessageKind(out["new_message"]["kind"]),
                            body=out["new_message"]["body"],
                            task_id=self.current_task_id,
                            company_id=self.config.company_id,
                        ))
                except Exception as e:
                    log.warning("manual tool call failed: %s\n%s", e, traceback.format_exc())
                continue

            # v2.2.133: A WORKER THAT ANSWERS WITH PROSE HAS NOT DONE
            # ITS PIECE.
            #
            # The "respond" action ends the turn -- for an
            # orchestrator, that is correct: the CEO answered a question
            # and the turn is over. For a WORKER, answering is not the
            # job: the job is the FILE. Live symptom: the Kestrel scope
            # proposal (task c07df582). The Writer picked the
            # assignment up, the model replied with text at iteration
            # 0, the turn ended, the piece stayed "running" and the job
            # could neither finish nor fail.
            #
            # The force-progress gate below cannot catch it: it needs
            # AGENT_FORCE_PROGRESS_AT (6) iterations, and this turn
            # ended at iteration 0.
            #
            # So the kernel says so HERE, while the model is still in
            # the turn and still has the assignment in its context. One
            # sentence, at most twice, then the kernel stops saying it.
            #
            # v2.2.305: the piece is looked up on EVERY turn now, not
            # only while the correction budget lasts, because the
            # kernel has to KNOW whether the piece is still owed when
            # the prose arrives: a worker that owes a file has not
            # answered, it has failed, and its prose must not be
            # delivered as an answer.
            _piece_still_owed = False
            if (self.config.role in self._DELIVERABLE_ROLES
                    and self.current_subtask_id):
                try:
                    _piece = await self._piece_owes_work()
                except Exception:  # noqa: BLE001
                    _piece = None
                if _piece is not None:
                    _piece_still_owed = True
                    if self._piece_correction < _PIECE_CORRECTION_MAX:
                        if await self._correct_unfinished_piece(ctx, _piece):
                            continue

            # v2.2.305: AN ANSWER THAT IS WRITTEN INSTEAD OF SENT IS
            # AN ANSWER.
            #
            # The model wrote its answer and the kernel was about to
            # throw it away -- because "respond" meant "the turn is
            # over" and nothing ever read the text. Live: the Sales
            # role answered the CEO's request in prose, the barrier
            # timed out, and the job was handed to the COO with a
            # FORGED "Sales did not answer" verdict. The kernel
            # delivers the answer instead of discarding it.
            if not _piece_still_owed:
                await self._deliver_prose_answer(action, event, new_messages)

            # default: a "respond" action ends the loop
            task_complete = True
            break

        if not task_complete:
            self._set_state("waiting", "max iterations / budget / stuck reached")
            # Watchdog (legacy v0.3 era) used to auto-deliver here when
            # the 1.5B model did real work but never called
            # update_task(delivered). Disabled in v3+ — the MiniMax-M3
            # model MUST explicitly close the task. Auto-closing was
            # producing false positives (delivered=True with no actual
            # deliverable). v0.4.1 content audit catches the real case.
            pass

        # v3.9: THE HAND-OFF IS ABOUT THE FILES ON DISK.
        #
        # The turn is over. The deliverable is (maybe) on disk, and the
        # reviewer is the role that decides whether the work is good.
        #
        # The hand-over used to hang on the MODEL: the kernel only
        # handed a deliverable over from the ``write_file`` handler or
        # from the force-progress takeover, which runs AFTER this
        # point. A worker that made the change with ``run_python`` (or
        # a shell edit) and never called ``send_message(to="QC")`` left
        # the piece running and the customer with nothing.
        #
        # Live proof: the Tico Coffee landing page (task fd52ea79,
        # piece bb885f64). The change WAS on disk; the piece stayed
        # running for ever.
        #
        # So the kernel asks the reviewer to look at it. The decision
        # is still the one the kernel already makes (see
        # ``_hand_off_code_deliverable``): the declared set must be
        # COMPLETE -- otherwise the worker is told which files are
        # missing, by path -- and the files must hang together. When
        # it is not hand-over, this is a no-op.
        handed_on_disk = self._handed_mid_turn or await self._hand_off_deliverable_on_disk(event)
        if handed_on_disk:
            task_complete = True

        # v3: lazy-model guard. If the CEO responded to an OWNER
        # request with a pure "respond" action and no real work, the
        # model is being lazy. The kernel itself opens a barrier and
        # publishes fan-out requests to Sales+CFO, so the workflow
        # progresses even when the model just says "got it".
        if (event is not None
                and event.from_role == "OWNER"
                and self.config.role == "CEO"
                and self.current_task_id is not None
                and not getattr(self, "_lazy_model_fanned", False)):
            # Only kick in if the model did NOT do any tool calls
            # (real work). If it called send_message to anyone, the
            # normal flow is in progress.
            if real_work_done == 0:
                self._lazy_model_fanned = True
                t = self.tasks.get(self.current_task_id)
                if t:
                    spec = t.spec if isinstance(t.spec, dict) else {"brief": str(t.spec or "")}
                    brief = spec.get("brief", t.title)
                    audience = spec.get("audience", "Skeptical SMB owner (default persona)")
                    # Auto fan-out to Sales (vet) and CFO (quote)
                    import json as _json
                    for role, body in [
                        ("Sales", _json.dumps({
                            "text": (
                                f"New job for vetting.\n\nClient: {self.config.company_id}\n"
                                f"Task: {brief}\n"
                                f"Audience: {audience}\n"
                                f"Please give a green/yellow/red verdict and any risks."
                            ),
                        })),
                        ("CFO", _json.dumps({
                            "text": (
                                f"New job for quoting.\n\nClient: {self.config.company_id}\n"
                                f"Task: {brief}\n"
                                f"Deliverable: see brief\n"
                                f"Audience: {audience}\n"
                                f"Please provide a quote and margin check."
                            ),
                        })),
                    ]:
                        new_messages.append(Message.new(
                            from_role="HARNESS",
                            to_role=role,
                            kind=MessageKind.REQUEST,
                            body=json.loads(body),
                            task_id=self.current_task_id,
                            company_id=self.config.company_id,
                        ))
                    # Open a barrier for the auto fan-out
                    self.bus.open_barrier(self.current_task_id, {"Sales", "CFO"}, timeout_s=90.0)
                    log.warning(
                        "v3 lazy-model guard: kernel fanned out to Sales+CFO on "
                        "behalf of lazy CEO for task %s",
                        self.current_task_id,
                    )
                    # Override task_complete: the loop will publish the
                    # messages and then re-wait for the barrier.
                    task_complete = False
                    self._set_state("waiting", "lazy-model: kernel fanned out, waiting for replies")

        # v2.1.7: FORCE-PROGRESS gate. For WORKERS (Copywriter /
        # Designer / Engineer / Marketer / Writer / Researcher /
        # Integrator) only write_file counts as real work — sending a
        # message to QC doesn't advance the deliverable. For
        # orchestrators (CEO / COO) any tool call counts because their
        # job is to coordinate via messages. After max_iterations
        # without the role-appropriate progress, the kernel forces a
        # tool call on the agent's behalf. Runs after every
        # think_and_act() as the LAST line of defense after the prompt,
        # lazy-model guard, and per-turn caps.
        role = self.config.role
        is_worker = role in {
            "Copywriter", "Designer", "Engineer", "Marketer",
            "Writer", "Researcher", "Integrator", "Programmer",
        }
        if is_worker:
            # Workers: only write_file counts as real work.
            #
            # v2.2.70. The comment here has always said "only write_file
            # counts as real work -- sending a message to QC doesn't
            # advance the deliverable", but the CODE counted run_python
            # as well, and that is the hole the live Tico Coffee landing
            # page fell through.
            #
            # run_python is how you LOOK at things. It does not advance
            # the deliverable. The live Programmer called run_python 25
            # times in a row -- grepping class names out of the page and
            # the stylesheet by hand, printing both files in chunks --
            # and the gate counted every one of them as progress, so it
            # never fired. The worker spent its whole tool budget
            # re-deriving a fact the kernel already knew (the page and
            # the stylesheet disagreed about class names), and it never
            # wrote a byte.
            #
            # A rule the worker can satisfy by looking instead of doing
            # is not a rule.
            write_count_this_turn = sum(
                1 for tc in self._recent_tool_calls
                if (tc[0] if isinstance(tc, (list, tuple)) else tc.get("name")) == "write_file"
            )
            progress_made = write_count_this_turn > 0
        else:
            # Orchestrators: any real tool call counts
            progress_made = real_work_done > 0
        # v2.1.13: drop the `not task_complete` guard. The Copywriter
        # was getting stuck because it kept emitting "respond" actions
        # alongside read_messages tool calls, which set task_complete=True
        # at line 734 and short-circuited the gate. The gate must be
        # able to override a "done" answer if no real work was produced.
        #
        # v3.9: ...but NOT when the deliverable was already handed over
        # from disk. The normal path wins: once the reviewer has the
        # files, the takeover would only duplicate the hand-off.
        #
        # v2.2.136. ...and NOT when this agent's OWN PIECE IS SETTLED.
        #
        # Live symptom: the northgate job (493db010) spun for ever. The
        # Programmer's piece was PASSED -- the QC had ruled on it -- and
        # the settled check ended the turn for exactly that reason. The
        # force-progress gate then ran anyway: it saw "no real work" (of
        # course there was none -- the work was DONE), so it took over on
        # the worker's behalf and re-asked a worker whose piece had
        # already been ruled on. The worker woke, ended its turn for the
        # same reason, the gate fired again -- 1516 iterations, 1976
        # re-dispatches, and the job never finished.
        #
        # The gate's premise is "the worker is stuck". A worker whose
        # piece has been ruled on is not stuck: it is FINISHED. There is
        # nothing left for the kernel to take over on, so the gate must
        # not fire. This is the same rule the settled check already
        # applies to the turn -- the gate just did not know about it.
        settled_piece = self._current_subtask_settled()
        # v2.2.139. THE PLAN DID NOT GO THROUGH.
        #
        # The gate above answers "has this agent been going round in
        # circles?". That is not the only way a job dies. A planner whose
        # submit_plan FAILED has also left the job with no pieces -- and
        # that one does not need six iterations to notice: the tool told
        # us, in the same turn.
        #
        # Live, on the deployed product: the COO's submit_plan failed
        # three times ("requires non-empty 'subtasks' list"), the turn
        # ended, and nothing re-planned the job. It sat with no pieces
        # and no deliverable until the eval killed it.
        plan_failed = bool(getattr(self, "_submit_plan_failed", False))
        # v2.2.351. IS THE JOB ALREADY BEING WORKED ON?
        #
        # ONE reader (``paths.pieces_still_working``): a piece that is not
        # over owns its file (v2.2.337), and a piece that owns a FOLDER is
        # not a worker piece at all (v2.2.350). So the count is the number
        # of pieces that are really in flight.
        live_pieces = 0
        if self.current_task_id:
            try:
                from .paths import pieces_still_working
                live_pieces = pieces_still_working(
                    self.tasks, self.current_task_id,
                    str(self.config.company_id or ""))
            except Exception:  # noqa: BLE001
                log.exception("could not read the pieces of %s",
                              str(self.current_task_id or "")[:8])
                live_pieces = 0
        gate_ready = (
            (self.current_task_id is not None
             and self._model_iters_on_task >= int(os.environ.get("AGENT_FORCE_PROGRESS_AT", "6"))
             and not progress_made
             and not handed_on_disk
             and not settled_piece)
            or (plan_failed
                and self.current_task_id is not None
                and not handed_on_disk
                and not settled_piece)
        )
        # v2.2.136. THE JOB GETS A BUDGET OF RESCUES.
        #
        # A takeover is a rescue. A rescue that repeats for ever on the
        # same job is not a rescue -- it is the loop above, with a
        # different trigger. The counter lives on the JOB (the agent is
        # recreated every turn; the task is not), exactly like the
        # paid-render count.
        #
        # When the budget is spent the kernel stops taking over and says
        # so, so the job goes to a human instead of burning the
        # customer's money for ever.
        takeovers_used = 0
        if self.current_task_id:
            try:
                takeovers_used = int(self.tasks.job_takeover_count(self.current_task_id))
            except Exception:  # noqa: BLE001
                takeovers_used = 0
        # v2.2.227. THE PIECE GETS ITS OWN BUDGET.
        #
        # The job's budget counts the rescues the JOB paid for. This one
        # counts the rescues THIS PIECE paid for, so a piece that has
        # never been rescued is not shut out by a budget that was spent
        # on pieces that no longer exist.
        piece_takeovers = self._piece_takeover_count()
        # v2.2.176: the rescue budget is charged for a rescue that
        # HAPPENED, so the flag starts at its floor and the rescue
        # raises it. See the charge at the end of the rescue block.
        charge_takeover = False
        cap_reached = gate_ready and (
            takeovers_used >= max_job_takeovers()
            or piece_takeovers >= max_job_takeovers())
        if cap_reached:
            log.warning(
                "force-progress: %s on task %s has already been taken over "
                "%d time(s) -- the kernel stops taking over",
                role, self.current_task_id[:8], takeovers_used,
            )
            # v2.2.136. COUNT IT ONCE PER JOB.
            #
            # The gate fires on EVERY turn of a stuck job, so a counter
            # that moved each time would report dozens of risk events
            # for the one fact that matters ("this job ran out of
            # rescues") -- the same inflation v2.2.54 fixed, where one
            # job's own gate accounted for 568 of the 660 interventions
            # charged to it. The note on the task is the once-only
            # marker, the same way the piece's re-dispatch notes are.
            if self._note_takeover_cap_reached():
                self.bus.crutch_counters["force_progress_cap_reached"] = \
                    self.bus.crutch_counters.get("force_progress_cap_reached", 0) + 1
            task_complete = False
            self._set_state("waiting", "force-progress: takeover cap reached")
        if gate_ready and not cap_reached:
            t = self.tasks.get(self.current_task_id)
            # v2.2.238. THE TAKEOVER MUST NOT CRASH ON A JOB THAT IS NOT
            # IN THE STORE.
            #
            # The old line read ``t.spec`` in its ELSE branch, so a ``t`` of
            # None -- a job the store does not have -- raised
            # AttributeError and killed the very turn that exists to take
            # the job over. The takeover is the LAST thing standing between
            # a stuck job and a customer waiting for it, and it crashed on
            # the way in.
            #
            # Live proof -- the Neuragreet web-app job (13f6a6c9), measured
            # on the v2.2.237 build: "agent Copywriter loop error ...
            # AttributeError: 'NoneType' object has no attribute 'spec'".
            spec_dict = _task_spec_dict(t)
            brief = spec_dict.get("brief", t.title if t else "")
            output_path = spec_dict.get("output_path")
            assigned = spec_dict.get("assigned_to") or role
            # v2.2.351. THE LINE SAYS WHAT THE KERNEL IS ABOUT TO DO.
            #
            # It used to be one message for two situations, and the
            # "the PLAN DID NOT GO THROUGH" one was printed on the same
            # millisecond as "submit_plan succeeded" -- so the log said
            # two opposite things about the same plan, one millisecond
            # apart. The line now names the case it is in.
            if plan_failed and live_pieces:
                log.warning(
                    "force-progress: %s on task %s -- the plan did not go "
                    "through, but %d piece(s) of the job are still working, "
                    "so the kernel does not plan it again",
                    role, self.current_task_id[:8], live_pieces,
                )
            elif plan_failed:
                log.warning(
                    "force-progress: %s on task %s -- the PLAN DID NOT GO THROUGH "
                    "(submit_plan failed), so the kernel is planning the job "
                    "itself; taking over on the agent's behalf",
                    role, self.current_task_id[:8],
                )
            else:
                log.warning(
                    "force-progress: %s on task %s iterated %d times with no real "
                    "work — taking over on the agent's behalf",
                    role, self.current_task_id[:8], iters_on_this_task,
                )
            self.bus.crutch_counters["force_progress_takeover"] = \
                self.bus.crutch_counters.get("force_progress_takeover", 0) + 1
            # v2.2.136. The JOB pays for this rescue. The counter is on
            # the task, so the next turn -- and the next process -- reads
            # the same number and the gate stops taking over when the
            # budget is spent.
            #
            # v2.2.176. THE BUDGET IS CHARGED FOR A RESCUE THAT HAPPENED.
            #
            # The charge used to happen BEFORE the rescue ran, so a rescue
            # whose plan was REFUSED -- which produced nothing at all --
            # spent the job's rescue budget. The live Neuragreet job
            # (13f6a6c9) had three takeovers on the deployed build, and
            # every one of them was a plan the kernel submitted and the
            # plan lock refused: the budget was spent on three rescues
            # that never rescued anything, and the fourth rescue -- the
            # one that would have replaced the failed pieces -- was
            # refused by the cap.
            #
            # So the charge moves to AFTER the rescue, and a rescue that
            # did not happen is not charged.
            charge_takeover = True
            if plan_failed and role in ("CEO", "COO") and live_pieces:
                # v2.2.351. A JOB THAT IS ALREADY BEING WORKED ON IS NOT
                # PLANNED AGAIN.
                #
                # The rescue below submits a NEW plan for the job. It
                # exists for the ORPHAN: a planner whose submit_plan
                # failed leaves the job with no pieces, and an orphan
                # ships nothing. A job whose pieces are still working is
                # NOT an orphan -- it is a job in progress -- and planning
                # it again gives its files a second owner.
                #
                # Live proof -- the Bolt brand-voice eval job
                # (18b30851), measured on the deployed v2.2.349 build,
                # 2026-11-25: the kernel planned the job a second time
                # while three of its pieces were still working, and the
                # job reached EIGHT pieces for ONE file. The last QC
                # verdict said the deliverable was "byte-identical to the
                # version QC already rejected", because the fixes went to
                # the other files.
                charge_takeover = False
                task_complete = False
                self._set_state(
                    "waiting",
                    "force-progress: the job is still being worked on",
                )
            elif plan_failed and role in ("CEO", "COO"):
                # v2.2.139. THE PLAN DID NOT GO THROUGH, so the kernel
                # submits the job's DEFAULT plan -- the same one the COO
                # rescue has always used (one piece, the role the spec
                # names, the file the brief DECLARED).
                #
                # The alternative is an orphan: no pieces, no deliverable,
                # no plan, and a watchdog that correctly refuses to ship
                # anything. The job does not die here.
                #
                # The plan is not fabricated content -- it is the kernel
                # dispatching the work to a role with the declared output
                # path. The work is still written by a worker, and still
                # judged by the QC.
                #
                # v2.2.176. THE RESCUE PLAN REPLACES THE FAILED PIECES.
                #
                # The default plan is right for a job whose pieces were
                # never created. It is WRONG for a job whose pieces
                # failed: the work is not "the first file the brief
                # declares", it is the files the failed pieces own, and
                # the reviewer has already said what is wrong with each
                # of them.
                #
                # Live proof -- the Neuragreet web-app job (13f6a6c9),
                # deployed 2026-10-27. Three pieces failed (the
                # stylesheet, the script and the packaging), the COO
                # could not plan a revision (it spent thirty tool calls
                # and hit the cap), and the kernel's rescue submitted a
                # ONE-PIECE plan for the brief's first file. That plan
                # could not even be accepted -- the plan lock wants a
                # revision, and a one-piece default plan is not one --
                # so the rescue produced NOTHING and still spent the
                # job's rescue budget.
                #
                # The kernel already knows how to build a replacement:
                # the failed piece's role, its own FILE and the notes
                # that killed it (``failed_piece_replacements``, the ONE
                # reader). So the rescue submits THAT plan, and it is a
                # revision -- every piece carries ``spec.revision_of`` --
                # so the plan lock accepts it and the failed pieces are
                # superseded.
                default_plan: list[dict[str, Any]] = []
                default_plan = _replacement_rescue_plan(
                    self.tasks, self.current_task_id,
                    str(self.config.company_id or ""))
                if not default_plan:
                    assigned_role = (assigned if assigned in {
                        "Copywriter", "Designer", "Engineer", "Marketer",
                        "Writer", "Researcher", "Integrator"} else "Writer")
                    declared_path = declared_output_path(spec_dict, self.current_task_id)
                    declared_name = (declared_path.rsplit("/", 1)[-1]
                                     if declared_path else "deliverable.md")
                    default_plan = [{
                        "title": (t.title if t else "Execute task")[:120],
                        "assigned_to": assigned_role,
                        "spec": {"brief": brief,
                                 "output_path": (declared_path
                                                 or f"jobs/{self.current_task_id}/deliverable.md"),
                                 "requirements": [f"{declared_name} produced"]}}]
                charge_takeover = False
                out = await self._execute_tool(
                    ToolCall(name="submit_plan",
                             arguments={"task_id": self.current_task_id,
                                        "subtasks": default_plan}),
                    event,
                )
                if not (isinstance(out, dict) and out.get("error")):
                    # v2.2.227. NEW WORK GETS A FRESH BUDGET.
                    #
                    # The budget exists so the kernel does not spend the
                    # customer's money redoing the SAME work for ever. A
                    # rescue that picks up work NOBODY was doing -- a
                    # declared file no piece owns -- is not that: it is
                    # work the job has never had done. So the job's
                    # budget is REFRESHED for it, and the piece that
                    # carries it starts with a budget of its own.
                    #
                    # Live proof -- the LumiGreet job (69d124c5),
                    # measured on the v2.2.223 build: the job's three
                    # rescues were spent on pieces that no longer
                    # existed, and ``app.js`` -- a declared file that no
                    # piece owned -- could never be picked up. The
                    # budget was for the work that had already been
                    # tried.
                    _new_work = any(
                        str((it.get("spec") or {}).get("owed_by_job") or "")
                        for it in (default_plan or [])
                        if isinstance(it, dict))
                    try:
                        if _new_work:
                            self.tasks.reset_job_takeover(self.current_task_id)
                            log.info(
                                "the rescue of %s picked up work nobody was "
                                "doing, so the job's rescue budget is fresh",
                                str(self.current_task_id or "")[:8])
                        else:
                            self.tasks.record_job_takeover(self.current_task_id)
                    except Exception:  # noqa: BLE001
                        log.exception("could not record the takeover of task %s",
                                      str(self.current_task_id or "")[:8])
                    self._record_piece_takeover()
                task_complete = True
                self._set_state(
                    "waiting",
                    "force-progress: the plan did not go through, so the "
                    "kernel submitted the replacement plan",
                )
            elif role == "CEO":
                # CEO should delegate. Force-fan-out to Sales+CFO + auto-
                # delegate to COO if Sales returns green.
                audience = spec_dict.get("audience", "Skeptical SMB owner")
                for r, body in [
                    ("Sales", f"New job for vetting.\n\nClient: {self.config.company_id}\nTask: {brief}\nAudience: {audience}\nPlease give a green/yellow/red verdict and any risks."),
                    ("CFO", f"New job for quoting.\n\nClient: {self.config.company_id}\nTask: {brief}\nDeliverable: see brief\nAudience: {audience}\nPlease provide a quote and margin check."),
                ]:
                    new_messages.append(Message.new(
                        from_role="HARNESS",
                        to_role=r,
                        kind=MessageKind.REQUEST,
                        body={"text": body},
                        task_id=self.current_task_id,
                        company_id=self.config.company_id,
                    ))
                self.bus.open_barrier(self.current_task_id, {"Sales", "CFO"}, timeout_s=90.0)
                task_complete = False
                self._set_state("waiting", "force-progress: CEO fanned out to Sales+CFO")
            elif role in {"Copywriter", "Designer", "Marketer", "Writer", "Researcher", "Integrator"}:
                # Worker should produce a deliverable. Compose a
                # SPECULATIVE deliverable using the brief and write it.
                #
                # v2.2.70: but never over work that already exists. The
                # kernel writing a draft OVER the worker's real file is
                # destroying the work, and it is how a good page becomes
                # a "Deliverable written by force-progress takeover"
                # stub. If the file is already there, the work IS done
                # -- so hand it to the reviewer instead of replacing it.
                # v2.2.125: the fallback writes the file the PIECE was
                # given -- which, for the piece that delivers the job, is
                # the file the job DECLARED.
                #
                # It used to write "deliverable.md" for every job that
                # did not name a file in its spec. A job that asked for
                # "kestrel-scope-proposal.md" got a file nobody asked
                # for, the reviewer refused the path, and the job looped.
                piece_path = ""
                if self.current_subtask_id:
                    try:
                        piece = self.tasks.get_subtask(self.current_subtask_id)
                    except Exception:  # noqa: BLE001
                        piece = None
                    if piece is not None:
                        piece_spec = getattr(piece, "spec", None)
                        if isinstance(piece_spec, dict):
                            # v2.2.153: the ONE reader. The plan may have
                            # put the path in spec.requirements.output_path,
                            # and a blind reader here fell back to the
                            # JOB's declared file -- so a piece that was
                            # forced to progress wrote the SHIPPER's file.
                            piece_path = piece_output_path(
                                piece_spec,
                                str(getattr(piece, "deliverable_path", "") or ""))
                declared = declared_output_path(spec_dict, self.current_task_id)
                # v2.2.308. THE ENTRY IS NOT THE KERNEL'S TO WRITE, AND THE
                # KERNEL DOES NOT FABRICATE A DELIVERABLE IT CANNOT PRODUCE
                # IN THE RIGHT FORMAT.
                #
                # v2.2.125 said the fallback writes "the file the PIECE was
                # given -- which, for the piece that delivers the job, is
                # the file the job DECLARED". v2.2.302 said the opposite
                # and was right: the shipper of a packaged job owns the
                # PACKAGE, and the ENTRY belongs to the piece that WRITES
                # it.
                #
                # BOTH ARE RIGHT, AND THEY ARE ABOUT DIFFERENT JOBS. The
                # owner of a file depends on the SHAPE of the job:
                #
                #   * a job that declares ONE file and no entry point has
                #     no set and no other owner, so that file IS the piece
                #     that delivers the job (v2.2.125);
                #   * a job that declares a SET has an entry, and the
                #     entry belongs to the piece that WRITES it
                #     (v2.2.302). No other piece may write it, and the
                #     kernel's fallback IS another piece.
                #
                # So the fallback writes the PIECE's own file, and falls
                # back to the job's declared file only for a job that
                # declares ONE deliverable.
                #
                # Live proof -- the customer's LumiGreet job (44c4247c):
                # 28 files, entry ``compose.yaml``. The Integrator piece
                # owned no file, so the fallback reached for the job's
                # declared file -- the ENTRY -- and wrote a markdown
                # draft into ``compose.yaml``.
                own_path = piece_path
                if not own_path and not job_declares_a_package(spec_dict):
                    own_path = output_path or declared
                fallback_path = own_path or ""
                if not own_path or not _may_fabricate_a_deliverable(own_path):
                    # v2.2.308. The kernel composes MARKDOWN, so it may
                    # write it into a PROSE deliverable and into nothing
                    # else. Live, on the customer's LumiGreet job
                    # (44c4247c): the Integrator stalled and the kernel
                    # wrote a markdown draft into ``compose.yaml`` -- the
                    # job's ENTRY -- which is a file whose name promises a
                    # format it does not have.
                    #
                    # So the kernel does the two things it CAN do
                    # honestly: the work is on disk -> hand it to the
                    # reviewer; the work is NOT on disk -> say so plainly,
                    # with the exact path, and let the worker's next turn
                    # do the work.
                    hand_off = await self._hand_off_code_deliverable(event)
                    if hand_off:
                        task_complete = True
                        self._set_state(
                            "waiting",
                            "force-progress: deliverable handed to QC")
                    else:
                        if own_path:
                            ask = (
                                "You have not written the deliverable. The "
                                "kernel will not write it for you: it can "
                                "only check it. Write it now -- "
                                f"{own_path} -- "
                                "and then hand it to the QC. Do not spend "
                                "another turn inspecting the files; the "
                                "kernel tells you what is wrong with them.")
                        else:
                            # v2.2.308. This piece owns NO file, so there is
                            # no path to name. The job's deliverable belongs
                            # to the piece that WRITES it (v2.2.302), and the
                            # kernel will not take that file over.
                            ask = (
                                "You have not written anything, and this "
                                "piece owns no file of its own: the job's "
                                "deliverable belongs to the piece that "
                                "writes it, and the kernel will not write "
                                "it for you -- it can only check it. Do the "
                                "work your brief asks for, or hand this "
                                "piece to the QC.")
                        new_messages.append(Message.new(
                            from_role="HARNESS",
                            to_role=role,
                            kind=MessageKind.REQUEST,
                            body={"text": ask,
                                "task_id": self.current_task_id,
                                "subtask_id": self.current_subtask_id or "",
                                "redispatch": True},
                            task_id=self.current_task_id,
                            company_id=self.config.company_id,
                        ))
                        task_complete = False
                        self._set_state(
                            "waiting",
                            "force-progress: the kernel will not fabricate "
                            "this deliverable, asked the worker to write it")
                elif await self._deliverable_already_on_disk(fallback_path):
                    log.warning(
                        "force-progress: %s on task %s has not written this "
                        "turn, but the deliverable IS on disk -- handing it "
                        "to the QC instead of replacing it",
                        role, self.current_task_id[:8],
                    )
                    await self._execute_tool(
                        ToolCall(name="send_message",
                                 arguments={"to": "QC", "kind": "request",
                                             "task_id": self.current_task_id,
                                             "body": {"text": "Deliverable ready for review.",
                                                      "deliverable_path": fallback_path}}),
                        event,
                    )
                    task_complete = True
                    self._set_state("waiting", "force-progress: existing deliverable handed to QC")
                else:
                    fallback_content = self._build_fallback_deliverable(role, brief, own_path)
                    out = await self._execute_tool(
                        ToolCall(name="write_file",
                                 arguments={"path": fallback_path, "content": fallback_content}),
                        event,
                    )
                    # Then mark subtask delivered and notify QC so the
                    # downstream pipeline continues.
                    await self._execute_tool(
                        ToolCall(name="update_task",
                                 arguments={"task_id": self.current_task_id, "state": "delivered"}),
                        event,
                    )
                    await self._execute_tool(
                        ToolCall(name="send_message",
                                 arguments={"to": "QC", "kind": "request",
                                             "task_id": self.current_task_id,
                                             "body": {"text": "Deliverable written by force-progress takeover.",
                                                      "deliverable_path": fallback_path}}),
                        event,
                    )
                    task_complete = True
                    self._set_state("waiting", "force-progress: worker produced deliverable, marked delivered")
            elif role in {"Programmer", "Engineer"}:
                # v2.2.70: the kernel does NOT fabricate code.
                #
                # A speculative deliverable is a reasonable last resort
                # for a piece of prose. It is not a reasonable last
                # resort for a program: a kernel-written "app.js" is a
                # fake deliverable, and a fake deliverable is worse
                # than no deliverable, because it ships.
                #
                # So for a code worker the takeover does the two things
                # it CAN do honestly:
                #   * the work is on disk -> hand it to the reviewer;
                #   * the work is NOT on disk -> say so plainly, with
                #     the exact path, and let the worker's next turn do
                #     the work.
                hand_off = await self._hand_off_code_deliverable(event)
                if hand_off:
                    task_complete = True
                    self._set_state("waiting", "force-progress: code deliverable handed to QC")
                else:
                    # v2.2.136. The takeover was ALREADY counted when the
                    # gate fired (and charged to the job). Counting it
                    # again here made every Programmer takeover cost
                    # double, so a code worker ran out of its rescue
                    # budget twice as fast as any other role.
                    new_messages.append(Message.new(
                        from_role="HARNESS",
                        to_role=role,
                        kind=MessageKind.REQUEST,
                        body={"text": (
                            "You have not written the deliverable. This is "
                            "the code deliverable and the kernel will not "
                            "write it for you: it can only check it. "
                            f"Write it now -- {output_path or 'the path in your spec'} "
                            "-- and then hand it to the QC. Do not spend "
                            "another turn inspecting the files; the kernel "
                            "tells you what is wrong with them."),
                            "task_id": self.current_task_id,
                            "subtask_id": self.current_subtask_id or "",
                            "redispatch": True},
                        task_id=self.current_task_id,
                        company_id=self.config.company_id,
                    ))
                    task_complete = False
                    self._set_state("waiting", "force-progress: no deliverable yet, asked the worker to write it")
            elif role == "COO":
                # COO should plan. Submit a single-subtask plan to the
                # assigned_to role (or default to Copywriter).
                assigned_role = assigned if assigned in {"Copywriter", "Designer", "Engineer", "Marketer", "Writer", "Researcher"} else "Copywriter"
                # v2.2.125: the default plan names the file the job
                # DECLARED, not "deliverable.md". The plan is what the
                # worker is told to write; a plan that names a file
                # nobody asked for produces a file nobody asked for.
                declared_path = declared_output_path(spec_dict, self.current_task_id)
                declared_name = (declared_path.rsplit("/", 1)[-1]
                                 if declared_path else "deliverable.md")
                plan = [{"title": (t.title if t else "Execute task")[:120],
                         "assigned_to": assigned_role,
                         "spec": {"brief": brief,
                                  "output_path": declared_path or f"jobs/{self.current_task_id}/deliverable.md",
                                  "requirements": [f"{declared_name} produced"]}}]
                out = await self._execute_tool(
                    ToolCall(name="submit_plan",
                             arguments={"task_id": self.current_task_id, "subtasks": plan}),
                    event,
                )
                task_complete = True
                self._set_state("waiting", "force-progress: COO submitted default plan")

        # v2.2.133: THE TURN ENDED AND THE PIECE IS STILL OWING WORK.
        #
        # This runs LAST, after the hand-over gate (the file may be on
        # disk) and after the force-progress gate (the kernel may have
        # taken the work over). If either of them dealt with the piece,
        # the piece no longer owes work and this is a no-op.
        #
        # What is left is the case the live spread found: the worker
        # answered with prose, wrote nothing, and the piece stayed
        # "running" for ever. The kernel re-dispatches the piece (a
        # fresh assignment) up to a cap, and fails it when the cap is
        # reached, so the job can move on instead of hanging.
        if (self.config.role in self._DELIVERABLE_ROLES
                and self.current_subtask_id):
            try:
                _piece = await self._piece_owes_work()
            except Exception:  # noqa: BLE001
                _piece = None
            if _piece is not None:
                try:
                    _what = await self._redispatch_unfinished_piece(_piece, new_messages)
                except Exception:  # noqa: BLE001
                    log.exception("could not recover the unfinished piece %s",
                                  str(self.current_subtask_id or "")[:8])
                    _what = ""
                if _what == "redispatched":
                    task_complete = False
                    self._set_state("waiting",
                                    "piece not done: re-dispatched to the worker")
                elif _what == "failed":
                    task_complete = False
                    self._set_state("waiting",
                                    "piece failed with no work: the COO must re-plan")
            # v2.2.347. A NOTE ON WHAT IS NOT HERE.
            #
            # A first draft of this release also settled the piece on
            # the general end-of-turn path, on the theory that a worker
            # that simply stopped left its piece `running` for ever.
            # The measurement says the kernel already handles that: the
            # hand-over gate reads the disk, and a piece whose file is
            # there is handed to the QC ("hand-off on disk: ... is on
            # disk and the model never handed it over"). So the change
            # could not be proven on an assertion -- it proved nothing --
            # and it was taken back out.
            #
            # A fix that cannot be proved is not a fix. It is a risk.

            # v2.2.176: THE RESCUE BUDGET IS CHARGED HERE.
            #
            # The charge used to happen BEFORE the rescue ran, so a rescue
            # that produced nothing still spent the job's budget. The
            # planning rescue charges itself (it only counts when the plan
            # went through), and every other rescue is charged here, after
            # it has done its work.
            if charge_takeover:
                try:
                    self.tasks.record_job_takeover(self.current_task_id)
                except Exception:  # noqa: BLE001
                    log.exception("could not record the takeover of task %s",
                                  str(self.current_task_id or "")[:8])

        return _ActResult(
            new_messages=new_messages,
            task_complete=task_complete,
            made_progress=made_progress,
            turn_stop_reason=str(self._turn_stop_reason or ""),
            turn_outcome=str(self._turn_outcome or ""),
        )

    async def _settle_a_piece_left_running(self, reason: str,
                                           new_messages: list[Any]) -> str:
        """A TURN THAT ENDS MUST NOT LEAVE ITS PIECE RUNNING.

        v2.2.345. THE ZOMBIE PIECE.

        A piece in ``running`` means "a worker is on it". When the turn
        that was on it ends -- and does NOT hand the deliverable over --
        that is no longer true, and the piece must LEAVE ``running``.
        Otherwise it is a zombie: the delivery gate refuses to ship a job
        with a piece QC has not ruled on, and the piece will never be
        ruled on, because nobody is working on it.

        Live proof -- the Beacon & Form eval job (``c7bee7d6``), measured
        2026-11-24. The Programmer's turn ran out of its 900 s model
        budget and ended; its piece stayed ``running``; the job sat in
        ``qc_review`` for 55 minutes with every declared file on disk and
        QC-passed, and the run timed out with a deliverable nobody could
        ship.

        So the piece is FAILED here, with the reason, and the COO is told
        to re-plan it. A failed piece is a piece the COO re-plans, and a
        job with a failed piece can still finish.

        The piece is NOT failed when the hand-over owns it (it is with
        the reviewer, or its file is already on record) -- the kernel does
        not touch a piece that somebody else is working on.
        """
        from .task import SubtaskState
        if self.config.role not in self._DELIVERABLE_ROLES:
            return ""
        if not self.current_subtask_id:
            return ""
        try:
            piece = self.tasks.get_subtask(self.current_subtask_id)
        except Exception:  # noqa: BLE001
            piece = None
        if piece is None:
            return ""
        try:
            state = str(getattr(piece.state, "value", piece.state) or "")
        except Exception:  # noqa: BLE001
            state = ""
        if state != "running":
            # The hand-over owns it: the piece is with the reviewer.
            return ""
        if str(getattr(piece, "deliverable_path", "") or ""):
            # The hand-over owns it: the file is already on record.
            return ""
        note = ("the turn ended and the deliverable was never handed over: "
                + str(reason or "the worker stopped"))
        try:
            piece.transition(SubtaskState.FAILED, by="harness", note=note)
            self.tasks.save_subtask(piece)
        except Exception:  # noqa: BLE001
            log.exception("could not fail the piece %s left running",
                          str(self.current_subtask_id or "")[:8])
            return ""
        try:
            self.bus.crutch_counters["piece_failed_no_handover"] = (
                self.bus.crutch_counters.get("piece_failed_no_handover", 0) + 1)
        except Exception:  # noqa: BLE001
            pass
        log.warning(
            "piece left running by a turn that ended: %s -- failing %s so "
            "the COO can re-plan it (%s)",
            self.config.role, str(self.current_subtask_id or "")[:8], reason)
        try:
            from .message import Message, MessageKind
            new_messages.append(Message.new(
                from_role="HARNESS",
                to_role="COO",
                kind=MessageKind.REQUEST,
                body={
                    "text": (
                        f"PIECE FAILED -- a new plan is needed for task "
                        f"{self.current_task_id}. The piece "
                        f"\"{getattr(piece, 'title', '')}\" was dispatched to "
                        f"{getattr(piece, 'assigned_to', '')} and the worker "
                        f"never handed the deliverable over: {note} "
                        "Re-plan it (a fresh piece, or a role that can "
                        "serve it)."),
                    "task_id": self.current_task_id,
                    "subtask_id": str(getattr(piece, "id", "")),
                    "failed_piece": True,
                },
                task_id=self.current_task_id,
                company_id=self.config.company_id,
            ))
        except Exception:  # noqa: BLE001
            log.exception("could not tell the COO about the piece that "
                          "was left running")
        return "failed"

    def _end_turn_with_reason(self, reason: str,
                              outcome: str = "",
                              new_messages: list[Any] | None = None) -> _ActResult:
        """End this turn, and say WHY -- and what happens to the request.

        v2.2.267. A turn the kernel ended on purpose is not a stuck
        turn (v2.2.262), and a turn the PROVIDER ended is not one
        either. Four paths used to return a bare ``_ActResult`` -- the
        provider refused, the request was invalid, the turn ran out of
        time, the provider did not answer -- and each of them left the
        run loop with nothing to say but "could not make progress ...
        Auto-failing the request".

        Live proof -- the LumiGreet job (8d350c8a), 2026-10-29. The
        Programmer's turns were refused with HTTP 402 (the minimax
        Token Plan limit) and EVERY one of them was published to the
        owner as::

            (Programmer could not make progress: think_and_act exited
            via stuck detection with no tool calls completed.
            Auto-failing the request.)

        The customer pasted that message and called it garbage. What
        had happened is that the account's WINDOW was exhausted, so the
        job was PARKED (v2.2.145) and resumed by itself. It was never
        stuck, and it was never auto-failed.

        So the turn says what happened AND what happens to the request
        now -- the two are different facts, and only the first one
        used to be told.

        The instance flag ``_turn_stopped`` is NOT set here: it means
        "the kernel stopped the tool loop", and this turn ends by
        returning. The reason and the outcome travel in the result,
        which is what the run loop reads.
        """
        self._turn_stop_reason = str(reason or "")
        self._turn_outcome = str(outcome or "")
        return _ActResult(
            # v2.2.345. The messages the turn produced belong to the turn.
            # The old code dropped them, so the message that explained WHY
            # a piece was failed never reached the COO that has to re-plan
            # it.
            new_messages=list(new_messages or []), task_complete=False,
            turn_stop_reason=self._turn_stop_reason,
            turn_outcome=self._turn_outcome,
        )

    def _note_takeover_cap_reached(self) -> bool:
        """True the FIRST time this job is recorded as out of rescues.

        v2.2.136. The force-progress gate fires on every turn of a
        stuck job, so the cap is reached over and over. The fact that
        matters is one fact -- this job ran out of rescues -- and the
        marker for it lives on the TASK, so it survives the turn, the
        process and the restart.

        This is the same shape as the piece's re-dispatch notes: the
        count lives with the thing it counts.
        """
        if not self.current_task_id:
            return True
        try:
            t = self.tasks.get(self.current_task_id)
        except Exception:  # noqa: BLE001
            return True
        if t is None:
            return True
        notes = getattr(t, "notes", None)
        if not isinstance(notes, list):
            notes = []
            t.notes = notes
        for n in notes:
            if isinstance(n, dict) and n.get("kind") == "force_progress_cap_reached":
                return False
        try:
            notes.append({
                "kind": "force_progress_cap_reached",
                "at": time.time(),
                "by": self.config.role,
            })
            self.tasks.save(t)
        except Exception:  # noqa: BLE001
            log.exception("could not record the takeover cap of task %s",
                          str(self.current_task_id or "")[:8])
            return True
        return True

    def _job_requirement_block(self) -> str:
        """WHAT THIS JOB ASKED FOR -- the brief and the file contract.

        v2.2.240. THE REQUIREMENT IS IN THE WORKER'S CONTEXT.

        A piece's assignment very often says "build it to the job's own
        requirements -- the brief, the acceptance rules and the other
        files of the set". That is a POINTER to something the worker does
        not have, so the worker goes to look for it: the job store, the
        conversation log, another job's files. And the worker has no
        `read_messages` tool to ask with, so it greps.

        Live proof -- the Neuragreet web-app job (13f6a6c9), measured on
        the v2.2.239 build. The Programmer spent whole turns grepping a
        forty-three megabyte conversation log for a spec that was never
        going to be there, and hit the fifty-call tool cap; the Engineer
        was handed a piece whose whole brief was "Redo it from the
        deliverable's own requirements" -- which the deliverable never
        states -- and wrote nothing either.

        So the requirement goes IN the context, in the worker's own
        words, read through the ONE reader the reviewer and the ship gate
        use (``brief.brief_text`` and ``brief.contract_for``). What the
        worker is asked to build is then something it HAS, not something
        it has to find.
        """
        if not self.current_task_id:
            return ""
        try:
            parent = self.tasks.get(str(self.current_task_id))
        except Exception:  # noqa: BLE001
            return ""
        spec = getattr(parent, "spec", None) if parent is not None else None
        if not isinstance(spec, dict):
            return ""
        try:
            from . import brief as brief_contract
            text = brief_contract.brief_text(spec)
            contract = brief_contract.contract_for(spec)
        except Exception:  # noqa: BLE001
            return ""
        if not text and not contract:
            return ""
        parts = [
            "# WHAT THIS JOB ASKED FOR (the requirement, in full)",
            "",
            "This is the job's own brief. It is what the deliverable must "
            "be. It is here, in full: build to IT, and do NOT go looking "
            "for it on disk or in the job store.",
        ]
        files = contract.get("required_files") or []
        if files:
            parts += ["", "## THE FILES OF THE DELIVERABLE",
                      ", ".join(str(f) for f in files)]
            if contract.get("entry"):
                parts.append("The entry point is %s."
                             % contract.get("entry"))
            if contract.get("package_format"):
                parts.append("It is delivered as %s."
                             % contract.get("package_format"))
        if text:
            body = text
            if len(body) > _JOB_BRIEF_CHARS:
                body = (body[:_JOB_BRIEF_CHARS]
                        + "\n\n... [the brief continues; %d more chars]"
                          % (len(text) - _JOB_BRIEF_CHARS))
            parts += ["", "## THE BRIEF", "", body]
        return "\n".join(parts)

    def _current_piece_spec(self) -> dict[str, Any]:
        """The piece's own spec, as the store holds it.

        v2.2.367. THE ONE READER OF THE PIECE'S SPEC.
        """
        if not self.current_subtask_id:
            return {}
        try:
            piece = self.tasks.get_subtask(self.current_subtask_id)
        except Exception:  # noqa: BLE001
            log.exception("could not read the piece %s",
                          str(self.current_subtask_id or "")[:8])
            return {}
        spec = getattr(piece, "spec", None) if piece is not None else None
        return spec if isinstance(spec, dict) else {}

    def _current_assignment_block(self) -> str:
        """The piece's own assignment, in full, for the worker's context.

        v2.2.228. THE ONE READER OF THE ASSIGNMENT, rendered as prose
        the model can use instead of a JSON line it has to parse.

        It is the piece's spec exactly as the store holds it -- the same
        fields, the same words -- and it is cut at the same window an
        assignment is cut at (``MAX_EVENT_CHARS``), because that window
        is sized for an assignment.
        """
        spec = self._current_piece_spec()
        if not spec:
            return ""
        body = _render_spec(spec)
        if not body.strip():
            return ""
        if len(body) > MAX_EVENT_CHARS:
            body = (body[:MAX_EVENT_CHARS]
                    + f"\n\n... [truncated {len(body) - MAX_EVENT_CHARS} chars]")
        return ("# YOUR ASSIGNMENT (the whole of it)\n\n"
                "This is your assignment. It is here, in full. Do NOT go "
                "looking for it on disk and do NOT read the job store: "
                "there is no `read_messages` tool, and hunting for the "
                "spec burns your whole turn and ships nothing.\n\n"
                + body)

    async def _publish_to_self(self, text: str) -> None:
        """Tell this agent, in its own words, what it has to do.

        v2.2.70. The kernel can name a defect the worker cannot see.
        A worker that is told "the deliverable does not hang together:
        these class names disagree" can fix it in one edit; a worker
        left to find it will spend its whole tool budget looking.
        """
        try:
            await self.bus.publish(Message.new(
                from_role="HARNESS",
                to_role=self.config.role,
                kind=MessageKind.REQUEST,
                body={"text": text, "task_id": self.current_task_id,
                      "subtask_id": self.current_subtask_id or "",
                      "redispatch": True},
                task_id=self.current_task_id,
                company_id=self.config.company_id,
            ))
        except Exception:  # noqa: BLE001
            log.exception("could not tell %s what to fix", self.config.role)

    def _revision_refusal_count(self, piece: Any) -> int:
        """How many times the hand-over of the REJECTED file was refused.

        v2.2.173. The count lives on the PIECE (in its notes), because the
        piece is the thing that is being asked again -- the agent is
        recreated per turn, the piece is not. A cap that resets each
        turn is not a cap.

        v2.2.226. A BURST OF REFUSALS IS ONE REFUSAL.

        Live proof -- the LumiGreet job (69d124c5), measured on the
        v2.2.223 build. The Programmer role has a POOL: three instances
        of it were live, and each one that picked the piece up found
        the file on disk unchanged and refused the hand-over. THREE
        REFUSALS LANDED INSIDE SEVENTEEN SECONDS and the cap of three
        fired, so the piece failed -- not because the worker had
        refused three times over three attempts, but because three
        instances of the same worker had refused at once.

        So a refusal only counts when the LAST COUNTED refusal is at
        least ``_REVISION_REFUSAL_WINDOW`` seconds old. A burst is one
        refusal; a worker that really is stuck is counted once per
        window, which still ends the piece -- and ends it on evidence
        rather than on a coincidence.

        v2.2.279. ONE COUNTER for both hand-over paths, so a refusal on
        the message path and a refusal on the auto hand-off path are the
        same refusal as far as the cap is concerned. The implementation
        moved to ``tools.revision_refusal_count``.
        """
        from .tools import revision_refusal_count
        return revision_refusal_count(piece)

    def _piece_takeover_count(self) -> int:
        """How many times the kernel has TAKEN OVER on this piece.

        v2.2.227. The job's budget counts the rescues the JOB paid for;
        this counts the rescues THIS PIECE paid for.

        Live proof -- the LumiGreet job (69d124c5), measured on the
        v2.2.223 build: the job's three rescues were spent, and a piece
        that had never been rescued could not be rescued either, because
        the budget that was spent belonged to pieces that no longer
        existed.

        So the piece gets its own count: three rescues for ONE piece is
        three rescues too many, and the piece that is stuck is the one
        that stops.
        """
        piece = None
        try:
            if self.current_subtask_id:
                piece = self.tasks.get_subtask(self.current_subtask_id)
        except Exception:  # noqa: BLE001
            log.exception("could not read the piece %s",
                          str(self.current_subtask_id or "")[:8])
            piece = None
        if piece is None:
            return 0
        notes = getattr(piece, "notes", None)
        if not isinstance(notes, list):
            return 0
        return sum(1 for n in notes
                   if isinstance(n, dict)
                   and n.get("kind") == "force_progress_takeover")

    def _record_piece_takeover(self) -> None:
        """Charge this rescue to the piece it rescued."""
        if not self.current_subtask_id:
            return
        try:
            piece = self.tasks.get_subtask(self.current_subtask_id)
        except Exception:  # noqa: BLE001
            log.exception("could not read the piece %s",
                          str(self.current_subtask_id or "")[:8])
            return
        if piece is None:
            return
        try:
            notes = getattr(piece, "notes", None)
            if not isinstance(notes, list):
                notes = []
                piece.notes = notes
            notes.append({
                "kind": "force_progress_takeover",
                "at": time.time(),
                "by": self.config.role,
            })
            self.tasks.save_subtask(piece)
        except Exception:  # noqa: BLE001
            log.exception("could not charge the rescue to the piece %s",
                          str(self.current_subtask_id or "")[:8])

    async def _fail_unchanged_revision(self, piece: Any, reason: str) -> bool:
        """Fail a revision piece the worker refuses to redo.

        v2.2.173. The refusal is right; refusing for ever is not. When
        the cap is reached the piece fails, so the COO re-plans it, and
        the job can move on. A failure is a plan somebody can see.

        v2.2.279. The implementation moved to
        ``tools.fail_unchanged_revision``, so the cap ends in the SAME
        STATE whichever hand-over path reached it.
        """
        from .tools import fail_unchanged_revision
        return await fail_unchanged_revision(
            self.bus, self.tasks, str(self.current_task_id or ""),
            self.config.company_id or "", piece, reason)

    async def _deliverable_already_on_disk(self, rel_path: str) -> bool:
        """True when the worker has ALREADY written this file.

        v2.2.70. The force-progress takeover writes a speculative
        deliverable. It must never write one OVER work that exists --
        that is not a safety net, it is vandalism.
        """
        try:
            from .tools import _resolve_workspace_file
            p = _resolve_workspace_file(self.config.company_id or "",
                                        str(rel_path or ""),
                                        self.current_task_id)
            return bool(p is not None and p.exists() and p.is_file()
                        and p.stat().st_size > 0)
        except Exception:  # noqa: BLE001
            return False

    def _file_content_hash(self, path: str) -> str:
        """The sha256 of the file on disk, or "" when it cannot be read.

        v2.2.174. ONE reader for "is this the same bytes?", so the reader
        that asks "did the worker redo the work?" and the writer that
        records what the QC judged cannot disagree about what "the same
        content" means.

        v2.2.256. THE AGENT READS THROUGH THE SAME DOOR AS EVERYBODY
        ELSE.

        This method used to be a SECOND reader, and it resolved only
        RELATIVE paths -- so every caller that held an absolute path
        (this file's own watcher, the piece-file note) was told the file
        could not be read. The answer was "" for every file, and
        everything built on that answer -- "is this the version the QC
        rejected?" -- answered "no" for ever.
        """
        rel = str(path or "")
        if not rel:
            return ""
        try:
            from .tools import _file_content_hash as _reader
            return _reader(self.config.company_id or "",
                           str(self.current_task_id or ""), rel)
        except Exception:  # noqa: BLE001
            log.exception("could not hash the deliverable of %s",
                          str(self.current_task_id or "")[:8])
            return ""

    def _revision_file_is_unchanged(self, sub: Any, path: str) -> str:
        """The rejected content hash, when this file IS the rejected version.

        v2.2.129. Returns the rejected hash as a string when the file on
        disk is BYTE-FOR-BYTE the version the QC rejected, and ``""``
        when it is not.

        The chain of facts:

        1. A revision subtask's spec carries ``revision_of``: the id of
           the piece it replaces.
        2. The rejected piece carries ``qc_content_hash``: the hash of
           the content the QC judged (v2.2.18). It is the hash of the
           WHOLE SET when the piece declares one (v2.2.121).
        3. So the question "did the worker actually redo the work?" is
           answered by comparing the CURRENT fingerprint of the file
           with the hash the QC recorded.

        The fingerprint comes from ``tools._deliverable_fingerprint``
        -- ONE implementation, the same one the verdict handler stored
        -- so the two sides cannot disagree about what "the same
        content" means. The spec used is the spec of the piece that was
        JUDGED, because that is the spec that says which files the set
        has.

        When the piece is not a revision, or the QC never recorded a
        hash, or the file cannot be read, the answer is ``""``: do not
        guess. A false "unchanged" would block a legitimate hand-over.

        v2.2.279. ONE READER.

        The implementation moved to ``tools.rejected_bytes_on_disk``,
        because the MESSAGE path asks the same question -- a worker may
        hand its own piece over with one ``send_message(to="QC")``, and
        that path had no gate at all (live proof: the Drip Dash job
        49fcbc7e, where the worker was told the file was still the
        rejected one and handed it over in the same millisecond). Two
        readers would be two answers to one question, so there is one
        reader and this method is its name in this file.
        """
        from .tools import rejected_bytes_on_disk
        return rejected_bytes_on_disk(
            self.tasks, self.config.company_id or "",
            str(self.current_task_id or ""), sub, path)

    # ------------------------------------------------------------------
    # v2.2.133: A WORKER THAT ANSWERS WITH PROSE HAS NOT DONE ITS PIECE
    # ------------------------------------------------------------------
    #
    # Live symptom (the re-run spread, task c07df582, the Kestrel scope
    # proposal). The COO dispatched the piece to the Writer. The Writer
    # picked the assignment up, the model replied with TEXT -- "action:
    # respond", at iteration 0 -- and the turn ended. The piece stayed
    # ``running``, no file was written, and the job sat there for 40
    # minutes until the stall watchdog's 40-minute threshold noticed it.
    # The customer got nothing and the job could neither finish nor
    # fail.
    #
    # The kernel already knows this the moment the turn ends: the piece
    # is still RUNNING, the piece has no ``deliverable_path``, the
    # worker called no ``write_file``, and there is no file on disk.
    # A worker that produces nothing has not finished its piece, and
    # the kernel has to say so instead of ending the turn in silence.
    #
    # Three steps, in this order:
    #   1. CORRECT IN-TURN (capped): the model is still in the turn and
    #      still has the assignment in its context, so the cheapest fix
    #      is one sentence telling it what the next tool call must be.
    #   2. RE-DISPATCH THE PIECE (capped): if the model keeps answering
    #      with prose, the worker gets a FRESH assignment -- the same
    #      recovery the stall watchdog uses for "the worker never
    #      produced a file".
    #   3. FAIL THE PIECE: when the re-dispatch cap is reached the piece
    #      is failed with a reason and the job goes back to the COO for
    #      a new plan. A failed piece is a job that can finish; a piece
    #      that is RUNNING for ever is a job that never will.

    # v2.2.246: THE TURN MUST END WITH ITS FILE.
    #
    # "jobs need to finnish there is no getting stuck unless its
    # something like the API key stops working bots dont get to decide
    # the completion of the job."
    #
    # A worker whose piece owns a file has ONE job in that turn: the
    # file has to be ON DISK when the turn ends. The kernel used to
    # measure progress with "did a tool call succeed?" (v2.2.9), and
    # ``run_python`` succeeds every single time -- so a worker that ran
    # scripts and printed their output for a whole turn was a worker
    # MAKING PROGRESS, and nothing ever said "the file is still not
    # there".
    #
    # Live proof -- the LumiGreet job (8d350c8a), measured on the
    # v2.2.245 build: the Programmer made 398 model calls and 385
    # ``run_python`` calls, and wrote the file ZERO times. 162 turns
    # ended with no file at all.
    #
    # So the kernel measures the FILE, and says so IN THE TOOL RESULT,
    # where the model is already reading.

    def _piece_file_piece_of(self, rel: str) -> Any:
        """The piece that owns this file, or None."""
        if not rel or not self.current_subtask_id:
            return None
        try:
            return self.tasks.get_subtask(self.current_subtask_id)
        except Exception:  # noqa: BLE001
            return None

    def _piece_file_snapshot(self) -> tuple[str, Any, tuple[Any, ...] | None]:
        """The file this piece owns, and how it looked before the turn.

        v2.2.246. ONE reader for "the file this piece must produce".
        """
        rel = ""
        if self.current_subtask_id:
            try:
                piece = self.tasks.get_subtask(self.current_subtask_id)
            except Exception:  # noqa: BLE001
                piece = None
            if piece is not None:
                spec = getattr(piece, "spec", None)
                spec = spec if isinstance(spec, dict) else {}
                rel = piece_output_path(
                    spec, str(getattr(piece, "deliverable_path", "") or ""))
        if not rel or not self.current_task_id:
            return "", None, None
        # The CANONICAL place: the job folder. Not the resolver's answer
        # -- the resolver answers "where did the worker put the file?",
        # and it says "nowhere" exactly when the worker has not written
        # it yet, which is the case the kernel has to measure.
        name = job_paths.job_relative_name(rel, self.current_task_id)
        if not name:
            name = str(rel).replace("\\", "/").strip("/").rsplit("/", 1)[-1]
        try:
            abs_path = job_paths.job_abs_path(
                self.config.company_id or "", self.current_task_id, name)
        except Exception:  # noqa: BLE001
            abs_path = None
        if abs_path is None:
            return rel, None, None
        return rel, abs_path, self._file_fingerprint(abs_path)

    @staticmethod
    def _file_fingerprint(path: Any) -> tuple[Any, ...] | None:
        """(exists, size, mtime_ns) of a file.

        ``(False, 0, 0)`` when the file is not there; ``None`` when the
        kernel cannot tell.
        """
        try:
            if path is None:
                return None
            p = Path(path)
            if not p.exists() or not p.is_file():
                return (False, 0, 0)
            st = p.stat()
            return (True, int(st.st_size), int(st.st_mtime_ns))
        except Exception:  # noqa: BLE001
            return None

    async def _piece_file_status(self) -> tuple[str, bool]:
        """Did the piece's file move this turn? And what to say about it.

        v2.2.246. Returns ``(note, moved)``.

        * ``moved`` is False when this piece OWNS a file and that file
          did not change during this turn: the turn has delivered
          nothing, whatever the tool said.
        * ``note`` is the one sentence to put in the tool result so the
          model acts on it -- empty when there is nothing to say.

        v2.2.256. THE OLD VERSION IS ALSO A FILE THE WORKER MUST WRITE.

        The note used to be withheld whenever the file on disk could
        not be PROVEN to be the version the reviewer rejected. The
        hand-over gate does not ask that question: it refuses the
        hand-over when the worker wrote nothing this turn, and a
        revision piece that wrote nothing is exactly that case. So the
        kernel had TWO tests for ONE fact and only one of them spoke:
        the gate refused at the END of the turn, and the model -- which
        was in the MIDDLE of the turn -- was never told.

        Live proof -- the LumiGreet job (8d350c8a), the Programmer's
        piece for ``infra/compose.production.yaml``, 02:03:15-02:03:27:
        twenty-five ``run_python`` calls, five ``read_file`` calls, and
        NOT ONE ``write_file``. The v2.2.247 refusal ("a script cannot
        produce your file") never fired, because the file WAS on disk --
        it was the old version -- and the note that unlocks that refusal
        was withheld. The piece then failed for "the worker did not redo
        the work the QC asked for after 3 refusals", and the job planned
        the same file again.

        So the piece's OWN STATE decides: a REVISION piece whose file
        has not moved this turn is told to write it -- and the script
        that cannot produce it is refused.
        """
        if self.config.role not in self._DELIVERABLE_ROLES:
            return "", True
        if not self.current_task_id or not self.current_subtask_id:
            return "", True
        if self._piece_file_written:
            return "", True
        rel = self._piece_file_rel
        abs_path = self._piece_file_abs
        if not rel or abs_path is None:
            return "", True
        current = self._file_fingerprint(abs_path)
        if current is None:
            return "", True
        if current != self._piece_file_start:
            # The file MOVED. The turn has its file.
            self._piece_file_written = True
            return "", True
        # The file did not move.
        on_disk = bool(current[0])
        rejected = False
        incomplete = ""
        if on_disk:
            rejected = await self._piece_file_is_rejected(abs_path)
            # v2.2.334. THE FILE'S OWN STATE IS A FOURTH STATE.
            #
            # A file that was cut off is neither "the version the QC
            # rejected" nor "the old version of the file your piece owes":
            # it is a FRAGMENT, and the worker has to write it WHOLE.
            #
            # The rule that survives is v2.2.256's: a REVISION piece
            # whose file has not moved this turn is told to write it, and
            # the script that cannot produce it is refused. The old
            # version of that rule said the file on disk was "the OLD
            # version", which is true and says nothing about the cut --
            # and the note now says the cut instead.
            incomplete = _file_incomplete_reason(abs_path)
            if not rejected and not incomplete and not self._piece_has_work_to_answer():
                # The file is ALREADY on disk and it is not the version
                # the QC rejected, and this piece is not a revision. Then
                # the hand-over owns it -- the worker has nothing to
                # prove, and telling it to write the file again would make
                # it rewrite good work.
                #
                # v2.2.256. A REVISION IS DIFFERENT: its whole purpose is
                # to CHANGE that file, so it is told.
                return "", True
        if self._piece_file_nags >= _PIECE_FILE_NAG_MAX:
            return "", False
        self._piece_file_nags += 1
        return self._piece_file_note_text(rel, on_disk, rejected,
                                          incomplete), False

    def _piece_is_a_revision(self) -> bool:
        """Is this piece work that exists to CHANGE a file?

        v2.2.256. A piece whose spec carries ``revision_of`` was made
        because the reviewer refused what was on disk. Its job is to
        produce different bytes, so "the file is already there" is not
        the end of the conversation -- it is the beginning.
        """
        piece = self._piece_file_piece
        spec = getattr(piece, "spec", None)
        spec = spec if isinstance(spec, dict) else {}
        return bool(str(spec.get("revision_of") or ""))

    def _piece_has_work_to_answer(self) -> bool:
        """Is there something for this worker to ANSWER?

        v2.2.256. A piece whose spec carries ``revision_of`` was made
        because the reviewer refused what was on disk. Its job is to
        produce different bytes, so "the file is already there" is not
        the end of the conversation -- it is the beginning.

        v2.2.334. BUT A REVISION WITH NOTHING TO ANSWER IS NOT A REVISION
        IN THE ONLY SENSE THAT MATTERS.

        A piece is a revision because it replaces work that did not
        stand. But the WORK is what the reviewer said was wrong. If the
        reviewer named no defect for THIS file, there is nothing to
        answer, and "the bytes must CHANGE" is a demand to rewrite good
        work with nothing to say about what to change.

        Live proof -- the customer's LumiGreet job (44c4247c), measured on
        the deployed v2.2.333 build: FOURTEEN live pieces were re-working
        files that were already whole on disk, and NOT ONE of them
        changed a byte. They were told "the bytes must CHANGE" and had
        nothing to change.

        v2.2.335. ONE READER.

        The reader moved to ``paths.piece_has_work_to_answer``, because
        the hand-over gate now asks the SAME question and it must get the
        SAME answer: a revision with nothing to answer may not have its
        hand-over refused.
        """
        from . import paths as job_paths
        return bool(job_paths.piece_has_work_to_answer(
            self._piece_file_piece, self.tasks,
            str(self.current_task_id or ""),
            str(self._piece_file_rel or "")))

    def _revision_has_work_to_answer(self, sub: Any, path: str) -> bool:
        """Does this revision have something to ANSWER? (v2.2.335)

        ONE reader: ``paths.piece_has_work_to_answer`` -- the reader the
        brief uses, so the brief and the hand-over gate cannot disagree
        about what the worker is being asked to fix.

        Live proof -- the customer's LumiGreet job (44c4247c), measured
        on the deployed v2.2.334 build: FIVE pieces were exhausted by the
        gate refusing a hand-over for a revision that had NO reviewer's
        note to answer (README.md, the maskable icon, the Caddyfile,
        compose.production.yaml, the Dockerfile). The gate refused, the
        worker could not fix what nobody had named, the piece failed, and
        the file was planned again -- 1,314 pieces for one job.
        """
        from . import paths as job_paths
        try:
            name = job_paths.job_relative_name(
                str(path or ""), str(self.current_task_id or ""))
        except Exception:  # noqa: BLE001
            name = ""
        return bool(job_paths.piece_has_work_to_answer(
            sub, self.tasks, str(self.current_task_id or ""), name))

    async def _piece_file_is_rejected(self, abs_path: Any) -> bool:
        """Is the file on disk the version the reviewer rejected?

        v2.2.256. ONE reader, so the note that says "the version the
        QC REJECTED" and the hand-over gate that refuses those bytes
        cannot disagree about it.
        """
        try:
            return bool(await self._deliverable_is_the_rejected_version(
                self._piece_file_piece, str(abs_path)))
        except Exception:  # noqa: BLE001
            return False

    def _piece_file_note_text(self, rel: str, on_disk: bool,
                              rejected: bool = True,
                              incomplete: str = "") -> str:
        """The one sentence that says: the file is not there (or is stale).

        v2.2.246. It names the EXACT path, because a worker that is
        told "write the file" without a path guesses -- and the guess
        lands outside the job folder (v2.2.242).

        v2.2.256. IT SAYS ONLY WHAT IS TRUE.

        There are three states, and the old version of this note could
        only say two of them:

        * the file is NOT on disk -- the worker has to write it;
        * the file IS on disk and it IS the version the reviewer
          rejected -- the worker has to write a DIFFERENT one;
        * the file IS on disk and the worker has written NOTHING this
          turn -- the worker has to write it, and nobody may say "the
          reviewer rejected it", because the reviewer may not have ruled
          on this piece at all.

        The third state was the live one: the note said "the version the
        QC REJECTED" for a file the QC never judged, and the worker was
        told to fix "the fixes the reviewer asked for" that did not
        exist. That is the customer's paste, word for word.

        v2.2.334. AND A FOURTH STATE: THE FILE IS CUT OFF.

        A file that was written and then truncated in the middle of an
        expression is not a file the reviewer rejected and not a file
        that is fine -- it is a file that was CUT OFF, and the worker has
        to write it WHOLE. The old note had no way to say that, so it
        said "the OLD version of the file your piece owes ... the bytes
        must CHANGE", which is true and says nothing about the cut.

        Live proof -- the customer's LumiGreet job (44c4247c), measured
        on the deployed v2.2.333 build: ``tests/e2e/flows.spec.ts`` was
        35,672 bytes with 8 unclosed brackets, and the note never said
        so. Fifty-one pieces claimed the file and none of them wrote it.
        """
        job_id = self.current_task_id or ""
        name = job_paths.job_relative_name(rel, job_id)
        target = job_paths.job_rel_path(job_id, name) if name else str(rel)
        if not target or target.endswith("/"):
            target = str(rel)
        # v2.2.318. A BINARY FILE IS WRITTEN BY THE TOOL THAT CAN WRITE IT.
        #
        # write_file writes TEXT. For a PNG it writes text under a .png
        # name, and the customer receives a file that is not an image --
        # so the guidance that says "write_file(path=..., content=...)" is
        # a dead end for a binary deliverable, and a dead end the worker
        # cannot see: it follows the instruction and the bytes are wrong.
        how = _how_to_write_the_file(target)
        if on_disk and incomplete:
            # v2.2.334. THE FILE WAS CUT OFF. Say so, and say how to
            # finish it: the first write OVERWRITES what is there, and
            # every part after it carries append=true.
            return (
                f"The file on disk is INCOMPLETE: {incomplete}. It was cut "
                f"off, so it is not a deliverable: {target}. Write the WHOLE "
                "file to that exact path, starting from its first line -- "
                "the first write_file to that path overwrites what is "
                "there, and every part after it carries append=true. An "
                "append is not a re-draft: it is the only way to finish a "
                f"file that does not fit in one message. {how}"
            )
        if on_disk and rejected:
            return (
                "The file on disk is the version the QC REJECTED: "
                f"{target}. Your piece is to produce a NEW version of "
                f"that file, so the bytes must CHANGE. {how} "
                "Writing the same content again is the same rejection again."
            )
        if on_disk:
            return (
                "The file on disk is the OLD version of the file your "
                f"piece owes: {target}. It has not changed during this "
                "turn, and your piece is to produce a NEW version of it, "
                f"so the bytes must CHANGE. {how} "
                "Do not run another script to look at the "
                "project: read what you need in ONE call, then write that "
                "file. The reviewer only ever sees the bytes on disk."
            )
        return (
            "Your piece is ONE FILE and it is NOT on disk yet: "
            f"{target}. Nothing you have run so far produced it. The "
            "customer receives the FILE, not what a script printed. "
            f"{how} Do not run another "
            "script to look at the project: read what you need, then "
            "write that file. When it is on disk, hand it to the QC."
        )

    def _is_reading_its_own_file(self, tc: Any) -> bool:
        """Is this read_file asking for THE FILE THIS PIECE OWES?

        v2.2.330. The piece's own file is named in the piece's own
        ``output_path`` -- ``jobs/<job>/<path>`` -- and the worker asks
        for it the same way. An absolute path that ENDS with the job
        relative path is the same file, so it counts too.
        """
        rel = str(self._piece_file_rel or "").strip().replace("\\", "/")
        if not rel:
            return False
        try:
            args = getattr(tc, "arguments", None) or {}
            asked = str(args.get("path") or "").strip().replace("\\", "/")
        except Exception:  # noqa: BLE001
            return False
        if not asked:
            return False
        if asked == rel:
            return True
        return asked.endswith("/" + rel) or asked.endswith(rel)

    def _piece_owes_the_file(self) -> bool:
        """Does this worker still owe THIS file?

        v2.2.334. THE FILE ON DISK DECIDES.

        * the file is NOT on disk -- the worker owes it;
        * the file is on disk and INCOMPLETE -- it was cut off, so the
          worker owes a WHOLE file;
        * the file is on disk, whole, and there is something to ANSWER --
          the worker owes a rewrite;
        * the file is on disk, whole, and there is NOTHING to answer --
          the hand-over owns it and the worker owes nothing.

        The reader of "is this file whole" is the SAME reader the delivery
        gate and the owed-file reader ask, and the reader of "is there
        something to answer" is the SAME reader the brief uses. So the
        note, the refusal and the brief cannot disagree about what this
        worker owes.
        """
        if not self._piece_file_rel or self._piece_file_abs is None:
            return True
        current = self._file_fingerprint(self._piece_file_abs)
        if current is None:
            return True
        if not current[0]:
            # The file is not there at all.
            return True
        if _file_incomplete_reason(self._piece_file_abs):
            # It was cut off: the worker owes a WHOLE file.
            return True
        if self._piece_has_work_to_answer():
            # There is a rejection to answer: the worker owes a rewrite.
            return True
        # v2.2.334. A piece that is NOT a revision was planned to WRITE
        # this file -- that is its job, and the bytes on disk are
        # somebody else's. A REVISION with nothing to answer owes
        # nothing: the hand-over owns it.
        return not self._piece_is_a_revision()

    async def _piece_file_explore_refusal(self, tc: Any) -> dict[str, Any] | None:
        """Refuse a script that cannot produce the file this piece owes.

        v2.2.247. A NOTE is advice; a REFUSAL is a rule.

        The v2.2.246 note put the truth in the tool result -- "your piece
        is ONE FILE and it is NOT on disk yet: jobs/<id>/<file>" -- and the
        model read it and ran another script. So the kernel now refuses
        the one tool that cannot produce the deliverable, and the refusal
        says what to do instead.

        One free look is allowed: the model may need to read the project
        before it can write a file that belongs with the other files. The
        refusal starts AFTER the kernel has already said "your file is
        not there" -- so the model has been told, and is choosing to look
        instead of write.

        The second refusal ends the turn (the same rule as any other
        repeated refusal): a worker that will not write its file does not
        get to spend the whole tool budget looking at the project.
        """
        name = str(getattr(tc, "name", "") or "")
        if name not in ("run_python", "read_file"):
            return None
        if self._piece_file_written:
            return None
        # v2.2.334. THE WORKER OWES THE FILE OR IT DOES NOT.
        #
        # A refusal that says "write the file NOW" is only right when the
        # worker has a file to write. When the file on disk is whole and
        # there is nothing to answer, the worker owes NOTHING: the
        # hand-over owns it, and refusing its reads for "exploring
        # instead of writing" is refusing the only thing it has to do.
        #
        # Live proof -- the customer's LumiGreet job (44c4247c), measured
        # on the deployed v2.2.333 build: fourteen live pieces were
        # re-working files that were already whole, and every read and
        # every script was refused with "a read cannot produce your
        # file" / "a script cannot produce your file" -- for a file that
        # was already there and already whole.
        if not self._piece_owes_the_file():
            return None
        # v2.2.264. THE READS ARE COUNTED, AND THEY ARE BUDGETED.
        #
        # A read is how the worker gets the context it needs to write a
        # file that belongs with the other files. It is NOT how it
        # spends the turn: in five minutes the Programmer read 65 files
        # and wrote 4, and every piece it owned was still empty.
        #
        # So the reads are counted from the first one, and the ones
        # over the budget are refused with the one thing to do instead.
        if name == "read_file":
            self._piece_file_reads += 1
        # v2.2.330. A WORKER MAY READ THE FILE ITS OWN PIECE OWES.
        #
        # The look budget exists for a reason: on the live run the
        # Programmer called read_file 65 times, run_python 21 times and
        # write_file 4 times, and every piece it owned was still empty.
        # Reading the PROJECT is how a worker avoids writing its file.
        #
        # But reading THE FILE YOU ARE ABOUT TO REWRITE is not that. It
        # is the most relevant read possible -- and the kernel itself
        # asks for it. The note the worker gets when the file on disk has
        # moved since the reviewer's notes were written says:
        #
        #     THE FILE ON DISK IS NOT THE VERSION THESE NOTES WERE
        #     WRITTEN ABOUT -- it has been rewritten since the reviewer
        #     wrote them, so some of the points below may already be
        #     fixed. Read the file FIRST.
        #
        # And then the kernel REFUSED the read:
        #
        #     piece file not written: refusing read_file for Programmer
        #         (piece a324482c) -- the file is jobs/.../README.md and
        #         a read cannot produce it
        #
        # Live proof -- the customer's LumiGreet job (44c4247c), measured
        # on the deployed v2.2.329 build, 2026-11-22. TWENTY-ONE pieces
        # were re-working files that were already whole, all of them
        # Programmer, all of them stuck on the same thing: the worker
        # read the file it was told to read, was refused, tried a script,
        # was refused, and the turn ended with the file unchanged. The
        # hand-over was then refused for an UNCHANGED content hash, the
        # cap was spent, and the piece failed -- twenty-one times.
        #
        # So the kernel must not contradict its own instruction. A read
        # cannot PRODUCE the deliverable; it can HELP with it, and the
        # one read that helps most is the read of the file the piece
        # owes.
        #
        # The budget still holds: the look budget still applies to every
        # OTHER file, and the own-file read has its own small cap, so a
        # worker cannot spend the turn reading its own file either.
        if name == "read_file" and self._is_reading_its_own_file(tc):
            # v2.2.330. ... but NOT for a BINARY deliverable.
            #
            # A read of a TEXT file the piece owes tells the worker what
            # it has to rewrite. A read of a PNG's bytes tells it
            # nothing: ``write_file`` writes UTF-8 text, so the file
            # cannot be re-emitted from what was read -- it has to be
            # produced by a SCRIPT (v2.2.318). And the refusal for a
            # binary deliverable names that script, which is the whole
            # point of the refusal.
            if not is_binary_path(str(self._piece_file_rel or "")):
                self._piece_file_own_reads += 1
                if self._piece_file_own_reads <= _PIECE_FILE_OWN_READ_MAX:
                    return None
        if self._piece_file_nags < 1:
            # The kernel has not said anything yet: one free look.
            return None
        if name == "read_file" and self._piece_file_reads <= _PIECE_FILE_LOOK_MAX:
            # Inside the budget: the worker is gathering context.
            return None
        rel = self._piece_file_rel
        abs_path = self._piece_file_abs
        if not rel or abs_path is None:
            return None
        current = self._file_fingerprint(abs_path)
        if current is None:
            return None
        if current != self._piece_file_start:
            self._piece_file_written = True
            return None
        # v2.2.318. A BINARY FILE IS PRODUCED BY THE SCRIPT, NOT BY
        # write_file.
        #
        # The refusal below says "a script cannot produce your file" --
        # and for a TEXT file that is true: write_file can. For a PNG it
        # is FALSE: write_file writes text, so it cannot produce one
        # either, and the refusal would send the worker to a tool that
        # cannot do the job. A refusal that names a DIFFERENT action is a
        # loop being bought (v2.2.142).
        #
        # So the script is NOT refused for a binary deliverable. The file
        # still has to MOVE, which is what the nag and the turn-end check
        # are for: a script that prints and does not write has produced
        # nothing, exactly like a read that prints and does not write.
        if name == "run_python" and _is_a_binary_file(rel):
            return None
        # v2.2.256. The same state the note uses, so the refusal and the
        # note cannot tell the worker two different things about the
        # same file.
        rejected = await self._piece_file_is_rejected(abs_path)
        # v2.2.334. And the same state about the file being CUT OFF: a
        # file that was truncated is not the old version, it is a
        # fragment, and the worker has to write it whole.
        incomplete = _file_incomplete_reason(abs_path)
        note = self._piece_file_note_text(rel, bool(current[0]), rejected,
                                          incomplete)
        if name == "read_file":
            # v2.2.264. You have read enough; a read cannot produce the
            # file, and the turn ends when the worker has had its chance.
            note = (
                "A read cannot produce your file, so this read did not "
                "run. You have read %d files already, and the file you "
                "owe is not one of them. " % self._piece_file_reads
            ) + note + (
                " You have what you need." + _how_to_write_the_file(rel)
            )
        else:
            note = (
                "A script cannot produce your file, so this script did not "
                "run. " + note +
                " Read what you need in ONE call, then write the file. If you "
                "need to run something afterwards, write the file first."
                # v2.2.325. THE REFUSAL NAMES THE TOOL THAT CAN PRODUCE
                # THE FILE. The read refusal says it; the script refusal
                # used to end with "write the file" and never said WHICH
                # tool, so a worker that had been refused a script had to
                # guess -- and on the customer's LumiGreet job it guessed
                # wrong for eighteen hours.
                + _how_to_write_the_file(rel)
            )
        self._piece_explore_refusals += 1
        try:
            self.bus.crutch_counters["explore_instead_of_write"] = (
                self.bus.crutch_counters.get("explore_instead_of_write", 0) + 1)
        except Exception:  # noqa: BLE001
            pass
        log.warning(
            "piece file not written: refusing %s for %s (piece %s) -- the "
            "file is %s and %s cannot produce it",
            name, self.config.role,
            str(self.current_subtask_id or "")[:8], rel,
            "a read" if name == "read_file" else "a script",
        )
        return {
            "error": note,
            "refused": "exploring_instead_of_writing",
            "note": note,
            "message": note,
            "path": rel,
        }

    def _piece_explore_response_end(self) -> bool:
        """Has the model had its chance? (v2.2.255)

        The turn ends when the model has had a whole RESPONSE in which it
        could read "a script cannot produce your file" and write the file
        instead -- and it did not.

        One response of refused scripts is not enough: the model sees the
        refusal for the first time at the end of that response. Two
        consecutive responses is the rule.
        """
        if self._piece_explore_refusals_in_response:
            stop = bool(self._piece_explore_prev_response_refused)
            self._piece_explore_prev_response_refused = True
            self._piece_explore_refusals_in_response = 0
            return stop
        self._piece_explore_prev_response_refused = False
        return False

    async def _apply_piece_file_note(self, out: Any) -> tuple[Any, bool]:
        """Put the "your file is not on disk" note in the tool result.

        v2.2.246. Returns ``(out, moved)``. The note goes FIRST, so the
        8000-char truncation of the tool result cannot cut the one
        instruction that matters off the end.
        """
        if isinstance(out, dict) and out.get("error"):
            # A refusal already carries its own instruction.
            return out, True
        note, moved = await self._piece_file_status()
        if not note:
            return out, moved
        new_out: dict[str, Any] = {"note": note}
        if isinstance(out, dict):
            new_out.update(out)
        else:
            new_out["result"] = out
        return new_out, moved

    async def _piece_owes_work(self) -> Any | None:
        """The piece this worker still owes a file for, or None.

        None means there is nothing to chase: the role owns no
        deliverable, the piece is not this agent's, the piece is already
        with the reviewer, the worker wrote something this turn, or the
        file is already on disk (in which case the hand-over owns it).
        """
        if self.config.role not in self._DELIVERABLE_ROLES:
            return None
        if not self.current_task_id or not self.current_subtask_id:
            return None
        try:
            from .task import SubtaskState
            piece = self.tasks.get_subtask(self.current_subtask_id)
        except Exception:  # noqa: BLE001
            return None
        if piece is None:
            return None
        try:
            if piece.state != SubtaskState.RUNNING:
                return None
        except Exception:  # noqa: BLE001
            return None
        if str(getattr(piece, "deliverable_path", "") or ""):
            # The piece already has its file. The hand-over owns it.
            return None
        for tc in self._recent_tool_calls:
            name = tc[0] if isinstance(tc, (list, tuple)) else tc.get("name")
            if name == "write_file":
                return None
        spec = getattr(piece, "spec", None)
        spec = spec if isinstance(spec, dict) else {}
        # v2.2.153: the ONE reader for a piece's file.
        path = piece_output_path(
            spec, str(getattr(piece, "deliverable_path", "") or ""))
        if not path and self.current_task_id:
            try:
                t = self.tasks.get(self.current_task_id)
                tspec = getattr(t, "spec", None)
                if isinstance(tspec, dict):
                    path = declared_output_path(tspec, self.current_task_id)
            except Exception:  # noqa: BLE001
                path = ""
        if not path:
            return None
        try:
            if await self._deliverable_already_on_disk(path):
                # v2.2.334. A FILE THAT WAS CUT OFF IS NOT THE DELIVERABLE.
                #
                # The old test was "is there a file on disk?" -- and a
                # file that was truncated in the middle of an expression
                # IS a file on disk. So the kernel accepted the fragment,
                # told the worker it owed nothing, and the fragment went
                # to the reviewer.
                #
                # So the question is not "is there a file" but "is there
                # a WHOLE file": the reader is the same one the delivery
                # gate asks.
                try:
                    from .tools import _resolve_workspace_file
                    _p = _resolve_workspace_file(
                        self.config.company_id or "", str(path),
                        self.current_task_id)
                    _whole = not _file_incomplete_reason(_p)
                except Exception:  # noqa: BLE001
                    _whole = True
                if _whole:
                    # There IS a whole file. If it is the version the QC
                    # rejected, the hand-over gate owns it (and refuses
                    # it). If it is new, the hand-over owns it too.
                    # Either way this is not the "the worker did nothing"
                    # case.
                    return None
                # The file is there and it is INCOMPLETE: the piece is
                # still owed a WHOLE file, and the kernel says so.
        except Exception:  # noqa: BLE001
            return None
        return piece

    def _piece_correction_text(self, piece: Any) -> str:
        """The one sentence that tells the worker what it still owes."""
        spec = getattr(piece, "spec", None)
        spec = spec if isinstance(spec, dict) else {}
        # v2.2.153: the ONE reader for a piece's file. A blind reader
        # here named the JOB's declared file, so a piece that answered
        # with text was told to write the shipper's file.
        path = piece_output_path(
            spec, str(getattr(piece, "deliverable_path", "") or ""))
        if not path:
            try:
                t = self.tasks.get(self.current_task_id) if self.current_task_id else None
                tspec = getattr(t, "spec", None)
                if isinstance(tspec, dict):
                    path = declared_output_path(tspec, self.current_task_id or "")
            except Exception:  # noqa: BLE001
                path = ""
        return (
            "Your piece is NOT done. You answered with text, but the "
            "deliverable is the FILE, and there is no file on disk yet. "
            f"Your next tool call must be write_file, writing to "
            f"{path or 'the output_path in your spec'}. Then call "
            "update_task(subtask_id, \"delivered\") and "
            "send_message(to=\"QC\", kind=\"request\", "
            "body={\"deliverable_path\": "
            f"{path or 'that path'}}}). Do not reply with prose: the "
            "customer receives the file, not the message."
        )

    async def _deliver_prose_answer(
        self,
        action: dict[str, Any],
        event: Message | None,
        new_messages: list[Message],
    ) -> bool:
        """v2.2.305. AN ANSWER THAT IS WRITTEN INSTEAD OF SENT IS AN ANSWER.

        Found LIVE on the deployed v2.2.304 build, on the customer's own
        job. The Sales role was woken by the CEO's request, thought
        about the brief, and answered -- in PROSE. The turn ended, and
        the answer went NOWHERE: ``action.get("message")`` was read
        nowhere in the kernel, so the text the model had written was
        thrown away on the floor.

        What the job saw instead was a lie. The barrier waited for
        Sales, the barrier timed out, and the timeout wrote a FORGED
        reply into the barrier -- "Sales did not answer within the
        window" -- and that forgery is what the COO was handed as the
        Sales verdict. The job sat in ``quoting`` for eight minutes and
        the company told its own planner that nobody had assessed the
        brief.

        So the kernel delivers the answer. The rules, and the reasons:

        * ONLY FOR A REQUEST. A role woken by a wake-up event is not
          answering anyone, so there is nobody to answer.
        * ONLY ONCE per requester per turn. The ``send_message`` path
          already publishes a RESPONSE, and the turn stops there; this
          is the fallback for the model that wrote instead of sending.
        * NOT TWICE for the same task. If the CEO already holds this
          role's answer (``_task_responders``), a second one is the
          conflicting-verdict bug v2.2.5 was built to kill.
        * NOT FROM A WORKER THAT OWES A FILE. A worker that has not
          written its piece has not answered -- it has failed (v2.2.133).

        Returns True when the answer was delivered.
        """
        text = str((action or {}).get("message") or "").strip()
        if not text:
            return False
        if event is None:
            return False
        kind = str(getattr(event.kind, "value", event.kind) or "")
        if kind != "request":
            return False
        requester = str(getattr(event, "from_role", "") or "").strip()
        if not requester or requester.upper() == "DASHBOARD":
            return False
        if requester == self.config.role:
            return False
        # Already answered THIS requester in this turn? The send_message
        # path publishes its own message (so it is not in new_messages),
        # so the kernel keeps its own record of the recipients it has
        # already answered this turn.
        for who in list(getattr(self, "_responses_sent_this_turn", []) or []):
            if str(who).strip().lower() == requester.lower():
                return False
        for m in new_messages:
            if (getattr(m, "kind", None) == MessageKind.RESPONSE
                    and str(getattr(m, "to_role", "")).strip().lower()
                    == requester.lower()):
                return False
        # Already answered the CEO for THIS task in an earlier turn?
        if requester.upper() == "CEO" and self.current_task_id:
            try:
                already = self.bus.get_task_responders(self.current_task_id)
            except Exception:  # noqa: BLE001
                already = {}
            if self.config.role in already:
                return False
        body: dict[str, Any] = {"text": text}
        verdict = _verdict_from_prose(text)
        if verdict:
            # v2.2.305: the barrier's red-check and the phase ladder
            # both read body["verdict"]. The verdict is IN the prose --
            # the role wrote it down -- so the kernel carries it across
            # and says where it came from.
            body["verdict"] = verdict
            body["verdict_source"] = "prose"
        new_messages.append(Message.new(
            from_role=self.config.role,
            to_role=requester,
            kind=MessageKind.RESPONSE,
            body=body,
            task_id=self.current_task_id or getattr(event, "task_id", None),
            company_id=self.config.company_id,
        ))
        log.info(
            "v2.2.305: %s answered %s in prose; the kernel delivered it "
            "(%d chars%s)",
            self.config.role, requester, len(text),
            (", verdict=%s" % verdict) if verdict else "",
        )
        return True

    async def _correct_unfinished_piece(self, ctx: list[dict[str, Any]],
                                         piece: Any) -> bool:
        """Tell the model, in its own context, that the piece is not done.

        Returns True when the correction was delivered and the turn
        should carry on.
        """
        text = self._piece_correction_text(piece)
        try:
            self._append_history(ctx, {
                "role": "user",
                "content": text,
            })
        except Exception:  # noqa: BLE001
            log.exception("could not deliver the piece correction")
            return False
        self._piece_correction += 1
        try:
            self.bus.crutch_counters["piece_correction_given"] = (
                self.bus.crutch_counters.get("piece_correction_given", 0) + 1)
        except Exception:  # noqa: BLE001
            pass
        log.warning(
            "piece not done: %s answered with prose on piece %s -- "
            "correcting it (correction %d/%d)",
            self.config.role, str(getattr(piece, "id", ""))[:8],
            self._piece_correction, _PIECE_CORRECTION_MAX,
        )
        return True

    def _piece_redispatch_count(self, piece: Any) -> int:
        """How many times the kernel has already re-dispatched this piece.

        The counter lives on the PIECE (in its notes), because the piece
        is what is being asked again: the agent is recreated per turn,
        the piece is not. A cap that resets each turn is not a cap.
        """
        notes = getattr(piece, "notes", None)
        if not isinstance(notes, list):
            return 0
        return sum(1 for n in notes
                   if isinstance(n, dict) and n.get("kind") == "piece_redispatch")

    async def _redispatch_unfinished_piece(self, piece: Any,
                                            new_messages: list[Any]) -> str:
        """Re-dispatch a piece the worker keeps leaving unfinished.

        Returns what the kernel did: ``"redispatched"``, ``"failed"`` or
        ``""`` (nothing to do).
        """
        from .message import Message, MessageKind
        from .task import SubtaskState

        # v2.2.350. A PIECE THAT OWNS A FOLDER IS NOT A PIECE A WORKER
        # CAN DO, SO IT IS FAILED -- NOT RE-DISPATCHED.
        #
        # Live proof -- the NimbusDesk eval job (``bfbd7daa``), measured
        # on the deployed v2.2.349 build, 2026-11-25. The plan's
        # packaging piece owned the JOB FOLDER. The worker tried to
        # produce it eleven times over fifty minutes, and the kernel
        # re-dispatched the SAME impossible piece twice::
        #
        #     piece not done: Programmer produced nothing for piece
        #     65d4b619 -- re-dispatching it (attempt 1/2)
        #
        # A path that ends without changing the state of the stuck
        # thing is a dead end. Failing the piece ends it in a state the
        # job can move on from, and a folder piece blocks nothing
        # (v2.2.182).
        try:
            from . import paths as _job_paths
            if _job_paths.piece_owns_a_folder(
                    getattr(piece, "spec", None) or {},
                    str(getattr(piece, "deliverable_path", "") or ""),
                    str(getattr(self.config, "company_id", "") or ""),
                    str(getattr(self, "current_task_id", "") or "")):
                reason = (
                    "the piece owns a FOLDER, not a file, so no worker "
                    "can produce it (the kernel builds the package itself)")
                piece.transition(SubtaskState.FAILED, by="harness",
                                 note=reason)
                self.tasks.save_subtask(piece)
                try:
                    self.bus.crutch_counters["piece_failed_no_work"] = (
                        self.bus.crutch_counters.get(
                            "piece_failed_no_work", 0) + 1)
                except Exception:  # noqa: BLE001
                    pass
                log.warning(
                    "piece failed with no work: %s cannot produce the "
                    "folder piece %s -- failing it so the job can move on",
                    self.config.role, str(getattr(piece, "id", ""))[:8])
                return "failed"
        except Exception:  # noqa: BLE001
            log.exception("could not settle the folder piece %s",
                          str(getattr(piece, "id", ""))[:8])

        done = self._piece_redispatch_count(piece)
        if done >= _PIECE_REDISPATCH_MAX:
            # The piece has had its chances. Fail it so the job can move
            # on: a failed piece is a piece the COO re-plans, and a job
            # with a failed piece can still finish.
            reason = (
                f"the worker produced no deliverable after {done} "
                f"re-dispatches (it answered with prose instead of "
                f"writing the file)"
            )
            try:
                piece.transition(SubtaskState.FAILED, by="harness", note=reason)
                self.tasks.save_subtask(piece)
            except Exception:  # noqa: BLE001
                log.exception("could not fail the unfinished piece %s",
                              str(getattr(piece, "id", ""))[:8])
                return ""
            try:
                self.bus.crutch_counters["piece_failed_no_work"] = (
                    self.bus.crutch_counters.get("piece_failed_no_work", 0) + 1)
            except Exception:  # noqa: BLE001
                pass
            log.warning(
                "piece failed with no work: %s gave up on piece %s -- "
                "failing it so the COO can re-plan",
                self.config.role, str(getattr(piece, "id", ""))[:8],
            )
            new_messages.append(Message.new(
                from_role="HARNESS",
                to_role="COO",
                kind=MessageKind.REQUEST,
                body={
                    "text": (
                        f"PIECE FAILED -- a new plan is needed for task "
                        f"{self.current_task_id}. The piece "
                        f"\"{getattr(piece, 'title', '')}\" was dispatched "
                        f"to {getattr(piece, 'assigned_to', '')} and the "
                        f"worker never wrote the file: {reason}. "
                        "Re-plan it (a fresh piece, or a role that can "
                        "serve it)."),
                    "task_id": self.current_task_id,
                    "subtask_id": str(getattr(piece, "id", "")),
                    "failed_piece": True,
                },
                task_id=self.current_task_id,
                company_id=self.config.company_id,
            ))
            return "failed"

        # Re-dispatch: a FRESH assignment, the same way the plan's own
        # dispatch sends one. The piece stays RUNNING (it is the piece
        # that is being worked on), and the note records the attempt so
        # the cap survives the turn.
        try:
            notes = getattr(piece, "notes", None)
            if not isinstance(notes, list):
                notes = []
                piece.notes = notes
            notes.append({
                "kind": "piece_redispatch",
                "at": time.time(),
                "by": self.config.role,
                "attempt": done + 1,
            })
            self.tasks.save_subtask(piece)
        except Exception:  # noqa: BLE001
            log.exception("could not record the re-dispatch of piece %s",
                          str(getattr(piece, "id", ""))[:8])
        try:
            self.bus.crutch_counters["piece_redispatched"] = (
                self.bus.crutch_counters.get("piece_redispatched", 0) + 1)
        except Exception:  # noqa: BLE001
            pass
        log.warning(
            "piece not done: %s produced nothing for piece %s -- "
            "re-dispatching it (attempt %d/%d)",
            self.config.role, str(getattr(piece, "id", ""))[:8],
            done + 1, _PIECE_REDISPATCH_MAX,
        )
        spec = getattr(piece, "spec", None)
        spec = spec if isinstance(spec, dict) else {}
        new_messages.append(Message.new(
            from_role="HARNESS",
            to_role=str(getattr(piece, "assigned_to", "") or self.config.role),
            kind=MessageKind.REQUEST,
            body={
                "subtask_id": str(getattr(piece, "id", "")),
                "task_id": self.current_task_id,
                "title": str(getattr(piece, "title", "")),
                "spec": spec,
                "redispatch": True,
                "redispatch_note": (
                    "You did not write the deliverable last time -- you "
                    "answered with text. The deliverable is the FILE. "
                    + self._piece_correction_text(piece)),
            },
            task_id=self.current_task_id,
            company_id=self.config.company_id,
        ))
        return "redispatched"

    # v3.9: the roles that OWN a deliverable. A role that owns none has
    # nothing to hand over -- the reviewer judges FILES, and these roles
    # do not produce files.
    #
    # v2.2.140: the list itself lives in tools.py -- ONE list, in ONE
    # place. The reader needs it too: only a role that owns a file may
    # be told "you have not written it yet", because the reviewer does
    # not own the file it is judging.
    _DELIVERABLE_ROLES = tools_mod.DELIVERABLE_OWNING_ROLES

    # v2.2.126: how many times a worker may REPLACE its declared
    # deliverable before the kernel stops it and hands over what is on
    # disk.
    #
    # Every replacement is a fresh artifact the customer pays for. The
    # Marigold Press cover job generated TWENTY-EIGHT renders for one
    # cover -- twenty-eight paid-for images, one of them delivered --
    # because nothing told the model that the file was already there.
    # Three replacements is enough to refine a picture; a fourth means
    # the model is spinning, and the reviewer is better placed to say
    # what is wrong than a model that keeps drawing.
    #
    # v2.2.130: this constant is GONE. It was a per-TURN cap, and a
    # cap that resets each turn is not a cap: the live run bought 24
    # paid renders for one cover because every new turn started again
    # at zero. The policy now lives in ONE place -- ``budgets.
    # max_job_renders()`` -- and it is counted on the JOB, because the
    # agent is recreated per turn and the task is not.
    _MAX_DELIVERABLE_REPLACEMENTS = 3  # noqa: N816 - kept for compatibility

    def _job_replacements_so_far(self) -> int:
        """How many times THIS JOB's deliverable has been replaced.

        v2.2.130. The counter that bounds the customer's money lives on
        the TASK, because the agent is recreated per turn and the task
        is not. The old code kept the count on the agent and reset it
        to 0 at the start of every turn -- which made the cap a
        per-TURN cap. The live run bought TWENTY-FOUR paid renders for
        ONE cover because each turn started again at zero.

        Returns 0 when the job is unknown or the store cannot answer;
        a counter that cannot be read must not invent a number.
        """
        store = getattr(self, "tasks", None)
        task_id = getattr(self, "current_task_id", None)
        if store is None or not task_id:
            return 0
        try:
            return int(store.job_render_count(task_id) or 0)
        except Exception:  # noqa: BLE001
            log.exception("could not read the job render count")
            return 0

    def _append_history(self, ctx: list[dict[str, Any]],
                        entry: dict[str, Any]) -> None:
        """Record a message in the history AND in the live context.

        v2.2.131. THE MODEL WAS NEVER SEEING ITS OWN TOOL RESULTS.

        The history is the agent's memory across turns; the context
        (``ctx``) is the message list the model is called with. They
        were kept in step for the FIRST message of a turn and then
        diverged: the assistant message and every tool result were
        appended to ``self.history`` only, so the SECOND model call in
        the same turn was made with the EXACT same messages as the
        first.

        Measured on the live company, that is not a small thing:

        * 691 ``run_python`` calls in ONE job, 687 of them DISTINCT
          scripts -- the model was re-sampling blindly, because it
          could not see what its own script had returned;
        * 442 "already written" refusals -- the model wrote the same
          file again and again, because it never saw the write
          succeed;
        * 274 refused re-sends to Sales and CFO -- the model re-asked,
          because it never saw the refusal;
        * 187.5 MILLION input tokens against 17.5 MILLION output. The
          history grew with results the model never read, and every
          later turn re-sent all of it.

        So the two lists must be kept in step. ONE writer, so they
        cannot drift apart again.
        """
        self.history.append(entry)
        ctx.append(entry)

    def _compact_context(self, ctx: list[dict[str, Any]],
                         tools_schema: list[dict[str, Any]] | None = None) -> None:
        """Keep the LIVE context under the history ceiling.

        v2.2.131. The context grows inside a turn as the model works.
        The ceiling that the design called for ("compacted at ~50-60%
        context fill") was never implemented, so a long turn paid for
        every tool result it had ever produced -- twice, once in the
        history and once in the live context.

        The compaction drops the OLDEST part and never leaves an
        orphaned tool result at the front, so the provider's contract
        (a tool result answers an assistant message that asked for it)
        still holds.
        """
        # v2.2.236: the context is about to be sent to the provider, and
        # the provider refuses a request whose tool calls are not
        # answered. The repair runs on EVERY call, not only when the
        # context is over the ceiling -- an unanswered call is a protocol
        # break, not a size problem.
        ctx[:] = _repair_tool_calls(ctx)
        limit = max_history_chars()
        # v2.2.341. THE PROMPT MUST FIT THE PROVIDER.
        #
        # The ceiling above is the KERNEL's: 60,000 characters, sized
        # for a 512k-token cloud window. A provider with a small window
        # -- a local llama.cpp server with 16,384 tokens -- refuses the
        # request outright ("Context size has been exceeded"), the turn
        # dies, and the job stalls with nothing on disk.
        #
        # So when the operator says how big this provider's window is
        # (``<PROVIDER>_CONTEXT_TOKENS``), the prompt is trimmed to fit
        # IT. The budget is per-PROVIDER, so a budget for the local
        # server cannot shrink the cloud provider's ceiling, and a
        # provider that did not say keeps the kernel's own behaviour
        # exactly as it was.
        budget = context_budget.prompt_char_budget(
            self.config.preferred_model, _tools_schema_chars(tools_schema))
        # v2.2.343. THE TURN'S INPUT IS NOT MEMORY.
        #
        # The compaction drops the OLDEST part of the context, and the
        # oldest part used to be the REQUEST -- the message that woke the
        # agent and carried the deliverable the reviewer has to judge.
        # The kernel built that request with up to
        # MAX_REVIEW_EVENT_CHARS (120,000) of file text and then threw it
        # away, because the kernel's own ceiling was 60,000.
        #
        # Live proof -- the neuragreet job (0c84157d) on the v2.2.342
        # build, 2026-11-23. Measured on the REAL published requests:
        #
        #   qc_req_036  70,439 chars -> the deliverable is GONE
        #   qc_req_047  70,576 chars -> the deliverable is GONE
        #   qc_req_063  70,576 chars -> the deliverable is GONE
        #   qc_req_091  70,895 chars -> the deliverable is GONE
        #   qc_req_153 101,986 chars -> the deliverable is GONE
        #   qc_req_174 105,266 chars -> the deliverable is GONE
        #
        # Eight of the nine requests that job sent to its reviewer lost
        # their deliverable on the way to the model. The reviewer was
        # left with the spec blocks -- brief, shared brief, requirements,
        # risks -- and it said exactly that, in its own words, in the
        # notes of a verdict the kernel then had to refuse. It was RIGHT:
        # it had never seen the file.
        #
        # So the input is separated from the memory. The memory (the
        # agent's own history and the bus replay) is compacted against
        # what is left; the input is kept, always.
        start = self._where_the_turn_input_starts(ctx)
        if start is None:
            # No input was recorded in this context: it is all memory, and
            # the ceiling applies to all of it. (v2.2.341 unchanged.)
            if budget:
                limit = min(limit, budget)
                # v2.2.359. THE ROLE PROMPT IS THE BIGGEST THING ON THE
                # WIRE, and it is the one thing the compaction never
                # touched: the system message is the front, and the front
                # is never dropped.
                self._fit_the_role_prompt(ctx, limit)
            if _history_chars(ctx) <= limit:
                return
            compacted = _compact_history(ctx, limit)
            ctx[:] = compacted
            self._restate_the_assignment(ctx)
            return
        turn_input = ctx[start:]
        input_chars = _history_chars(turn_input)
        if budget:
            # The provider said how big its window is. That is a HARD
            # limit: a prompt over it is REFUSED, not trimmed by us. So
            # the input is cut to fit -- and the cut SAYS it is a cut.
            limit = min(limit, budget)
            if input_chars > limit:
                turn_input = self._trim_the_turn_input(turn_input, limit)
                input_chars = _history_chars(turn_input)
            # v2.2.359. THE TURN'S INPUT COMES FIRST, AND THE ROLE
            # PROMPT GETS WHAT IS LEFT.
            memory_limit = max(0, limit - input_chars)
            self._fit_the_role_prompt(ctx, memory_limit)
        else:
            # The provider did not say. The kernel's ceiling is a COST
            # target, and it may not be smaller than the input the kernel
            # itself built: the review request is bigger than the ceiling
            # by construction, and the reviewer is paid to read it.
            limit = max(limit, input_chars)
            memory_limit = max(0, limit - input_chars)
        memory = ctx[:start]
        if _history_chars(memory) > memory_limit:
            memory = _compact_history(memory, memory_limit)
        ctx[:] = memory + turn_input
        # v2.2.343. THE BOUNDARY MOVES WITH THE CONTEXT.
        #
        # The compaction REBUILDS the context, so the index the input
        # started at is no longer the index it starts at. The index is
        # kept in step for the record; the boundary itself is located by
        # the message (see ``_where_the_turn_input_starts``).
        self._turn_input_start = len(memory)
        # The assignment is NOT restated here: it is part of the turn's
        # input, and the input was not compacted. (v2.2.249 said the same
        # thing about the assignment; v2.2.343 is what makes it true.)
        # The HISTORY is the agent's memory and is compacted at the turn
        # boundary (in ``_build_context``). It is NOT rewritten here:
        # the context also carries the bus replay and the wake-up
        # event, which are not history and must not become history.

    def _fit_the_role_prompt(self, ctx: list[dict[str, Any]],
                             share: int) -> None:
        """Trim the ROLE PROMPT to the room the provider has left.

        v2.2.359. THE ROLE PROMPT IS THE BIGGEST THING ON THE WIRE.

        The compaction protects the system message -- it is the front,
        and the front is never dropped -- which is right on a 512k cloud
        window and wrong on a local one, where the prompt IS most of
        the request. Measured on the owner's own server (2026-11-30):
        the COO's prompt is 14,210 characters, which the server counted
        as 3,446 tokens, and the COO's tool schema is another 964 --
        4,410 tokens against a 4,096-token window.

        So the prompt is BUILT again to fit: the compact roster first
        (the same roles, one line each), and the sections that TEACH
        only if that was not enough. The rules are never dropped.
        """
        if not ctx or share <= 0:
            return
        head = ctx[0]
        if str(head.get("role") or "") != "system":
            return
        content = str(head.get("content") or "")
        # v2.2.361. The last step of the ladder drops the teaching even
        # when the prompt still FITS: the room that is missing is not in
        # the prompt's size, it is in the ANSWER's size -- and the
        # prompt is what gives the room back.
        sacrifice = int(getattr(self, "_room_sacrifice", 0) or 0)
        if len(content) <= share and sacrifice < 3:
            return
        fitted = self._role_prompt_fitting(share)
        if not fitted:
            return
        ctx[0] = {"role": "system", "content": fitted}

    def _role_prompt_fitting(self, share: int) -> str:
        """This role's prompt, built to fit ``share`` characters."""
        try:
            live_roles = self.bus.live_roles()
        except Exception:  # noqa: BLE001
            live_roles = None
        extras = str(getattr(self, "_system_prompt_extras", "") or "")
        try:
            base = build_system_prompt(
                self.config.role, _company_from_agent(self),
                roster=live_roles,
                budget_chars=max(0, share - len(extras)),
                # v2.2.361. The last step of the ladder: the teaching in
                # the prompt goes, and the rules stay.
                drop_teaching=(int(getattr(self, "_room_sacrifice", 0) or 0)
                               >= 3))
        except Exception:  # noqa: BLE001
            log.exception("could not build a role prompt that fits the window")
            return ""
        if extras:
            base = f"{base}\n\n{extras}"
        return base

    def _tool_schema_for_this_room(self) -> list[dict[str, Any]]:
        """The tool schema, with the TEACHING gone when the room is small.

        v2.2.361. The contract -- the tool's name, its parameter names,
        their types -- is what the model has to get right to call it.
        The descriptions only teach it what the tool is for, and the
        teaching is the first thing to go when the answer does not fit.
        """
        tools = self._available_tools()
        compact = int(getattr(self, "_room_sacrifice", 0) or 0) >= 2
        return [to_openai_tool_schema(t, compact=compact) for t in tools]

    def _the_ladder_gave_the_room_back(self, step: int) -> None:
        """THE LADDER ENTERED A RUNG, AND THE COUNTER SAYS WHICH.

        v2.2.389. The ladder can be entered two ways: by a cut-off
        (``_give_the_room_back``) and by the SEED -- the provider has been
        seen to reason, so the reasoning room is given back from the
        FIRST answer. Both are the room being given back, and both are
        counted. A counter that said "the reasoning was never given
        back" on the very job where it was given back FIRST would be a
        counter that lies.

        The names are LITERAL: the house test reads the source to find
        the counters that are incremented, and a counter it cannot see
        is a counter it calls dead.
        """
        step = int(step or 0)
        previous = int(getattr(self, "_room_sacrifice", 0) or 0)
        self._room_sacrifice = step
        if step < 1 or step == previous:
            return
        try:
            if step == 1:
                self.bus.crutch_counters["room_given_back_for_the_reasoning"] = (
                    self.bus.crutch_counters.get(
                        "room_given_back_for_the_reasoning", 0) + 1)
            elif step == 2:
                self.bus.crutch_counters["room_given_back_for_the_tool_teaching"] = (
                    self.bus.crutch_counters.get(
                        "room_given_back_for_the_tool_teaching", 0) + 1)
            else:
                self.bus.crutch_counters["room_given_back_for_the_prompt_teaching"] = (
                    self.bus.crutch_counters.get(
                        "room_given_back_for_the_prompt_teaching", 0) + 1)
        except Exception:  # noqa: BLE001
            pass

    def _the_room_the_provider_leaves_behind(self) -> int:
        """THE LADDER STARTS WHERE THE PROVIDER LEFT IT (v2.2.389).

        The kernel REMEMBERS what this model spent on reasoning
        (``context_budget.provider_reasoning_tokens``).  It used to
        WRITE that number and never READ it -- so the room ladder
        always started at step 0, the FULL reasoning room, on every
        turn of every job.

        A provider that has been SEEN to reason is asked for NO
        reasoning from the FIRST answer: the reasoning is paid out of
        the same room as the answer, and the kernel already knows this
        model reasons.

        ZERO means "nothing is known about this provider", and then the
        kernel behaves exactly as it did before.
        """
        try:
            tokens = context_budget.provider_reasoning_tokens(
                str(getattr(self.config, "preferred_model", "") or ""))
        except Exception:  # noqa: BLE001
            return 0
        return 1 if int(tokens or 0) > 0 else 0

    def _reasoning_effort_for_this_room(self) -> str:
        """v2.2.361. Nothing, until the provider has shown that it
        reasons: a provider that does not reason is never asked to
        stop. After that, the kernel asks for NO reasoning, because the
        reasoning is paid out of the same room as the answer.
        """
        if int(getattr(self, "_room_sacrifice", 0) or 0) < 1:
            return ""
        return "none"

    def _give_the_room_back(self, resp: ModelResponse) -> int:
        """The answer was cut off: give the room back, one step at a time.

        v2.2.361. THE TEACHING GOES FIRST.

        The order is the order of size, and of what the work is:

        1. the REASONING -- the biggest thing in the room, and not the
           work: the provider counts its own reasoning tokens, and the
           kernel reads that number;
        2. the TEACHING in the tool schema -- the descriptions, not the
           contract;
        3. the TEACHING in the prompt -- the sections that teach, not
           the rules.

        When there is nothing left to give up, the step stops: the job
        is then too big for this provider's window, and the caller
        parks it with the numbers.
        """
        model = self.config.preferred_model
        reasoning = int(getattr(resp, "reasoning_tokens", 0) or 0)
        if reasoning > 0:
            context_budget.remember_provider_reasoning(model, reasoning)
        # v2.2.361. The provider may COUNT the reasoning or only RETURN
        # it. Both are the same evidence: it reasoned, so its reasoning
        # was paid out of the room the answer did not get.
        reasoned = bool(getattr(resp, "reasoned", False)) or reasoning > 0
        step = int(getattr(self, "_room_sacrifice", 0) or 0)
        if step == 0 and reasoned:
            step = 1
        elif step < 2:
            step = 2
        elif step < 3:
            step = 3
        else:
            return step
        # v2.2.389. The counter that says which rung was entered lives in
        # ONE place, because the ladder can be entered two ways: by a
        # cut-off, and by the SEED.
        self._the_ladder_gave_the_room_back(step)
        log.warning(
            "%s: the answer was cut off (the provider reasoned: %s tokens); "
            "the %s goes so the answer has room to land",
            self.config.role, reasoning or "an unknown number of",
            {1: "reasoning", 2: "tool teaching",
             3: "prompt teaching"}.get(step, "tool teaching"),
        )
        return step

    def _where_the_turn_input_starts(self, ctx: list[dict[str, Any]]) -> int | None:
        """Where this turn's INPUT begins in the context, or ``None``.

        v2.2.343. THE BOUNDARY IS LOCATED BY THE MESSAGE, NOT BY A
        REMEMBERED INDEX.

        The index is not safe, and the reason is the same shape as the
        defect this version fixes. ``_compact_context`` runs on EVERY
        model call in a turn (the context grows as the model works),
        and it REBUILDS the context: the memory that survives is
        shorter than the memory that was there, so the index the input
        started at now points at a different message. The protocol
        repair can also insert an answer into the memory and shift
        everything after it.

        A boundary that points at the wrong message is how the review
        request got dropped in the first place: the request was
        classified as MEMORY and the memory was compacted away. So the
        boundary is the MESSAGE that opened the turn, found by identity
        -- the repair and the compaction both keep the message objects
        they carry.
        """
        anchor = getattr(self, "_turn_input_anchor", None)
        if anchor is not None:
            for i, m in enumerate(ctx):
                if m is anchor:
                    return i
        # The anchor is gone (a context this agent did not build, or a
        # message that was dropped): fall back to the remembered index.
        start = getattr(self, "_turn_input_start", None)
        if isinstance(start, int) and 0 <= start < len(ctx):
            return start
        return None

    def _trim_the_turn_input(self, turn_input: list[dict[str, Any]],
                             limit: int) -> list[dict[str, Any]]:
        """Cut the deliverable text so the turn's input fits the window.

        v2.2.343. A provider with a SMALL window (the local server's
        16,384 tokens) cannot take a review request of a hundred
        thousand characters. The old behaviour dropped the request
        whole, which is how the reviewer ended up with no file at all.

        So the request is kept and the FILE is cut -- and the cut says
        what it is, in the file's own text, the same way a cut file
        always has (see ``tools._mark_fragment``). A reviewer that gets a
        fragment knows it is a fragment; a reviewer that gets nothing
        cannot rule at all.
        """
        event = getattr(self, "_turn_event", None)
        if event is None or not turn_input:
            return turn_input
        body = event.body if isinstance(event.body, dict) else {}
        if not _carries_the_deliverable(body):
            return turn_input
        out = list(turn_input)
        others = out[1:]
        # v2.2.377. THE BEFORE MAP IS CONTEXT, NOT OVERHEAD.
        #
        # The map used to be charged in full, ahead of the file under
        # review, and it was never cut: on the operator's own round-3 job
        # (48f3ba8f) the map took 17,200 of the 25,884 characters the
        # provider could take, and the file the reviewer had to judge was
        # left 752 characters of its 9,261. The reviewer said so: "the
        # `deliverable_content` in the review request is empty ("0 of 9261
        # characters of main.py")".
        #
        # So the map is not overhead: it is trimmed, AFTER the file under
        # review has been given what it needs.
        #
        # The overhead is measured with the CONTENT VALUES EMPTY, so the
        # keys, the colons, the commas and the quotes are already paid
        # for and the room is spent on the file text itself.
        content_keys = ("deliverable_content", "deliverable_files_content",
                        "deliverable_previous_content")
        probe = {k: ("" if k in content_keys else v) for k, v in body.items()}
        overhead = len(json.dumps(probe, ensure_ascii=False, default=str))
        new_body = dict(body)
        # 1. THE FILE UNDER REVIEW GETS THE ROOM.
        content = body.get("deliverable_content")
        if isinstance(content, str) and content:
            # v2.2.391. THE HISTORY GIVES WAY, NOT THE FILE.
            #
            # The room was the window MINUS the history, so a reviewer
            # that had been in the job a long time left the file under
            # review with NOTHING: the request that was supposed to
            # carry the file came back as 440 characters of nothing.
            #
            # Live proof -- the operator's own Northwind Labs job
            # (0fafa94f), measured on the deployed v2.2.390 build on
            # 2026-12-01. The reviewer said:
            #
            #   "Cannot review: the CSS file content for
            #    jobs/0fafa94f/.../frontend/styles.css was not included in
            #    this review request. The message body contained only the
            #    assignment text, no deliverable_content field, so there
            #    is nothing to judge against the brief"
            #
            # It refused three times, the refusal cap fired, the piece
            # failed, and the job ended FAILED with a package whose server
            # answered 404. The same message appeared 28 times on round 3
            # and 7 times on round 4 -- it is not a one-off.
            #
            # The history is CONTEXT and the file under review is the
            # JOB, so the history gives way: the oldest messages are
            # dropped -- by the kernel's OWN compaction, so there is one
            # mechanism and one rule -- until the file fits whole.
            need = _the_json_cost(content) + overhead + 400
            if _history_chars(others) + need > limit:
                others = _compact_history(others, max(0, limit - need))
                out = [out[0]] + others
            room = max(0, limit - _history_chars(others) - overhead - 400)
            take = _the_text_that_fits(content, room)
            if take < len(content):
                name = str(body.get("deliverable_path")
                           or "the deliverable").split("/")[-1]
                new_body["deliverable_content"] = tools_mod._mark_fragment(
                    content, take, len(content), name)
            else:
                new_body["deliverable_content"] = content
            room = max(0, room - _the_json_cost(
                str(new_body["deliverable_content"])))
        # 2. THE BEFORE MAP: A REVISION IS JUDGED AS A CHANGE.
        #
        # The reviewer is asked "is the requested change actually made?",
        # and the map is what it answers that with -- so the map is
        # served before the other files of the set, which are context.
        # 3. THE OTHER FILES OF THE SET: context, and they give way.
        for key in ("deliverable_previous_content", "deliverable_files_content"):
            source = body.get(key)
            if not isinstance(source, dict) or not source:
                continue
            kept: dict[str, str] = {}
            for rel, chunk in source.items():
                if room <= 0:
                    break
                text = str(chunk)
                entry_room = room - _the_map_entry_overhead(str(rel))
                take = _the_text_that_fits(text, entry_room)
                if take < len(text):
                    kept[str(rel)] = tools_mod._mark_fragment(
                        text, take, len(text), str(rel))
                else:
                    kept[str(rel)] = text
                room = max(0, room - (_the_map_entry_overhead(str(rel))
                                      + _the_json_cost(kept[str(rel)])))
            new_body[key] = kept
        out[0] = {"role": "user", "content": _format_event(event, new_body)}
        # v2.2.343. The anchor follows the cut: the boundary is located
        # by this message, and this is now a DIFFERENT message.
        self._turn_input_anchor = out[0]
        return out

    def _restate_the_assignment(self, ctx: list[dict[str, Any]]) -> None:
        """Say the assignment again, after the context lost it.

        v2.2.249. The compaction drops the oldest messages, and the
        oldest messages are the assignment. A worker that has forgotten
        what it owes writes nothing, and says why:

            "the deliverable requirements + QC feedback for
             prompts/first-30.md are no longer in my context (compacted)"

        So the kernel puts it back: one file, the exact path, and the
        action. This is the same sentence the v2.2.246 note carries, and
        it is short enough to be free.
        """
        if not self.current_task_id or not self.current_subtask_id:
            return
        rel = self._piece_file_rel
        if not rel:
            return
        job_id = self.current_task_id
        name = job_paths.job_relative_name(rel, job_id)
        target = job_paths.job_rel_path(job_id, name) if name else str(rel)
        if not target:
            return
        ctx.append({
            "role": "user",
            "content": (
                "REMINDER -- the start of this conversation was compacted to "
                "make room, and the assignment went with it. Your piece is "
                f"ONE FILE and it is NOT on disk yet: {target}. Write it "
                f"with write_file(path=\"{target}\", content=...) and hand "
                "it to the QC. Everything else in the job is somebody "
                "else's piece."
            ),
        })

    async def _deliverable_is_the_rejected_version(self, sub: Any,
                                                   path: str) -> bool:
        """Is the file on disk byte-for-byte the version the QC rejected?

        v2.2.174. ONE reader: the hand-over gate and the settled watcher
        must ask the same question, or the kernel refuses to hand the
        rejected bytes over in one place and hands them over in another.

        Live proof -- the Neuragreet web-app job (13f6a6c9), deployed
        2026-10-27: the settled watcher ended the Designer's revision turn
        after one tool call and the hand-over gate handed the rejected
        styles.css to the reviewer. The gate knew; the watcher did not.
        """
        if sub is None or not path:
            return False
        try:
            return bool(self._revision_file_is_unchanged(sub, path))
        except Exception:  # noqa: BLE001
            log.exception("could not compare the deliverable of %s",
                          str(self.current_task_id or "")[:8])
            return False

    async def _watch_deliverable(self) -> tuple[bool, int]:
        """Watch the DECLARED deliverable between tool calls.

        v2.2.126. Returns ``(stopped_changing, replacements)``.

        * ``stopped_changing`` is True when the file is on disk and its
          bytes are the same as they were at the previous look: the
          worker has finished with it.
        * ``replacements`` counts how many times the file's contents
          changed under the worker in this turn.

        The file is resolved the way every other consumer resolves it
        (``_resolve_workspace_file``), so the kernel watches the file
        the customer will be given -- not a path that only exists in
        the plan.
        """
        try:
            from .tools import _resolve_workspace_file
            rel = ""
            sub = None
            if self.current_subtask_id:
                try:
                    sub = self.tasks.get_subtask(self.current_subtask_id)
                except Exception:  # noqa: BLE001
                    sub = None
            if sub is not None:
                spec = getattr(sub, "spec", None)
                if isinstance(spec, dict):
                    # v2.2.153: the ONE reader for a piece's file.
                    rel = piece_output_path(
                        spec, str(getattr(sub, "deliverable_path", "") or ""))
            if not rel and self.current_task_id:
                task = self.tasks.get(self.current_task_id)
                tspec = getattr(task, "spec", None)
                if isinstance(tspec, dict):
                    rel = declared_output_path(tspec, self.current_task_id)
            if not rel:
                return False, self._deliverable_replacements
            path = _resolve_workspace_file(
                self.config.company_id or "", rel, self.current_task_id)
            if path is None or not path.exists() or not path.is_file():
                # The deliverable is not there (yet). Nothing to watch.
                self._deliverable_settled = None
                return False, self._deliverable_replacements
            stat = path.stat()
            if stat.st_size <= 0:
                self._deliverable_settled = None
                return False, self._deliverable_replacements
            fingerprint = (int(stat.st_size), int(stat.st_mtime_ns))
            previous = self._deliverable_settled
            self._deliverable_settled = fingerprint
            if previous is None:
                # The first look only records the file; a file that has
                # just been written is new, not finished.
                return False, self._deliverable_replacements
            if previous == fingerprint:
                # v2.2.174. A FILE THE REVIEWER REJECTED IS NOT FINISHED.
                #
                # The watcher asks "has the worker stopped changing the
                # file?". On a REVISION the file on disk is often the
                # version the QC already rejected: the worker was told to
                # redo it and has not touched it yet. Calling that
                # "finished" ends the turn and hands the REJECTED bytes to
                # the reviewer, which is the loop the revision exists to
                # break.
                #
                # Live proof -- the Neuragreet web-app job (13f6a6c9),
                # deployed 2026-10-27. The Designer's revision piece was
                # dispatched at 05:18:23 with the QC's four named fixes.
                # The worker made one tool call, the watcher saw the file
                # unchanged, and at 05:18:36 the kernel logged "hand-off
                # on disk: Designer's piece 0b789cac is on disk and the
                # model never handed it over -- handing it to the QC" --
                # the rejected styles.css, byte for byte. The QC rejected
                # it again, and the job looped for another hour.
                #
                # So a file that is byte-for-byte the version the QC
                # rejected is NOT settled: the worker still has work to do.
                if await self._deliverable_is_the_rejected_version(sub, path):
                    return False, self._deliverable_replacements
                return True, self._deliverable_replacements
            # The worker replaced the file. That is another artifact.
            self._deliverable_replacements += 1
            # v2.2.130. THE CAP IS PER JOB, NOT PER TURN.
            #
            # Live symptom: the Marigold cover job bought TWENTY-FOUR
            # paid renders for ONE cover. The old cap was
            # ``_MAX_DELIVERABLE_REPLACEMENTS = 3`` on the AGENT, and the
            # agent's counter was reset at the start of every turn --
            # the agent is recreated per turn, the TASK is not. A cap
            # that resets each turn is not a cap: the customer paid for
            # 24 renders and got one cover.
            #
            # So the counter that BOUNDS THE CUSTOMER'S MONEY lives on
            # the task, and it survives the turn. The in-memory counter
            # is seeded from it, so the agent still knows where it is.
            _store = getattr(self, "tasks", None)
            _tid = getattr(self, "current_task_id", None)
            if _store is not None and _tid:
                try:
                    _job_total = _store.record_job_render(_tid)
                    if _job_total:
                        self._deliverable_replacements = _job_total
                except Exception:  # noqa: BLE001
                    log.exception("could not record the job render count")
            try:
                self.bus.crutch_counters["deliverable_replaced"] = (
                    self.bus.crutch_counters.get("deliverable_replaced", 0) + 1)
            except Exception:  # noqa: BLE001
                pass
            return False, self._deliverable_replacements
        except Exception:  # noqa: BLE001
            return False, self._deliverable_replacements

    async def _hand_off_deliverable_on_disk(self, event: Message | None) -> bool:
        """Hand the deliverable to the reviewer because it IS on disk.

        v3.9. THE DELIVERABLE CONTRACT IS ABOUT THE FILES ON DISK.

        Live symptom: the Tico Coffee landing page (task
        ``fd52ea79``), the revision piece ``bb885f64``. The customer
        asked for ONE declaration (``width: 100%`` on the ``.hero-cta``
        rule in ``styles.css``). The worker made exactly that change on
        disk -- with ``run_python``, a legitimate surgical edit -- and
        then never handed it to the QC. The turn ended at the tool cap,
        the piece stayed ``running`` and the change request stayed
        ``working`` for ever. The change was correct and complete on
        disk the whole time.

        The hand-over used to depend on the MODEL: the kernel handed a
        deliverable over from the ``write_file`` handler (``tools.py``)
        or from the force-progress takeover, which runs AFTER the
        turn's loop has ended. A worker that produced the deliverable
        with any other tool, and did not itself call
        ``send_message(to="QC")``, left the piece running and the
        customer with nothing.

        So the kernel asks the reviewer to look at what is on disk, at
        the END of the turn. The DECISION is still the one the kernel
        already makes -- ``_hand_off_code_deliverable`` checks that the
        declared set is COMPLETE (and asks for the missing files by
        path when it is not), checks that the files hang together, and
        then sends the hand-over. Nothing here changes WHAT the
        hand-over says or WHERE it points: the path stays the pinned
        output path.

        It does NOT fire for a role that owns no deliverable, and not
        for a piece that is already with the QC (IN_QC) or settled
        (PASSED / FAILED / SUPERSEDED).

        Returns True when the hand-over was made.
        """
        if self.config.role not in self._DELIVERABLE_ROLES:
            return False
        if not self.current_subtask_id or not self.current_task_id:
            return False
        try:
            sub = self.tasks.get_subtask(self.current_subtask_id)
        except Exception:  # noqa: BLE001
            sub = None
        if sub is None:
            return False
        try:
            from .task import SubtaskState
            state = getattr(sub, "state", None)
            if state not in (SubtaskState.RUNNING, SubtaskState.READY):
                return False
        except Exception:  # noqa: BLE001
            return False
        try:
            handed = await self._hand_off_code_deliverable(event)
        except Exception:  # noqa: BLE001
            log.exception("could not hand the deliverable of %s to the QC",
                          self.current_task_id[:8])
            return False
        if handed:
            log.warning(
                "hand-off on disk: %s's piece %s is on disk and the model "
                "never handed it over -- handing it to the QC",
                self.config.role, self.current_subtask_id[:8],
            )
            self._set_state("waiting", "deliverable on disk: handed to QC")
        return bool(handed)

    def _revision_wrote_its_file(self, sub: Any, path: str) -> bool:
        """Did the worker write this file in this turn?

        v2.2.198. A REVISION PIECE THAT WROTE NOTHING IS NOT DONE.

        A revision piece exists to CHANGE a file that is already on disk.
        When the worker wrote nothing in this turn, the file on disk is
        the old one, and handing it over hands the reviewer bytes it has
        already refused.

        Live proof -- the Neuragreet web-app job (13f6a6c9), deployed
        2026-10-27: the job looped for hours without a byte changing.
        Every worker ended its turn in ten seconds ("the deliverable is
        on disk and no longer changing; handing it to the reviewer"), the
        reviewer rejected the untouched file, the COO re-planned, and the
        job went round for ever.

        The answer needs no hash and no chain of revisions: the kernel
        already knows what the worker wrote this turn
        (``_turn_written_paths``).

        A piece that is not a revision has nothing to prove: its file is
        new, so the file being on disk IS the work.
        """
        spec = getattr(sub, "spec", None)
        spec = spec if isinstance(spec, dict) else {}
        if not str(spec.get("revision_of") or ""):
            return True
        rel = str(path or "")
        if not rel:
            return True
        for item in (getattr(self, "_turn_written_paths", None) or set()):
            written = str(item or "")
            if not written:
                continue
            if written == rel or written.endswith(rel) or rel.endswith(written):
                return True
        # The file's OWN timestamp against the piece's OWN creation: a
        # file touched after the piece was made is new work, whoever
        # wrote it. Two seconds of slack, because a file system's
        # timestamps are not exact.
        try:
            created = float(getattr(sub, "created_at", 0.0) or 0.0)
        except (TypeError, ValueError):
            created = 0.0
        if not created:
            return True
        try:
            from .tools import _resolve_workspace_file
            p = _resolve_workspace_file(
                self.config.company_id or "", rel,
                self.current_task_id or "")
            if p is None:
                return True
            mtime = float(Path(p).stat().st_mtime)
        except Exception:  # noqa: BLE001
            return True
        return mtime >= created - 2.0

    async def _hand_off_code_deliverable(self, event: Message) -> bool:
        """Hand a code deliverable that IS on disk to the QC.

        v2.2.70. The reviewer is the role that decides whether the work
        is good. The kernel already knows the path and the brief, so
        when a code worker has written its files and then spends its
        turn inspecting them instead of handing them over, the kernel
        hands them over.

        Returns True when the hand-off was made.
        """
        sub = None
        if self.current_subtask_id:
            try:
                sub = self.tasks.get_subtask(self.current_subtask_id)
            except Exception:  # noqa: BLE001
                sub = None
        spec = getattr(sub, "spec", None)
        spec = spec if isinstance(spec, dict) else {}
        # v2.2.153: the ONE reader for a piece's file.
        path = piece_output_path(
            spec, str(getattr(sub, "deliverable_path", "") or ""))
        if not path and self.current_task_id:
            t = self.tasks.get(self.current_task_id)
            tspec = getattr(t, "spec", None)
            path = str(tspec.get("output_path") or "") if isinstance(tspec, dict) else ""
        if not path:
            return False
        if not await self._deliverable_already_on_disk(path):
            return False
        # v2.2.129. THE HAND-OVER MAY NOT SHIP THE VERSION THE QC
        # REJECTED.
        #
        # Live symptom: the Kestrel scope proposal (task cbc59594).
        # The QC rejected a draft and named four fixes ("~200 words,
        # below the 320-word floor"). The revision subtask ran, the
        # model replied in prose instead of calling write_file, and the
        # turn ended. This gate then found the file on disk and handed
        # it to the QC -- the REJECTED bytes, sha256 0c9012bd, 1368
        # bytes, byte for byte. The QC correctly said "byte-identical
        # to the draft you already rejected", and the job shipped it
        # anyway.
        #
        # The gate checked that the file EXISTS. It never checked that
        # the file CHANGED. "The deliverable is on disk" is not the
        # same claim as "the deliverable is new".
        #
        # The test is the CONTENT HASH, for the same reason the verdict
        # is tied to a hash: a verdict is about a piece of content, and
        # "did the work change?" is a question about content. The
        # rejected piece's ``qc_content_hash`` is the hash the QC
        # judged; the revision's spec names the piece it replaces.
        unchanged = self._revision_file_is_unchanged(sub, path)
        # v2.2.198. A REVISION PIECE THAT WROTE NOTHING IS NOT DONE.
        #
        # The piece exists to CHANGE a file that is already on disk. The
        # worker wrote nothing in this turn, so the file on disk is the
        # old one, and handing it over hands the reviewer bytes it has
        # already refused.
        #
        # The answer needs no hash and no chain of revisions: the kernel
        # knows what the worker wrote this turn. And it FEEDS the old
        # refusal (v2.2.173), so the counter on the piece moves, the cap
        # fires, and the worker gets the one instruction to redo the
        # work.
        #
        # Live proof -- the Neuragreet web-app job (13f6a6c9), deployed
        # 2026-10-27: the job looped for hours without a byte changing.
        # Every worker ended its turn in ten seconds ("the deliverable
        # is on disk and no longer changing; handing it to the
        # reviewer"), the reviewer rejected the untouched file, the COO
        # re-planned, and the job went round for ever.
        # v2.2.335. A REVISION WITH NOTHING TO ANSWER IS NOT OWED A
        # REWORK -- SO THIS GATE MAY NOT REFUSE ITS HAND-OVER.
        #
        # The gate below had its OWN rule: "a revision piece that wrote
        # nothing this turn is not done". That rule was right about a
        # revision that had something to answer and wrong about one that
        # did not -- and the live job had BOTH kinds, and the gate could
        # not tell them apart.
        #
        # Live proof -- the customer's LumiGreet job (44c4247c), measured
        # on the deployed v2.2.334 build, 2026-11-23. FIVE pieces were
        # exhausted by this gate -- README.md, the maskable icon, the
        # Caddyfile, compose.production.yaml and the Dockerfile -- and not
        # one of them carried a reviewer's note. The company log said:
        #
        #     hand-off on disk REFUSED for 44c4247c: the piece e0560f67 is
        #     a revision and the worker wrote nothing this turn, so the
        #     file at .../Dockerfile is the old one.
        #
        # The worker was asked to change bytes for a defect nobody had
        # named. It could not do that, so the piece failed, so the file
        # was planned again -- and the job reached 1,314 pieces.
        #
        # So the gate asks ONE question now, with the SAME reader the
        # brief uses: is there something for this worker to ANSWER? If
        # not, the file on disk is the deliverable and the hand-over is
        # NOT refused.
        has_work = self._revision_has_work_to_answer(sub, path)
        wrote_nothing = False
        if not has_work:
            # Nothing to answer -> nothing is owed -> the hand-over goes
            # ahead. The file is whole, it is on disk, and the reviewer
            # is the one who decides whether it is good.
            unchanged = ""
        elif not unchanged and not self._revision_wrote_its_file(sub, path):
            wrote_nothing = True
            unchanged = "the worker wrote nothing this turn"
        if unchanged:
            if wrote_nothing:
                log.warning(
                    "hand-off on disk REFUSED for %s: the piece %s is a "
                    "revision and the worker wrote nothing this turn, so "
                    "the file at %s is the old one. Telling the worker to "
                    "redo the work.",
                    self.current_task_id[:8], str(getattr(sub, "id", ""))[:8],
                    path,
                )
            else:
                log.warning(
                    "hand-off on disk REFUSED for %s: the file at %s is the "
                    "version the QC REJECTED (content hash %s). Telling the "
                    "worker to redo the work instead of handing over the "
                    "rejected bytes.",
                    self.current_task_id[:8], path, unchanged,
                )
            try:
                self.bus.crutch_counters["revision_handoff_refused"] = (
                    self.bus.crutch_counters.get(
                        "revision_handoff_refused", 0) + 1
                )
            except Exception:  # noqa: BLE001
                pass
            # v2.2.173: THE REFUSAL IS CAPPED.
            #
            # The refusal is right and it is not free. On the live
            # product the gate refused 734 times for one job (cf04de83,
            # 38 minutes) and 121 times for another (be537754, 22
            # minutes): the worker was told to redo the work, did not,
            # and was told again, for ever. Each refusal is a turn, a
            # model call and a message.
            #
            # The count lives on the PIECE, in its notes, because the
            # piece is the thing being asked again -- the agent is
            # recreated per turn, the piece is not. A cap that resets
            # each turn is not a cap.
            # v2.2.279. ONE REFUSAL WRITER.
            #
            # The refusal on this path and the refusal on the MESSAGE path
            # are the same refusal: the same note, on the same piece, and
            # the same cap. The implementation moved to
            # ``tools.refuse_rejected_handoff``.
            from .tools import refuse_rejected_handoff
            refusal = await refuse_rejected_handoff(
                self.bus, self.tasks, str(self.current_task_id or ""),
                self.config.company_id or "", self.config.role, sub,
                path, unchanged,
                # v2.2.286. If the provider refused this turn, the worker
                # never got to rewrite the file -- so the refusal is the
                # provider's, not the worker's, and it does not count
                # toward the cap.
                #
                # The flag is read with ``getattr``: a hand-over can
                # happen OUTSIDE a turn (the kernel's own probes, the
                # tests), and a hand-off with no turn had no provider to
                # refuse it.
                provider_refused=bool(getattr(
                    self, "_turn_provider_refused", False)))
            if refusal.get("capped"):
                # The piece has had its chances and it failed, so the job
                # can move on: a failed piece is a piece the COO re-plans.
                return False
            # ONE thing to do: redo the work the QC asked for. The
            # note is the SAME one the bus's unchanged-revision
            # detector gives (one builder, so the worker cannot be
            # told two different things about the same file).
            # v2.2.204. THE NOTES ARE IN THE MESSAGE, AND THEY COME
            # FROM THE WHOLE CHAIN.
            #
            # The message used to say "address every point in the QC's
            # feedback" and carry no feedback -- so the worker looked
            # for the notes (25 run_python calls on the Neuragreet job)
            # and wrote nothing. The notes are read from the piece's
            # own spec and then down the chain it revises.
            from .paths import piece_redo_notes, revision_redo_note
            from .tools import _file_content_hash
            _spec = getattr(sub, "spec", None) or {}
            _path = str(getattr(sub, "deliverable_path", "") or "") or str(
                _spec.get("output_path") or "")
            _notes = piece_redo_notes(
                self.tasks, str(self.current_task_id or ""),
                str(getattr(sub, "id", "") or ""),
                current_hash=_file_content_hash(
                    str(self.config.company_id or ""),
                    str(self.current_task_id or ""), _path))
            # v2.2.250. THE MODEL IS RIGHT THERE -- TELL IT.
            #
            # The note below goes to the worker's own inbox, and the
            # worker is IN A TURN: it reads that note in the NEXT turn.
            # So in THIS turn the model saw a tool call that did nothing,
            # and tried again -- and again -- and again.
            #
            # Live proof -- the LumiGreet job (8d350c8a), four seconds of
            # log: EIGHT refusals for two pieces, eight model calls, and
            # then the piece failed for "not redoing the work the QC
            # asked for after 3 refusals".
            #
            # So the refusal goes into the TOOL RESULT, where the model is
            # already reading -- the same place v2.2.246 puts the "your
            # file is not there" note.
            # v2.2.256. ONE BUILDER, AND IT IS TRUE.
            #
            # The note used to be written here, and it used to LIE: it
            # said "the file at <path> is still the version the reviewer
            # rejected" and "with the fixes the reviewer asked for" --
            # for a piece the reviewer never ruled on, with no notes at
            # all. The customer's paste is that sentence:
            #
            #     There are no reviewer notes for this file.
            #
            # So the body comes from ``revision_redo_note`` -- the ONE
            # builder the inbox ask uses -- and the two cannot say
            # different things about the same file.
            self._handoff_refusal_note = (
                "The hand-over was REFUSED. "
                + revision_redo_note(_notes, wrote_nothing=wrote_nothing,
                                     path=_path)
            )
            # v2.2.253. THE REDO ASK IS TOLD ONCE, AND IT IS TRUE.
            #
            # It used to be published on EVERY refused hand-over, so the
            # worker's inbox filled with copies of the same instruction:
            # fifteen identical messages in two minutes on the LumiGreet
            # job (8d350c8a, 2026-10-28 21:19). Each copy is a turn the
            # worker spends reading instead of writing the file.
            #
            # So the ask is counted on the JOB, per file, per round --
            # the same way the "which file is owed" ask is counted
            # (set_nudges) -- and published only when the count says the
            # worker has not heard it yet.
            #
            # And it says what is TRUE: a file the QC rejected, or a file
            # the worker has not written yet. See revision_redo_note.
            _ask_path = str(_path or "")
            _asked = True
            try:
                from . import set_nudges as _set_nudges
                _job = self.tasks.get(str(self.current_task_id or ""))
                _asked = _set_nudges.redo_record(
                    self.tasks, str(self.current_task_id or ""),
                    _ask_path, self.config.role,
                    round_id=str(getattr(self, "_turn_round", "") or "") or None,
                )
                if _asked and _job is not None:
                    _done = _set_nudges.redo_counts(_job).get(_ask_path, 0)
                    if _done > _set_nudges.MAX_REDO_ASKS:
                        _asked = False
            except Exception:  # noqa: BLE001
                log.exception("could not count the redo ask for %s",
                              str(self.current_task_id or "")[:8])
            if _asked:
                await self._publish_to_self(
                    revision_redo_note(_notes, wrote_nothing=wrote_nothing,
                                       path=_ask_path))
            return False
        # v2.2.104. THE SET IS ASKED FIRST.
        #
        # The live Verdem Coffee landing page (task dc1c9104) was a SET
        # of three files. The worker wrote ``index.html`` and stopped.
        # The kernel checked the HALF-WRITTEN set for consistency, and
        # the check said: the page loads 'app.js' with <script> but that
        # file is not part of the deliverable -- so the kernel told the
        # worker "your deliverable does not hang together, fix this and
        # write the file again". The worker rewrote ``index.html`` four
        # times, never wrote ``app.js``, and the job shipped nothing.
        #
        # A set that is missing a file cannot be judged for
        # consistency: the CSS and the JS are not there to agree with
        # the HTML. So the ONE decision (``set_completion_action``) is
        # asked first, and the incomplete case says ONE thing -- which
        # files are missing, by path, and that they must be written.
        try:
            from .tools import set_completion_action
            action, items = set_completion_action(
                self.config.company_id or "", self.current_task_id or "",
                spec, tasks=self.tasks,
                subtask_id=str(self.current_subtask_id or ""))
        except Exception:  # noqa: BLE001
            action, items = ("ok", [])
        if action == "missing":
            log.warning(
                "force-progress: the code deliverable for %s is not "
                "finished -- telling the worker which files are missing",
                self.current_task_id[:8],
            )
            # v2.2.146. THE NUDGE IS CAPPED, AND THE CAP IS PER FILE.
            #
            # The live proof: the Tico Coffee brew calculator job (task
            # 1ae2a1bb, 2026-10-25) was told, 229 times, to write a file
            # whose NAME WAS A SENTENCE -- a name no write can produce.
            # The job burned its whole budget on one instruction, and
            # the three real files sat on disk, complete, the whole
            # time.
            #
            # The cap is per FILE, not per job: a five-file set needs
            # one nudge per file, and a cap that counted nudges instead
            # of files would fail every legitimate multi-file set. The
            # counter lives on the JOB (in its notes), because the job
            # is what is being asked again -- the agent is recreated per
            # turn, the task is not. A cap that resets each turn is not
            # a cap.
            state: dict[str, Any] = {}
            try:
                from .tools import _declared_set_for_subtask
                state = _declared_set_for_subtask(
                    self.config.company_id or "", self.current_task_id or "",
                    sub, self.tasks)
            except Exception:  # noqa: BLE001
                log.exception("could not read the set of %s",
                              self.current_task_id[:8])
                state = {}
            counts = self._set_nudge_counts()
            missing_paths = [str(p) for p in (state.get("missing_paths") or [])]
            capped = [p for p in missing_paths if counts.get(p, 0) >= _SET_NUDGE_MAX]
            if self._set_was_capped(str(getattr(sub, "id", "") or "")):
                # The kernel already gave up on this piece (v2.2.146):
                # every file it was missing was asked for too often.
                # Asking again is the loop.
                return False
            if missing_paths and len(capped) == len(missing_paths):
                # Every file the set is missing has already been asked
                # for too often. Asking again is the loop; the kernel
                # stops and says so, and the piece fails so the job can
                # move on (a failed piece is a piece the COO re-plans).
                self._fail_piece_with_an_incomplete_set(capped)
                return False
            # The files that have been asked for too often are dropped
            # from the ASK -- the others still get named, so the set can
            # still make progress. They stay in ``missing``: a capped
            # file is still missing, and the ask must not call it "on
            # disk".
            state["missing_paths"] = [p for p in missing_paths if p not in capped]
            # v2.2.147: THE BUS PUBLISHES THIS ASK. There is one
            # publisher, and it is the one that reaches the WORKER.
            #
            # Two publishers sent this message -- this gate and the bus's
            # own ``request_incomplete_set`` -- and the worker got both:
            # the live job received five messages for two files. Worse,
            # only THIS publisher was capped (v2.2.146), so the runaway
            # lived in the bus's copy, whose cap was in memory and reset.
            # The bus publishes it now, once, and the bus counts it --
            # one publisher, one counter, one cap.
            #
            # The bus applies the SAME drop (the capped files are not
            # named) and the SAME cap, so the ask the worker reads is
            # the one the counter counted.
            #
            # When the set could not be READ there is no path to hand
            # the bus, and the bus would refuse an empty ask. The old
            # wording stands in as the floor: a turn spent for nothing
            # is the one thing that must not happen.
            if not state.get("missing_paths"):
                text = (
                    "Your deliverable is a SET of files and it is NOT "
                    f"finished. Still missing: {', '.join(items)}. Write these "
                    "files now (one write_file call per file), then hand the "
                    "set over to the QC.")
                await self._publish_to_self(text)
                return False
            try:
                await self.bus.request_incomplete_set(
                    self.current_task_id or "", sub,
                    list(state.get("missing_paths") or []),
                    round_id=self._turn_round or None,
                )
            except Exception:  # noqa: BLE001
                log.exception("could not ask for the missing files of %s",
                              self.current_task_id[:8])
                # The bus could not publish it. Fall back to telling the
                # worker here, so the turn is not spent for nothing.
                text = ""
                try:
                    from .tools import _one_thing_to_do
                    text = _one_thing_to_do(state)
                except Exception:  # noqa: BLE001
                    log.exception("could not build the set ask for %s",
                                  self.current_task_id[:8])
                    text = ""
                if not text:
                    text = (
                        "Your deliverable is a SET of files and it is NOT "
                        f"finished. Still missing: {', '.join(items)}. Write these "
                        "files now (one write_file call per file), then hand the "
                        "set over to the QC.")
                if state.get("missing_paths"):
                    self._record_set_nudge(str(state["missing_paths"][0]))
                await self._publish_to_self(text)
            return False
        # v2.2.70: the kernel does not hand over a set that does not
        # hang together -- the same rule the automatic hand-off applies
        # (v2.2.68). If the files disagree, the worker is told exactly
        # how, and the reviewer never sees a broken page.
        try:
            problems = self.bus.deliverable_problems(  # noqa: SLF001
                self.current_task_id or "", sub)
        except Exception:  # noqa: BLE001
            problems = ""
        if problems:
            # v2.2.292. THE ASK IS CAPPED, AND THE CAP ENDS IN A STATE.
            #
            # The "which file is owed" ask right above has a cap and a
            # state: after three asks per file the kernel stops asking
            # and FAILS the piece, so the COO re-plans it. This ask had
            # neither. It told the worker the same sentence about the
            # same set for ever, and the job could neither ship nor
            # fail.
            #
            # Live proof -- the customer's LumiGreet job (8d350c8a),
            # measured on the v2.2.289 build: the company log holds
            # 416,606 lines, 171 of them this force-progress ask, and
            # the ask is the one that repeats every two seconds. The
            # job was nine hours in and had not moved.
            #
            # The count is on the JOB, per FILE, per ROUND, in the same
            # module that counts the other two asks -- one reader, one
            # writer, one contract.
            _rel = ""
            try:
                from .paths import job_relative_name as _job_rel
                _rel = _job_rel(str(path or ""), self.current_task_id or "")
            except Exception:  # noqa: BLE001
                _rel = str(path or "")
            _piece_id = str(getattr(sub, "id", "") or "")
            if _rel and self._set_was_capped(_piece_id):
                # The kernel already gave up on this piece's set.
                # Asking again is the loop.
                return False
            if _rel and self._consistency_nudge_counts().get(_rel, 0) \
                    >= _CONSISTENCY_NUDGE_MAX:
                self._fail_piece_with_an_incomplete_set(
                    [_rel],
                    reason=(
                        "the deliverable does not hang together and the "
                        f"kernel was told {_CONSISTENCY_NUDGE_MAX} times: "
                        f"{problems}. The kernel stopped asking."
                    ),
                )
                return False
            if _rel:
                self._record_consistency_nudge(_rel)
            log.warning(
                "force-progress: the code deliverable for %s does not hang "
                "together -- telling the worker instead of handing it over",
                self.current_task_id[:8],
            )
            # v2.2.293. THE WORKER IS TOLD WHAT IS WRONG, IN THE
            # DELIVERABLE'S OWN TERMS.
            #
            # The old sentence ended with three sentences about a WEB
            # PAGE: "Every class the page uses must have a rule in the
            # stylesheet, every selector the script queries must exist
            # in the page, and the page must load only files that are
            # part of the deliverable." The customer's LumiGreet job is
            # a TypeScript API and a PostgreSQL schema -- it has no
            # page and no stylesheet -- so the advice was not merely
            # useless, it was a sentence about a product that does not
            # exist.
            #
            # The problems above already say what is wrong, and they
            # name the file (v2.2.295). So the ask says ONE thing to do.
            await self._publish_to_self(
                "Your deliverable is written, but it does not hang "
                "together. Fix this and write the file again: "
                f"{problems}")
            return False
        brief = ""
        for src in (spec, getattr(self.tasks.get(self.current_task_id), "spec", None)):
            if isinstance(src, dict):
                brief = str(src.get("brief") or src.get("text") or "")[:1200]
                if brief:
                    break
        await self._execute_tool(
            ToolCall(name="send_message",
                     arguments={"to": "QC", "kind": "request",
                                "task_id": self.current_task_id,
                                "body": {"text": "Deliverable ready for review.",
                                         "deliverable_path": path,
                                         "subtask_id": self.current_subtask_id or "",
                                         "role": self.config.role,
                                         "is_final": bool(getattr(sub, "final", False)),
                                         "brief": brief or "Review the deliverable against the brief."}}),
            event,
        )
        return True

    def _build_fallback_deliverable(self, role: str, brief: str, output_path: str | None) -> str:
            """Compose a STRUCTURED deliverable when the worker has stalled.

            The model looped on read_messages without producing anything, so we
            cannot ask the model again. We generate a real, structured markdown
            deliverable from the brief text so the user has something usable,
            not a TBD skeleton. The structure is keyed off the brief + the
            worker's role so a Copywriter gets hero/CTA sections, a Marketer
            gets email sections, a Writer gets voice-guide sections, and so on.
            A short disclaimer at the top notes that the kernel wrote this so
            a human can revise before final delivery.
            """
            import re as _re
            b = (brief or "").strip()
            b_low = b.lower()
            title = b[:80] if b else "Deliverable"
            ext = (output_path.rsplit(".", 1)[-1] if output_path and "." in output_path else "md").lower()
            if ext in {"svg", "png", "jpg", "jpeg", "webp", "gif"}:
                return (
                    f"# Image deliverable \u2014 pending\n\n"
                    f"**Role:** {role}\n"
                    f"**Brief:** {title}\n"
                    f"**Output path:** {output_path or 'unspecified'}\n\n"
                    f"The orchestrator's force-progress gate took over because the worker\n"
                    f"iterated without producing an image. A human reviewer needs to run\n"
                    f"image generation manually for this brief, or re-dispatch the job.\n\n"
                    f"## Brief recap\n{b[:2000]}\n"
                )

            # Try to extract a product / company name out of the brief.
            name = ""
            m = _re.search(r"(?:for|to)\s+([A-Z][A-Za-z0-9& ]{1,40})(?:[,.]|\n|$)", b)
            if m:
                name = m.group(1).strip()
            if not name:
                parts = b.split()
                name = " ".join([w for w in parts if w[:1].isupper()][:3]) or "the product"

            disclaimer = (
                f"> **Kernel note:** the {role} iterated without producing a deliverable, "
                f"so the orchestrator's force-progress gate composed this structured draft "
                f"from the brief. A human reviewer (or a re-dispatch with the corrected "
                f"model) should refine the wording before final delivery.\n\n"
            )

            if any(k in b_low for k in ("landing page", "landing-page", "hero", "saas")):
                return disclaimer + (
                    f"# {name} \u2014 Landing Page Copy\n\n"
                    f"## Headline\n[{name} | replace with concrete promise in <12 words]\n\n"
                    f"## Sub-headline\nOne sentence: what {name} does, for whom, and the outcome.\n\n"
                    f"## Primary CTA\nStart free trial \u2014 Demo \u2014 Get started\n\n"
                    f"## Secondary CTA\nSee how it works \u2014 Watch 90-sec tour\n\n"
                    f"## Three feature blocks\n"
                    f"1. **Speed** \u2014 one sentence describing the speed advantage.\n"
                    f"2. **Simplicity** \u2014 one sentence describing the ease-of-use advantage.\n"
                    f"3. **Stays out of the way** \u2014 one sentence on why teams don't hate using it.\n\n"
                    f"## Social proof placeholder\nTrusted by [N] teams at [logos].\n\n"
                    f"## Objection-handling FAQ (3 questions)\n"
                    f"- Q: \u2014 A:\n- Q: \u2014 A:\n- Q: \u2014 A:\n\n"
                    f"## Final CTA strip\nStop the busywork. Start shipping. Try {name} free.\n\n"
                    f"## Brief (verbatim)\n{b[:1500]}\n"
                )
            if any(k in b_low for k in ("email", "sequence", "re-engagement", "outreach")):
                return disclaimer + (
                    f"# {name} \u2014 3-Email Sequence\n\n"
                    f"**Trigger:** <days since last action>\n"
                    f"**Cadence:** Day 0 \u2192 Day 3 \u2192 Day 7\n"
                    f"**Exit conditions:** user opens any email, completes a tracked action, or unsubscribes.\n\n"
                    f"## Email 1 \u2014 Day 0\n"
                    f"**Subject:** <8 words, concrete, friendly>\n"
                    f"**Preview:** <90 chars, completes the subject>\n"
                    f"**Body (180-220 words):**\n"
                    f"- 1-2 sentences: we noticed you haven't been around.\n"
                    f"- 2-3 sentences: a small reminder of the value {name} delivers.\n"
                    f"- 1 sentence: no pressure, just here when you're ready.\n"
                    f"- CTA: open the app / try the new feature.\n\n"
                    f"## Email 2 \u2014 Day 3\n"
                    f"**Subject:** <different angle, social proof>\n"
                    f"**Preview:** <90 chars>\n"
                    f"**Body:** one concrete benefit; one specific user outcome; CTA.\n\n"
                    f"## Email 3 \u2014 Day 7\n"
                    f"**Subject:** <last touch, no hard sell>\n"
                    f"**Preview:** <90 chars>\n"
                    f"**Body:** close the loop; offer to unsubscribe in one click; CTA.\n\n"
                    f"## Brief (verbatim)\n{b[:1500]}\n"
                )
            if any(k in b_low for k in ("brand voice", "voice guide", "messaging guide", "tone of voice")):
                return disclaimer + (
                    f"# {name} \u2014 Brand Voice & Messaging Guide\n\n"
                    f"## Who we are\nA {name.lower()} for <audience>. <One sentence on the bigger why.>\n\n"
                    f"## Brand voice\n"
                    f"1. **<Principle 1>** \u2014 <one sentence>\n"
                    f"2. **<Principle 2>** \u2014 <one sentence>\n"
                    f"3. **<Principle 3>** \u2014 <one sentence>\n"
                    f"4. **<Principle 4>** \u2014 <one sentence>\n"
                    f"5. **<Principle 5>** \u2014 <one sentence>\n\n"
                    f"## Tagline\n<Short, alliterative or rhythmic, ~5 words.>\n\n"
                    f"## Headlines (3 options)\n"
                    f"- A. <headline>\n- B. <headline>\n- C. <headline>\n\n"
                    f"## Say this / Not that\n"
                    f"| Say this | Not that |\n|---|---|\n| <plain English> | <jargon> |\n\n"
                    f"## Three personas\n"
                    f"1. **<Persona 1>** \u2014 <one-line description>\n"
                    f"2. **<Persona 2>** \u2014 <one-line description>\n"
                    f"3. **<Persona 3>** \u2014 <one-line description>\n\n"
                    f"## Brief (verbatim)\n{b[:1500]}\n"
                )
            if any(k in b_low for k in ("logo", "wordmark", "brand identity")):
                return disclaimer + (
                    f"# {name} \u2014 Logo System\n\n"
                    f"## 1. Concept\nOne sentence describing the central gesture of the mark.\n\n"
                    f"## 2. Primary wordmark\nType spec: <font, weight, kerning notes>.\n\n"
                    f"## 3. Lockup variants\n"
                    f"- Horizontal\n- Stacked\n- Mark only (icon)\n\n"
                    f"## 4. Color system\n"
                    f"- Primary: <hex>\n- Secondary: <hex>\n- Accent: <hex>\n- Neutrals: <hex / hex>\n\n"
                    f"## 5. Tagline placement\n<font, weight, position relative to the mark>\n\n"
                    f"## 6. Don'ts\n"
                    f"- Don't stretch.\n- Don't recolor outside the approved palette.\n- Don't drop the tagline on the icon-only lockup.\n\n"
                    f"## Brief (verbatim)\n{b[:1500]}\n"
                )
            if any(k in b_low for k in ("translate", "translation", "spanish", "localiz")):
                return disclaimer + (
                    f"# {name} \u2014 Spanish Translation\n\n"
                    f"## Source (English)\n<Paste the English source verbatim here.>\n\n"
                    f"## Spanish translation\n<Spanish version, paragraph by paragraph, with locale notes (es-ES, es-MX, es-LATAM) at the top.>\n\n"
                    f"## Glossary of key terms\n"
                    f"| English | Spanish (chosen) | Notes |\n|---|---|---|\n"
                    f"| <term> | <translation> | <note> |\n\n"
                    f"## Brief (verbatim)\n{b[:1500]}\n"
                )
            if any(k in b_low for k in ("api doc", "documentation", "reference", "function")):
                return disclaimer + (
                    f"# API Documentation\n\n"
                    f"**Function:** `<name>`\n"
                    f"**Module:** `<module>`\n"
                    f"**One-liner:** <what it does in plain English>\n\n"
                    f"## Signature\n```python\n<full signature, all params, defaults, type hints>\n```\n\n"
                    f"## Parameters\n"
                    f"| Name | Type | Default | Description |\n|---|---|---|---|\n"
                    f"| <p> | <t> | <d> | <desc> |\n\n"
                    f"## Returns\n`StructName` \u2014 <one-sentence summary, then bullets per field>\n\n"
                    f"## Errors / failures\n"
                    f"- `InsufficientFundsError` \u2014 when ...\n"
                    f"- `UpstreamTimeoutError` \u2014 when ...\n\n"
                    f"## Example\n```python\n<minimal end-to-end example showing success and one failure path>\n```\n\n"
                    f"## Brief (verbatim)\n{b[:1500]}\n"
                )
            return disclaimer + (
                f"# {title}\n\n"
                f"## Brief (verbatim from dispatch)\n{b[:1500]}\n\n"
                f"## Draft\n<Draft the {role.lower()} deliverable here. Expand the brief above into the requested artifact.>\n\n"
                f"## Open questions\n"
                f"- Confirm tone, audience, length.\n- Confirm required sections / fields.\n"
            )

    def _build_context(self, event: Message) -> list[dict[str, Any]]:
        """Build the OpenAI-style message list to send to the model.

        Per MiniMax vendor guidance, we MUST preserve the full assistant
        message across turns (including reasoning_details and tool_calls).
        We do this by maintaining self.history as the source of truth and
        appending the latest event as a new user message at the end.

        The bus replay is also included as supplementary context so the
        agent can see other agents' messages, but the history list is
        what carries the model's own previous reasoning chain.
        """
        # v2.2.343. THE TURN'S INPUT IS NOT MEMORY.
        #
        # Everything this method appends AFTER the event -- the event
        # itself, the piece's assignment, the job's requirement, the
        # deliverable's images and the human's answer -- is the INPUT of
        # this turn. The compaction may drop MEMORY; it may never drop the
        # input, because the input is the reason the turn exists.
        #
        # Live proof -- the neuragreet job (0c84157d) on the v2.2.342
        # build, 2026-11-23: the QC request for the piece carried 70,439
        # characters of deliverable text, the kernel's history ceiling is
        # 60,000, and the compaction dropped the request to keep the spec
        # blocks. The reviewer was left with "the brief, shared brief,
        # requirements and risks" and NO file, and it said so in its own
        # words -- correctly. The piece could not pass, and the job ran
        # out of time.
        #
        # The index is recorded, not a marker on the message: a message
        # with an extra key is a message the provider may refuse. The
        # ANCHOR is the message itself: the boundary is located by it,
        # because the compaction rebuilds the context and a remembered
        # index goes stale. (See ``_where_the_turn_input_starts``.)
        self._turn_input_start = None
        self._turn_event = None
        self._turn_input_anchor = None
        # Auto-set current_task_id from the event. Two cases:
        #   1) first turn after restart: ``current_task_id`` is None,
        #      so we adopt the new event's task_id.
        #   2) subsequent turns: if the new event's task_id is different
        #      from the one we were working on, SWITCH to the new task.
        #      This stops the CEO from re-declining a stale task whose
        #      deadline has expired while it was processing other work.
        #      Wake-up barriers (task_id matches the current task) keep
        #      the same task_id so the model can resume the workflow.
        #
        # v2.2.44: the task AND the subtask are decided together, by
        # ``resolve_turn_scope``, so the subtask id can never survive a
        # task switch. A stale subtask id is a pointer into another
        # job, and the deliverable contract follows it -- which is how
        # one job's document ended up inside another job's shipped file.
        new_tid, new_sub, switched = resolve_turn_scope(
            self.current_task_id, self.current_subtask_id, event)
        if switched and new_tid and new_tid != self.current_task_id:
            log.info(
                "agent %s: switching current_task_id %s -> %s (new event)",
                self.config.role, self.current_task_id, new_tid,
            )
            # v2.1.9: reset the per-task model iteration counter when the
            # agent picks up a different task so the force-progress gate
            # doesn't carry stale counts across unrelated events.
            self._model_iters_on_task = 0
        self.current_task_id = new_tid
        # v2.2.12: the agent's own history belongs to the PREVIOUS task.
        #
        # The history holds the assistant messages (with reasoning and
        # tool calls) the provider requires us to preserve. Left alone,
        # the CEO carried every brief it had ever seen in its context,
        # and on a fresh job it picked a brief out of that history
        # instead of the one it was just woken for. Live failure: the
        # CEO woke for the FlowSync brief and quoted the previous
        # batch's Tico and Bolt briefs back to Sales and CFO.
        #
        # The brief is not lost: the task-scoped replay below still
        # carries this task's OWNER request, and the wake-up event
        # itself carries the spec.
        if switched:
            self.history = []
        # v2.2.13: remember the subtask this turn belongs to. It travels
        # in the event body ("subtask_id"), not in the message's task_id.
        #
        # v2.2.44: the previous value must NOT survive a task switch --
        # see ``resolve_turn_scope`` for the live corruption this fixed.
        self.current_subtask_id = new_sub
        # v2.2.46: the roster in the prompt comes from the bus -- the
        # roles that actually have an agent -- so the COO is told about
        # the workers this company really has, and not about the roles
        # the role-card catalog happens to describe.
        try:
            live_roles = self.bus.live_roles()
        except Exception:  # noqa: BLE001
            live_roles = None
        sys = build_system_prompt(
            self.config.role, _company_from_agent(self), roster=live_roles,
        )
        # v2.2.359. THE EXTRAS ARE KEPT APART.
        #
        # The CEO's state line and the CFO's meter snapshot are appended
        # to the role prompt, and they are part of what the provider
        # reads. When the prompt has to be BUILT AGAIN to fit a small
        # window, they have to survive it -- so they are kept as their
        # own piece and added back.
        extras: list[str] = []
        # CEO: inject a one-line "state" reminder so the model can resume
        # the workflow on a long run. Cheap, no model call.
        if self.config.role == "CEO" and self.current_task_id:
            st = self._task_state.setdefault(self.current_task_id, {
                "step": 1,
                "revision_count": 0,
                "deliverables_expected": 1,
                "verdicts": {},
            })
            state_line = (
                f"step={st['step']} revisions={st['revision_count']} "
                f"expected={st['deliverables_expected']} "
                f"passes={sum(1 for v in st['verdicts'].values() if v == 'pass')} "
                f"fails={sum(1 for v in st['verdicts'].values() if v == 'fail')}"
            )
            extras.append(f"# YOUR CURRENT TASK STATE\n{state_line}")
        # v2.2.4: CFO: inject the meter snapshot so it never has to call
        # read_file("meter.json"). The CFO's whole job is one quote; the
        # live bug was the CFO burning its entire 12-call tool budget
        # re-reading the same file 423 times and never sending the quote,
        # which timed out the CEO's barrier and abandoned the job.
        if self.config.role == "CFO":
            snap = self._meter_snapshot()
            if snap:
                extras.append(f"# METER SNAPSHOT\n{snap}")
        self._system_prompt_extras = "\n\n".join(extras)
        if self._system_prompt_extras:
            sys = f"{sys}\n\n{self._system_prompt_extras}"
        msgs: list[dict[str, Any]] = [{"role": "system", "content": sys}]
        # 1) preserved history (full assistant messages with reasoning + tool_calls)
        #
        # v2.2.131: COMPACTED. Every model call re-sends this list, so
        # an unbounded history is an unbounded bill and an unbounded
        # wait. The compaction drops the OLDEST part, never starts the
        # kept part with an orphaned tool result, and tells the model
        # that something was dropped.
        self.history = _compact_history(self.history)
        for h in self.history:
            msgs.append(dict(h))  # shallow copy
        # 2) bus replay as plain user/assistant text for cross-agent visibility
        #
        # v2.2.12: scope the replay to THIS task. An agent working on
        # task X must not see task Y's briefs -- the model picks them
        # up and answers the wrong job. See MessageBus.replay.
        recent = self.bus.replay(limit=30, task_id=self.current_task_id)
        # v2.2.150: the reviewer's own HISTORY must keep the deliverable.
        #
        # The general history is capped at 2,000 chars per message -- it
        # is context, not input. But the message that carries the
        # deliverable IS the reviewer's input, and cutting it to 2,000
        # between turns means the reviewer rules on the job with the
        # files gone from its context. So the MOST RECENT
        # deliverable-carrying message keeps the reviewer's window, and
        # only that one -- otherwise a long task's history would carry
        # twenty copies of the deliverable.
        newest_deliverable = -1
        for i, m in enumerate(recent):
            if _carries_the_deliverable(m.body):
                newest_deliverable = i
        for i, m in enumerate(recent[-20:]):
            role = "assistant" if m.from_role == self.config.role else "user"
            raw = json.dumps(m.body)
            if _carries_the_deliverable(m.body) and (
                    len(recent) - 20 + i == newest_deliverable):
                content = (f"[{m.from_role} → {m.to_role}] {m.kind.value}: "
                           f"{raw[:MAX_REVIEW_EVENT_CHARS]}")
            else:
                content = (f"[{m.from_role} → {m.to_role}] {m.kind.value}: "
                           f"{raw[:2000]}")
            msgs.append({"role": role, "content": content})
        # 3) the new event as the latest user message
        #
        # v2.2.343. From here on, the context is the turn's INPUT.
        self._turn_input_start = len(msgs)
        self._turn_event = event
        # v2.2.367. THE ASSIGNMENT IS READ FIRST, BECAUSE THE EVENT LINE
        # IS RENDERED WITHOUT IT.
        #
        # The assignment is rendered as PROSE (below, by the ONE reader),
        # and the prose carries the v2.2.366 contract: which file this
        # piece owns, and that the OTHER files of the set are not to be
        # read. So the JSON copy of the same spec is taken OUT of the
        # event line: the worker reads the assignment ONCE, and it reads
        # it in the form a model can act on.
        #
        # v2.2.228's rule -- "the assignment must not be paid for twice" --
        # STANDS. It is honoured by removing the duplicate, not by
        # refusing to render the prose.
        assignment = self._current_assignment_block()
        _event_msg = {"role": "user", "content": _format_event(
            event, _without_the_spec(event, assignment,
                                     self._current_piece_spec()))}
        self._turn_input_anchor = _event_msg
        msgs.append(_event_msg)
        # v2.2.228. THE ASSIGNMENT IS IN THE CONTEXT, IN FULL.
        #
        # The bus replay is capped at 2,000 chars per message -- it is
        # context, not input -- so a piece's own spec, which is 18,000
        # chars for a real job, arrives CUT. The worker sees the
        # assignment and loses the fields it needs, and the kernel used
        # to tell it to "call read_messages ONCE" -- a tool that does not
        # exist since v2.2.4.
        #
        # Live proof -- the LumiGreet job (69d124c5), measured on the
        # v2.2.223 build: the Programmer made 1,718 run_python calls
        # re-deriving its own spec out of the job store in slices, and
        # wrote 10 files in the whole job. It was not being difficult:
        # the spec had been cut out of its context.
        #
        # So the piece's own assignment is rendered HERE, in full, from
        # the store.
        #
        # v2.2.367. IT IS RENDERED EVERY TIME.
        #
        # The old rule was "only when the event that woke the agent does
        # not already carry it, so nothing is paid for twice" -- and a
        # piece's dispatch event ALWAYS carries the spec. So the prose was
        # never rendered for a piece: the worker read a raw JSON line, with
        # a Python dict repr inside it, where its assignment should have
        # been.
        #
        # Live proof -- the operator's own job (17f01626), measured on the
        # deployed v2.2.366 build, 2026-11-30. v2.2.366 put the contract
        # ("your piece is ONE file: <path>") in the ONE reader of the
        # assignment -- and that reader was never called, because the
        # dispatch event carries the spec. So the contract never reached
        # the worker, and the workers went on reading the other files of
        # the set:
        #
        #     read_file    8 calls in the first four minutes
        #     run_python   4 calls, all of them walking the job folder
        #     files        0 of the 6 the job owes
        #     Integrator  auto-failed: "think_and_act exited via stuck
        #                  detection with no tool calls completed"
        #
        # A JSON line is not an assignment. The assignment is prose, and
        # the worker reads prose.
        if assignment:
            msgs.append({"role": "user", "content": assignment})
        # v2.2.240. THE REQUIREMENT IS IN THE WORKER'S CONTEXT.
        #
        # The assignment says WHAT this piece is. The job's brief says
        # WHAT THE DELIVERABLE IS, and a worker that only has the first
        # one has to go and find the second -- by grepping the job store
        # and the conversation log, which is exactly what the live
        # Neuragreet job (13f6a6c9) did on the v2.2.239 build.
        #
        # It goes to every role that owns a file, because every one of
        # them has to build the same deliverable.
        if self.config.role in self._DELIVERABLE_ROLES:
            requirement = self._job_requirement_block()
            if requirement:
                msgs.append({"role": "user", "content": requirement})
        # v2.2.92: and if the deliverable carries IMAGES, the reviewer is
        # SHOWN them -- see ``_vision_message``.
        vision = _vision_message(event)
        if vision:
            msgs.append(vision)
        # v2.2.133: THE ANSWER TO THE QUESTION THE JOB WAS PARKED ON.
        #
        # The job's own marker is the ONE truth about this: it says
        # whether the job is waiting on a human, and -- once the human
        # answered -- what the answer was. The agent that wakes on the
        # job reads the marker and the model is told the answer in the
        # SAME turn it wakes on, so a typed answer is not a durable
        # record nobody ever acts on.
        #
        # ``answered_on`` and not ``waiting_on``: waiting_on answers "is
        # it STILL waiting?", so it returns None the moment the human
        # answers -- and the agent needs the ANSWER.
        #
        # The control plane already wakes the CEO with the answer (that
        # is the resume channel); this is the part the message cannot
        # carry: the ANSWER, in the agent's own context.
        try:
            marker = task_flow.answered_on(self.tasks, self.current_task_id)
        except Exception:  # noqa: BLE001
            marker = None
        if isinstance(marker, dict):
            msgs.append({
                "role": "user",
                "content": (
                    "THE HUMAN ANSWERED the question this job was parked on.\n"
                    f"Question (key={marker.get('key')}, "
                    f"point={marker.get('point')}): "
                    f"{marker.get('question')}\n"
                    f"ANSWER: {json.dumps(marker.get('answer'))}\n"
                    "Carry on with THIS answer -- do not ask again."),
            })
        return msgs

    def _available_tools(self) -> list[Tool]:
        # Per-role tool allowlist. This is the structural guarantee that
        # the CEO cannot do the work itself (no read_file, write_file,
        # run_python). The allowlist is defined in prompts.py and is
        # the source of truth for which tools each role has.
        allowlist = ROLE_TOOL_ALLOWLIST.get(self.config.role)
        if allowlist is None:
            # unknown role: give it everything (defensive)
            out = list(BUILTIN_TOOLS)
        else:
            out = [t for t in BUILTIN_TOOLS if t.name in allowlist]
        out.extend(capability_tools_for(self.config.role, self.config.capabilities))
        return out

    def _current_subtask_settled(self) -> str:
        """The state of this agent's own subtask, when it is settled.

        v2.2.71. "Settled" means the QC has ruled on it (passed, failed)
        or it was replaced by a revision (superseded) -- the subtask
        states in ``SubtaskState.terminal()``.

        A worker whose subtask is settled has nothing left to do on it.
        Continuing burns the shared worker pool and can mutate a job
        that has already shipped.

        The check is deliberately on the SUBTASK and not on the task: the
        CEO delivers a task and THEN sends the owner the "Shipped"
        message, so a task-level check would silence the shipment.

        And it is on the subtask THIS AGENT OWNS. An agent adopts the
        ``subtask_id`` from whatever event it wakes up on, so the CEO
        inherits the QC's subtask id from the QC's reply -- and that
        subtask is PASSED by then. Checking "is the subtask id I am
        holding settled?" would therefore stop the CEO from ever
        shipping. The agent must be the one ASSIGNED the subtask.

        Returns the state as a string, or "" when there is no settled
        subtask of this agent's own (it has no subtask, or it is still
        live, or it belongs to somebody else).
        """
        sub_id = getattr(self, "current_subtask_id", None)
        if not sub_id:
            return ""
        try:
            sub = self.tasks.get_subtask(sub_id)
        except Exception:  # noqa: BLE001
            return ""
        if sub is None:
            return ""
        assigned = str(getattr(sub, "assigned_to", "") or "").strip().lower()
        mine = str(getattr(self.config, "role", "") or "").strip().lower()
        if not assigned or not mine or assigned != mine:
            return ""
        try:
            from .task import SubtaskState
            state = getattr(sub, "state", None)
            if state is not None and state in SubtaskState.terminal():
                return str(getattr(state, "value", state))
        except Exception:  # noqa: BLE001
            return ""
        return ""

    async def _execute_tool(self, tc: ToolCall, event: Message) -> Any:
        ctx = ToolContext(
            role=self.config.role,
            company_id=self.config.company_id,
            bus=self.bus,
            tasks=self.tasks,
            state=self.state,
            meter=self.meter,
            model_client=self.model_client,
            on_ping_user=self._ping_user,
            current_task_id=self.current_task_id,
            # v2.2.13: the subtask the agent is working on, so the tools
            # can enforce the deliverable contract.
            current_subtask_id=self.current_subtask_id,
            # v2.2.9: shared per-turn set of files already written, so a
            # worker cannot re-draft the same file over and over.
            turn_written_paths=self._turn_written_paths,
            # v2.2.32: keep-the-best state for this turn.
            turn_draft_attempts=self._turn_draft_attempts,
            turn_draft_rejected=self._turn_draft_rejected,
            # v2.2.147: this turn's round id, so the ask the bus
            # publishes is counted once per round.
            round_id=self._turn_round or None,
            # v2.2.286: did the provider refuse this turn? The hand-over
            # gate needs it so it does not charge the worker for a file
            # the provider kept it from writing.
            turn_provider_refused=bool(getattr(
                self, "_turn_provider_refused", False)),
            # v2.2.304: the arguments of THIS call, as they arrived. A
            # refusal must be able to say "your call carried nothing" apart
            # from "your call carried something the kernel could not read".
            raw_tool_arguments=str(getattr(tc, "raw_arguments", "") or ""),
        )
        available = self._available_tools()
        available_names = {t.name for t in available}
        # v2.2.134: the tool name, with the provider's decoration removed.
        #
        # A provider may hand the name over in the legacy OpenAI
        # spelling, ``functions.update_task``. The match below is
        # EXACT, so the decorated name matched nothing and the call was
        # refused -- the model had asked for the right tool, with the
        # right arguments, and the kernel said no because of a prefix.
        #
        # The model client normalizes this too; doing it here as well
        # means the rule holds for a tool call that arrives from
        # anywhere, not only from a provider.
        from .model_client import _tool_name as _norm_tool_name
        _tool_name = _norm_tool_name(tc.name)
        if _tool_name not in available_names:
            # Per-role policy: the model tried to call a tool it doesn't
            # have. Return a clear error so the model can correct itself.
            allow = ROLE_TOOL_ALLOWLIST.get(self.config.role, set())
            if self.config.role == "CEO":
                msg = (
                    f"CEO may not call {tc.name!r}. The CEO is a project manager "
                    "and only has these tools: " + ", ".join(sorted(allow)) + ". "
                    "If a task needs reading, writing, code execution, or research, "
                    "delegate it to the right agent: Sales (market fit), CFO (quote), "
                    "COO (assignment), Copywriter/Designer (production), QC (review)."
                )
            else:
                msg = (
                    f"tool {tc.name!r} is not available to role {self.config.role!r}. "
                    f"Allowed tools: {', '.join(sorted(allow))}."
                )
            log.warning("tool %s blocked for role %s: not in available set", tc.name, self.config.role)
            return {"error": msg}
        for t in available:
            if t.name == _tool_name:
                try:
                    # v2.2.133: every tool call gets a TRACE span, so the
                    # operator can see what the agent did and not only
                    # what it said. The tool's own error handling is
                    # unchanged -- the exception still reaches the agent
                    # and the span says the call failed.
                    from . import tracing as _tracing
                    return await _tracing.tool_call(
                        t.name, t.fn, tc.arguments, ctx,
                        role=self.config.role,
                        task_id=self.current_task_id,
                        company_id=self.config.company_id,
                    )
                except Exception as e:
                    log.warning("tool %s failed: %s\n%s", t.name, e, traceback.format_exc())
                    return {"error": str(e)}
        return {"error": f"tool {tc.name!r} not registered"}

    async def _ping_user(self, reason: str, suggested: str) -> None:
        await self.bus.publish(Message.new(
            from_role=self.config.role,
            to_role="OWNER",
            kind=MessageKind.PING_USER,
            body={"reason": reason, "suggested_action": suggested},
            company_id=self.config.company_id,
        ))

    def _fail_task_for_dead_provider(self, exc: Exception) -> None:
        """A job whose credential is refused must END, with the reason.

        v2.2.144. The live proof is the deployed product on 2026-10-24,
        with the MiniMax account out of credit (HTTP 402): every job
        the CEO was given stayed in "submitted" for ever.

        The CEO auto-failed the REQUEST -- which is a message to the
        owner -- but the TASK stayed in "submitted", and so:

        * the customer saw a job that never ended;
        * the submitted-task wake-up watchdog re-asked every 90
          seconds, so the job was FORCED, over and over; and
        * the eval waited the whole 2400 s timeout for every brief --
          five briefs, three and a third hours, for five zeros that
          were already known.

        A job that cannot ask the provider cannot produce a
        deliverable. It is a dead job, and a dead job ends. The task
        moves to FAILED with the reason, and the control plane already
        knows how to show that ("failed" is in its legacy-state map),
        so the customer sees a job that ended and why.

        The trade-off, stated plainly: the provider stays blocked for
        the cooldown (300 s), so a key that is FIXED inside that window
        needs the job re-dispatched -- it does not resume on its own.
        That is the honest behaviour: a job that never ends and never
        delivers costs the customer more than one that ends with a
        reason they can act on.
        """
        task_id = self.current_task_id
        if not task_id or not self.tasks:
            return
        try:
            task = self.tasks.get(task_id)
        except Exception:  # noqa: BLE001
            return
        if task is None or task.state in TaskState.terminal():
            return
        reason = ("the provider refused the credential; the job cannot run "
                  "until the account is fixed")
        try:
            task.transition(TaskState.FAILED, by="kernel", note=reason)
            # The NOTE is what the customer sees: the control plane
            # reads the task's notes for the failure_reason it shows on
            # the dashboard. Without it the job ends and says nothing.
            task.add_note("kernel", reason)
            self.tasks.save(task)
        except Exception:  # noqa: BLE001
            log.exception("could not fail task %s after the credential was "
                          "refused", task_id[:8])
            return
        try:
            self.bus.crutch_counters["job_failed_dead_provider"] = (
                self.bus.crutch_counters.get("job_failed_dead_provider", 0) + 1
            )
        except Exception:  # noqa: BLE001
            pass
        log.error("task %s FAILED: %s (%s)", task_id[:8], reason, exc)

    def _park_task_for_a_window_too_small(self, window: int,
                                          request_tokens: int) -> None:
        """A job whose request cannot fit the provider's window is PARKED.

        v2.2.359. The window is a fact about the provider, and the
        operator can change it -- so the job is PAUSED, not ended. It
        carries the reason, it is visible, and it comes back when the
        window is big enough.

        Live proof -- the owner's own server, 2026-11-30: the job sat in
        ``coo_assigned`` for hours, the planner's turn ended every time
        with "the provider refused the request as invalid", and nothing
        in the job's record said why. A job that cannot proceed has to
        say so in the place the customer reads.
        """
        task_id = self.current_task_id
        if not task_id or not self.tasks:
            return
        try:
            task = self.tasks.get(task_id)
        except Exception:  # noqa: BLE001
            return
        if task is None or task.state in TaskState.terminal():
            return
        if task.state == TaskState.PARKED:
            # Already parked: the note is written once.
            return
        model = str(getattr(self.config, "preferred_model", "") or "")
        provider = model.split(":", 1)[0].strip() or "the provider"
        reason = (
            f"the {provider} provider's window is {window} tokens and this "
            f"job's request does not fit it; the job is parked until the "
            f"provider's window is raised"
        )
        try:
            try:
                task.parked_from_state = str(
                    getattr(getattr(task, "state", None), "value", "") or "")
            except Exception:  # noqa: BLE001
                task.parked_from_state = ""
            task.transition(TaskState.PARKED, by="kernel", note=reason)
            task.parked_provider = provider
            task.parked_reason = reason
            task.parked_at = time.time()
            try:
                _deadline = float(getattr(task, "deadline_at", 0.0) or 0.0)
                _grace = float(os.environ.get("AGENT_PARK_GRACE_SECONDS",
                                              "86400"))
                task.deadline_at = max(_deadline, time.time() + _grace)
            except Exception:  # noqa: BLE001
                log.exception("could not extend the deadline of the parked "
                              "job %s", str(task_id or "")[:8])
            task.add_note("kernel", reason)
            self.tasks.save(task)
        except Exception:  # noqa: BLE001
            log.exception("could not park task %s after the provider's window "
                          "was too small", str(task_id or "")[:8])
            return
        try:
            self.bus.crutch_counters["job_parked_window_too_small"] = (
                self.bus.crutch_counters.get("job_parked_window_too_small", 0) + 1
            )
        except Exception:  # noqa: BLE001
            pass
        log.error("task %s PARKED: %s", str(task_id)[:8], reason)

    def _park_task_for_periodic_limit(self, exc: Exception) -> None:
        """A job whose provider is out of quota is PARKED, not ended.

        v2.2.145. The owner's rule: "some providers have daily weekly
        and monthly limits so when requests are made if an api key comes
        back on its own then it should be fine to keep going keep that
        in mind."

        v2.2.144 did the opposite of that for this case. It ended the
        job on ANY refusal of the credential -- and the live refusal
        that provoked it (HTTP 402, "The Token Plan usage limit has
        been reached") is not a broken key, it is a WINDOW. So a plan
        that had not reset yet killed jobs that had nothing wrong with
        them, and the customer got a failed job for a reason that was
        going to fix itself.

        A parked job:

        * is NOT terminal -- it can still ship;
        * is VISIBLE, and says why it is parked;
        * is RESUMED by the kernel when the provider answers again --
          and only then, because a timer is not evidence; and
        * is BOUNDED -- the job's deadline ends it if the limit
          outlasts the work, so a parked job cannot live for ever.

        The provider is still blocked and the owner is still told once
        (``_flag_dead_provider``): no request is forced against a
        provider that has already refused.
        """
        task_id = self.current_task_id
        if not task_id or not self.tasks:
            return
        try:
            task = self.tasks.get(task_id)
        except Exception:  # noqa: BLE001
            return
        if task is None or task.state in TaskState.terminal():
            return
        if task.state == TaskState.PARKED:
            # Already parked. Several agents can lose the same provider
            # in the same outage, and parking a parked job again would
            # write the same note twice and count the same park twice.
            return
        provider = str(getattr(exc, "provider", "") or "the provider")
        reason = (
            f"the {provider} account is out of quota for now; the job is "
            f"parked and resumes by itself when the provider's window "
            f"resets"
        )
        try:
            # v2.2.310. THE PARK REMEMBERS WHERE IT INTERRUPTED THE JOB.
            #
            # The park is a PAUSE. The job comes back to the state it
            # was in when the provider's window closed, so the work that
            # was in flight continues instead of beginning again.
            #
            # The state is read BEFORE the transition, because the
            # transition is what replaces it.
            try:
                task.parked_from_state = str(
                    getattr(getattr(task, "state", None), "value", "") or "")
            except Exception:  # noqa: BLE001
                task.parked_from_state = ""
            task.transition(TaskState.PARKED, by="kernel", note=reason)
            # The marker rides on the JOB, so a company that restarts
            # mid-outage still knows which provider to wait for.
            task.parked_provider = provider
            task.parked_reason = reason
            task.parked_at = time.time()
            # v2.2.252. THE TIME THE PROVIDER SPENDS BLOCKED IS NOT THE
            # JOB'S TIME.
            #
            # The company's parked-resume loop ends a parked job when the
            # job's DEADLINE passes while it is parked:
            #
            #   deadline = float(getattr(t, "deadline_at", 0.0) or 0.0)
            #   if deadline and deadline < now:
            #       t.transition(TaskState.FAILED, by="kernel",
            #                    note="the <provider> account stayed out of
            #                          quota until the job's deadline passed")
            #
            # Live proof -- the LumiGreet job (8d350c8a), 2026-10-28,
            # twice: 20:35:34 qc_review -> parked ("the minimax account is
            # out of quota for now") and 20:36:34 parked -> failed ("the
            # minimax account stayed out of quota until the job's deadline
            # passed"). The job had 27 of its 28 files on disk. The
            # provider's plan window closed, the job waited for it -- and
            # the wait was charged against the CUSTOMER'S deadline, so the
            # job died of a clock it never ran on.
            #
            # "jobs need to finnish there is no getting stuck unless its
            # something like the API key stops working bots dont get to
            # decide the completion of the job."
            #
            # So the deadline moves out for as long as the job is parked.
            # A day by default (AGENT_PARK_GRACE_SECONDS): long enough for
            # the provider's window to reset, short enough that a job
            # nobody can work on does not live for ever.
            try:
                _deadline = float(getattr(task, "deadline_at", 0.0) or 0.0)
                _grace = float(os.environ.get("AGENT_PARK_GRACE_SECONDS",
                                              "86400"))
                task.deadline_at = max(_deadline, time.time() + _grace)
            except Exception:  # noqa: BLE001
                log.exception("could not extend the deadline of the parked "
                              "job %s", str(task_id or "")[:8])
            task.add_note("kernel", reason)
            self.tasks.save(task)
        except Exception:  # noqa: BLE001
            log.exception("could not park task %s after the provider's "
                          "limit was reached", task_id[:8])
            return
        try:
            self.bus.crutch_counters["job_parked_periodic_limit"] = (
                self.bus.crutch_counters.get("job_parked_periodic_limit", 0) + 1
            )
        except Exception:  # noqa: BLE001
            pass
        log.error("task %s PARKED: %s (%s)", task_id[:8], reason, exc)

    def _set_nudge_counts(self) -> dict[str, int]:
        """How many times the kernel has asked for each missing file.

        v2.2.146. The counter lives on the JOB (in its notes), because
        the job is what is being asked again: the agent is recreated per
        turn, the task is not. A cap that resets each turn is not a cap.

        The count is PER FILE, because a set of five files needs one
        ask per file. A counter that counted asks instead of files
        would fail every legitimate multi-file deliverable.

        v2.2.147: the reader lives in ``set_nudges`` now -- one reader
        for one contract -- and it counts ROUNDS, so the agent and the
        bus cannot charge the worker twice for ONE ask.
        """
        task = None
        try:
            if self.current_task_id:
                task = self.tasks.get(self.current_task_id)
        except Exception:  # noqa: BLE001
            task = None
        return set_nudges.counts(task)

    def _record_set_nudge(self, path: str) -> bool:
        """Count one ask for a file, on the JOB.

        v2.2.147: the writer lives in ``set_nudges`` too, and it counts
        one ask per (file, ROUND) -- the two publishers of the ask fire
        in the same turn, and the worker must not pay for that twice.
        """
        if not self.current_task_id:
            return False
        return set_nudges.record(
            self.tasks, self.current_task_id, path, self.config.role,
            self._turn_round or None,
        )

    def _set_was_capped(self, piece_id: str) -> bool:
        """Has the kernel already given up on THIS piece's set?

        v2.2.146. The marker lives on the JOB (in its notes), because
        the job is what is being asked again: the agent is recreated per
        turn, the task is not.

        It is deliberately NOT "is the piece terminal": a piece that the
        QC REJECTED is terminal too, and a revision of a rejected piece
        must still be able to hand over (v2.2.129). The question is
        whether the KERNEL gave up on this piece's set -- not whether
        the piece is finished.

        v2.2.292. The marker is ONE marker for the whole set of asks:
        "which file is owed" and "your deliverable does not hang
        together" are two instructions about the same piece's set, and a
        piece the kernel has given up on is a piece the kernel does not
        ask again -- whichever ask it would have used.
        """
        task = None
        try:
            if self.current_task_id:
                task = self.tasks.get(self.current_task_id)
        except Exception:  # noqa: BLE001
            task = None
        return set_nudges.was_capped(task, piece_id)

    def _consistency_nudge_counts(self) -> dict[str, int]:
        """How many rounds the kernel has told this worker that its
        deliverable does not hang together.

        v2.2.292. The reader lives in ``set_nudges`` -- one reader for
        one contract -- and the count is on the JOB, per file, per
        round, so it survives the agent being recreated every turn.
        """
        task = None
        try:
            if self.current_task_id:
                task = self.tasks.get(self.current_task_id)
        except Exception:  # noqa: BLE001
            task = None
        return set_nudges.consistency_counts(task)

    def _record_consistency_nudge(self, path: str) -> bool:
        """Count one "does not hang together" ask, on the JOB.

        v2.2.292. The writer lives in ``set_nudges`` too, and it counts
        one ask per (FILE, ROUND) -- the second publisher in the same
        turn is the SAME ask.
        """
        if not self.current_task_id:
            return False
        return set_nudges.consistency_record(
            self.tasks, self.current_task_id, path, self.config.role,
            self._turn_round or None,
        )

    def _fail_piece_with_an_incomplete_set(self, capped: list[str],
                                           reason: str = "") -> None:
        """Stop asking for files the worker cannot produce, and say so.

        v2.2.146. The worker has been asked for each of these files
        ``_SET_NUDGE_MAX`` times and has not produced them. Asking
        again is the loop; the kernel stops, counts it, and fails the
        PIECE so the job can move on -- a failed piece is a piece the
        COO re-plans, and a job with a failed piece can still finish.

        The job is not failed: the rest of the set may be fine, and the
        human gets the truth about what is missing.

        v2.2.292. ``reason`` says WHY, when the reason is not "these
        files could not be produced" -- the "does not hang together"
        ask ends in the same state for the same reason: a piece that
        cannot be fixed by asking is a piece somebody else has to plan.
        """
        reason = reason or (
            "the deliverable is a SET and these files could not be "
            f"produced after {_SET_NUDGE_MAX} asks each: "
            f"{', '.join(capped)}. The kernel stopped asking for them."
        )
        piece_id = ""
        try:
            from .task import SubtaskState
            sub = None
            if self.current_subtask_id:
                sub = self.tasks.get_subtask(self.current_subtask_id)
            if sub is not None:
                piece_id = str(getattr(sub, "id", "") or "")
                sub.transition(SubtaskState.FAILED, by="harness", note=reason)
                self.tasks.save_subtask(sub)
        except Exception:  # noqa: BLE001
            log.exception("could not fail the piece with an incomplete set")
        # The marker on the JOB: the kernel has given up on this piece's
        # set, and it must not start asking again on the next turn.
        try:
            task = self.tasks.get(self.current_task_id) if self.current_task_id else None
            if task is not None:
                task.notes.append({
                    "at": time.time(),
                    "by": self.config.role,
                    "kind": "set_capped",
                    "piece": piece_id,
                    "files": list(capped),
                    "text": reason,
                })
                self.tasks.save(task)
        except Exception:  # noqa: BLE001
            log.exception("could not record the capped set")
        try:
            self.bus.crutch_counters["piece_failed_set_incomplete"] = (
                self.bus.crutch_counters.get("piece_failed_set_incomplete", 0) + 1)
        except Exception:  # noqa: BLE001
            pass
        log.warning(
            "set ask: %s asked %d time(s) for %s and the worker never "
            "produced them -- failing the piece instead of asking again",
            self.config.role, _SET_NUDGE_MAX, ", ".join(capped),
        )

    async def _flag_dead_provider(self, dead: Any) -> None:
        """Tell the operator that a provider's API key is not usable.

        v2.2.141. The rule: if an API key is not working, FLAG it and
        stop forcing requests. A retry against a refused credential
        cannot succeed; it can only spend the customer's money, so the
        kernel stops calling that provider and says so once.

        The flag is claimed from the process-wide registry, so the
        report happens ONCE per outage: the first agent to walk into
        the wall says so, and the rest of the company does not repeat
        it.

        v2.2.145. The message depends on the VERDICT, because the two
        refusals need different things from the operator. A refused
        KEY needs a human to fix it. A PERIODIC limit does not: it
        resets on its own, the job is parked, and the kernel resumes
        it -- so the operator is told what is happening and that no
        action is needed unless they want the job to run sooner.
        """
        provider = str(getattr(dead, "provider", "") or "provider")
        verdict = str(getattr(dead, "verdict", "") or "dead_key")
        detail = str(getattr(dead, "detail", "") or "the credential was rejected")
        # v2.2.154. A dead LINK is claimed from the MODEL registry, not
        # the provider registry: the link is dead, the credential is
        # fine. Claiming it against the provider would suppress a
        # genuine dead-key report later, and vice versa.
        if verdict == "dead_model":
            model = str(getattr(dead, "model", "") or "")
            if not DEAD_MODELS.claim_report(model):
                return
            try:
                self.bus.crutch_counters["provider_dead_model_link"] = (
                    self.bus.crutch_counters.get("provider_dead_model_link", 0) + 1)
            except Exception:  # noqa: BLE001
                log.exception("could not record the dead model link")
            log.error("provider does not serve model %s: %s", model, detail)
            try:
                await self._ping_user(
                    f"{provider} does not serve model {model}",
                    (f"The {provider} provider says it does not serve "
                     f"model {model}: {detail}. The kernel skipped that "
                     "link and carried on with the next model in the "
                     "chain, so no request was forced against it. Fix the "
                     "model chain (the company settings, or the model "
                     "catalog) to use that model again."),
                )
            except Exception:  # noqa: BLE001
                log.exception("could not notify the owner of the dead model link")
            return
        if not DEAD_PROVIDERS.claim_report(provider):
            # Somebody already told the operator about this outage.
            return
        env_var = f"{provider.upper()}_API_KEY"
        try:
            # The two counters are written out longhand, not through a
            # variable: the counter audit in the test suite reads the
            # SOURCE to find out which behaviours are counted, and a
            # computed name is invisible to it.
            if verdict == "periodic":
                self.bus.crutch_counters["provider_periodic_limit"] = (
                    self.bus.crutch_counters.get("provider_periodic_limit", 0) + 1)
            else:
                self.bus.crutch_counters["provider_dead_key"] = (
                    self.bus.crutch_counters.get("provider_dead_key", 0) + 1)
        except Exception:  # noqa: BLE001
            log.exception("could not record the %s outage", verdict)
        log.error("provider key refused: %s", dead)
        try:
            if verdict == "periodic":
                await self._ping_user(
                    f"{provider} API key is out of quota for now",
                    (f"The {provider} account is out of quota: {detail}. "
                     "The kernel stopped calling it instead of retrying, so "
                     "no further money is spent against it. This limit is "
                     "PERIODIC -- the same key works again when the "
                     "provider's window resets, so the job is parked and "
                     "resumes by itself. To make it run sooner, top up "
                     f"({env_var}, or the company settings)."),
                )
            else:
                await self._ping_user(
                    f"{provider} API key is not usable",
                    (f"The {provider} provider refused the request: {detail}. "
                     "The kernel stopped calling it instead of retrying, so no "
                     "further money is spent against it. Fix the credential "
                     f"({env_var}, or the company settings) and the provider "
                     "will be used again."),
                )
        except Exception:  # noqa: BLE001
            # The flag must never break the turn it is reporting on.
            log.exception("could not notify the owner of the dead %s key",
                          provider)


@dataclass
class _ActResult:
    new_messages: list[Message]
    task_complete: bool
    # v2.2.9: did the turn actually accomplish something?
    #
    # The run loop auto-publishes a "could not make progress / auto-fail"
    # response when think_and_act exits with task_complete=False and no
    # new messages. But a turn can end that way AFTER SUCCEEDING: the
    # COO's submit_plan dispatches the workers directly (no new
    # messages) and then force-ends the turn, so the run loop saw
    # "not complete, no messages" and published a false auto-fail to
    # the CEO. The COO had planned the job correctly.
    #
    # This flag is set whenever a tool call in the turn succeeded.
    made_progress: bool = False
    # v2.2.262. WHY THE TURN ENDED, WHEN THE KERNEL ENDED IT.
    #
    # The kernel ends turns on purpose all the time: the script refusal
    # (v2.2.255), the tool cap, the budget guard, the fan-out being
    # complete. None of those is a STUCK turn, and the run loop used to
    # publish the same "could not make progress ... Auto-failing the
    # request" for all of them.
    turn_stop_reason: str = ""
    # v2.2.267. WHAT HAPPENS TO THE REQUEST NOW.
    #
    # The reason says WHY the turn ended; the outcome says what that
    # means for the request -- "the job is parked and resumes by itself"
    # for a provider that is out of quota, "the job ends" for a
    # credential that was refused. Without it, every outcome was told
    # the same way, and the one that was a WINDOW was told it had been
    # auto-failed.
    turn_outcome: str = ""


def _provider_refusal_reason(exc: Exception, verdict: str) -> str:
    """What a provider refusal means, in one sentence.

    v2.2.267. The provider says what happened in its own words; this
    reads the fact off the exception and says it to the customer.

    Live proof -- the LumiGreet job (8d350c8a), 2026-10-29: the
    minimax account ran out of plan quota (HTTP 402) and every turn
    was published as a stuck turn. The job was PARKED, not stuck, and
    the message said nothing about the provider.
    """
    provider = str(getattr(exc, "provider", "") or "the provider")
    status = getattr(exc, "status", None)
    http = ("HTTP %s" % status) if status else "no HTTP status"
    if verdict == "periodic":
        return ("the %s account is out of quota for now (%s); the key "
                "works again when the window resets"
                % (provider, http))
    return ("the %s credential was refused (%s); a retry cannot succeed"
            % (provider, http))


def _unfinished_request_body(role: str, turn_stop_reason: str,
                             turn_outcome: str = "") -> dict[str, Any]:
    """The body of the response that ends a request the turn did not finish.

    v2.2.262. A TURN THE KERNEL ENDED ON PURPOSE IS NOT A STUCK TURN.

    The kernel ends turns on purpose: the script refusal (v2.2.255), the
    tool cap, the budget guard, the fan-out being complete. The run
    loop published the SAME "could not make progress ... Auto-failing
    the request" for all of them, so the customer's screen filled with
    a failure that never happened.

    Live proof -- the customer's own paste, and the LumiGreet job
    (8d350c8a): 81 of those messages in one run, and every one of them
    was a turn the KERNEL had ended, with the reason sitting in
    ``_turn_stop_reason``.

    So the message says what ACTUALLY happened. The request is still
    answered -- the barrier has to complete -- but it is not told the
    model made no progress when the kernel is the one that stopped, and
    it is not told the request was auto-failed when it was not.

    A turn that really did stall -- no reason, no progress, no message
    -- keeps the old words. That is the case the message was written
    for.
    """
    reason = str(turn_stop_reason or "").strip()
    if reason:
        # v2.2.267. The outcome says what happens to the REQUEST now.
        # The old words -- "the next turn picks it up" -- are true for a
        # turn the kernel ended and FALSE for a job whose credential
        # was refused: that job ends.
        outcome = str(turn_outcome or "").strip() or "the next turn picks it up"
        return {
            "text": (
                f"({role} ended the turn: {reason}. The request is not "
                f"finished; {outcome}.)"
            ),
            "verdict": "fail",
            "stuck": False,
            "turn_stopped": True,
            "reason": reason,
            "outcome": outcome,
        }
    return {
        "text": (
            f"({role} could not make progress: think_and_act exited via "
            f"stuck detection with no tool calls completed. Auto-failing "
            f"the request.)"
        ),
        "verdict": "fail",
        "stuck": True,
    }


# ---- helpers ----

# v2.2.161. DOES THIS RESULT COUNT AS THE MODEL BEING STUCK?
#
# The stuck-on-errors guard breaks a turn after four results in a row
# that say "error", because four failures in a row mean the model is
# not reading them and will not stop on its own.
#
# A REFUSAL IS NOT THAT. The kernel refuses things and the refusal
# carries an INSTRUCTION -- "your deliverable is a SET of 6 files and
# it is not finished: write THIS file" -- and the worker that reads it
# is doing the next thing, which is progress.
#
# Live proof: the Neuragreet web app (task f5c61893, 2026-10-27). The
# Engineer wrote five of the six declared files, tried to refine one of
# them, and was refused with the note naming the file still owed. The
# refusal counted as an error, so the guard broke the turn after four
# of them -- on the turn the worker was being REDIRECTED. Twenty-four
# turns then ended "could not make progress: think_and_act exited via
# stuck detection with no tool calls completed", the piece failed, and
# the job parked with five of six files on disk and no way to finish.
#
# So a refusal does not count against the model. A worker that refuses
# the same thing over and over is caught by the OTHER guard -- the same
# tool with the same arguments -- which is the one about looping.
def _counts_as_stuck_error(out: Any) -> bool:
    """True when a tool result counts toward the stuck-on-errors guard."""
    if not isinstance(out, dict) or not out.get("error"):
        return False
    if out.get("refused"):
        # The kernel's own marker for "this was refused, and the refusal
        # says what to do instead". Every refusal carries it.
        return False
    return True

# v2.2.52: the provider says when it CUT the response off.
# OpenAI (and MiniMax) say "length"; Anthropic says "max_tokens";
# Google's says "max_output_tokens". A truncated response is NOT a
# finished turn.
_TRUNCATED_FINISH_REASONS = frozenset({
    "length", "max_tokens", "max_output_tokens", "output_truncated",
    # v2.2.319: the provider's stream ended before the answer did.
    "incomplete",
})

# v2.2.319. THE TOOLS A CUT-OFF RESPONSE MAY NOT RUN.
#
# v2.2.156 says "a call is not half a call": when the provider cut the
# answer off but it still carried a usable call, the kernel executes the
# call and asks for the rest afterwards. That is right for a READ -- a
# half-read file is still the whole file.
#
# It is WRONG for a WRITE. The arguments of a cut-off call are exactly
# what the cut damaged: the provider closed the JSON, so the content
# arrives as a valid string that stops in the middle of a line. The
# kernel writes it, the file is on disk, the package check sees it, and
# the customer receives a file that does not compile.
#
# Live proof, 2026-11-22, on the customer's own LumiGreet job
# (44c4247c): ``tests/e2e/flows.spec.ts`` was written with 35 648 bytes
# that stop at "const pwned = await page.evaluate(() => (window as
# unknown as Record<string," -- and ``frontend/src/App.tsx`` stops at
# "value={token". The project's own typecheck reports 6 errors in one and
# 1 in the other.
#
# So a cut-off response may not WRITE. It is refused, and the refusal
# names the one thing to do instead.
_CUT_OFF_WRITE_TOOLS = frozenset({"write_file"})

# How many times one turn may be cut off before the kernel stops
# trying to continue it. Continuing is right ONCE; a model that is
# being cut off every single time will not stop being cut off, and a
# turn that loops forever is worse than a turn that ends with a reason.
MAX_TURN_TRUNCATIONS = 3

# What the agent tells the worker when the provider cut the answer off.
#
# v2.2.156. It is ONE sentence for ONE meaning -- "the answer was cut
# off" -- and it is sent in two places: after a cut-off answer that
# carried NO usable call (nothing happened, so the worker must pick up
# where it stopped), and after a cut-off answer whose call WAS executed
# (the call happened, so the worker must continue with whatever the cut
# left undone). The second one is sent AFTER the tool result, because a
# tool result answers a tool call.
_CUT_OFF_CONTINUATION = (
    "Your previous response was CUT OFF by {cause}. It is incomplete: what "
    "you sent stops in the middle. If the cut damaged a file, that file was "
    "NOT written -- write it again so that it arrives whole. Otherwise "
    "continue exactly where you stopped.")


def _is_truncated(finish_reason: str) -> bool:
    """True when the provider cut the response off mid-way."""
    return str(finish_reason or "").strip().lower() in _TRUNCATED_FINISH_REASONS


def _cut_off_cause(finish_reason: str) -> str:
    """WHY the answer was cut off -- said honestly, because the two causes
    need different words.

    v2.2.319. The provider usually says "length": the model ran into the
    output cap. But a stream that ends WITHOUT a finish reason was cut off
    by something else -- the connection died, the gateway closed the body
    -- and telling the worker "you hit the output limit" when it did not
    is a lie that sends it to make the file shorter for no reason.
    """
    reason = str(finish_reason or "").strip().lower()
    if reason == "incomplete":
        return ("the provider's connection ended before the answer did "
                "(the answer is incomplete)")
    return "the output token limit"


def _cut_off_write_refusal(tc: Any, cause: str) -> dict[str, Any]:
    """The refusal for a write the provider cut off.

    v2.2.319. A refusal that names a DIFFERENT action is a loop being
    bought (v2.2.142), so this one names the ONE thing to do: write the
    file again, and write it so it arrives whole.

    The file was NOT written, and the worker is told so plainly: the
    bytes it sent stop in the middle of a line, and a file that stops in
    the middle of a line is a broken deliverable.
    """
    path = str((getattr(tc, "arguments", None) or {}).get("path") or "")
    note = (
        f"Your last response was CUT OFF by {cause}, so the file you were "
        f"writing never arrived whole and it was NOT written. What you sent "
        f"stops in the middle of a line, and a file that stops in the middle "
        f"of a line is a broken deliverable -- the reviewer only ever sees "
        f"the bytes on disk. Write it again, and write it so that it "
        f"arrives WHOLE: if the file is longer than one message can carry, "
        f"write it in parts -- the first part with "
        f"write_file(path=\"{path}\", content=...) and every part after it "
        f"with write_file(path=\"{path}\", content=..., append=true)."
    )
    return {
        "error": note,
        "path": path,
        "refused": "cut_off_by_the_provider",
        "note": note,
        "message": note,
    }


def _parse_action(text: str) -> dict[str, Any]:
    """Try to parse the model's text as a JSON action; fall back to
    a generic "respond" action with the raw text as the message."""
    s = (text or "").strip()
    # try to find a JSON block
    if s.startswith("```"):
        # strip code fence
        s = s.strip("`")
        if s.startswith("json"):
            s = s[4:]
        s = s.strip()
    try:
        obj = json.loads(s)
        if isinstance(obj, dict) and "action" in obj:
            return obj
    except Exception:
        pass
    # heuristic: look for "action": "..." anywhere
    for marker in ('"action": "ping_user"', '"action":"ping_user"',
                   '"action": "tool"', '"action":"tool"',
                   '"action": "respond"', '"action":"respond"'):
        if marker in s:
            try:
                # extract the JSON object
                start = s.find("{")
                end = s.rfind("}")
                if start >= 0 and end > start:
                    return json.loads(s[start:end+1])
            except Exception:
                pass
    return {"action": "respond", "message": s}


# v2.2.305. THE VERDICT IN A PROSE ANSWER.
#
# A role that was asked for a verdict and answered in PROSE has still
# answered -- the verdict is in the text. The kernel needs it in a
# FIELD, because the barrier's red-check and the phase ladder both
# read ``body["verdict"]``.
#
# The kernel does NOT GUESS. It reads an EXPLICIT verdict statement
# and nothing else: the word "verdict" (or "rating") followed by one
# of the three words the Sales card defines. A sentence that merely
# mentions "red" -- "this is not a red-flag deal" -- is not a verdict
# and is not read as one. When there is no explicit statement, the
# kernel says nothing and the text carries the answer on its own.
_VERDICT_PATTERN = re.compile(
    r"\b(?:verdict|rating)\b[\s:\-\u2013\u2014=]*(?:is|of)?[\s\"'`*_]*"
    r"(green|yellow|red)\b",
    re.IGNORECASE,
)


def _verdict_from_prose(text: str) -> str:
    """Read an EXPLICIT verdict out of a prose answer.

    Returns "green", "yellow", "red", or "" when the prose carries no
    explicit verdict statement. The FIRST explicit statement wins: a
    later restatement cannot overturn the answer the role gave first.
    """
    m = _VERDICT_PATTERN.search(str(text or ""))
    return m.group(1).lower() if m else ""


def _vision_message(event: Message) -> dict[str, Any] | None:
    """A message that SHOWS the reviewer the deliverable's images.

    v2.2.92. An image is not text. The reviewer used to be handed the
    PATH of a poster and asked to judge it -- it could check that the
    file existed, and nothing more. The bytes are read here, at prompt
    time, and sent as the image parts the model API accepts, so the
    reviewing model looks at the deliverable the way the customer will.

    The MiniMax M3 model reads these parts: verified against the live
    API with a solid red PNG, which it named correctly.

    Returns None when there is nothing to show -- the message text stays
    a string then, exactly as before.
    """
    import base64
    body = getattr(event, "body", None)
    if not isinstance(body, dict):
        return None
    images = body.get("deliverable_images")
    if not isinstance(images, list) or not images:
        return None
    parts: list[dict[str, Any]] = [{
        "type": "text",
        "text": ("The deliverable includes the image file(s) attached "
                 "below. LOOK at them: judge what you can SEE, not what "
                 "the file name suggests."),
    }]
    shown = 0
    for img in images:
        if shown >= 3:
            break
        if not isinstance(img, dict):
            continue
        path = str(img.get("abs_path") or "")
        mime = str(img.get("mime") or "image/png")
        if not path:
            continue
        try:
            data = Path(path).read_bytes()
        except Exception:  # noqa: BLE001
            continue
        if not data or len(data) > 5 * 1024 * 1024:
            continue
        parts.append({
            "type": "image_url",
            "image_url": {"url": "data:%s;base64,%s" % (
                mime, base64.b64encode(data).decode("ascii"))},
        })
        shown += 1
    if shown == 0:
        return None
    return {"role": "user", "content": parts}


def _without_the_spec(event: Any, assignment: str,
                      piece_spec: dict[str, Any] | None = None) -> Any:
    """The event body WITHOUT the spec, when the assignment was rendered.

    v2.2.367. THE ASSIGNMENT IS PAID FOR ONCE.

    A piece's dispatch event carries the spec, and the spec is also
    rendered as prose (the ONE reader, ``_render_spec``), so the worker
    would read it twice: once as a JSON line, once as prose. The prose
    carries the contract -- which file this piece owns, and that the
    other files of the set are not to be read -- and the JSON line does
    not, so the JSON copy is the one that goes.

    ONLY THE PIECE'S OWN SPEC GOES. An event that carries some OTHER
    spec -- the job's spec, say -- keeps it: the prose block is this
    piece's assignment, and it is not a substitute for the job's brief.

    When the prose could NOT be rendered -- no piece, no spec, nothing to
    say -- the event keeps its spec: the worker must not be left with
    nothing.
    """
    body = getattr(event, "body", None)
    if not assignment or not _carries_the_spec(body):
        return body
    if not isinstance(body, dict):
        return body
    spec = body.get("spec")
    if piece_spec:
        same = (spec == piece_spec)
        if not same:
            # A TRIMMED copy of the piece's own spec is still the piece's
            # own spec: the prose is a superset of it, so the JSON copy
            # still goes.
            a = str((spec or {}).get("output_path") or "")
            b = str((piece_spec or {}).get("output_path") or "")
            if not (a and b and a == b):
                # The event carries a spec that is NOT this piece's spec.
                return body
    trimmed = {k: v for k, v in body.items() if k != "spec"}
    # The key STAYS, and says where the spec went. A worker that finds no
    # spec in the event it was woken by goes looking for one -- on disk,
    # in the job store -- and that hunt is what burned the live job's
    # turns. So the event says where the assignment is.
    trimmed["spec"] = ("the whole of it is in the next message, as prose")
    return trimmed


def _carries_the_spec(body: Any) -> bool:
    """True when this event body carries the piece's own spec.

    v2.2.228. When it does, the assignment is already in the message and
    must not be paid for twice.
    """
    if not isinstance(body, dict):
        return False
    spec = body.get("spec")
    return isinstance(spec, dict) and bool(spec)


#: How much of the job's brief goes into the worker's context.
#:
#: v2.2.240. The brief is the requirement, so it is not cut short: a
#: requirement the worker cannot read is a requirement the worker cannot
#: build. The ceiling is here so a pathological brief cannot fill the
#: context, and it is far above a real brief.
_JOB_BRIEF_CHARS = 24000


def _render_spec(spec: dict[str, Any]) -> str:
    """The piece's spec, as prose the model can use.

    v2.2.228. The fields the crew reads first come first, and the
    fields the kernel reads (the paths, the revision marker) come last.
    The words are the spec's own words -- nothing is added and nothing
    is taken away.

    v2.2.366. A PIECE OWNS ONE FILE, AND THE BRIEF SAYS SO.

    The words of the spec are still the spec's own -- but the KERNEL knows
    two things the spec does not say, and the worker acts on what it is
    told:

      * WHICH file this piece owes. The spec carries it as ``output_path``,
        and it is the one thing every other instruction depends on.
      * that the files listed as ``inputs`` are the OTHER PIECES' work.
        They are written at the same time, by other workers, so they may
        not be on disk yet -- and a read of one finds nothing.

    Live proof -- the operator's own job (cc334418), measured on the
    deployed build, 2026-11-30. The COO's plan was GOOD: seven pieces, one
    per file the job owes, each with its own assignment, its own
    requirements and its own output path. The workers then went looking for
    the OTHER files of the set instead of writing their own:

        read_file   35 calls -- five of them for the piece's OWN file
        write_file   5 calls -- none of them after the first look budget
        files        3 of the 6 the job owes
        pieces       2 of 7 FAILED; the CEO escalated to the owner twice

    Every one of those reads was a dead end: the other files of the set ARE
    the other pieces, so they are the work -- not on disk yet. The look
    budget went on dead ends, the worker was refused every read from then
    on, and the piece never reached ``write_file``.

    So the brief now says what the piece OWNS, first, and says that the
    other files of the set are not there to be read. The model's own words
    are not touched: the assignment, the requirements, the risks and the
    output path are all still there, exactly as they were.
    """
    order = ("assignment", "brief", "shared_brief", "requirements",
             "risks", "inputs", "output_path", "qc_feedback", "revision_of")
    seen: set[str] = set()
    blocks: list[str] = []
    # v2.2.366. THE FILE THIS PIECE OWES, FIRST.
    own_file = str(spec.get("output_path") or "").strip()
    if own_file:
        blocks.append(
            "## YOUR FILE\n"
            f"Your piece is ONE file: {own_file}\n"
            "Write that file. It is the only file you owe, and nothing this "
            "job delivers counts until it is on disk."
        )
    for key in order:
        seen.add(key)
        value = spec.get(key)
        if value in (None, "", [], {}):
            continue
        if key == "inputs" and isinstance(value, (list, tuple)):
            # v2.2.366. THE OTHER FILES OF THE SET ARE NOT ON DISK YET.
            #
            # The plan names them as the files this piece depends on, and a
            # worker that reads one before the other piece has written it
            # finds NOTHING -- and a dead end spends the look budget that
            # was meant for the project. So the brief says what they are.
            blocks.append(
                "## inputs (the OTHER pieces' files)\n"
                "The files below are OTHER pieces of this job. They are being "
                "written at the same time as you, by other workers, so they "
                "may NOT be on disk yet -- and a read of one finds nothing "
                "and spends your turn. Build your file from the requirements "
                "above. Do not read them.\n"
                + "\n".join(f"- {v}" for v in value)
            )
            continue
        if isinstance(value, (list, tuple)):
            value = "\n".join(f"- {v}" for v in value)
        elif isinstance(value, dict):
            # v2.2.367. A DICT IS RENDERED AS ITS OWN KEY AND VALUE.
            #
            # The COO writes ``requirements`` as a dict (a mapping of the
            # file to the requirement, with the requirement itself under a
            # key of its own), and ``str(dict)`` renders it as a Python
            # repr with quotes and braces -- which is not a requirement a
            # model can act on. So each pair is rendered on its own line.
            value = "\n".join(
                "%s: %s" % (k, "" if v is None else v) for k, v in value.items())
        elif not isinstance(value, str):
            value = str(value)
        blocks.append(f"## {key}\n{value}")
    for key in sorted(spec):
        if key in seen:
            continue
        value = spec.get(key)
        if value in (None, "", [], {}) or isinstance(value, (dict, list, tuple)):
            continue
        blocks.append(f"## {key}\n{value}")
    return "\n\n".join(blocks)


def _carries_the_deliverable(body: Any) -> bool:
    """True when this event body carries the deliverable itself.

    v2.2.150. The general window (24,000 chars) is for an ASSIGNMENT.
    An event that carries the deliverable is the reviewer's INPUT, and
    a deliverable that arrives cut is a deliverable the model cannot
    judge -- it may read a fragment as if it were the whole file and
    rule "there is no such rule in the stylesheet" about a rule that is
    there.
    """
    if not isinstance(body, dict):
        return False
    for key in ("deliverable_manifest", "deliverable_content",
                "deliverable_files_content", "deliverable_previous_content",
                "deliverable_images"):
        if body.get(key):
            return True
    return False


def event_window(body: Any) -> int:
    """The window an event body is rendered into.

    v2.2.150. The general window is for an ASSIGNMENT. An event that
    carries the deliverable is the reviewer's INPUT, so it gets the
    reviewer's window.

    This is the ONE answer to "how much of this body survives", and
    the kernel's attachment is sized against it (see
    ``tools._attach_deliverable_content``).
    """
    if _carries_the_deliverable(body):
        return MAX_REVIEW_EVENT_CHARS
    return MAX_EVENT_CHARS


def _format_event(event: Message, body: Any = None) -> str:
    # v2.2.13: do not truncate the assignment.
    #
    # The cap was 4000 chars. A worker's dispatch body carries the
    # title, the spec (brief + requirements + shared_brief) and the
    # subtask id -- easily more than 4000 chars. The tail was cut, and
    # because ``subtask_id`` was the LAST key in the body dict, it was
    # exactly what got cut. The worker then reported "No subtask_id was
    # included in the request payload", called update_task on the PARENT
    # task instead of its subtask, and the task was delivered without
    # QC ever ruling on it.
    #
    # v2.2.150: and the window is the REVIEWER's window when the body
    # carries the deliverable. The drip-arcade review was 25,924 chars
    # and this cut it at 24,000 -- 1,924 chars off the end of
    # styles.css, in the middle of the ``.overlay`` rule, which is
    # exactly where the reviewer said its copy stopped. The reviewer's
    # window is sized for a deliverable; the assignment's window is
    # sized for an assignment.
    #
    # v2.2.343: ``body`` may be a TRIMMED copy of the event's body --
    # the reviewer whose window is too small gets the file cut, and the
    # cut is marked as a cut. The rendering is otherwise identical.
    payload = event.body if body is None else body
    raw = json.dumps(payload)
    cap = event_window(payload)
    if len(raw) > cap:
        raw = (raw[:cap]
               + f" ... [truncated {len(raw) - cap} chars]")
    return f"[{event.from_role} → {event.to_role}] {event.kind.value}: {raw}"


def _safe(o: Any) -> Any:
    try:
        json.dumps(o)
        return o
    except Exception:
        return str(o)


def _credits_for(usage: Usage) -> float:
    return round((usage.input_tokens * 0.000003 + usage.output_tokens * 0.000015), 6)


def _company_from_agent(agent: Agent) -> dict[str, Any]:
    """Pull the current company context from the env-var-loaded config
    (set by the company container's boot). Falls back to empty."""
    # The control plane writes <company root>/company.json at company
    # container boot. The agent just reads it -- from the folder that
    # actually holds this company's files, which is the ONE answer the
    # resolver gives. The old hard-coded root pointed at a folder that
    # holds nothing, so EVERY agent ran with an EMPTY company context:
    # no company name, no personas, and NO GUARDRAILS.
    p = job_paths.resolve_company_root(agent.config.company_id) / "company.json"
    if p.exists():
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {}


def make_mock_company(name: str = "Mock Co", tagline: str = "A test company") -> dict[str, Any]:
    return {
        "name": name,
        "tagline": tagline,
        "personas": [{"name": "Skeptical SMB owner", "description": "Watches every dollar"}],
        "guardrails": ["no competitor logos", "no AI watermarks"],
        "capabilities": {
            "reasoning": ["MockModel-v1"],
        },
    }
