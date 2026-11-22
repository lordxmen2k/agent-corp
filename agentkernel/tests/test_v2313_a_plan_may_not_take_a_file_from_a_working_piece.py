"""A PLAN MAY NOT TAKE A FILE AWAY FROM A PIECE THAT IS WORKING ON IT.

v2.2.313. Found LIVE, in the customer's own job (company ``b0882d0f5ac3``,
job ``44c4247c-b201-4c5f-aa68-6a773cb85135``), measured on the deployed
v2.2.312 build on 2026-11-22.

The job was resumed in place at 01:37 and twenty pieces went to work on
the files it still owed. At 01:51:38 the delivery gate asked the COO to
re-plan the job (ask 3 of 3), and at 01:52:12 the plan that came back
superseded TWENTY pieces:

    submit_plan: superseded subtask 14805134 (replaced by a revision)
    ... twenty of them, one per running piece ...

and a minute later every one of those workers was told:

    turn complete: Programmer's subtask 087ba30b is superseded; ending
    turn.

    turn ended after stop reason: your subtask is superseded; there is
    nothing left to do on it (Programmer)

So the re-plan threw away twenty files' worth of work in flight. The
job's file count did not move for fifteen minutes, and the round
repeated: a piece failed, the gate asked again, the plan took the work
away again.

Two things were wrong, and they are two halves of ONE contract:

* **the gate asked** -- a job with one failed piece and twenty pieces
  in flight is not a job that needs a new plan; it is a job that needs
  its workers to finish. The ask waits for the job to be quiet.
* **the plan took the file** -- v2.2.202 already said "a file a running
  piece owns is not owed work", and the KERNEL'S OWN rescue plan obeys
  it. The MODEL's plan did not, and two paths that disagree about one
  contract is how a job loses its work.

These tests fail on the old tree, on the ASSERTION and not on an import:
the old tree superseded the running piece and the worker was told there
was nothing left to do on it.
"""

from __future__ import annotations

import asyncio
import os
import tempfile
import unittest
from pathlib import Path

from agentkernel.bus import MessageBus
from agentkernel.task import Subtask, SubtaskState, Task
from agentkernel.task_store import TaskStore
from agentkernel.tools import ToolContext


class _StubState:
    def __init__(self) -> None:
        self.calls: list[dict] = []


class TestAPlanMayNotTakeAFileFromAWorkingPiece(unittest.TestCase):
    """A plan may not plan a file a worker is writing."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.cid = "co-livework"
        self._old_data = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)

        self.store = TaskStore(self.root / "companies" / self.cid / "tasks.json")
        self.task = Task.new("job", spec={}, created_by="test")
        self.store.save(self.task)

        self.job_dir = (self.root / "companies" / self.cid / "workspace"
                        / "jobs" / self.task.id)
        self.job_dir.mkdir(parents=True, exist_ok=True)

        # The piece that is WORKING: it owns compose.yaml and it is
        # writing it right now.
        self.working = Subtask.new(
            parent_id=self.task.id, assigned_to="Programmer",
            title="compose.yaml -- owed by the job (no owner)",
            spec={"output_path": "jobs/%s/compose.yaml" % self.task.id})
        self.working.transition(SubtaskState.RUNNING, by="harness")
        self.store.save_subtask(self.working)

        # A piece that FAILED: its file needs new work, and the plan must
        # be allowed to plan it.
        self.failed = Subtask.new(
            parent_id=self.task.id, assigned_to="Programmer",
            title="backend/src/server.ts",
            spec={"output_path": "jobs/%s/backend/src/server.ts" % self.task.id})
        self.failed.transition(SubtaskState.RUNNING, by="harness")
        self.failed.transition(SubtaskState.IN_QC, by="Programmer")
        self.failed.transition(SubtaskState.FAILED, by="QC", note="the file is not there")
        self.failed.last_verdict = "fail"
        self.failed.last_notes = "the file is not there"
        self.store.save_subtask(self.failed)

        self.bus = MessageBus(self.root / "messages.jsonl")
        self.bus._company_id = self.cid
        self.bus._task_store = self.store
        self.bus._task_lookup_fn = self.store.get
        self.ceo_inbox = self.bus.subscribe("CEO")
        # The company's roster IS its subscribers: the kernel refuses a
        # plan that names a role this company has no agent for.
        self.bus.subscribe("Programmer")

    def tearDown(self) -> None:
        self.bus.close()
        if self._old_data is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old_data
        self.tmp.cleanup()

    # -- helpers ----------------------------------------------------------

    def _ctx(self, role: str = "COO") -> ToolContext:
        return ToolContext(
            role=role, company_id=self.cid, bus=self.bus, tasks=self.store,
            state=_StubState(), meter=None, current_task_id=self.task.id)

    def _plan(self, items: list[dict]) -> dict:
        from agentkernel.tools import _submit_plan
        os.environ["AGENT_CORP_DATA"] = str(self.root)
        loop = asyncio.new_event_loop()
        try:
            return loop.run_until_complete(
                _submit_plan.fn({"task_id": self.task.id, "subtasks": items},
                                self._ctx("COO")))
        finally:
            loop.close()

    def _piece(self, piece_id: str) -> Subtask:
        return self.store.get_subtask(piece_id)

    # -- the checks -------------------------------------------------------

    def test_the_working_piece_is_not_superseded(self):
        """THE LIVE CASE: the plan named twenty RUNNING pieces as the
        pieces it replaces, and every one of them was thrown away."""
        self._plan([{
            "title": "compose.yaml -- owed by the job (no owner)",
            "assigned_to": "Programmer",
            "spec": {"revision_of": self.working.id,
                     "output_path": "jobs/%s/compose.yaml" % self.task.id},
        }])
        self.assertNotEqual(
            SubtaskState.SUPERSEDED, self._piece(self.working.id).state,
            "the plan superseded the piece that was WRITING the file: the "
            "worker was told there was nothing left to do on it and the "
            "work was thrown away")
        self.assertEqual(
            SubtaskState.RUNNING, self._piece(self.working.id).state,
            "the working piece must keep working")

    def test_the_plan_does_not_create_a_second_owner_of_the_file(self):
        """One file, one owner (v2.2.196)."""
        self._plan([{
            "title": "compose.yaml -- owed by the job (no owner)",
            "assigned_to": "Programmer",
            "spec": {"revision_of": self.working.id,
                     "output_path": "jobs/%s/compose.yaml" % self.task.id},
        }])
        owners = [s for s in self.store.all_subtasks(parent_id=self.task.id)
                  if str((s.spec or {}).get("output_path") or "").endswith(
                      "compose.yaml")
                  and s.state != SubtaskState.SUPERSEDED]
        self.assertEqual(
            1, len(owners),
            "the file has %d live owners: a file that is being worked on "
            "must have exactly one" % len(owners))

    def test_the_counter_moves(self):
        before = self.bus.crutch_counters.get("plan_dropped_for_live_work", 0)
        self._plan([{
            "title": "compose.yaml -- owed by the job (no owner)",
            "assigned_to": "Programmer",
            "spec": {"revision_of": self.working.id,
                     "output_path": "jobs/%s/compose.yaml" % self.task.id},
        }])
        after = self.bus.crutch_counters.get("plan_dropped_for_live_work", 0)
        self.assertEqual(
            before + 1, after,
            "the dropped item was not counted: the operator cannot see a "
            "plan that tried to take a file that was being worked on")

    def test_a_failed_piece_is_still_replaced(self):
        """THE OLD CASE MUST NOT CHANGE: the work a FAILED piece owes is
        still planned."""
        out = self._plan([{
            "title": "backend/src/server.ts",
            "assigned_to": "Programmer",
            "spec": {"revision_of": self.failed.id,
                     "output_path": "jobs/%s/backend/src/server.ts" % self.task.id},
        }])
        self.assertNotEqual("error", out.get("error"), out)
        live = [s for s in self.store.all_subtasks(parent_id=self.task.id)
                if str((s.spec or {}).get("output_path") or "").endswith(
                    "backend/src/server.ts")
                and s.state != SubtaskState.SUPERSEDED]
        self.assertEqual(
            1, len(live),
            "the replacement for the failed piece was not planned: %r" % out)
        self.assertNotEqual(
            self.failed.id, live[0].id,
            "the failed piece was REUSED instead of replaced")

    def test_a_plan_for_a_file_nobody_works_on_is_untouched(self):
        """THE OLD CASE MUST NOT CHANGE: the plan of a job with nothing in
        flight is planned as it was."""
        out = self._plan([{
            "title": "backend/src/server.ts",
            "assigned_to": "Programmer",
            "spec": {"revision_of": self.failed.id,
                     "output_path": "jobs/%s/backend/src/server.ts" % self.task.id},
        }, {
            "title": "frontend/src/main.tsx",
            "assigned_to": "Programmer",
            "spec": {"output_path": "jobs/%s/frontend/src/main.tsx" % self.task.id},
        }])
        self.assertNotEqual("error", out.get("error"), out)
        live = [s for s in self.store.all_subtasks(parent_id=self.task.id)
                if str((s.spec or {}).get("output_path") or "").endswith(
                    "frontend/src/main.tsx")
                and s.state != SubtaskState.SUPERSEDED]
        self.assertEqual(
            1, len(live),
            "a file nobody was working on was dropped from the plan: %r -- "
            "pieces: %r" % (
                out, [(str(s.id)[:8], str(s.state),
                       str((s.spec or {}).get("output_path") or "")[-30:],
                       str(s.title)[:30])
                      for s in self.store.all_subtasks(
                          parent_id=self.task.id)]))


class TestTheGateDoesNotAskWhileTheJobIsWorking(unittest.TestCase):
    """A job that is still working is not asked to re-plan."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.cid = "co-gate"
        self._old_data = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)
        self.store = TaskStore(self.root / "companies" / self.cid / "tasks.json")
        self.task = Task.new("job", spec={}, created_by="test")
        self.store.save(self.task)
        self.bus = MessageBus(self.root / "messages.jsonl")
        self.bus._company_id = self.cid
        self.bus._task_store = self.store
        self.bus._task_lookup_fn = self.store.get
        self.coo_inbox = self.bus.subscribe("COO")

    def tearDown(self) -> None:
        self.bus.close()
        if self._old_data is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old_data
        self.tmp.cleanup()

    def _asks(self) -> int:
        n = 0
        while not self.coo_inbox.empty():
            msg = self.coo_inbox.get_nowait()
            body = msg.body if isinstance(msg.body, dict) else {}
            if "Revision needed" in str(body.get("text") or ""):
                n += 1
        return n

    def test_the_gate_asks_the_coo_when_the_job_is_quiet(self):
        """THE OLD CASE MUST NOT CHANGE: a job with a failed piece and
        nothing in flight IS asked to re-plan."""
        sub = Subtask.new(
            parent_id=self.task.id, assigned_to="Programmer",
            title="compose.yaml",
            spec={"output_path": "jobs/%s/compose.yaml" % self.task.id})
        sub.transition(SubtaskState.RUNNING, by="harness")
        sub.transition(SubtaskState.IN_QC, by="Programmer")
        sub.transition(SubtaskState.FAILED, by="QC", note="the file is not there")
        sub.last_verdict = "fail"
        self.store.save_subtask(sub)

        import asyncio
        loop = asyncio.new_event_loop()
        try:
            loop.run_until_complete(
                self.bus._request_a_replan_for_failed_pieces(self.task.id))
        finally:
            loop.close()
        self.assertEqual(
            1, self._asks(),
            "a job with a failed piece and nothing in flight was NOT asked "
            "to re-plan")

    def test_the_gate_does_not_ask_while_the_job_is_working(self):
        """THE LIVE CASE: the ask fired while twenty pieces were running,
        and the plan it produced threw their work away."""
        working = Subtask.new(
            parent_id=self.task.id, assigned_to="Programmer",
            title="backend/src/server.ts",
            spec={"output_path": "jobs/%s/backend/src/server.ts" % self.task.id})
        working.transition(SubtaskState.RUNNING, by="harness")
        self.store.save_subtask(working)

        failed = Subtask.new(
            parent_id=self.task.id, assigned_to="Programmer",
            title="compose.yaml",
            spec={"output_path": "jobs/%s/compose.yaml" % self.task.id})
        failed.transition(SubtaskState.RUNNING, by="harness")
        failed.transition(SubtaskState.IN_QC, by="Programmer")
        failed.transition(SubtaskState.FAILED, by="QC", note="the file is not there")
        failed.last_verdict = "fail"
        self.store.save_subtask(failed)

        import asyncio
        loop = asyncio.new_event_loop()
        try:
            loop.run_until_complete(
                self.bus._request_a_replan_for_failed_pieces(self.task.id))
        finally:
            loop.close()
        self.assertEqual(
            0, self._asks(),
            "the COO was asked to re-plan a job that was still WORKING: the "
            "plan would take the files away from the workers writing them")


if __name__ == "__main__":
    unittest.main()
