"""A DOCUMENT JOB HAS ONE OWNER. A REFUSAL NAMES THE FILE.

v2.2.354. Found live, on the deployed v2.2.352 build, 2026-11-25, while
measuring the Neuragreet eval job (34094845).

THE DEFECT -- TWO PARTS

1. A DOCUMENT'S FILE SET IS NOT FIXED BY THE BRIEF.

   v2.2.353 told the COO the truth ("the deliverable is ONE document, not a
   set of files") and made the kernel DROP a plan item that claimed a file
   the brief never declared. But the file-set rule exempts the FIRST plan
   of a job -- the first plan IS the job's file set -- and that exemption
   was never lifted for a document.

   So the COO split the document on its first plan, and the split was
   legal::

       Part 1  ->  part-a-concept-philosophy.md
       Part 2  ->  part-b-economics-security.md
       Part 3  ->  part-c-stack-vision-roadmap.md
       Final   ->  neuragreet-system-spec.md

   The brief declares ONE file (neuragreet-system-spec.md). The job made
   NINE pieces for it. The reviewer judged the side files against the
   one-file contract, the Writer's piece froze with nobody on it (the
   stall watchdog re-dispatched it after 1,491 s and the re-dispatch hit
   a provider connection error), and the merge piece sat blocked for half
   an hour. The run did not come back before its 3,600 s deadline.

   THE RULE: A DOCUMENT JOB'S FILE SET IS FIXED BY THE BRIEF, NOT BY THE
   FIRST PLAN. A document job's plan keeps exactly ONE piece -- the one
   that owns the declared file.

2. A REFUSAL THAT ANSWERS ABOUT A DIFFERENT FILE IS NOT A REFUSAL.

   The Writer asked for "part-b-token-economics-security.md". The kernel
   redirected it onto the piece's own file and then answered about THAT
   file ("... was already written in this turn"), so the Worker learned
   nothing it could act on, wrote the same name again, and the turn ended
   on "the same action was refused twice". The content it wrote for the
   name it asked for was silently DISCARDED.

   THE RULE: A REFUSAL NAMES THE FILE THE WORKER ASKED FOR, THE FILE THE
   PIECE OWNS, AND SAYS THAT THE CONTENT WAS NOT SAVED.

These tests fail on the old code, on ASSERTIONS.
"""
from __future__ import annotations

import asyncio
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from agentkernel.task import Subtask, SubtaskState, Task, TaskState
from agentkernel.task_store import TaskStore


class _Meter:
    def record(self, *a, **kw):
        pass

    def snapshot(self):
        return ""


class _Case(unittest.TestCase):
    """A document job, and the store it lives in."""

    FILE = "neuragreet-system-spec.md"

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.cid = "co-test"
        self.base = self.root / "companies" / self.cid
        (self.base / "workspace" / "jobs" / "job-1").mkdir(parents=True,
                                                            exist_ok=True)
        self._old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)

        self.store = TaskStore(self.base / "tasks.json")
        self.task = Task(
            id="job-1", title="Write the system specification",
            spec={"output_path": "jobs/job-1/%s" % self.FILE,
                  "assigned_to": "Writer",
                  "deliverable_filename": self.FILE,
                  "deliverable_spec": {"required_files": [self.FILE]},
                  "brief": "Write the system specification."},
            state=TaskState.IN_PROGRESS, created_at=0.0, updated_at=0.0,
            created_by="OWNER")
        self.store.save(self.task)

    def tearDown(self) -> None:
        if self._old is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old
        self.tmp.cleanup()

    # ---- helpers --------------------------------------------------------

    def _bus(self):
        from agentkernel.bus import MessageBus
        bus = MessageBus(self.root / "messages.jsonl")
        bus._company_id = self.cid
        bus.set_task_store(self.store)
        bus.set_task_lookup(self.store.get)
        return bus

    def _ctx(self):
        return SimpleNamespace(tasks=self.store, company_id=self.cid,
                               bus=self._bus())

    def _tool_ctx(self, role="COO"):
        from agentkernel.tools import ToolContext
        ctx = ToolContext(role=role, company_id=self.cid, bus=self._bus(),
                          tasks=self.store, state={}, meter=_Meter())
        ctx.current_task_id = "job-1"
        return ctx

    def _a_piece(self, sub_id: str = "piece-1", path: str = "",
                 state=SubtaskState.RUNNING) -> Subtask:
        sub = Subtask(
            id=sub_id, parent_id="job-1", assigned_to="Writer",
            title="Write the system specification",
            spec={"brief": "write %s" % self.FILE,
                  "output_path": path or ("jobs/job-1/%s" % self.FILE)},
            state=state, created_at=0.0, updated_at=0.0)
        self.store.save_subtask(sub)
        return sub

    def _item(self, title: str, path: str, role: str = "Writer",
              final: bool = False, revision_of: str = "") -> dict:
        spec = {"brief": "write %s" % path, "output_path": path}
        if revision_of:
            spec["revision_of"] = revision_of
        return {"title": title, "assigned_to": role, "final": final,
                "spec": spec}

    def _drop(self, items):
        from agentkernel.tools import _drop_items_that_claim_an_undeclared_file
        kept, dropped, declared = _drop_items_that_claim_an_undeclared_file(
            self._ctx(), "job-1", items)
        return kept, dropped, declared

    def _make_it_a_set(self) -> None:
        self.task.spec = dict(self.task.spec)
        self.task.spec["deliverable_spec"] = {
            "required_files": ["index.html", "styles.css"],
            "entry": "index.html"}
        self.store.save(self.task)


class TestADocumentJobHasOneOwner(_Case):
    """RULE 1. A DOCUMENT JOB OWNS ONE FILE, AND IT HAS ONE OWNER."""

    def test_the_first_plan_may_not_split_a_document(self) -> None:
        """THE DEFECT. The Neuragreet first plan split one file into four."""
        kept, dropped, _declared = self._drop([
            self._item("Part 1", "jobs/job-1/part-a-concept-philosophy.md"),
            self._item("Part 2", "jobs/job-1/part-b-economics-security.md"),
            self._item("Part 3", "jobs/job-1/part-c-stack-vision-roadmap.md"),
            self._item("Final", "jobs/job-1/%s" % self.FILE,
                       role="Integrator", final=True),
        ])
        self.assertEqual(
            len(kept), 1,
            "the brief declares ONE file, so the plan may keep ONE piece: "
            "the one that owns it. The side files are not part of the "
            "deliverable, and the split made nine pieces for one document. "
            "Dropped: %r" % ([str(d.get("reason")) for d in dropped],))
        self.assertEqual(
            len(dropped), 3,
            "every piece that claimed a side file must be named in the "
            "result, so the plan can say what it dropped and why")
        self.assertEqual(
            str(kept[0].get("title") or ""), "Final",
            "the piece that owns the declared file is the one that survives")

    def test_a_document_job_has_one_owner(self) -> None:
        """Two pieces on one document is a file written twice."""
        kept, dropped, _declared = self._drop([
            self._item("Writer", "jobs/job-1/%s" % self.FILE),
            self._item("Copywriter", "jobs/job-1/%s" % self.FILE,
                       role="Copywriter"),
        ])
        self.assertEqual(
            len(kept), 1,
            "a document job has ONE owner: two pieces on the same file is a "
            "file written over, and the reviewer cannot say which one it "
            "read")
        self.assertEqual(len(dropped), 1)
        self.assertIn(
            "one owner", str(dropped[0].get("reason") or ""),
            "the dropped piece must be told WHY it was dropped")

    def test_a_plan_that_names_no_owner_is_refused(self) -> None:
        """A document job with no owner is a job that can never ship."""
        kept, dropped, _declared = self._drop([
            self._item("Part 1", "jobs/job-1/part-a-concept-philosophy.md"),
            self._item("Part 2", "jobs/job-1/part-b-economics-security.md"),
        ])
        self.assertEqual(
            len(kept), 0,
            "no piece owns the declared file, so NOTHING may start: the "
            "caller refuses the plan and the COO re-plans it in one more "
            "turn. Dropped: %r" % ([str(d.get("reason")) for d in dropped],)
        )
        self.assertEqual(len(dropped), 2)

    def test_a_revision_of_the_owner_is_kept(self) -> None:
        """THE KEPT INVARIANT. A revision rewrites the document IN PLACE."""
        old = self._a_piece(sub_id="old-piece", state=SubtaskState.FAILED)
        kept, dropped, _declared = self._drop([
            self._item("Revise the specification", "",
                       revision_of=old.id),
        ])
        self.assertEqual(
            len(kept), 1,
            "a revision names the piece it replaces and may leave the path "
            "out; the file it owns is the file of the piece it replaces. "
            "Dropped: %r" % (dropped,))
        self.assertEqual(len(dropped), 0)

    def test_a_set_job_keeps_its_first_plan(self) -> None:
        """THE KEPT INVARIANT. A SET job's first plan IS its file set."""
        self._make_it_a_set()
        kept, dropped, _declared = self._drop([
            self._item("Page", "jobs/job-1/index.html", role="Programmer"),
            self._item("Styles", "jobs/job-1/styles.css", role="Designer"),
        ])
        self.assertEqual(
            len(kept), 2,
            "a job that declares MORE THAN ONE file is a set, and the first "
            "plan of a set is what the set is made of")
        self.assertEqual(len(dropped), 0)


class TestTheRefusalIsAQuestionTheJobCanAnswer(_Case):
    """RULE 2. A REFUSAL NAMES THE FILE, AND SAYS NOTHING WAS SAVED."""

    def _refusal(self) -> str:
        from agentkernel.tools import _submit_plan
        ctx = self._tool_ctx()
        out = asyncio.run(_submit_plan.fn({
            "task_id": "job-1",
            "subtasks": [
                self._item("Part 1", "jobs/job-1/part-a-concept-philosophy.md"),
                self._item("Part 2", "jobs/job-1/part-b-economics-security.md"),
            ]}, ctx))
        return str(out.get("error") or "")

    def test_a_plan_with_no_owner_is_refused(self) -> None:
        """THE DEFECT. The split was legal, so the job deadlocked."""
        error = self._refusal()
        self.assertTrue(
            error,
            "a plan whose every piece claims a file the brief never "
            "declared must be REFUSED, not started: the job would own no "
            "file at all")
        self.assertIn(
            "ONE owner", error,
            "the refusal must say the rule the COO broke: a document job "
            "has ONE owner, and it owns the file the brief names. Got: %r"
            % error)
        self.assertIn(
            self.FILE, error,
            "the refusal must name the file the plan has to give an owner")
        self.assertEqual(
            len(list(self.store.all_subtasks(parent_id="job-1"))), 0,
            "a refused plan starts NOTHING")

    def test_a_refusal_names_the_file_the_worker_asked_for(self) -> None:
        """THE DEFECT. The worker asked for one file and was told about
        another, so it wrote the same name again and the turn died."""
        from agentkernel.tools import _write_file
        piece = self._a_piece()
        ctx = self._tool_ctx(role="Writer")
        ctx.current_subtask_id = piece.id
        ctx.turn_written_paths = {"jobs/job-1/%s" % self.FILE}
        ctx.turn_draft_attempts = {}
        ctx.turn_draft_rejected = set()
        out = asyncio.run(_write_file.fn({
            "path": "jobs/job-1/part-b-token-economics-security.md",
            "content": "the content the worker wrote"}, ctx))
        note = str(out.get("note") or out.get("message") or "")
        self.assertIn(
            "part-b-token-economics-security.md", note,
            "the refusal must name the file the WORKER asked for, or the "
            "worker learns nothing it can act on and repeats the same "
            "action. Got: %r" % note)
        self.assertIn(
            "NOT saved", note,
            "the refusal must say the content was not saved: the worker "
            "must know it still owes that work. Got: %r" % note)
        self.assertIn(
            self.FILE, note,
            "the refusal must name the file this piece owns, so the worker "
            "knows where the work belongs")


if __name__ == "__main__":
    unittest.main()
