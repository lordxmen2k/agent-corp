"""Task phase driver (v2.2.11).

The kernel documents a full lifecycle in ``TaskState``:

    submitted -> quoting -> quoted -> sales_review -> coo_assigned
              -> in_progress -> qc_review -> customer_sim
              -> ceo_review -> delivered

but until now nothing ever moved a task along it. Every job stayed in
``submitted`` for its whole life, which caused two real failures:

1. The dashboard showed every in-flight job as "submitted" instead of
   the phase it was actually in.

2. ``company-image/app/main.py``'s submitted-wakeup watchdog re-nudged
   the CEO for any task still in ``submitted`` after 90s -- including
   jobs that were already mid-flight. The CEO woke up, found it had
   already asked Sales and CFO, and asked again. The kernel's
   duplicate-fan-out guard turned the second ask into an error, so the
   live log filled with "you already sent to Sales in this turn" and
   the job still never advanced.

This module is the single place that maps a *workflow event* to a task
phase. The events are raised by the kernel at the points where the
contract is objectively observable:

    CEO asks Sales/CFO      -> quoting
    both advisors replied   -> quoted (+ sales_review once Sales ruled)
    CEO delegates to COO    -> coo_assigned
    a worker was dispatched -> in_progress
    a worker sent to QC     -> qc_review
    every final passed QC   -> ceo_review
    the CEO shipped         -> delivered

Rules:

* **Forward only.** A task never moves back to an earlier phase. The
  truth is the furthest point the workflow reached, not the paperwork.
* **Skip tolerant.** If the kernel never observes a separate "both
  advisors replied" event, the task jumps ``quoting`` ->
  ``coo_assigned``. We record the phase that is actually true.
* **Terminal safe.** ``Task.transition`` (v2.2.8) refuses to leave a
  terminal state, and we never force, so a delivered task stays
  delivered and a declined task stays declined.
* **Never raises.** A phase transition is bookkeeping. If anything
  goes wrong it must not take down the agent that triggered it.
"""
from __future__ import annotations

import logging
from typing import Any

from .task import TaskState

log = logging.getLogger("agentkernel.task_flow")


# Forward-only ordering of the lifecycle. The gaps are deliberate:
# they leave room for states the runtime may adopt later without
# renumbering everything.
_RANK: dict[TaskState, int] = {
    TaskState.SUBMITTED: 0,
    TaskState.QUOTING: 10,
    TaskState.QUOTED: 20,
    TaskState.AWAITING_USER_APPROVAL: 25,
    TaskState.SALES_REVIEW: 30,
    TaskState.COO_ASSIGNED: 40,
    TaskState.IN_PROGRESS: 50,
    TaskState.QC_REVIEW: 60,
    TaskState.CUSTOMER_SIM: 70,
    TaskState.CEO_REVIEW: 80,
    TaskState.DELIVERED: 90,
}

# Sales = green | yellow | red, QC = pass | fail.
_SALES_VERDICTS = ("green", "yellow", "red")


def rank(state: Any) -> int:
    """Forward-order rank of a state. Non-lifecycle states rank -1."""
    try:
        s = state if isinstance(state, TaskState) else TaskState(str(state))
    except ValueError:
        return -1
    return _RANK.get(s, -1)


def _coerce(state: Any) -> TaskState | None:
    try:
        return state if isinstance(state, TaskState) else TaskState(str(state))
    except ValueError:
        return None


def advance(tasks: Any, task_id: str | None, target: Any, by: str,
            note: str = "") -> str | None:
    """Move ``task_id`` forward to ``target`` when that is a legal move.

    ``tasks`` is the ``TaskStore`` (anything with ``get(task_id)`` and
    ``save(task)``). Returns the new state value, or ``None`` when
    nothing moved -- which is the normal outcome for an event that
    does not apply or for a move that would go backwards.
    """
    if not tasks or not task_id:
        return None
    try:
        t = tasks.get(task_id)
    except Exception:  # noqa: BLE001 -- bookkeeping must never raise
        log.exception("task-flow: task lookup failed for %s", str(task_id)[:8])
        return None
    if t is None:
        return None
    cur = _coerce(getattr(t, "state", None))
    tgt = _coerce(target)
    if cur is None or tgt is None:
        return None
    if tgt == cur:
        return None
    # A delivered / declined / retired / failed task is finished.
    # Nothing re-opens it from here.
    if cur in TaskState.terminal():
        return None
    # Forward only.
    if rank(tgt) <= rank(cur):
        return None
    try:
        if not t.transition(tgt, by=by, note=note):
            return None
    except Exception:  # noqa: BLE001
        log.exception("task-flow: transition failed for %s", str(task_id)[:8])
        return None
    try:
        tasks.save(t)
    except Exception:  # noqa: BLE001
        log.exception("task-flow: could not persist task %s", str(task_id)[:8])
        return None
    log.info("task-flow: task %s %s -> %s (by %s)",
             str(task_id)[:8], cur.value, tgt.value, by)
    return tgt.value


# ---- workflow events -------------------------------------------------

def on_advisory_request(tasks: Any, task_id: str | None, by: str = "CEO") -> str | None:
    """The CEO asked an advisor (Sales / CFO) for a quote."""
    return advance(tasks, task_id, TaskState.QUOTING, by=by,
                   note="CEO asked the advisors for a quote")


def on_advisors_replied(tasks: Any, task_id: str | None, by: str = "kernel",
                         quote_complete: bool = False,
                         has_verdict: bool = False,
                         advisors: str = "") -> str | None:
    """The advisors answered.

    ``quoted`` means the quote is in; ``sales_review`` means Sales has
    ruled and the CEO is weighing the verdict.

    v2.2.125: the flag used to be ``both_replied``, which meant
    "Sales AND CFO both replied". That is a promise the kernel cannot
    keep for a company that staffs no Sales agent -- and the live
    Marigold Press cover job sat in ``quoting`` for ever because of
    it: the CFO quoted, the barrier waited for a Sales that did not
    exist, and the job never left the quoting phase.

    It is ``quote_complete`` now: every advisor THIS company staffs
    has replied. ``advisors`` names them, so the job's history says
    who actually answered.
    """
    if not quote_complete:
        return None
    who = advisors or "the advisors"
    out = advance(tasks, task_id, TaskState.QUOTED, by=by,
                  note=f"{who} replied")
    if has_verdict:
        out = advance(tasks, task_id, TaskState.SALES_REVIEW, by=by,
                      note="Sales verdict received; CEO is reviewing it") or out
    return out


def on_coo_delegation(tasks: Any, task_id: str | None, by: str = "kernel") -> str | None:
    """The plan was handed to the COO."""
    return advance(tasks, task_id, TaskState.COO_ASSIGNED, by=by,
                   note="the plan was delegated to the COO")


def on_worker_dispatch(tasks: Any, task_id: str | None, by: str = "kernel") -> str | None:
    """A worker picked up a subtask."""
    return advance(tasks, task_id, TaskState.IN_PROGRESS, by=by,
                   note="a worker picked up a subtask")


def on_qc_request(tasks: Any, task_id: str | None, by: str = "worker") -> str | None:
    """A deliverable went to QC for review."""
    return advance(tasks, task_id, TaskState.QC_REVIEW, by=by,
                   note="a deliverable went to QC")


def on_all_finals_passed(tasks: Any, task_id: str | None, by: str = "kernel") -> str | None:
    """Every final subtask passed QC; the CEO has the last word."""
    return advance(tasks, task_id, TaskState.CEO_REVIEW, by=by,
                   note="every final subtask passed QC")


def on_shipped(tasks: Any, task_id: str | None, by: str = "CEO") -> str | None:
    """The CEO shipped the deliverable."""
    return advance(tasks, task_id, TaskState.DELIVERED, by=by,
                   note="shipped")


def is_sales_verdict(value: Any) -> bool:
    """True when ``value`` looks like a Sales verdict."""
    return str(value or "").strip().lower() in _SALES_VERDICTS


# The states that claim forward progress. A move between two of these
# is only legal forwards. Everything else (awaiting_user_approval is a
# parking state, declined/failed/retired are outcomes, submitted is the
# start) is outside the progress ladder and is never blocked by it.
_PROGRESS: tuple[TaskState, ...] = (
    TaskState.QUOTING,
    TaskState.QUOTED,
    TaskState.SALES_REVIEW,
    TaskState.COO_ASSIGNED,
    TaskState.IN_PROGRESS,
    TaskState.QC_REVIEW,
    TaskState.CUSTOMER_SIM,
    TaskState.CEO_REVIEW,
    TaskState.DELIVERED,
)


# v2.2.41: the phase ladder is the KERNEL's, and the outcomes are the
# MODEL's.
#
# The kernel advances a task when it observes the workflow event that
# PROVES the phase happened: a worker was dispatched, a file went to
# QC, every final passed QC. A model that sets a phase is asserting
# something the kernel can check for itself -- and the live run showed
# exactly what happens when it does.
#
# The CEO slid a qc_review task back to in_progress 46 times and an
# in_progress task back to coo_assigned 36 times; Sales tried to set
# "quoted" on jobs that were already delivered or retired. All 139
# were refused transitions, and every refusal cost a model turn to
# learn nothing the refusal could have said up front.
#
# So the contract is split:
#   * MODEL_SETTABLE_STATES -- the outcomes a model may set.
#   * PHASE_STATES          -- the kernel sets these, a model may not.
#
# A refusal that only says "no" is a loop; a refusal that names the
# legal options ends it. See ``forward_options``.
#
# The states a model is allowed to set on a task.
#
# ``delivered``   -- the work is done and reviewed.
# ``declined``    -- the work should not happen (Sales said red).
# ``failed``      -- the work could not be done.
# ``retired``     -- the job is being abandoned on purpose.
# ``awaiting_user_approval`` -- a HUMAN has to decide. The kernel pings
#                   the owner and the dashboard offers the release.
MODEL_SETTABLE_STATES: tuple[TaskState, ...] = (
    TaskState.DELIVERED,
    TaskState.DECLINED,
    TaskState.FAILED,
    TaskState.RETIRED,
    TaskState.AWAITING_USER_APPROVAL,
)

# DELIVERED is on the ladder (it is the last rung) AND it is an
# outcome a model may set, so the phase set is the ladder MINUS the
# outcomes. "Delivered" is a decision; "qc_review" is bookkeeping.
PHASE_STATES: frozenset[TaskState] = (
    frozenset(_PROGRESS) - frozenset(MODEL_SETTABLE_STATES)
)


def is_phase(state: Any) -> bool:
    """True when ``state`` is a kernel-owned phase."""
    s = _coerce(state)
    return s is not None and s in PHASE_STATES


def forward_options(current: Any) -> list[str]:
    """The lifecycle states a task in ``current`` may still move to.

    Used in the refusal the kernel hands a model that tried to move a
    task by hand. The refusal names the legal next states, because a
    refusal that only says "no" costs the model another turn.
    """
    cur = _coerce(current)
    if cur is None:
        return []
    r = rank(cur)
    if r < 0:
        return []
    return [s.value for s in _PROGRESS if rank(s) > r]


def is_backward(current: Any, target: Any) -> bool:
    """True when moving from ``current`` to ``target`` slides backwards.

    The lifecycle is a ladder: a task that is already in progress does
    not go back to quoting. The kernel drives the ladder (see
    :func:`advance`), but a model can also call ``update_task`` with a
    phase name it invented. Live run: the CEO called
    ``update_task(status="quoted")`` while the task was already
    ``in_progress``, and the dashboard slid backwards.
    """
    cur = _coerce(current)
    tgt = _coerce(target)
    if cur is None or tgt is None:
        return False
    if cur not in _PROGRESS or tgt not in _PROGRESS:
        return False
    return rank(tgt) < rank(cur)


# The phases that mean the job has produced something.
_HAS_PROGRESS_STATES = (
    TaskState.QC_REVIEW,
    TaskState.CUSTOMER_SIM,
    TaskState.CEO_REVIEW,
    TaskState.DELIVERED,
)


def has_progress(tasks: Any, task_id: str | None) -> bool:
    """True when the task has produced something and must not be dropped.

    v2.2.16: a deadline must not kill a job that is nearly done.

    Live failure: the FlowSync landing page (1ebf26ea) was written,
    QC-passed and shipped by the CEO -- and then the deadline watchdog
    declined it, because the default 30-minute deadline had passed
    while the job waited its turn in the QC queue. The task ended
    ``declined`` with a finished, reviewed deliverable on disk.

    A task has progress when it is in a late phase, or when any of its
    subtasks has a deliverable on record, or when a subtask has passed
    QC. Such a task is allowed to finish; the deadline only applies to
    a job that never got going.
    """
    if not tasks or not task_id:
        return False
    try:
        t = tasks.get(task_id)
    except Exception:  # noqa: BLE001
        return False
    if t is None:
        return False
    state = _coerce(getattr(t, "state", None))
    if state is not None and state in _HAS_PROGRESS_STATES:
        return True
    try:
        subs = tasks.all_subtasks(parent_id=task_id)
    except Exception:  # noqa: BLE001
        subs = []
    from .task import SubtaskState
    for s in subs:
        if getattr(s, "deliverable_path", ""):
            return True
        try:
            if s.state == SubtaskState.PASSED:
                return True
        except Exception:  # noqa: BLE001
            pass
    return False
