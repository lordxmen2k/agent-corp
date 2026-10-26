"""The agent loop and the Agent dataclass.

This is the heart of the kernel. Every agent in every company runs
the same `run()` loop, configured by AgentConfig.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import time
import traceback
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .bus import MessageBus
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
    is_connection_failure,
)
from .prompts import build_system_prompt
from .state import StateStore
from .task_store import TaskStore
from .task import TaskState
from .tools import (
    BUILTIN_TOOLS, Tool, ToolContext, capability_tools_for,
    declared_output_path, piece_output_path, to_openai_tool_schema,
)
from . import tools as tools_mod
from . import task_flow
# The ONE resolver for "where does this company live". The kernel used
# to keep a second, hard-coded copy of the data root in this file, and
# in the deployed product it pointed at a folder that holds nothing --
# so every agent ran with an EMPTY company context. Same alias as
# tools.py, so there is one name for the one resolver.
from . import paths as job_paths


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

# v2.2.133: how many times, in ONE turn, the kernel may tell a worker
# that its piece is not done because the model answered with prose.
#
# The correction is the same kind of thing as the inline-read guidance
# above: one clear sentence, said once or twice, and then the kernel
# stops saying it. A correction the model ignores twice is not
# information; it is a loop.
_PIECE_CORRECTION_MAX = 2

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
_REVISION_HANDOFF_REFUSAL_MAX = 3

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


def _history_chars(history: list[dict[str, Any]]) -> int:
    """Rough size of a history list, in characters."""
    total = 0
    for h in history or []:
        try:
            total += len(json.dumps(h, ensure_ascii=False, default=str))
        except Exception:  # noqa: BLE001
            total += 500
    return total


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
    if not history:
        return history
    limit = max_history_chars() if max_chars is None else max_chars
    if _history_chars(history) <= limit:
        return history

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
    groups = _history_groups(history)

    keep_from: int | None = None
    for gi, (start, group) in enumerate(groups):
        suffix = [m for _, g in groups[gi:] for m in g]
        if suffix and str(suffix[0].get("role") or "") == "tool":
            # An orphaned tool result: skip past it.
            continue
        if _history_chars(suffix) <= limit:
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
        keep_from = groups[-1][0] if groups else len(history)

    dropped = history[:keep_from]
    kept = history[keep_from:]
    if not dropped:
        return kept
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
    return [marker] + kept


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
    max_tool_calls_per_turn: int = 30  # hard cap on tool calls per turn.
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

    # ---- public ----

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
                    stuck_resp = Message.new(
                        from_role=self.config.role,
                        to_role=event.from_role,
                        kind=MessageKind.RESPONSE,
                        body={
                            "text": (
                                f"({self.config.role} could not make progress: "
                                f"think_and_act exited via stuck detection with no "
                                f"tool calls completed. Auto-failing the request.)"
                            ),
                            "verdict": "fail",
                            "stuck": True,
                        },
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
                log.warning("deadline watchdog: declining %s — %s", cur.id, reason)
                cur.transition(TaskState.DECLINED, by="deadline-watchdog", note=reason)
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
            tools_schema = [to_openai_tool_schema(t) for t in self._available_tools()]

            # Per-call timeout + retry on 429/5xx
            resp: ModelResponse | None = None
            last_err: Exception | None = None
            budget_exhausted = False
            # v2.2.131: keep the live context under the ceiling before
            # the call. The context grows inside a turn as the model
            # works, and every call re-sends all of it.
            self._compact_context(ctx)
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
                _call_started = time.monotonic()
                try:
                    resp = await asyncio.wait_for(
                        self.model_client.call(
                            model=self.config.preferred_model,
                            messages=ctx,
                            tools=tools_schema if tools_schema else None,
                            thinking_mode=self.config.thinking_mode_override,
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
                    last_err = e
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
                        else:
                            # v2.2.144: a job that cannot even ASK the
                            # provider is DEAD, and a dead job ends.
                            self._fail_task_for_dead_provider(e)
                        return _ActResult(new_messages=[], task_complete=False)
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
                    # Non-transient: surface to user
                    self._set_state("waiting", f"model call failed: {e}")
                    await self._ping_user(f"model call failed for {self.config.role}", str(e)[:200])
                    return _ActResult(new_messages=[], task_complete=False)
            if resp is None:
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
                    return _ActResult(new_messages=[], task_complete=False)
                # All retries exhausted
                self._set_state("waiting", f"model call failed after {max_retries} attempts: {last_err}")
                await self._ping_user(f"model call failed for {self.config.role} after retries", str(last_err)[:200] if last_err else "")
                return _ActResult(new_messages=[], task_complete=False)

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
                    "%s: the model response was cut off by the output "
                    "limit (truncation %d)", self.config.role, self._truncations,
                )
                if self._truncations > MAX_TURN_TRUNCATIONS:
                    # The model keeps getting cut off. End the turn with
                    # a reason instead of looping, and let the QC judge
                    # what is on disk.
                    self._turn_stopped = True
                    self._turn_stop_reason = (
                        f"the model response was cut off by the output limit "
                        f"{self._truncations} times")
                    self._set_state("waiting", self._turn_stop_reason)
                    break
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
                        "content": _CUT_OFF_CONTINUATION,
                    })
                    self._set_state("talking",
                                    "response cut off by the output limit")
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
                    out = await self._execute_tool(tc, event)
                    # v2.2.9: a successful tool call means the turn made
                    # progress, even if the turn is force-ended afterwards
                    # (submit_plan ends the turn without new messages).
                    if not (isinstance(out, dict) and out.get("error")):
                        made_progress = True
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
                    if tc.name == "submit_plan" and isinstance(out, dict) and out.get("submitted"):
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
                    if (tc.name == "submit_plan"
                            and isinstance(out, dict)
                            and out.get("error")):
                        self._submit_plan_failed = True
                        try:
                            self.bus.crutch_counters["submit_plan_failed"] = (
                                self.bus.crutch_counters.get("submit_plan_failed", 0) + 1)
                        except Exception:  # noqa: BLE001
                            pass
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
                    if isinstance(out, dict) and out.get("error"):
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
                        "content": _CUT_OFF_CONTINUATION,
                    })
                    self._set_state("talking",
                                    "response cut off by the output limit")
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
            if (self.config.role in self._DELIVERABLE_ROLES
                    and self.current_subtask_id
                    and self._piece_correction < _PIECE_CORRECTION_MAX):
                try:
                    _piece = await self._piece_owes_work()
                except Exception:  # noqa: BLE001
                    _piece = None
                if _piece is not None:
                    if await self._correct_unfinished_piece(ctx, _piece):
                        continue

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
        cap_reached = gate_ready and takeovers_used >= max_job_takeovers()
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
            spec_dict = (t.spec if t and isinstance(t.spec, dict) else {"brief": str(t.spec or "")})
            brief = spec_dict.get("brief", t.title if t else "")
            output_path = spec_dict.get("output_path")
            assigned = spec_dict.get("assigned_to") or role
            log.warning(
                "force-progress: %s on task %s iterated %d times with no real "
                "work — taking over on the agent's behalf",
                role, self.current_task_id[:8], iters_on_this_task,
            ) if not plan_failed else log.warning(
                "force-progress: %s on task %s -- the PLAN DID NOT GO THROUGH "
                "(submit_plan failed), so the kernel is planning the job "
                "itself; taking over on the agent's behalf",
                role, self.current_task_id[:8],
            )
            self.bus.crutch_counters["force_progress_takeover"] = \
                self.bus.crutch_counters.get("force_progress_takeover", 0) + 1
            # v2.2.136. The JOB pays for this rescue. The counter is on
            # the task, so the next turn -- and the next process -- reads
            # the same number and the gate stops taking over when the
            # budget is spent.
            try:
                self.tasks.record_job_takeover(self.current_task_id)
            except Exception:  # noqa: BLE001
                log.exception("could not record the takeover of task %s",
                              str(self.current_task_id or "")[:8])
            if plan_failed and role in ("CEO", "COO"):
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
                out = await self._execute_tool(
                    ToolCall(name="submit_plan",
                             arguments={"task_id": self.current_task_id,
                                        "subtasks": default_plan}),
                    event,
                )
                task_complete = True
                self._set_state(
                    "waiting",
                    "force-progress: the plan did not go through, so the "
                    "kernel submitted the default plan",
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
                fallback_path = (output_path or piece_path or declared
                                 or f"jobs/{self.current_task_id}/deliverable.md")
                if await self._deliverable_already_on_disk(fallback_path):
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
                    fallback_content = self._build_fallback_deliverable(role, brief, output_path)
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

        return _ActResult(
            new_messages=new_messages,
            task_complete=task_complete,
            made_progress=made_progress,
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
        """
        if piece is None:
            return 0
        notes = getattr(piece, "notes", None)
        if not isinstance(notes, list):
            return 0
        return sum(1 for n in notes
                   if isinstance(n, dict)
                   and n.get("kind") == "revision_handoff_refused")

    async def _fail_unchanged_revision(self, piece: Any, reason: str) -> bool:
        """Fail a revision piece the worker refuses to redo.

        v2.2.173. The refusal is right; refusing for ever is not. When
        the cap is reached the piece fails, so the COO re-plans it, and
        the job can move on. A failure is a plan somebody can see.
        """
        from .message import Message, MessageKind
        from .task import SubtaskState

        if piece is None:
            return False
        try:
            piece.transition(SubtaskState.FAILED, by="harness", note=reason)
            self.tasks.save_subtask(piece)
        except Exception:  # noqa: BLE001
            log.exception("could not fail the unchanged revision piece %s",
                          str(getattr(piece, "id", ""))[:8])
            return False
        try:
            self.bus.crutch_counters["revision_handoff_refusal_capped"] = (
                self.bus.crutch_counters.get(
                    "revision_handoff_refusal_capped", 0) + 1)
        except Exception:  # noqa: BLE001
            pass
        log.warning(
            "hand-off on disk REFUSED and CAPPED for %s: %s -- failing the "
            "piece so the COO can re-plan it",
            self.current_task_id[:8], reason,
        )
        try:
            await self.bus.publish(Message.new(
                from_role="HARNESS",
                to_role="COO",
                kind=MessageKind.REQUEST,
                body={
                    "text": (
                        f"PIECE FAILED -- a new plan is needed for task "
                        f"{self.current_task_id}. The piece "
                        f"\"{getattr(piece, 'title', '')}\" was a revision "
                        f"of work the QC rejected, and the worker never "
                        f"redid it: {reason}. Re-plan it (a fresh piece, or "
                        f"a role that can serve it)."),
                    "task_id": self.current_task_id,
                    "subtask_id": str(getattr(piece, "id", "")),
                    "failed_piece": True,
                },
                task_id=self.current_task_id,
                company_id=self.config.company_id,
            ))
        except Exception:  # noqa: BLE001
            log.exception("could not tell the COO that the piece failed")
        return True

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
        """
        spec = getattr(sub, "spec", None)
        spec = spec if isinstance(spec, dict) else {}
        revision_of = str(spec.get("revision_of") or "")
        if not revision_of:
            return ""
        try:
            old = self.tasks.get_subtask(revision_of)
        except Exception:  # noqa: BLE001
            return ""
        if old is None:
            return ""
        rejected = str(getattr(old, "qc_content_hash", "") or "")
        if not rejected:
            # The QC never recorded a hash for the piece this revises,
            # so there is nothing to compare against. Do NOT guess.
            return ""
        try:
            from .tools import (_deliverable_fingerprint,
                                effective_deliverable_spec)
            company_id = self.config.company_id or ""
            # The EFFECTIVE spec of the piece that was JUDGED: the same
            # resolution the bus's own fingerprint uses, so the two
            # sides cannot disagree about what the set contains.
            effective = effective_deliverable_spec(
                company_id, self.current_task_id or "",
                getattr(old, "spec", None) or {}, self.tasks)
            current = _deliverable_fingerprint(
                company_id, self.current_task_id or "",
                str(path or ""), effective)
        except Exception:  # noqa: BLE001
            log.exception("could not fingerprint the deliverable of %s",
                          self.current_task_id[:8])
            return ""
        if not current or current != rejected:
            # The content changed (or cannot be read): the worker wrote
            # a new version.
            return ""
        return rejected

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
                # There IS a file. If it is the version the QC rejected,
                # the hand-over gate owns it (and refuses it). If it is
                # new, the hand-over owns it too. Either way this is not
                # the "the worker did nothing" case.
                return None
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

    def _compact_context(self, ctx: list[dict[str, Any]]) -> None:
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
        limit = max_history_chars()
        if _history_chars(ctx) <= limit:
            return
        compacted = _compact_history(ctx, limit)
        ctx[:] = compacted
        # The HISTORY is the agent's memory and is compacted at the turn
        # boundary (in ``_build_context``). It is NOT rewritten here:
        # the context also carries the bus replay and the wake-up
        # event, which are not history and must not become history.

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
        if unchanged:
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
            refusals = self._revision_refusal_count(sub)
            if refusals >= _REVISION_HANDOFF_REFUSAL_MAX:
                # The piece has had its chances. Fail it so the job can
                # move on: a failed piece is a piece the COO re-plans.
                reason = (
                    f"the worker did not redo the work the QC asked for "
                    f"after {refusals} refusals (the file on disk is still "
                    f"the version the QC rejected)"
                )
                await self._fail_unchanged_revision(sub, reason)
                return False
            try:
                notes = getattr(sub, "notes", None)
                if not isinstance(notes, list):
                    notes = []
                    sub.notes = notes
                notes.append({
                    "kind": "revision_handoff_refused",
                    "at": time.time(),
                    "by": self.config.role,
                    "attempt": refusals + 1,
                    "content_hash": unchanged,
                })
                self.tasks.save_subtask(sub)
            except Exception:  # noqa: BLE001
                log.exception(
                    "could not record the refused hand-over of piece %s",
                    str(getattr(sub, "id", "") or "")[:8])
            # ONE thing to do: redo the work the QC asked for. The
            # note is the SAME one the bus's unchanged-revision
            # detector gives (one builder, so the worker cannot be
            # told two different things about the same file).
            await self._publish_to_self(
                "This is a REVISION. The file at that path is still the "
                "version the QC REJECTED -- it has not changed since the "
                "QC ruled on it. Redo the work: address every point in "
                "the QC's feedback, write the file again, and only then "
                "send it to the QC. Do not hand over the file that is "
                "already there; it is the one that was rejected."
            )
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
            log.warning(
                "force-progress: the code deliverable for %s does not hang "
                "together -- telling the worker instead of handing it over",
                self.current_task_id[:8],
            )
            await self._publish_to_self(
                "Your deliverable is written, but it does not hang "
                "together. Fix this and write the file again: "
                f"{problems}. Every class the page uses must have a rule in "
                "the stylesheet, every selector the script queries must "
                "exist in the page, and the page must load only files that "
                "are part of the deliverable.")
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
            sys = f"{sys}\n\n# YOUR CURRENT TASK STATE\n{state_line}"
        # v2.2.4: CFO: inject the meter snapshot so it never has to call
        # read_file("meter.json"). The CFO's whole job is one quote; the
        # live bug was the CFO burning its entire 12-call tool budget
        # re-reading the same file 423 times and never sending the quote,
        # which timed out the CEO's barrier and abandoned the job.
        if self.config.role == "CFO":
            snap = self._meter_snapshot()
            if snap:
                sys = f"{sys}\n\n# METER SNAPSHOT\n{snap}"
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
        msgs.append({"role": "user", "content": _format_event(event)})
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
            task.transition(TaskState.PARKED, by="kernel", note=reason)
            # The marker rides on the JOB, so a company that restarts
            # mid-outage still knows which provider to wait for.
            task.parked_provider = provider
            task.parked_reason = reason
            task.parked_at = time.time()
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
        """
        task = None
        try:
            if self.current_task_id:
                task = self.tasks.get(self.current_task_id)
        except Exception:  # noqa: BLE001
            task = None
        return set_nudges.was_capped(task, piece_id)

    def _fail_piece_with_an_incomplete_set(self, capped: list[str]) -> None:
        """Stop asking for files the worker cannot produce, and say so.

        v2.2.146. The worker has been asked for each of these files
        ``_SET_NUDGE_MAX`` times and has not produced them. Asking
        again is the loop; the kernel stops, counts it, and fails the
        PIECE so the job can move on -- a failed piece is a piece the
        COO re-plans, and a job with a failed piece can still finish.

        The job is not failed: the rest of the set may be fine, and the
        human gets the truth about what is missing.
        """
        reason = (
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


# ---- helpers ----

# v2.2.52: the provider says when it CUT the response off.
# OpenAI (and MiniMax) say "length"; Anthropic says "max_tokens";
# Google's says "max_output_tokens". A truncated response is NOT a
# finished turn.
_TRUNCATED_FINISH_REASONS = frozenset({
    "length", "max_tokens", "max_output_tokens", "output_truncated",
})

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
    "Your previous response was CUT OFF by the output "
    "token limit. It is incomplete. Continue exactly "
    "where you stopped. If you were writing a file, "
    "the file on disk is truncated -- finish it and "
    "write the whole thing.")


def _is_truncated(finish_reason: str) -> bool:
    """True when the provider cut the response off mid-way."""
    return str(finish_reason or "").strip().lower() in _TRUNCATED_FINISH_REASONS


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


def _format_event(event: Message) -> str:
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
    body = json.dumps(event.body)
    cap = event_window(event.body)
    if len(body) > cap:
        body = (body[:cap]
                + f" ... [truncated {len(body) - cap} chars]")
    return f"[{event.from_role} → {event.to_role}] {event.kind.value}: {body}"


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
