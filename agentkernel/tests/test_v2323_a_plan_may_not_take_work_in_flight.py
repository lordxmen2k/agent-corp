"""A PLAN MAY NOT TAKE WORK IN FLIGHT (v2.2.323).

Found LIVE, in the customer's own job (company ``b0882d0f5ac3``, job
``44c4247c-b201-4c5f-aa68-6a773cb85135``), measured on the deployed
v2.2.322 build on 2026-11-22.

WHAT HAPPENED
-------------

The job had been running for nine hours and had 734 pieces: 696 of them
SUPERSEDED, 26 FAILED and three READY. Its owed list had grown from TWO
files to SEVEN, and it could not ship.

The company's own log shows the round, at 15:23:10::

    submit_plan: superseded subtask c8b1d9cf (replaced by a revision)
    submit_plan: superseded subtask e858c669 (replaced by a revision)
    submit_plan: superseded subtask af4dc971 (replaced by a revision)

and, twelve seconds later, the workers that had just picked those pieces
up::

    turn complete: Programmer's subtask af4dc971 is superseded; ending turn.

    hand-off on disk REFUSED for 44c4247c: the piece e858c669 is a
    revision and the worker wrote nothing this turn, so the file at
    jobs/44c4247c-.../tests/e2e/flows.spec.ts is the old one. Telling the
    worker to redo the work.

    hand-off on disk REFUSED and CAPPED for 44c4247c: the worker did not
    redo the work the QC asked for after 3 refusals ... failing the piece
    so the COO can re-plan it

So the file was never written, the piece failed, the file was owed again,
the gate asked for a new plan, and the new plan took the next piece's work
away too. Nine hours, 696 superseded pieces, and the owed list grew.

WHY THE PLAN COULD DO IT
------------------------

v2.2.202 already said the rule: "a file a RUNNING piece owns is IN FLIGHT:
the job does not owe that file again". v2.2.313 applied it to the MODEL's
plan -- and the plan's filter counted only ``running`` and ``in_qc``.

A piece that is **READY** -- planned, waiting for a worker -- is not over
either. The plan superseded those, and the worker that picked one up a
second later was told "your subtask is superseded; there is nothing left
to do on it", having written nothing.

And the v2.2.263 path -- "a new piece takes the file from the piece that
owns it" -- already refused to supersede a piece that was still working.
So the two paths disagreed about ONE contract, and the disagreeing one is
the one that threw the work away.

THE RULES
---------

1. **A piece that is not over owns its file.** READY, RUNNING, IN_QC and
   BLOCKED pieces are not over. A plan may not replace one, and the
   supersede path may not take one.
2. **A file with no extension is still a file.** ``Dockerfile`` and
   ``infra/Caddyfile`` are two of the thirty files the customer's brief
   names, and the "no worker can write" rule dropped their pieces out of
   every replacement plan.
3. **The nested job tree is not part of the job.** ``jobs/<job>/jobs/<job>/x``
   is a copy of the job inside the job, and a piece that owns it owns
   nothing the customer receives.

These tests fail on the old tree on the ASSERTION and not on an import.
"""

from __future__ import annotations

import asyncio
import os
import tempfile
import unittest
from pathlib import Path

from agentkernel import agent as agent_mod
from agentkernel import manifestcheck
from agentkernel import paths
from agentkernel.bus import MessageBus
from agentkernel.task import Subtask, SubtaskState, Task
from agentkernel.task_store import TaskStore
from agentkernel.tools import ToolContext


class _StubState:
    def __init__(self) -> None:
        self.calls: list[dict] = []


class _PlanHarness(unittest.TestCase):
    """A job, a bus and a store -- the smallest thing a plan can be asked
    to do to."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.cid = "co-v2323"
        self._old_data = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)

        self.store = TaskStore(self.root / "companies" / self.cid / "tasks.json")
        self.task = Task.new("job", spec={}, created_by="test")
        self.store.save(self.task)

        self.job_dir = (self.root / "companies" / self.cid / "workspace"
                        / "jobs" / self.task.id)
        self.job_dir.mkdir(parents=True, exist_ok=True)

        self.bus = MessageBus(self.root / "messages.jsonl")
        self.bus._company_id = self.cid
        self.bus._task_store = self.store
        self.bus._task_lookup_fn = self.store.get
        self.bus.subscribe("CEO")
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

    def _new_piece(self, title: str, rel: str, state: SubtaskState) -> Subtask:
        sub = Subtask.new(
            parent_id=self.task.id, assigned_to="Programmer", title=title,
            spec={"output_path": "jobs/%s/%s" % (self.task.id, rel)})
        if state is SubtaskState.RUNNING:
            sub.transition(SubtaskState.RUNNING, by="harness")
        elif state is SubtaskState.IN_QC:
            sub.transition(SubtaskState.RUNNING, by="harness")
            sub.transition(SubtaskState.IN_QC, by="Programmer")
        elif state is SubtaskState.FAILED:
            sub.transition(SubtaskState.RUNNING, by="harness")
            sub.transition(SubtaskState.IN_QC, by="Programmer")
            sub.transition(SubtaskState.FAILED, by="QC",
                           note="the file is not there")
            sub.last_verdict = "fail"
            sub.last_notes = "the file is not there"
        elif state is SubtaskState.BLOCKED:
            sub.transition(SubtaskState.BLOCKED, by="harness")
        self.store.save_subtask(sub)
        return sub

    def _live_owners(self, rel: str) -> list[Subtask]:
        return [s for s in self.store.all_subtasks(parent_id=self.task.id)
                if str((s.spec or {}).get("output_path") or "").endswith(rel)
                and s.state != SubtaskState.SUPERSEDED]


class TestAPlanMayNotTakeWorkInFlight(_PlanHarness):
    """A piece that is not over keeps its file."""

    def test_a_ready_piece_is_not_superseded(self):
        """THE LIVE CASE: the plan superseded a READY piece and the
        worker that picked it up was told there was nothing left to do."""
        ready = self._new_piece(
            "frontend/public/icons/icon-192.png -- owed by the job (no owner)",
            "frontend/public/icons/icon-192.png", SubtaskState.READY)
        self._plan([{
            "title": "frontend/public/icons/icon-192.png -- owed by the job",
            "assigned_to": "Programmer",
            "spec": {"revision_of": ready.id,
                     "output_path": "jobs/%s/frontend/public/icons/"
                                    "icon-192.png" % self.task.id},
        }])
        self.assertNotEqual(
            SubtaskState.SUPERSEDED, self._piece(ready.id).state,
            "the plan superseded a piece that had NOT finished: the worker "
            "was told there was nothing left to do on it and the file was "
            "never written")
        self.assertEqual(
            SubtaskState.READY, self._piece(ready.id).state,
            "the ready piece must stay ready: it still owns its file")

    def test_a_ready_piece_keeps_the_only_owner_of_its_file(self):
        """One file, one owner (v2.2.196)."""
        ready = self._new_piece(
            "frontend/public/icons/icon-192.png -- owed by the job (no owner)",
            "frontend/public/icons/icon-192.png", SubtaskState.READY)
        self._plan([{
            "title": "frontend/public/icons/icon-192.png -- owed by the job",
            "assigned_to": "Programmer",
            "spec": {"revision_of": ready.id,
                     "output_path": "jobs/%s/frontend/public/icons/"
                                    "icon-192.png" % self.task.id},
        }])
        owners = self._live_owners("frontend/public/icons/icon-192.png")
        self.assertEqual(
            1, len(owners),
            "the file has %d live owners: a file a piece is working on must "
            "have exactly one" % len(owners))

    def test_a_blocked_piece_is_not_superseded(self):
        """A BLOCKED piece is waiting for its dependencies; it is not
        over either."""
        blocked = self._new_piece(
            "backend/src/server.ts", "backend/src/server.ts",
            SubtaskState.BLOCKED)
        self._plan([{
            "title": "backend/src/server.ts",
            "assigned_to": "Programmer",
            "spec": {"revision_of": blocked.id,
                     "output_path": "jobs/%s/backend/src/server.ts"
                                    % self.task.id},
        }])
        self.assertNotEqual(
            SubtaskState.SUPERSEDED, self._piece(blocked.id).state,
            "the plan superseded a piece that was still waiting for its "
            "dependencies")

    def test_a_running_piece_is_still_protected(self):
        """THE OLD CASE MUST NOT CHANGE (v2.2.313): a RUNNING piece keeps
        its file."""
        running = self._new_piece(
            "compose.yaml -- owed by the job (no owner)", "compose.yaml",
            SubtaskState.RUNNING)
        self._plan([{
            "title": "compose.yaml -- owed by the job (no owner)",
            "assigned_to": "Programmer",
            "spec": {"revision_of": running.id,
                     "output_path": "jobs/%s/compose.yaml" % self.task.id},
        }])
        self.assertNotEqual(
            SubtaskState.SUPERSEDED, self._piece(running.id).state,
            "the plan superseded the piece that was WRITING the file")
        self.assertEqual(
            SubtaskState.RUNNING, self._piece(running.id).state,
            "the working piece must keep working")

    def test_a_failed_piece_is_still_replaced(self):
        """THE OLD CASE MUST NOT CHANGE: the work a FAILED piece owes is
        still planned."""
        failed = self._new_piece(
            "backend/src/server.ts", "backend/src/server.ts",
            SubtaskState.FAILED)
        out = self._plan([{
            "title": "backend/src/server.ts",
            "assigned_to": "Programmer",
            "spec": {"revision_of": failed.id,
                     "output_path": "jobs/%s/backend/src/server.ts"
                                    % self.task.id},
        }])
        self.assertNotEqual("error", out.get("error"), out)
        live = self._live_owners("backend/src/server.ts")
        self.assertEqual(
            1, len(live),
            "the replacement for the failed piece was not planned: %r" % out)
        self.assertNotEqual(
            failed.id, live[0].id,
            "the failed piece was REUSED instead of replaced")

    def test_a_plan_for_a_file_nobody_works_on_is_untouched(self):
        """THE OLD CASE MUST NOT CHANGE: a file nobody is working on is
        planned as it was."""
        failed = self._new_piece(
            "backend/src/server.ts", "backend/src/server.ts",
            SubtaskState.FAILED)
        out = self._plan([{
            "title": "backend/src/server.ts",
            "assigned_to": "Programmer",
            "spec": {"revision_of": failed.id,
                     "output_path": "jobs/%s/backend/src/server.ts"
                                    % self.task.id},
        }, {
            "title": "frontend/src/main.tsx",
            "assigned_to": "Programmer",
            "spec": {"output_path": "jobs/%s/frontend/src/main.tsx"
                                    % self.task.id},
        }])
        self.assertNotEqual("error", out.get("error"), out)
        live = self._live_owners("frontend/src/main.tsx")
        self.assertEqual(
            1, len(live),
            "a file nobody was working on was dropped from the plan: %r" % out)


class TestTheNestedJobTreeIsNotPartOfTheJob(unittest.TestCase):
    """``jobs/<job>/jobs/<job>/x`` is a copy of the job inside the job."""

    JOB = "44c4247c-b201-4c5f-aa68-6a773cb85135"

    def test_the_nested_tree_is_not_a_file_of_the_job(self):
        self.assertEqual(
            "", paths.job_relative_name(
                "jobs/%s/jobs/%s/frontend/public/icons/icon-512.png"
                % (self.JOB, self.JOB), self.JOB),
            "the nested job tree is not part of the job: a piece that owns "
            "it owns nothing the customer receives")

    def test_the_clean_path_is_still_the_file(self):
        """THE OLD CASE MUST NOT CHANGE."""
        self.assertEqual(
            "frontend/public/icons/icon-512.png",
            paths.job_relative_name(
                "jobs/%s/frontend/public/icons/icon-512.png" % self.JOB,
                self.JOB))

    def test_the_rule_lives_in_one_place(self):
        """The packer and the path reader must agree about the job's tree."""
        reader = getattr(paths, "is_in_the_job_tree", None)
        self.assertIsNotNone(
            reader,
            "paths has no is_in_the_job_tree: the rule that says what is "
            "part of the job must live in the one module that answers "
            "questions about paths")
        for rel, inside in (("frontend/index.html", True),
                            ("jobs/%s/x" % self.JOB, False),
                            ("jobs", False),
                            ("", True)):
            self.assertEqual(
                inside, bool(reader(rel)),
                "paths.is_in_the_job_tree(%r) is not %r" % (rel, inside))
            self.assertEqual(
                inside, bool(manifestcheck._is_in_the_job_tree(rel)),
                "the packer and the path reader disagree about %r" % rel)

    def test_a_nested_path_owns_nothing(self):
        """The consequence the job felt: the icon was owed again and again
        because a piece that owned the nested copy owned nothing."""
        self.assertEqual(
            "", paths.job_relative_name(
                "jobs/%s/jobs/%s/frontend/public/icons/icon-512.png"
                % (self.JOB, self.JOB), self.JOB),
            "the doubled path is not this job's file")


class TestAFileWithNoExtensionIsStillAFile(unittest.TestCase):
    """``Dockerfile`` and ``infra/Caddyfile`` are files."""

    JOB = "44c4247c-b201-4c5f-aa68-6a773cb85135"

    def _reader(self):
        reader = getattr(agent_mod, "_the_path_is_a_folder", None)
        self.assertIsNotNone(
            reader,
            "there is no rule that tells a FOLDER from a FILE: the plan "
            "dropped the Dockerfile and the Caddyfile out of every "
            "replacement plan because their names have no dot in them")
        return reader

    def test_the_dockerfile_is_a_file(self):
        self.assertFalse(
            self._reader()("co-x", self.JOB, "jobs/%s/Dockerfile" % self.JOB),
            "Dockerfile is one of the thirty files the customer's brief "
            "names: the plan must be able to plan for it")

    def test_the_caddyfile_is_a_file(self):
        self.assertFalse(
            self._reader()("co-x", self.JOB,
                           "jobs/%s/infra/Caddyfile" % self.JOB),
            "infra/Caddyfile is one of the thirty files the customer's "
            "brief names: the plan must be able to plan for it")

    def test_the_job_folder_is_still_a_folder(self):
        """THE OLD CASE MUST NOT CHANGE (v2.2.181): the packaging piece
        owns the JOB FOLDER, and no worker can write a folder."""
        reader = self._reader()
        self.assertTrue(
            reader("co-x", self.JOB, "jobs/%s/" % self.JOB),
            "the job folder is not a file")
        self.assertTrue(
            reader("co-x", self.JOB, "jobs/%s" % self.JOB),
            "the job folder is not a file")

    def test_a_path_with_a_trailing_separator_is_still_a_folder(self):
        self.assertTrue(
            self._reader()("co-x", self.JOB, "jobs/%s/frontend/" % self.JOB),
            "a path that ends with a separator names a folder")


if __name__ == "__main__":
    unittest.main()
