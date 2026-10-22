"""Plan reconciliation: the current plan is the plan.

v2.2.57. Live symptom on the first landing-page run (task
``f409f69e``, Tico Coffee Roasters):

    SUB 61996404 ready     Designer    <- never dispatched
    SUB 211dc863 ready     Copywriter  <- never dispatched
    SUB 24fdd2bd failed    Programmer  <- failed on an unresolvable dependency
    SUB d4c7cc51 superseded Programmer <- replaced by a revision
    SUB fb4b4053 running    Programmer  <- the current plan

Three of those five pieces belong to a plan the COO has already
REPLACED. They were still sitting in the subtask table, so two
permanent conditions held:

* the auto-deliver watchdog refused to ship the job -- "has FAILED
  subtask", and the two ``ready`` pieces -- and it re-checked every
  15 seconds, forever, filling the log;
* the ``ready`` pieces would never be dispatched, because the plan is
  locked and only ``submit_plan`` dispatches.

So the job could neither finish nor fail, and the operator saw nothing
but a log line repeating.

The root cause is that the kernel had TWO copies of the plan and only
one of them was enforced:

* ``MessageBus._existing_plans`` -- the plan that was locked, which
  names the pieces that are actually the job;
* the subtask table -- every piece ever created for the task, which
  includes the pieces a later plan replaced.

The delivery gate read the second one. The fix is not another
comparison; it is to make the pieces that the current plan dropped
STOP BEING PIECES of the job.

**The rule.** A subtask belongs to the current plan when the plan
names it. A subtask that the current plan does not name, and that
cannot progress on its own, is an ORPHAN and is superseded:

* ``ready``    -- nobody will ever dispatch it: the plan is locked and
  only a plan dispatches.
* ``failed``   -- it blocks the delivery gate forever.
* ``blocked``  -- its dependency was replaced, so it will never be
  released.

What is NOT superseded, on purpose:

* ``running`` / ``in_qc`` / ``passed`` -- work in flight, or work that
  already happened. A piece the plan dropped may still be part of the
  deliverable, and the QC's verdict on it is real.
* any piece CREATED AFTER the current plan -- it was added on purpose
  (a worker asked for more work), not left over.

The "created after the plan" test is what keeps this safe: the plan
carries the timestamp of its newest piece, and only pieces OLDER than
that are candidates.

Why a plan revision creates orphans at all: a revision replaces a
failed piece, but the kernel only ever superseded the ONE piece whose
``output_path`` the revision reused (v2.2.24). Every other piece of
the old plan was left behind.
"""

from __future__ import annotations

import logging
import time
from typing import Any

log = logging.getLogger("agentkernel.plan_reconcile")

# The states a piece cannot move out of by itself.
#
# ``ready``    -- waiting for a worker; only a plan dispatches workers.
# ``failed``   -- the QC rejected it; only a revision replaces it.
# ``blocked``  -- waiting on a dependency that the plan replaced.
ORPHANABLE = ("ready", "failed", "blocked")


def _state_of(sub: Any) -> str:
    raw = getattr(sub, "state", None)
    value = getattr(raw, "value", raw)
    return str(value or "")


def _created_at(sub: Any) -> float:
    try:
        return float(getattr(sub, "created_at", 0.0) or 0.0)
    except (TypeError, ValueError):
        return 0.0


def plan_subtask_ids(plan: list[dict[str, Any]] | None) -> set[str]:
    """The ids the locked plan names."""
    out: set[str] = set()
    for item in plan or []:
        if not isinstance(item, dict):
            continue
        sid = item.get("subtask_id")
        if sid:
            out.add(str(sid))
    return out


def plan_created_at(plan: list[dict[str, Any]] | None,
                    subtasks: list[Any]) -> float:
    """When the current plan was made.

    The plan itself does not carry a timestamp, but its pieces do. The
    NEWEST piece of the plan is when the plan was submitted, so a piece
    created after that was added on purpose and is not an orphan.
    """
    ids = plan_subtask_ids(plan)
    stamps = [_created_at(s) for s in subtasks if str(getattr(s, "id", "")) in ids]
    return max(stamps) if stamps else 0.0


def orphan_subtasks(
    plan: list[dict[str, Any]] | None,
    subtasks: list[Any],
) -> list[Any]:
    """The pieces of an earlier plan that the current plan dropped.

    Returns the subtask objects, in table order. A piece is an orphan
    when ALL of these hold:

    * the plan does not name it;
    * it was created BEFORE the plan (so it is left over, not added);
    * it is in a state it cannot move out of by itself.
    """
    if not plan:
        return []
    ids = plan_subtask_ids(plan)
    if not ids:
        return []
    cutoff = plan_created_at(plan, subtasks)
    if not cutoff:
        # The plan names pieces the table does not have (a trimmed or
        # half-written table). Without a cutoff we cannot tell "left
        # over" from "added on purpose", so we reconcile nothing.
        return []
    out: list[Any] = []
    for sub in subtasks:
        sid = str(getattr(sub, "id", "") or "")
        if not sid or sid in ids:
            continue
        if _state_of(sub) not in ORPHANABLE:
            continue
        if _created_at(sub) >= cutoff:
            continue
        out.append(sub)
    return out


def reconcile(tasks: Any, task_id: str, plan: list[dict[str, Any]] | None) -> list[str]:
    """Supersede the pieces the current plan dropped.

    ``tasks`` is the ``TaskStore``. Returns the ids that were
    superseded. Never raises: reconciliation is bookkeeping, and a
    bookkeeping failure must not take down the runtime.
    """
    if not tasks or not task_id or not plan:
        return []
    try:
        subtasks = list(tasks.all_subtasks(parent_id=task_id))
    except Exception:  # noqa: BLE001
        log.exception("plan-reconcile: could not read subtasks for %s",
                      str(task_id)[:8])
        return []
    try:
        orphans = orphan_subtasks(plan, subtasks)
    except Exception:  # noqa: BLE001
        log.exception("plan-reconcile: could not compute orphans for %s",
                      str(task_id)[:8])
        return []
    superseded: list[str] = []
    for sub in orphans:
        try:
            was = _state_of(sub)
            sub.state = _superseded_state()
            sub.updated_at = time.time()
            history = getattr(sub, "history", None)
            if isinstance(history, list):
                history.append({
                    "at": time.time(), "from": was,
                    "to": "superseded", "by": "kernel",
                    "note": "dropped by the current plan",
                })
            tasks.save_subtask(sub)
            superseded.append(str(sub.id))
        except Exception:  # noqa: BLE001
            log.exception("plan-reconcile: could not supersede %s",
                          str(getattr(sub, "id", ""))[:8])
            continue
    if superseded:
        log.info("plan-reconcile: task %s — superseded %d orphan piece(s): %s",
                 str(task_id)[:8], len(superseded),
                 ", ".join(s[:8] for s in superseded))
    return superseded


def _superseded_state() -> Any:
    from .task import SubtaskState
    return SubtaskState.SUPERSEDED
