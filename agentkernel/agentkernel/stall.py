"""Stall recovery: a task must never be stranded by a role that stopped.

v2.2.18. Live symptom on the six-job verification run: task
``cb1b3337`` (PawPal email sequence) sat in ``coo_assigned`` with ZERO
subtasks for more than ten minutes. The COO had received the delegation,
but its model call hit the 240 s per-call timeout and the turn was
retried; when the turn finally gave up the event was gone and nobody
ever asked the COO again. The auto-deliver watchdog only looks for
deliverables, so the job sat there forever -- a job that can never
finish and can never fail.

The kernel already owns the task lifecycle (``task_flow``), so the
kernel must also own the recovery. This module is the pure decision
logic: given the task table and the subtask table, which tasks are
waiting for a role that has stopped working?

The rules are deliberately conservative:

* only the phases that mean "somebody owes this task a reply" are
  considered -- a job in ``in_progress`` is a job with a worker on it;
* a task needs to have been in the SAME phase for ``stall_seconds``
  before anybody is disturbed, so a slow-but-healthy role is never
  interrupted;
* ``coo_assigned`` additionally requires that no subtask exists yet,
  because a COO that already planned has done its job.
"""

from __future__ import annotations

import time
from typing import Any

from .paths import piece_output_path
from .prompts import role_can_write

#: v2.2.254. The roles that never PRODUCE A FILE: they rule, they plan,
#: they advise. A piece assigned to one of them is not a worker that is
#: late with a file, so the stall detector must not treat it as one.
#:
#: v2.2.286. ONE LIST FOR THE CONCEPT.
#:
#: This was a hard-coded set -- a SECOND answer to "can this role
#: produce a file", and it could drift from the tool grant. The answer
#: now lives in ``prompts.ROLE_TOOL_ALLOWLIST`` (the table that hands
#: the tools to the role) and is read through ``role_can_write``.
#:
#: It was also CASE-SENSITIVE while the live stores carry ``qc`` and
#: ``QC`` alike, so a piece assigned to ``qc`` was treated as a worker
#: late with a file -- the opposite of the rule, on a spelling.

# Which role owes a reply in which phase.
PHASE_OWNER: dict[str, str] = {
    "quoting": "CEO",        # the CEO is fanning out to Sales/CFO
    "sales_review": "CEO",   # the CEO is waiting for the advisors
    "coo_assigned": "COO",   # the COO owes a plan
    "qc_review": "QC",       # the QC owes a verdict
    "ceo_review": "CEO",     # the CEO owes the shipment
}

# Phases where a stalled task is only a problem if a subtask is
# actually waiting on a reviewer.
NEEDS_REVIEWABLE_SUBTASK = {"qc_review"}


def phase_changed_at(task: dict[str, Any]) -> float:
    """When did this task last change phase?

    The task's history is the authoritative record, but a REFUSED
    transition is also appended to it: the CEO tried to move the task
    backwards, the kernel said "REJECTED: in_progress is behind
    qc_review", and the state stayed qc_review. Taking the last
    history entry would date the phase change to that refusal, which
    is wrong.

    So: find the most recent transition whose destination IS the
    current state. Fall back to ``updated_at`` for a task that has
    never transitioned.
    """
    state = str(task.get("state") or "")
    hist = task.get("history") or []
    for h in reversed(hist):
        if str(h.get("to") or "") == state:
            try:
                return float(h.get("at") or 0.0)
            except (TypeError, ValueError):
                break
    try:
        return float(task.get("updated_at") or task.get("created_at") or 0.0)
    except (TypeError, ValueError):
        return 0.0


def _subtask_states(subs: list[dict[str, Any]], task_id: str) -> list[dict[str, Any]]:
    return [s for s in subs if s.get("parent_id") == task_id]


def _dependencies_met(sub: dict[str, Any],
                      subs_by_id: dict[str, dict[str, Any]]) -> bool:
    """Are this piece's dependencies satisfied?

    v2.2.81. A READY piece is "dependencies passed, waiting for a
    worker" by definition. If the table says otherwise, the piece is
    WAITING for a dependency -- not lost -- and re-dispatching it would
    start work the kernel is not ready to start.

    An unknown dependency is not treated as unmet: the table may be
    trimmed, and the kernel's own dispatch is the authority on what a
    worker is told.
    """
    for dep_id in (sub.get("depends_on") or []):
        dep = subs_by_id.get(str(dep_id))
        if dep is None:
            continue
        if str(dep.get("state") or "") != "passed":
            return False
    return True


def _owns_a_folder(sub: dict[str, Any]) -> bool:
    """Does this piece own a FOLDER rather than a file?

    v2.2.352. A piece that owns the job folder is a CHECK, not work: no
    worker can produce a directory, so re-dispatching it spends the
    customer's money on a piece that can only fail -- "a path that ends
    without changing the state of the stuck thing is a dead end"
    (v2.2.350). The reader is the ONE reader
    (``paths.piece_owns_a_folder``).
    """
    try:
        from .paths import piece_owns_a_folder
        spec = sub.get("spec") or {}
        path = str(sub.get("deliverable_path") or "")
        if not path:
            path = piece_output_path(spec) or ""
        return bool(piece_owns_a_folder(spec, path))
    except Exception:  # noqa: BLE001 -- a reader must never crash
        return False


def _has_dead_dependency(sub: dict[str, Any],
                         subs_by_id: dict[str, dict[str, Any]]) -> bool:
    """Is this piece waiting on something that can never happen?

    v2.2.83. A dependency that is FAILED or SUPERSEDED will never
    PASS, and a dependency that is not in the table at all never
    existed. A piece waiting on either waits for ever.

    That is a job nobody is doing, and it has to be a stall: the
    auto-deliver watchdog skips the job ("has READY/BLOCKED subtask"),
    so without a rule here the job can neither finish nor fail.
    """
    for dep_id in (sub.get("depends_on") or []):
        dep = subs_by_id.get(str(dep_id))
        if dep is None:
            return True
        if str(dep.get("state") or "") in ("failed", "superseded"):
            return True
    return False


def stalled_tasks(
    tasks: list[dict[str, Any]],
    subs: list[dict[str, Any]],
    now: float | None = None,
    stall_seconds: float = 420.0,
    running_stall_seconds: float = 2400.0,
) -> list[dict[str, Any]]:
    """Return the tasks that are waiting for a role that stopped.

    Each entry is ``{"task_id", "phase", "role", "reason", "waited"}``.
    """
    now = time.time() if now is None else now
    out: list[dict[str, Any]] = []
    for t in tasks:
        phase = str(t.get("state") or "")
        role = PHASE_OWNER.get(phase)
        state = str(t.get("state") or "")
        if state in ("delivered", "declined", "retired", "failed"):
            continue
        parent_subs = _subtask_states(subs, str(t.get("id") or ""))

        # v2.2.28: a task in progress whose worker never produced a file.
        #
        # A worker can drop its assignment (the stuck-on-errors guard
        # used to swallow it) and the subtask stays "running" forever:
        # the job can neither finish nor fail. The threshold is
        # deliberately generous -- 40 minutes -- because a real worker
        # can legitimately spend half an hour on a long document.
        if phase == "in_progress":
            live = [s for s in parent_subs if str(s.get("state")) != "superseded"]
            # v2.2.47: the test is on the RUNNING subtasks, not on all
            # of them.
            #
            # It used to be ``all(state == "running")`` over every live
            # subtask. A subtask that is BLOCKED -- waiting on a
            # dependency -- made that test false, so a worker that had
            # dropped its assignment was invisible: the job had one
            # running subtask with no file and one blocked sibling, and
            # the watchdog decided there was nothing to re-ask.
            #
            # Live symptom: the CodeForge job (23b7654c) had a
            # Programmer whose turn was killed by the 30-tool-call cap
            # (it never wrote a file) and a Copywriter waiting on it.
            # The Programmer was never re-asked, the job could neither
            # finish nor fail, and the eval runner gave up on it.
            #
            # The rule now matches the ACTION: re-ask every running
            # subtask that produced no file. A blocked subtask is not a
            # stall -- it is waiting for a dependency -- and it must not
            # hide the one that is.
            running = [s for s in live if str(s.get("state")) == "running"]
            without_file = [s for s in running if not s.get("deliverable_path")]
            # v2.2.254. A PIECE ASSIGNED TO A REVIEWER IS NOT A STALLED
            # WORKER.
            #
            # The REVIEWER never produces a file -- it produces a
            # VERDICT -- so a QC piece waiting for the review to finish
            # was reported as "the worker never produced a file". And the
            # give-up path fails EVERY running piece of the job when it
            # gives up: one stalled QC piece killed the workers.
            #
            # Live proof -- the LumiGreet job (8d350c8a), the piece
            # history of the piece for tests/integration/api.test.ts,
            # 2026-10-28:
            #
            #   {"from": "running", "to": "failed", "by": "kernel",
            #    "note": "no progress: QC never produced the file after 3
            #             re-asks (limit 3)"}
            #
            # The Programmer's piece was failed by the QC's stall. The
            # file was never written, because the piece was killed before
            # the worker got to it.
            without_file = [s for s in without_file
                            if role_can_write(str(s.get("assigned_to") or ""))]
            if without_file:
                changed = phase_changed_at(t)
                waited = now - changed if changed else 0.0
                if changed and waited >= running_stall_seconds:
                    out.append({
                        "task_id": str(t.get("id") or ""),
                        "phase": phase,
                        "role": str(without_file[0].get("assigned_to") or "") or "COO",
                        "reason": "the worker never produced a file",
                        "waited": waited,
                        "redispatch_subtask": True,
                    })
            elif not running:
                # v2.2.81: a READY subtask with nobody working on it is
                # a job nobody is doing.
                #
                # The rules above look at RUNNING subtasks (the worker
                # that dropped its assignment) and at FAILED ones (the
                # COO that owes a revision). A subtask that is READY --
                # planned, dispatched, and then never picked up -- fell
                # between them: not running, not failed, and the job sat
                # there with nothing happening.
                #
                # Live proof: the Tico Coffee job (fd52ea79). A customer
                # change request created a revision subtask; the worker's
                # turn was interrupted by a deploy; the subtask stayed
                # READY; and the auto-deliver watchdog skipped the job
                # ("has READY/BLOCKED subtask; skipping") while the
                # stall watchdog had no case at all.
                #
                # The condition is "nothing is running and something is
                # READY": the dispatch was lost, so re-dispatch it.
                #
                # v2.2.81: a piece whose dependencies are NOT met is
                # waiting, not lost -- it must not be re-dispatched.
                subs_by_id = {str(s.get("id") or ""): s for s in subs}
                ready = [s for s in live
                         if str(s.get("state")) == "ready"
                         and _dependencies_met(s, subs_by_id)]
                if ready:
                    changed = phase_changed_at(t)
                    waited = now - changed if changed else 0.0
                    if changed and waited >= stall_seconds:
                        out.append({
                            "task_id": str(t.get("id") or ""),
                            "phase": phase,
                            "role": str(ready[0].get("assigned_to") or "") or "COO",
                            "reason": "the subtask was never started",
                            "waited": waited,
                            "redispatch_subtask": True,
                            "redispatch_ready": True,
                        })
                        continue
                # v2.2.49: nothing is working on this task and a
                # subtask was REJECTED, so the COO owes a revision.
                #
                # The qc_review branch already has this rule, but a
                # task whose phase is still in_progress never reached
                # it. Live symptom: the Lumen job (8a846b78) had a
                # Designer whose deliverable failed a deterministic
                # check ("missing required section: 'dimensions'"), so
                # the subtask was failed -- and with nothing running,
                # the watchdog had no case at all. The job could
                # neither finish nor fail.
                #
                # "Nothing is running" is the condition: if a subtask
                # IS running, the COO already re-planned.
                #
                # v2.2.80: a failed subtask owes a revision, WHATEVER
                # failed it.
                #
                # The rule used to require a QC verdict
                # (``last_verdict == "fail"``). That is too narrow: a
                # subtask can be failed by the deterministic check, by
                # the model-time budget, or by the COO itself -- and
                # only the QC's verdict set ``last_verdict``.
                #
                # Live proof: the Verdem Coffee job (83f44f0f). The
                # Programmer's turn burned its model budget in a
                # probe/rewrite loop. The COO failed the subtask (with
                # no QC verdict anywhere in its history) and, with
                # nothing running, no rule matched: the job sat in
                # in_progress for ever, with a failed final subtask and
                # nobody owing a revision.
                #
                # "A failed subtask with nobody working on it means
                # nobody is doing the job" is the honest condition.
                failed = [s for s in live
                          if str(s.get("state")) == "failed"]
                if failed:
                    changed = phase_changed_at(t)
                    waited = now - changed if changed else 0.0
                    if changed and waited >= stall_seconds:
                        out.append({
                            "task_id": str(t.get("id") or ""),
                            "phase": phase,
                            "role": "COO",
                            "reason": "revision needed",
                            "waited": waited,
                        })
                    continue
                # v2.2.83: a BLOCKED piece whose dependency can NEVER
                # pass is a job nobody is doing.
                #
                # Live proof: the Verdem ghost job (da93c06c). Its
                # Programmer piece was blocked on a Copywriter piece
                # that the plan reconciler had SUPERSEDED. The
                # dependency can never pass, so the piece waits for
                # ever -- and the auto-deliver watchdog skips the job
                # ("has READY/BLOCKED subtask"). Nothing was running,
                # nothing was failed and nothing was READY, so the
                # stall watchdog had no case at all.
                #
                # The job needs a NEW PLAN, not a revision: the piece
                # is not broken, it is orphaned by a plan that is gone.
                blocked = [s for s in live
                           if str(s.get("state")) == "blocked"
                           and _has_dead_dependency(s, subs_by_id)]
                if blocked:
                    changed = phase_changed_at(t)
                    waited = now - changed if changed else 0.0
                    if changed and waited >= stall_seconds:
                        out.append({
                            "task_id": str(t.get("id") or ""),
                            "phase": phase,
                            "role": "COO",
                            "reason": "the plan is blocked",
                            "waited": waited,
                        })
            continue

        if not role:
            continue
        if phase == "coo_assigned" and parent_subs:
            # The COO already planned. Not a stall.
            continue
        reason = "waiting for a reply"
        # v2.2.48: the phase-change time is needed by the reviewable
        # branch below, so it is computed first.
        changed = phase_changed_at(t)
        if not changed:
            continue
        waited = now - changed
        if phase in NEEDS_REVIEWABLE_SUBTASK:
            # v2.2.20: a failed subtask owes a REVISION, and the COO is
            # the role that plans a revision. A subtask that is still
            # running means the worker has not handed the file over yet.
            #
            # v2.2.80: WHATEVER failed it. A subtask can be failed by
            # the deterministic check, by the model-time budget, or by
            # the COO -- and only the QC's verdict set
            # ``last_verdict``. A failed subtask with nobody working on
            # it means nobody is doing the job.
            failed = [s for s in parent_subs
                      if str(s.get("state")) == "failed"]
            # v2.2.352. A REVIEW IN PROGRESS IS A REVIEW, WITH OR
            # WITHOUT A FILE.
            #
            # The list asked for a ``deliverable_path``, so a piece the
            # reviewer was given WITHOUT one -- the final-assembly piece,
            # the piece that checks the set -- was invisible to the whole
            # detector: the branch below ends in ``continue``, so nothing
            # else saw it either.
            #
            # Live proof -- the Beacon & Form eval job (6fc6d094),
            # measured on the v2.2.351 build, 2026-11-25: the job sat in
            # qc_review for 55 minutes with the delivery gate shut ("a
            # subtask QC has not ruled on yet") and the re-plan ask
            # deferred ("1 piece(s) still working"), and the runner gave
            # up on it. The stall watchdog saw nothing to do, because the
            # piece it was waiting for was invisible.
            reviewable = [
                s for s in parent_subs
                if str(s.get("state")) == "in_qc"
            ]
            if failed:
                role = "COO"
                reason = "revision needed"
            elif reviewable:
                role = "QC"
                reason = "the QC owes a verdict"
            elif parent_subs:
                # v2.2.48: a subtask that is still RUNNING **and has a
                # file** means the worker wrote the deliverable and
                # never handed it over. The QC cannot review what it
                # was never told about, and the task sits in qc_review
                # until something else gives up on it.
                #
                # A running subtask with NO file is a worker that is
                # still working (or one that dropped it -- which the
                # in_progress rule already covers). That case is left
                # alone, on purpose.
                #
                # This branch used to `continue` for every task with
                # subtasks, so the case was invisible. Live symptom:
                # the BlueWave job sat in qc_review for an hour with a
                # 23 KB revision on disk that no reviewer ever saw.
                # v2.2.51: the file counts whether the kernel KNOWS about
                # it or not. A worker that wrote the file and never
                # reported the path leaves ``deliverable_path`` empty --
                # which is exactly the failure this branch exists for,
                # so keying on the record made the branch blind to its
                # own case. The DECLARED ``spec.output_path`` is what
                # the worker said it would write, and the bus checks it
                # on disk before it asks anybody for a hand-off.
                #
                # Live symptom: the BlueWave job sat in qc_review for
                # hours with a 23 KB deliverable on disk that no
                # reviewer was ever told about.
                # v2.2.352. THE SAME TWO RULES THE in_progress PHASE
                # HAS.
                #
                # A piece that is READY -- planned, dispatched, never
                # picked up -- and a piece BLOCKED on a dependency that
                # can never pass are jobs nobody is doing. The delivery
                # gate skips the job for a READY or BLOCKED piece, so a
                # job that has one can neither ship nor fail -- and this
                # branch ended in ``continue``, so the detector never saw
                # either case in the qc_review phase.
                #
                # Live proof -- the Beacon & Form eval job (6fc6d094),
                # 2026-11-25: the last piece of the job sat in ``ready``
                # with no deliverable path and no verdict, and nothing was
                # ever going to pick it up.
                subs_by_id = {str(s.get("id") or ""): s for s in subs}
                ready = [s for s in parent_subs
                         if str(s.get("state")) == "ready"
                         and _dependencies_met(s, subs_by_id)
                         and not _owns_a_folder(s)]
                if ready:
                    changed = phase_changed_at(t)
                    waited = now - changed if changed else 0.0
                    if changed and waited >= stall_seconds:
                        out.append({
                            "task_id": str(t.get("id") or ""),
                            "phase": phase,
                            "role": str(ready[0].get("assigned_to") or "") or "COO",
                            "reason": "the subtask was never started",
                            "waited": waited,
                            "redispatch_subtask": True,
                            "redispatch_ready": True,
                        })
                        continue
                blocked = [s for s in parent_subs
                           if str(s.get("state")) == "blocked"
                           and _has_dead_dependency(s, subs_by_id)
                           and not _owns_a_folder(s)]
                if blocked:
                    changed = phase_changed_at(t)
                    waited = now - changed if changed else 0.0
                    if changed and waited >= stall_seconds:
                        out.append({
                            "task_id": str(t.get("id") or ""),
                            "phase": phase,
                            "role": "COO",
                            "reason": "the plan is blocked",
                            "waited": waited,
                        })
                        continue
                running = [s for s in parent_subs
                           if str(s.get("state")) == "running"
                           and (s.get("deliverable_path")
                                or piece_output_path(s.get("spec") or {}))]
                # v2.2.345. A RUNNING PIECE WITH NO FILE IS A DROPPED
                # WORKER -- AND IN THIS PHASE NOTHING ELSE COVERS IT.
                #
                # The rule below ("a running piece that HAS a file means
                # the worker wrote it and never handed it over") left the
                # other case alone ON PURPOSE, because "the in_progress
                # rule already covers it". It does not: that rule reads
                # the PHASE, and a job whose phase has moved on to
                # qc_review is covered by nothing at all.
                #
                # Live proof -- the Beacon & Form eval job (c7bee7d6),
                # measured 2026-11-24: the job sat in qc_review with one
                # piece `running`, with no deliverable path and no declared
                # path. The delivery gate refused to ship (a piece QC has
                # not ruled on) and this detector saw nothing to do, so
                # the job sat for 55 minutes with a complete, QC-passed
                # deliverable on disk and nobody able to ship it.
                #
                # So: a running piece with NO file and NO declared path is
                # a worker that dropped its assignment. It is re-asked,
                # measured by its OWN age (v2.2.201), so a worker that
                # started a moment ago is never disturbed.
                dropped = [s for s in parent_subs
                           if str(s.get("state")) == "running"
                           and not s.get("deliverable_path")
                           and not piece_output_path(s.get("spec") or {})]
                if dropped:
                    _since = 0.0
                    for s in dropped:
                        try:
                            _t = float(s.get("updated_at")
                                       or s.get("created_at") or 0.0)
                        except (TypeError, ValueError):
                            _t = 0.0
                        if _t:
                            _since = max(_since, _t)
                    _age = (now - _since) if _since else 0.0
                    if _since and _age >= stall_seconds:
                        out.append({
                            "task_id": str(t.get("id") or ""),
                            "phase": phase,
                            "role": (str(dropped[0].get("assigned_to") or "")
                                      or "QC"),
                            "reason": "the worker dropped its assignment",
                            "waited": waited,
                            "redispatch_subtask": True,
                        })
                # v2.2.201. A PIECE THAT JUST STARTED IS NOT A STALL.
                #
                # This rule measured the age of the JOB's phase and
                # called every running piece a stall. The job's phase is
                # OLDER than the piece: the piece was created after the
                # job entered qc_review, so a worker that had been
                # working for eleven seconds was measured against a
                # phase that was hours old -- and the watchdog called it
                # "the worker never handed the file to the QC" and
                # superseded it.
                #
                # Live proof -- the Neuragreet web-app job (13f6a6c9):
                # six new pieces every thirty seconds, each one
                # superseding the worker that was eleven seconds into
                # its turn.
                #
                # The worker is measured by its OWN age now: a piece
                # that has not been running for the stall window has
                # not had the chance to hand anything over yet.
                #
                # v2.2.203. A piece whose record carries NO timestamp
                # cannot be called young: we do not know when it started,
                # so the job's phase age stands, exactly as it did before.
                # The new rule only speaks when it has something to
                # measure.
                piece_age: float | None = None
                for s in running:
                    since = float(s.get("updated_at") or s.get("created_at") or 0.0)
                    if since:
                        age = now - since
                        piece_age = age if piece_age is None else max(piece_age, age)
                started_young = (piece_age is not None
                                 and piece_age < stall_seconds)
                if (running and waited >= stall_seconds
                        and not started_young):
                    out.append({
                        "task_id": str(t.get("id") or ""),
                        "phase": phase,
                        "role": str(running[0].get("assigned_to") or "") or "QC",
                        "reason": "the worker never handed the file to the QC",
                        "waited": waited,
                        "redispatch_subtask": True,
                        "redispatch_with_file": True,
                    })
                continue
        if waited < stall_seconds:
            continue
        out.append({
            "task_id": str(t.get("id") or ""),
            "phase": phase,
            "role": role,
            "reason": reason,
            "waited": waited,
        })
    return out
