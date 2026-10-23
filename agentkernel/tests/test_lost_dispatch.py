"""A dispatch that was LOST must be re-dispatched (v2.2.81).

Live symptom: the Tico Coffee job (``fd52ea79``). The customer asked for
a change to the delivered landing page, so the kernel created a revision
subtask and dispatched it. Then a deploy interrupted the worker's turn.
The revision piece stayed ``READY`` and the job -- which the change
request had re-opened -- could neither finish nor fail:

* the auto-deliver watchdog SKIPS a job that has a READY subtask;
* the stall watchdog had no case for a READY piece at all: it looked at
  RUNNING pieces (the worker that dropped its assignment) and at FAILED
  ones (the COO that owes a revision), and a piece that was planned,
  dispatched, and never picked up fell between them.

So the piece sat READY for ever. The customer had asked for a change and
the company had gone quiet.

The rule: **a READY piece with nobody working on it means the dispatch
was lost.** Re-dispatch it.

Two things had to be true for that to work:

1. the watchdog's orphan filter must not drop the piece. It dropped every
   piece the locked plan does not name -- but the kernel creates the
   revision piece AFTER the plan is locked, on purpose. The reconciler
   already had the right rule ("created after the plan" is not an
   orphan); the watchdog had a different one. One rule, one module.

2. the "already has a deliverable" skip must not drop it either. A
   revision piece carries the path of the PREVIOUS version -- the file it
   is meant to replace. There is nothing to hand over yet.

These tests fail on the old code.
"""
from __future__ import annotations

import asyncio
import tempfile
import time
import unittest
from pathlib import Path

from agentkernel.bus import MessageBus
from agentkernel.stall import stalled_tasks
from agentkernel.task import Subtask, SubtaskState, Task
from agentkernel.task_store import TaskStore


def _task(task_id: str = "t1", state: str = "in_progress",
          changed_at: float = 1000.0) -> dict:
    return {"id": task_id, "state": state, "title": "a job",
            "created_by": "OWNER", "updated_at": changed_at,
            "history": [{"at": changed_at, "from": "submitted",
                         "to": state, "by": "kernel", "note": "planned"}]}


def _sub(sid: str = "s1", state: str = "ready",
         assigned: str = "Programmer", depends_on: list | None = None,
         deliverable_path: str = "") -> dict:
    return {"id": sid, "parent_id": "t1", "state": state,
            "assigned_to": assigned, "final": True,
            "last_verdict": "", "deliverable_path": deliverable_path,
            "depends_on": depends_on or [],
            "title": "the page", "spec": {}}


class TestAReadyPieceIsAStall(unittest.TestCase):
    """A READY piece with nobody working on it is a lost dispatch."""

    def test_a_ready_piece_with_nobody_working_is_a_stall(self):
        """THE DEFECT: the watchdog had no case for a READY piece."""
        out = stalled_tasks([_task()], [_sub(state="ready")],
                            now=1000.0 + 4000.0, stall_seconds=420.0)
        self.assertTrue(
            out, "the dispatch was lost: the piece is READY, nobody is "
                 "working on it, and nobody was told")
        self.assertEqual("the subtask was never started", out[0]["reason"])
        self.assertEqual("Programmer", out[0]["role"])

    def test_the_stall_item_asks_for_a_ready_redispatch(self):
        """The recovery must say it is a READY piece, not a running one."""
        out = stalled_tasks([_task()], [_sub(state="ready")],
                            now=1000.0 + 4000.0, stall_seconds=420.0)
        self.assertTrue(out)
        self.assertTrue(out[0].get("redispatch_subtask"))
        self.assertTrue(out[0].get("redispatch_ready"),
                        "the recovery did not say the piece is READY, so the "
                        "watchdog would not re-dispatch it")

    def test_a_ready_piece_waiting_on_a_dependency_is_not_a_stall(self):
        """A piece that is WAITING is not a lost dispatch.

        READY means "dependencies passed, waiting for a worker". If the
        table says a dependency has not passed, the piece is waiting --
        and re-dispatching it would start work the kernel is not ready
        to start.
        """
        out = stalled_tasks(
            [_task()],
            [_sub(sid="s1", state="ready", depends_on=["s2"]),
             _sub(sid="s2", state="running")],
            now=1000.0 + 4000.0, stall_seconds=420.0)
        self.assertEqual(
            [], [o for o in out
                 if o.get("reason") == "the subtask was never started"],
            "a piece waiting on its dependency was treated as a lost "
            "dispatch")

    def test_a_running_piece_is_not_a_ready_stall(self):
        """A worker that IS working is not a lost dispatch."""
        out = stalled_tasks([_task()], [_sub(state="running")],
                            now=1000.0 + 4000.0, stall_seconds=420.0)
        self.assertEqual(
            [], [o for o in out
                 if o.get("reason") == "the subtask was never started"])

    def test_a_healthy_job_is_not_a_stall(self):
        out = stalled_tasks([_task(state="delivered")],
                            [_sub(state="passed")],
                            now=1000.0 + 4000.0, stall_seconds=420.0)
        self.assertEqual([], out)


class TestTheWatchdogRedispatchesTheLostPiece(unittest.TestCase):
    """The kernel's OWN piece (a customer change request) must survive."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.bus = MessageBus(self.root / "messages.jsonl")
        self.bus._company_id = "co-test"
        self.store = TaskStore(self.root / "tasks.json")
        self.bus.set_task_store(self.store)
        self.bus._task_lookup_fn = self.store.get
        self.task = Task.new("job-1", spec={}, created_by="test")
        self.store.save(self.task)

    def tearDown(self) -> None:
        self.bus.close()
        self.tmp.cleanup()

    def _piece(self, role: str, state: SubtaskState, created_at: float,
               *, final: bool = False, deliverable_path: str = "",
               spec: dict | None = None) -> Subtask:
        s = Subtask.new(self.task.id, role, f"the {role} piece",
                        spec if spec is not None else {},
                        final=final)
        s.state = state
        s.created_at = created_at
        s.updated_at = created_at
        s.deliverable_path = deliverable_path
        return s

    def _revision_job(self) -> Subtask:
        """The Tico Coffee case: v1 shipped, then a change request.

        The plan names the piece that produced v1. The kernel then
        created the revision piece -- AFTER the plan was locked -- and
        it carries v1's path, because the new version replaces that
        file.
        """
        now = time.time()
        planned = self._piece("Programmer", SubtaskState.SUPERSEDED,
                              now - 900, final=True,
                              deliverable_path="jobs/job-1/index.html")
        planned.spec = {"output_path": "jobs/job-1/index.html"}
        revision = self._piece(
            "Programmer", SubtaskState.READY, now, final=True,
            deliverable_path="jobs/job-1/index.html",
            spec={"output_path": "jobs/job-1/index.html",
                  "change_request": "cr-1",
                  "change_note": "centre the image"})
        self.store._subtasks[planned.id] = planned
        self.store._subtasks[revision.id] = revision
        self.store._save_subtasks()
        self.bus._existing_plans[self.task.id] = [
            {"subtask_id": planned.id, "title": "the page",
             "assigned_to": "Programmer", "final": True}]
        return revision

    def _redispatch(self) -> list:
        # The recovery is called the way the watchdog calls it. The
        # ``include_ready`` flag is new (v2.2.81), so it is passed only
        # when the kernel supports it -- otherwise the test would fail
        # on a TYPE ERROR instead of on the behaviour, and a test that
        # fails for the wrong reason proves nothing.
        import inspect

        kwargs = {"redispatch": True, "with_file": False}
        try:
            if "include_ready" in inspect.signature(
                    self.bus._publish_stall_recovery).parameters:
                kwargs["include_ready"] = True
        except (TypeError, ValueError):
            pass
        loop = asyncio.new_event_loop()
        try:
            return loop.run_until_complete(self.bus._publish_stall_recovery(
                self.task.id, "Programmer", "the subtask was never started",
                **kwargs))
        finally:
            loop.close()

    def _sent_to(self, role: str = "Programmer") -> list:
        return [m.body.get("subtask_id")
                for m in self.bus.replay(limit=100) if m.to_role == role]

    def test_the_revision_piece_is_re_dispatched(self) -> None:
        """THE DEFECT: the watchdog dropped the piece.

        The plan does not name it (the kernel created it after the plan
        was locked) and the watchdog's filter dropped every piece the
        plan does not name. The piece sat READY for ever.
        """
        revision = self._revision_job()
        self._redispatch()
        self.assertIn(
            revision.id, self._sent_to(),
            "the lost dispatch was not re-dispatched: the piece is READY, "
            "nobody is working on it, and the customer asked for a change")

    def test_the_re_dispatched_piece_moves_to_running(self) -> None:
        """The state must say what is true.

        Otherwise the job has a piece that is "ready" and a worker
        working on it, and the next watchdog pass sees a contradiction.
        """
        revision = self._revision_job()
        self._redispatch()
        piece = self.store.get_subtask(revision.id)
        self.assertEqual(
            SubtaskState.RUNNING, piece.state,
            "the re-dispatched piece is still READY: the record says the "
            "work never started while a worker is doing it")

    def test_a_ready_piece_with_the_previous_version_path_is_re_dispatched(self):
        """THE SECOND DEFECT: the "already has a deliverable" skip.

        A revision piece carries the path of the version it replaces.
        The skip is about a FINISHED artifact -- there is nothing to
        hand over yet, so the piece must not be dropped.
        """
        revision = self._revision_job()
        self.assertTrue(revision.deliverable_path,
                        "the fixture must carry the previous version's path")
        self._redispatch()
        self.assertIn(
            revision.id, self._sent_to(),
            "the piece that carries the previous version's path was "
            "dropped, so the customer's change could never be worked on")

    def test_an_orphan_piece_is_still_not_re_dispatched(self) -> None:
        """THE OLD CASE MUST KEEP WORKING (v2.2.66).

        A RUNNING piece that the locked plan does not name is the live
        failure that made the watchdog steal the worker pool from the
        job the customer was waiting for. The new exception is for the
        states the reconciler would have superseded -- a running piece
        is not one of them.
        """
        now = time.time()
        planned = self._piece("Programmer", SubtaskState.SUPERSEDED,
                              now - 900, final=True)
        orphan = self._piece("Programmer", SubtaskState.RUNNING, now - 600,
                             final=True)
        self.store._subtasks[planned.id] = planned
        self.store._subtasks[orphan.id] = orphan
        self.store._save_subtasks()
        self.bus._existing_plans[self.task.id] = [
            {"subtask_id": planned.id, "title": "the page",
             "assigned_to": "Programmer", "final": True}]
        self._redispatch()
        self.assertNotIn(
            orphan.id, self._sent_to(),
            "the watchdog re-dispatched a running piece the locked plan does "
            "not name, so it stole the worker pool from the job the "
            "customer was waiting for")

    def test_the_plans_own_piece_is_still_re_dispatched(self) -> None:
        """THE OLD CASE MUST KEEP WORKING: the rule must not stop the
        watchdog doing its job."""
        now = time.time()
        planned = self._piece("Programmer", SubtaskState.RUNNING, now - 600,
                              final=True)
        self.store._subtasks[planned.id] = planned
        self.store._save_subtasks()
        self.bus._existing_plans[self.task.id] = [
            {"subtask_id": planned.id, "title": "the page",
             "assigned_to": "Programmer", "final": True}]
        self._redispatch()
        self.assertIn(planned.id, self._sent_to())


if __name__ == "__main__":
    unittest.main()
