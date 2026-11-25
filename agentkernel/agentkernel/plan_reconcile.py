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


def _declared_names(tasks: Any, task_id: str) -> set[str]:
    """The file names the JOB declared.

    v2.2.169. Read by the ONE reader, ``brief.contract_for``, from the
    parent job's own spec -- the same contract the QC checks the
    deliverable with, so the reconcile and the QC cannot disagree about
    what the job owes.
    """
    try:
        from . import brief as brief_contract
        task = tasks.get(str(task_id or ""))
        spec = getattr(task, "spec", None) or {}
        contract = brief_contract.contract_for(spec)
        names = contract.get("required_files") or []
        return {str(n).strip() for n in names if str(n).strip()}
    except Exception:  # noqa: BLE001
        log.exception("plan-reconcile: could not read the contract of %s",
                      str(task_id)[:8])
        return set()


def _claimed_name(sub: Any) -> str:
    """The file name this piece claims, if it claims one."""
    try:
        from .paths import piece_output_path
        spec = getattr(sub, "spec", None) or {}
        path = piece_output_path(
            spec, str(getattr(sub, "deliverable_path", "") or ""))
    except Exception:  # noqa: BLE001
        return ""
    return path.rsplit("/", 1)[-1].strip() if path else ""


def _still_missing(company_id: str, tasks: Any, task_id: str,
                   names: set[str]) -> set[str]:
    """Which of these declared files are NOT on disk.

    v2.2.169. The DISK is what is true: a file the piece wrote is done,
    whatever the plan says, and a piece that owns a file which is
    already there has nothing left to prove.
    """
    if not company_id or not names:
        return set()
    try:
        from .tools import _SetContext, _missing_declared_files
        scoped = {"deliverable_spec": {"required_files": sorted(names)}}
        missing = _missing_declared_files(_SetContext(company_id, tasks),
                                          task_id, scoped)
    except Exception:  # noqa: BLE001
        log.exception("plan-reconcile: could not read the files of %s",
                      str(task_id)[:8])
        return set()
    return {str(m).strip() for m in (missing or []) if str(m).strip()}


def _rejection_still_owes(sub: Any, company_id: str, task_id: str) -> bool:
    """Was this piece REJECTED, and is its file still the rejected bytes?

    v2.2.179. A PIECE THE QC REJECTED IS NOT AN ORPHAN UNTIL ITS FILE
    CHANGES.

    WHY THIS EXISTS

    The reconciler drops the pieces the current plan does not name, and it
    drops a FAILED piece because a failed piece blocks the delivery gate
    for ever. But a failure is not always the same thing as "the work is
    over": when the QC REJECTED a file, the file on disk is not
    acceptable, and the plan dropping the piece does not make the file
    acceptable. The rejection is work that is still owed.

    So the rejection survives as long as the file is byte-for-byte what
    the QC rejected. When the worker rewrites the file, the bytes differ,
    the old piece really is history, and it can be dropped.

    Live proof -- the Neuragreet web-app job (13f6a6c9), deployed
    2026-10-27. The reviewer rejected the Programmer's piece at 06:58:50
    with three precise, correct fixes (index.html never links
    manifest.webmanifest, the button label is not the one the brief names,
    the sign-in notice contradicts what the app does). Fifteen seconds
    later the reconciler logged "superseded 1 orphan piece(s): c18352de"
    -- and the reviewer's verdict, the only record of what was wrong with
    the deliverable, went with it. The job then had nothing left to fix
    except three old complaints about files that had already been
    rewritten.
    """
    # v2.2.347. THE OLD TEST WAS RIGHT. It is kept, and it is kept
    # DELIBERATELY.
    #
    # A first draft of this release changed the test to "the piece
    # FAILED, whatever failed it", on the belief that a piece failed by
    # the deterministic check never gets a verdict. The measurement of
    # the live job says otherwise: both pieces that failed the
    # deterministic check on the Beacon & Form eval job (``aaac9fdc``)
    # carried ``last_verdict: fail`` AND a file hash, so the guard below
    # DID protect them -- and it let them go for the right reason (the
    # file on disk had been rewritten since the rejection, so the
    # rejection was history).
    #
    # A change that the evidence does not support is not a fix, it is a
    # risk: this guard decides whether a rejected file still owes work.
    # So the rule stays as it was.
    if str(getattr(sub, "last_verdict", "") or "") != "fail":
        return False
    rejected = str(getattr(sub, "qc_file_hash", "") or "")
    if not rejected or not company_id:
        # A piece judged before v2.2.174 carries no file hash: the set
        # hash is the only record, and it cannot say whether THIS file is
        # still the rejected one.
        return False
    try:
        from .paths import piece_output_path
        from .tools import _file_content_hash
        spec = getattr(sub, "spec", None) or {}
        path = piece_output_path(
            spec, str(getattr(sub, "deliverable_path", "") or ""))
        if not path or path.endswith("/"):
            # The piece owns the FOLDER, not a file: there are no bytes to
            # compare, so there is no rejection still owed.
            return False
        current = _file_content_hash(company_id, str(task_id or ""), path)
        if not current:
            return False
        return current == rejected
    except Exception:  # noqa: BLE001
        log.exception("plan-reconcile: could not compare the rejected file of %s",
                      str(getattr(sub, "id", ""))[:8])
        return False


def reconcile(tasks: Any, task_id: str, plan: list[dict[str, Any]] | None,
              company_id: str = "") -> list[str]:
    """Supersede the pieces the current plan dropped.

    ``tasks`` is the ``TaskStore``. Returns the ids that were
    superseded. Never raises: reconciliation is bookkeeping, and a
    bookkeeping failure must not take down the runtime.

    v2.2.169. A piece that owns a DECLARED file of the job -- a file the
    job is still owed and that is not on disk -- is NOT superseded when
    no piece in the current plan owns that file. See
    ``_keeps_a_declared_file`` for why.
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
    declared = _declared_names(tasks, task_id)
    plan_owners = _plan_owners(plan, subtasks)
    missing = _still_missing(company_id, tasks, task_id, declared)
    superseded: list[str] = []
    kept: list[str] = []
    for sub in orphans:
        if _keeps_a_declared_file(sub, declared, missing, plan_owners):
            kept.append(str(sub.id))
            continue
        if _rejection_still_owes(sub, company_id, task_id):
            # v2.2.179: the reviewer rejected this file and the file is
            # still the rejected bytes. The rejection is work that is
            # still owed, so the piece stays alive and the replan must
            # replace it -- with the reviewer's notes.
            kept.append(str(sub.id))
            continue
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
    if kept:
        log.info(
            "plan-reconcile: task %s — KEPT %d orphan piece(s) that own a "
            "declared file nobody else owns: %s",
            str(task_id)[:8], len(kept), ", ".join(s[:8] for s in kept),
        )
    return superseded


def _plan_owners(plan: list[dict[str, Any]] | None,
                 subtasks: list[Any]) -> set[str]:
    """The file names the CURRENT PLAN's pieces own."""
    ids = plan_subtask_ids(plan)
    out: set[str] = set()
    for sub in subtasks:
        if str(getattr(sub, "id", "") or "") not in ids:
            continue
        name = _claimed_name(sub)
        if name:
            out.add(name)
    return out


def repair_dead_edges(tasks: Any, task_id: str,
                      plan: list[dict[str, Any]] | None) -> list[str]:
    """A piece must not wait for a piece that no longer exists.

    v2.2.171. THE DEFECT, live, on the deployed v2.2.170 build (the Tico
    Coffee brew calculator, job ``42a21ee4``).

    The plan was revised at 12:18:37 and the reconcile superseded the
    Programmer in the same moment. The Integrator -- the last owner of
    ``index.html`` -- still waited for it. ``Subtask.is_ready`` says a
    piece is ready when every dependency is PASSED, and a SUPERSEDED
    piece is not PASSED and never will be. So the Integrator waited for
    a corpse for ever: the job could neither ship nor fail, it sat in
    ``qc_review``, and the evaluation gave up on it at the 2400 s
    timeout.

    v2.2.132 solved this shape for a REVISED piece: the edge is
    REDIRECTED to the revision. The plan reconcile had no answer for it,
    because the piece it superseded was DROPPED and not replaced.

    So the rule is the same one, with the same two answers:

    * if the CURRENT PLAN has a piece that owns the file the dead piece
      claimed, the edge is REDIRECTED to that piece -- the work is still
      the job's, and somebody is going to do it;
    * otherwise the edge is REMOVED. The piece it named is gone, and a
      piece that waits for a piece that no longer exists waits for ever.

    What this does NOT do:

    * it does not touch a piece that is already SUPERSEDED -- that is a
      dead branch, and the kernel leaves dead branches alone;
    * it does not touch a piece whose dependencies are all alive;
    * it does not release anything. Releasing is the dispatcher's job
      (``tools._release_ready_dependents``), and this module does not
      publish messages.

    Returns the ids of the pieces whose edges were repaired.
    """
    if not tasks or not task_id:
        return []
    try:
        subtasks = list(tasks.all_subtasks(parent_id=task_id))
    except Exception:  # noqa: BLE001
        log.exception("plan-reconcile: could not read the pieces of %s",
                      str(task_id)[:8])
        return []
    by_id = {str(getattr(sub, "id", "") or ""): sub for sub in subtasks}
    plan_ids = plan_subtask_ids(plan)
    # the piece of the CURRENT PLAN that owns each file.
    owner_of: dict[str, str] = {}
    for sub in subtasks:
        sid = str(getattr(sub, "id", "") or "")
        if sid not in plan_ids:
            continue
        name = _claimed_name(sub)
        if name and name not in owner_of:
            owner_of[name] = sid

    repaired: list[str] = []
    for sub in subtasks:
        sid = str(getattr(sub, "id", "") or "")
        if not sid or _state_of(sub) == "superseded":
            continue
        deps = list(getattr(sub, "depends_on", None) or [])
        if not deps:
            continue
        new_deps: list[str] = []
        for dep in deps:
            dead = by_id.get(str(dep))
            if dead is None:
                # The piece is not in the table at all, so it can never
                # pass. Waiting for it is waiting for ever.
                continue
            if _state_of(dead) != "superseded":
                new_deps.append(str(dep))
                continue
            # The piece this edge names is GONE. If the current plan has
            # somebody who owns the file it claimed, wait for THAT one.
            name = _claimed_name(dead)
            target = owner_of.get(name) if name else None
            if target and target != sid:
                new_deps.append(target)
        if new_deps == deps:
            continue
        sub.depends_on = new_deps
        try:
            tasks.save_subtask(sub)
        except Exception:  # noqa: BLE001
            log.exception("plan-reconcile: could not repair the edges of %s",
                          sid[:8])
            continue
        repaired.append(sid)
        log.info(
            "plan-reconcile: task %s — piece %s no longer waits for a piece "
            "that no longer exists (%d edge(s) repaired)",
            str(task_id)[:8], sid[:8], len(deps) - len(new_deps))
    return repaired


def _keeps_a_declared_file(sub: Any, declared: set[str], missing: set[str],
                            plan_owners: set[str]) -> bool:
    """Does this piece own a file the job is still owed?

    v2.2.169. THE DEFECT, live, on the deployed v2.2.165 build (the Tico
    Coffee brew calculator, job ``b4751f79``).

    The plan reconcile superseded three orphan pieces -- and one of them
    was the PROGRAMMER, which owned ``index.html``. The plan did not
    replace it. So ``index.html`` was a file the job DECLARED, it was
    not on disk, and NOBODY owned it any more.

    The kernel then did what it always does with a file nobody owns: it
    asked the piece that WAS working to write it. The Designer, whose
    job was ``design-spec.md``, was told it still owed ``index.html``,
    and it failed for it. That is the v2.2.160 disaster again -- "the
    COPYWRITER -- whose piece was ``tips.md`` -- was told it still owed
    ``index.html``" -- in a path v2.2.160 did not cover, because v2.2.160
    fixed who SHIPS and not who may be ORPHANED.

    So a piece is KEPT when all three hold:

    * it owns a file the job DECLARED;
    * that file is not on disk -- the disk is what is true;
    * no piece in the current plan owns that file.

    A piece whose file IS on disk has nothing left to prove, so it is
    superseded as before. And a piece that owns a file nobody is owed
    (a side file, like a copy deck) is superseded as before.
    """
    if not declared or not missing:
        return False
    name = _claimed_name(sub)
    if not name:
        return False
    if name not in declared:
        return False
    if name not in missing:
        return False
    return name not in plan_owners


def _superseded_state() -> Any:
    from .task import SubtaskState
    return SubtaskState.SUPERSEDED
