"""A plan the COO has replaced must not keep the job hostage.

v2.2.57. Live symptom on the first landing-page run (task ``f409f69e``,
Tico Coffee Roasters). The subtask table held five pieces::

    SUB 61996404 ready      Designer    <- from a plan that was replaced
    SUB 211dc863 ready      Copywriter  <- from a plan that was replaced
    SUB 24fdd2bd failed     Programmer  <- from a plan that was replaced
    SUB d4c7cc51 superseded Programmer  <- replaced by a revision
    SUB fb4b4053 running    Programmer  <- the current plan

Three of those belong to a plan the COO had already replaced, and they
held two permanent conditions:

* the auto-deliver watchdog refused to ship the job -- "has FAILED
  subtask", plus the two ``ready`` pieces -- and it re-checked every 15
  seconds, forever;
* the ``ready`` pieces would never be dispatched, because the plan is
  locked and only a plan dispatches workers.

So the job could neither finish nor fail, and the operator saw nothing
but a log line repeating.

The kernel had TWO copies of the plan and enforced only one of them:
the locked plan (``MessageBus._existing_plans``) names the pieces that
are the job, while the subtask table holds every piece ever created.
The delivery gate read the second one.

The fix: **the plan that is locked is the plan that is enforced.** A
piece the current plan does not name, that cannot move on its own, and
that was created BEFORE the plan, is an orphan and is superseded.

These tests fail on the old code.
"""
from __future__ import annotations

import asyncio
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import patch

from agentkernel.bus import MessageBus
from agentkernel.task import Subtask, SubtaskState, Task, TaskState
from agentkernel.task_store import TaskStore

try:
    from agentkernel import plan_reconcile
except ImportError:  # the OLD code: there is no reconciler yet
    plan_reconcile = None  # type: ignore[assignment]


def _piece(parent_id: str, role: str, state: SubtaskState,
           created_at: float, *, final: bool = False,
           deliverable_path: str = "") -> Subtask:
    s = Subtask.new(parent_id, role, f"the {role} piece", {}, final=final)
    s.state = state
    s.created_at = created_at
    s.updated_at = created_at
    s.deliverable_path = deliverable_path
    return s


class TestTheReconcilerExists(unittest.TestCase):
    def test_the_kernel_has_a_plan_reconciler(self) -> None:
        self.assertIsNotNone(plan_reconcile,
                             "the kernel has no plan reconciler, so a piece "
                             "the COO replaced keeps blocking the job forever")


class TestWhichPiecesAreOrphans(unittest.TestCase):
    """The rule, on the pure module."""

    def setUp(self) -> None:
        if plan_reconcile is None:
            self.skipTest("no reconciler on the old code")
        self.now = time.time()
        self.current = _piece("job-1", "Programmer", SubtaskState.RUNNING,
                              self.now - 10)
        self.plan = [{"subtask_id": self.current.id, "title": "the page",
                      "assigned_to": "Programmer", "final": True}]

    def test_a_ready_piece_from_an_earlier_plan_is_an_orphan(self) -> None:
        old = _piece("job-1", "Designer", SubtaskState.READY, self.now - 500)
        orphans = plan_reconcile.orphan_subtasks(self.plan, [old, self.current])
        self.assertEqual([s.id for s in orphans], [old.id])

    def test_a_failed_piece_from_an_earlier_plan_is_an_orphan(self) -> None:
        old = _piece("job-1", "Programmer", SubtaskState.FAILED, self.now - 500)
        orphans = plan_reconcile.orphan_subtasks(self.plan, [old, self.current])
        self.assertEqual([s.id for s in orphans], [old.id])

    def test_a_blocked_piece_from_an_earlier_plan_is_an_orphan(self) -> None:
        old = _piece("job-1", "Copywriter", SubtaskState.BLOCKED, self.now - 500)
        orphans = plan_reconcile.orphan_subtasks(self.plan, [old, self.current])
        self.assertEqual([s.id for s in orphans], [old.id])

    def test_a_piece_of_the_current_plan_is_not_an_orphan(self) -> None:
        orphans = plan_reconcile.orphan_subtasks(self.plan, [self.current])
        self.assertEqual(orphans, [])

    def test_a_running_piece_from_an_earlier_plan_is_kept(self) -> None:
        """Work in flight is not an orphan -- the plan may have dropped it,
        but it is still running and its output may be part of the job."""
        busy = _piece("job-1", "Designer", SubtaskState.RUNNING, self.now - 500)
        orphans = plan_reconcile.orphan_subtasks(self.plan, [busy, self.current])
        self.assertEqual(orphans, [])

    def test_a_passed_piece_from_an_earlier_plan_is_kept(self) -> None:
        """The QC's verdict on it is real."""
        done = _piece("job-1", "Designer", SubtaskState.PASSED, self.now - 500,
                      deliverable_path="jobs/job-1/design.md")
        orphans = plan_reconcile.orphan_subtasks(self.plan, [done, self.current])
        self.assertEqual(orphans, [])

    def test_a_piece_added_after_the_plan_is_kept(self) -> None:
        """A worker asked for more work AFTER the plan was locked. That
        piece was added on purpose; it is not residue."""
        late = _piece("job-1", "Researcher", SubtaskState.READY, self.now + 60)
        orphans = plan_reconcile.orphan_subtasks(self.plan, [late, self.current])
        self.assertEqual(orphans, [])

    def test_no_plan_reconciles_nothing(self) -> None:
        old = _piece("job-1", "Designer", SubtaskState.READY, self.now - 500)
        self.assertEqual(plan_reconcile.orphan_subtasks(None, [old]), [])
        self.assertEqual(plan_reconcile.orphan_subtasks([], [old]), [])

    def test_a_plan_whose_pieces_are_missing_reconciles_nothing(self) -> None:
        """Without the plan's pieces we cannot tell residue from a piece
        added on purpose, so we must not guess."""
        old = _piece("job-1", "Designer", SubtaskState.READY, self.now - 500)
        plan = [{"subtask_id": "not-in-the-table", "title": "x",
                 "assigned_to": "Programmer", "final": True}]
        self.assertEqual(plan_reconcile.orphan_subtasks(plan, [old]), [])


class TestTheReconcilerMutatesTheStore(unittest.TestCase):
    def setUp(self) -> None:
        if plan_reconcile is None:
            self.skipTest("no reconciler on the old code")
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.store = TaskStore(Path(self.tmp.name) / "tasks.json")
        self.task = Task.new("job", spec={}, created_by="test")
        self.store.save(self.task)
        self.now = time.time()
        self.current = _piece(self.task.id, "Programmer", SubtaskState.RUNNING,
                              self.now - 10)
        self.plan = [{"subtask_id": self.current.id, "title": "the page",
                      "assigned_to": "Programmer", "final": True}]

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _add(self, sub: Subtask) -> Subtask:
        self.store._subtasks[sub.id] = sub
        self.store._save_subtasks()
        return sub

    def _state_of(self, sub_id: str) -> SubtaskState:
        return next(s.state for s in self.store.all_subtasks(parent_id=self.task.id)
                    if s.id == sub_id)

    def test_an_orphan_is_superseded(self) -> None:
        old = self._add(_piece(self.task.id, "Designer", SubtaskState.READY,
                               self.now - 500))
        self._add(self.current)
        out = plan_reconcile.reconcile(self.store, self.task.id, self.plan)
        self.assertIn(old.id, out)
        self.assertEqual(self._state_of(old.id), SubtaskState.SUPERSEDED)
        self.assertEqual(self._state_of(self.current.id), SubtaskState.RUNNING,
                         "the piece of the current plan must not be touched")

    def test_the_supersede_is_recorded_in_the_history(self) -> None:
        old = self._add(_piece(self.task.id, "Designer", SubtaskState.FAILED,
                               self.now - 500))
        self._add(self.current)
        plan_reconcile.reconcile(self.store, self.task.id, self.plan)
        stored = next(s for s in self.store.all_subtasks(parent_id=self.task.id)
                      if s.id == old.id)
        self.assertEqual(stored.state, SubtaskState.SUPERSEDED)
        self.assertTrue(stored.history, "the supersede must be recorded")
        self.assertEqual(stored.history[-1].get("to"), "superseded")


class TestTheWatchdogShipsAJobItsOrphanWasBlocking(unittest.TestCase):
    """The end-to-end symptom: the job that could neither ship nor fail."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.cid = "co-test"
        self.base = self.root / "companies" / self.cid
        (self.base / "workspace" / "jobs" / "job-1").mkdir(parents=True,
                                                           exist_ok=True)
        (self.base / "workspace" / "jobs" / "job-1" / "index.html").write_text(
            "<html><body>the page</body></html>", encoding="utf-8")
        self._old_data = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)
        self.bus = MessageBus(self.root / "messages.jsonl")
        self.bus._company_id = self.cid
        self.store = TaskStore(self.base / "tasks.json")
        self.bus.set_task_store(self.store)

    def tearDown(self) -> None:
        self.bus.close()
        if self._old_data is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = str(self._old_data)
        self.tmp.cleanup()

    def _write_disk(self) -> None:
        (self.base / "tasks.json").write_text(json.dumps({"tasks": [{
            "id": "job-1", "title": "a job", "spec": {},
            "state": "in_progress", "created_at": time.time() - 3600,
            "updated_at": time.time(), "created_by": "OWNER",
            "history": [],
        }]}), encoding="utf-8")

    def _put_in_store(self) -> None:
        t = Task(id="job-1", title="a job", spec={}, state=TaskState.IN_PROGRESS,
                 created_at=time.time() - 3600, updated_at=time.time(),
                 created_by="OWNER")
        self.store.save(t)
        now = time.time()
        # The current plan's piece: done, passed, file on disk.
        good = _piece("job-1", "Programmer", SubtaskState.PASSED, now - 30,
                      final=True, deliverable_path="jobs/job-1/index.html")
        good.last_verdict = "pass"
        self.store._subtasks[good.id] = good
        # The residue of the plan the COO replaced.
        for state, role in ((SubtaskState.FAILED, "Programmer"),
                            (SubtaskState.READY, "Designer"),
                            (SubtaskState.READY, "Copywriter")):
            old = _piece("job-1", role, state, now - 900)
            self.store._subtasks[old.id] = old
        self.store._save_subtasks()
        # The locked plan names ONLY the piece that is the job.
        self.bus.lock_plan("job-1", [{
            "subtask_id": good.id, "title": good.title,
            "assigned_to": good.assigned_to, "final": True,
        }])

    async def _one_tick(self) -> None:
        real_sleep = asyncio.sleep
        ticks = {"n": 0}

        async def fake_sleep(delay, *a, **k):
            if delay < 5:
                return await real_sleep(delay)
            ticks["n"] += 1
            if ticks["n"] > 1:
                raise asyncio.CancelledError()
            return await real_sleep(0)

        with patch("asyncio.sleep", fake_sleep):
            try:
                await self.bus._auto_deliver_watchdog()
            except asyncio.CancelledError:
                pass

    def test_the_job_ships_instead_of_spinning_forever(self) -> None:
        self._write_disk()
        self._put_in_store()
        asyncio.run(self._one_tick())
        self.assertEqual(
            self.store.get("job-1").state, TaskState.DELIVERED,
            "the job could not ship because a piece from a plan the COO "
            "had already replaced was still blocking the delivery gate")

    def test_the_orphans_are_superseded(self) -> None:
        self._write_disk()
        self._put_in_store()
        asyncio.run(self._one_tick())
        states = [s.state for s in self.store.all_subtasks(parent_id="job-1")]
        self.assertEqual(states.count(SubtaskState.SUPERSEDED), 3,
                         "the pieces the plan dropped must be superseded, "
                         "not left blocking the job")


class TestTheReplanReconcilesThePiecesItDropped(unittest.TestCase):
    """The rule runs at the moment the plan is locked, not only later."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.store = TaskStore(Path(self.tmp.name) / "tasks.json")
        self.task = Task.new("job", spec={}, created_by="test")
        self.store.save(self.task)
        self.bus = MessageBus(Path(self.tmp.name) / "messages.jsonl")

    def tearDown(self) -> None:
        self.bus.close()
        self.tmp.cleanup()

    def _ctx(self):
        from agentkernel.tools import ToolContext

        class _Stub:
            def __init__(self) -> None:
                self.calls: list[dict[str, Any]] = []

        return ToolContext(
            role="COO", company_id="c1", bus=self.bus, tasks=self.store,
            state=_Stub(), meter=None, current_task_id=self.task.id,
            current_subtask_id=None, turn_written_paths=set(),
        )

    def test_a_replan_drops_the_pieces_of_the_plan_it_replaces(self) -> None:
        from agentkernel.tools import _submit_plan
        now = time.time()
        # The residue of an earlier plan: two pieces that were never
        # dispatched, and one that failed.
        for state, role in ((SubtaskState.READY, "Designer"),
                            (SubtaskState.READY, "Copywriter"),
                            (SubtaskState.FAILED, "Programmer")):
            old = _piece(self.task.id, role, state, now - 900)
            self.store._subtasks[old.id] = old
        self.store._save_subtasks()

        loop = asyncio.new_event_loop()
        try:
            out = loop.run_until_complete(_submit_plan.fn({
                "task_id": self.task.id,
                "subtasks": [{
                    "title": "Build the page", "assigned_to": "Programmer",
                    "depends_on": [], "final": True,
                    "spec": {"output_path": "jobs/x/index.html"},
                }],
            }, self._ctx()))
        finally:
            loop.close()
        self.assertNotIn("error", out, f"the plan was refused: {out}")

        states = {s.state for s in self.store.all_subtasks(parent_id=self.task.id)}
        self.assertNotIn(SubtaskState.READY, states,
                         "the pieces of the replaced plan that were never "
                         "dispatched must not stay ready forever")
        self.assertNotIn(SubtaskState.FAILED, states,
                         "the failed piece of the replaced plan blocks the "
                         "delivery gate forever unless it is superseded")


class TestTheWatchdogOnlyWorksThePlan(unittest.TestCase):
    """v2.2.66: the watchdog must not work against the locked plan.

    The live failure: a job whose plan named a piece that had since
    been superseded kept a SECOND, running piece that no plan named.
    The watchdog re-dispatched that orphan every 18 minutes -- and
    because the company's workers are a shared pool, it pulled the
    Programmer away from the job the customer was actually waiting for.
    The other job's file was never written and both jobs stalled.
    """

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.cid = "co-test"
        self.bus = MessageBus(self.root / "messages.jsonl")
        self.bus._company_id = self.cid
        self.store = TaskStore(self.root / "tasks.json")
        self.bus.set_task_store(self.store)
        self.bus._task_lookup_fn = self.store.get
        self.task = Task.new("job-1", spec={}, created_by="test")
        self.store.save(self.task)

    def tearDown(self) -> None:
        self.bus.close()
        self.tmp.cleanup()

    def _pieces(self) -> tuple[Subtask, Subtask]:
        now = time.time()
        # The plan's piece -- already superseded.
        planned = _piece(self.task.id, "Programmer", SubtaskState.SUPERSEDED,
                         now - 900, final=True)
        planned.spec = {"output_path": "jobs/job-1/index.html"}
        # The orphan: running, and named by NO plan.
        orphan = _piece(self.task.id, "Programmer", SubtaskState.RUNNING,
                        now - 600, final=True)
        orphan.spec = {"output_path": "jobs/job-1/index.html"}
        self.store._subtasks[planned.id] = planned
        self.store._subtasks[orphan.id] = orphan
        self.store._save_subtasks()
        self.bus._existing_plans[self.task.id] = [
            {"subtask_id": planned.id, "title": "the page",
             "assigned_to": "Programmer", "final": True}]
        return planned, orphan

    def _redispatch(self) -> list:
        loop = asyncio.new_event_loop()
        try:
            return loop.run_until_complete(self.bus._publish_stall_recovery(
                self.task.id, "Programmer", "revision needed",
                redispatch=True, with_file=False))
        finally:
            loop.close()

    def test_an_orphan_piece_is_not_re_dispatched(self) -> None:
        _planned, orphan = self._pieces()
        self._redispatch()
        got = [m.body.get("subtask_id") for m in self.bus.replay(limit=100)
               if m.to_role == "Programmer"]
        self.assertNotIn(orphan.id, got,
                         "the watchdog re-dispatched a piece the locked plan "
                         "does not name, so it stole the worker pool from the "
                         "job the customer was waiting for")

    def test_a_job_with_no_plan_is_unchanged(self) -> None:
        """A job with no locked plan has nothing else to enforce."""
        _planned, orphan = self._pieces()
        self.bus._existing_plans.pop(self.task.id, None)
        self._redispatch()
        got = [m.body.get("subtask_id") for m in self.bus.replay(limit=100)
               if m.to_role == "Programmer"]
        self.assertIn(orphan.id, got,
                      "a job with no plan must still be re-dispatched, or it "
                      "would hang instead of failing")

    def test_the_plan_piece_is_still_re_dispatched(self) -> None:
        """The rule must not stop the watchdog doing its job."""
        planned, _orphan = self._pieces()
        planned.state = SubtaskState.RUNNING
        self.store.save_subtask(planned)
        self._redispatch()
        got = [m.body.get("subtask_id") for m in self.bus.replay(limit=100)
               if m.to_role == "Programmer"]
        self.assertIn(planned.id, got,
                      "the plan's own piece must still be re-dispatched")


if __name__ == "__main__":
    unittest.main()
