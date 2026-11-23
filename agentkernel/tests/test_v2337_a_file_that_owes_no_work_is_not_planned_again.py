"""A FILE THAT OWES NO WORK IS NOT PLANNED AGAIN.

v2.2.337. Found LIVE, in the customer's own job (company ``b0882d0f5ac3``,
job ``44c4247c-b201-4c5f-aa68-6a773cb85135``), measured on the deployed
v2.2.335 build on 2026-11-23.

THE JOB HAD EVERYTHING AND COULD NOT FINISH.

* ALL THIRTY declared files were WHOLE on disk.
* NO rejection was outstanding anywhere: every verdict the reviewer had
  written about a file described bytes that had since been rewritten, so
  every one of them was history.
* NO failed piece was blocking the ship gate.
* And the job had 1,391 pieces, 1,364 of them SUPERSEDED.

The company's own log shows one plan superseding eighteen pieces in a
single second::

    submit_plan: superseded subtask d84281c8 (replaced by a revision)
    ... eighteen of them ...

Every one of those eighteen was a piece for a file that was ALREADY
WHOLE. The new pieces were told to redo files nobody had complained
about; the workers had nothing to change; the hand-over was refused
("the worker wrote nothing this turn"); the piece failed; and the next
round planned it again.

WHY THE LOOP HELD

The reader that decides WHAT THE JOB OWES said a file was owed when no
piece owned it. A file whose every piece was SUPERSEDED is owned by
nobody -- so it was owed, so the plan's completeness gate told the COO
"the brief still owes N files, call submit_plan again with a piece for
each of them", so the COO planned them, so the new pieces superseded the
failed ones, so the files were owned by nobody again, and the round
repeated.

THE RULE

A file OWES work when EITHER

1. its bytes on disk are not a whole file (missing, or cut off); OR
2. the reviewer has an OUTSTANDING rejection of it: their own last
   verdict on that file is a fail, the notes name a defect for THAT
   file, and the bytes on disk are STILL the ones they judged.

Anything else is DONE. The file is a deliverable, nobody asked for it to
change, and a plan that writes it is work nobody asked for.

THE THREE READERS THAT HAD TO AGREE

* ``paths.file_owes_work`` -- the ONE reader of that question;
* ``paths.owed_declared_files`` -- what the job owes, and what the plan's
  completeness gate and the batch check read;
* ``paths.failed_piece_replacements`` -- what the planner may plan again,
  and what the COO is told to plan;
* ``tools._plan_items_for_files_that_are_not_owed`` -- the enforcement
  point, in the kernel, where the work is created.

And ONE list for "a piece that is not over still owns its file":
``paths.PIECE_IS_NOT_OVER`` -- READY, RUNNING, IN_QC, BLOCKED. The kernel's
rescue planner read only "running" while the model's plan path read all
four, so the kernel planned a replacement for a file that was already with
the reviewer.

These tests fail on the old tree on the ASSERTION and not on an import:
the old tree had no such reader, planned the work again, and kept the job
at 1,391 pieces.
"""

from __future__ import annotations

import hashlib
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from agentkernel import paths
from agentkernel.task import Subtask, SubtaskState, Task
from agentkernel.task_store import TaskStore


#: A real defect, naming the file it is about.
NOTES_ABOUT_THIS_FILE = ("the header of README.md is missing and the "
                          "install steps do not match the compose file")

#: A real defect, but about ANOTHER file.
NOTES_ABOUT_ANOTHER_FILE = ("frontend/vite.config.ts DOES NOT EXIST on disk "
                             "and the icon set is incomplete")


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class TestAFileThatOwesNoWorkIsNotPlannedAgain(unittest.TestCase):
    """A file that is whole and that nobody rejected is delivered."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.cid = "co-owed"
        self._old_data = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)

        self.store = TaskStore(self.root / "companies" / self.cid / "tasks.json")
        self.task = Task.new("job", spec={}, created_by="test")
        self.store.save(self.task)
        self.job_id = self.task.id

        self.job_dir = (self.root / "companies" / self.cid / "workspace"
                        / "jobs" / self.job_id)
        self.job_dir.mkdir(parents=True, exist_ok=True)
        self.whole = "export const a = 1;\n"
        (self.job_dir / "README.md").write_text(
            "# The readme\n\n" + ("word " * 40), encoding="utf-8")
        (self.job_dir / "app.ts").write_text(self.whole, encoding="utf-8")
        # A file that was cut off in the middle of an expression.
        (self.job_dir / "broken.ts").write_text(
            "export function go() {\n  return 1;\n", encoding="utf-8")

    def tearDown(self) -> None:
        if self._old_data is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old_data
        self.tmp.cleanup()

    # ---- helpers ---------------------------------------------------

    def _piece(self, name: str, state: str = "failed",
               verdict: str = "", notes: str = "",
               judged_hash: str = "") -> Subtask:
        sub = Subtask.new(
            parent_id=self.job_id, assigned_to="Programmer",
            title="Write %s" % name,
            spec={"output_path": "jobs/%s/%s" % (self.job_id, name)})
        sub.deliverable_path = "jobs/%s/%s" % (self.job_id, name)
        sub.last_verdict = verdict
        sub.last_notes = notes
        sub.qc_file_hash = judged_hash
        if state == "running":
            sub.transition(SubtaskState.RUNNING, by="harness")
        elif state == "in_qc":
            sub.transition(SubtaskState.RUNNING, by="harness")
            sub.transition(SubtaskState.IN_QC, by="Programmer")
        elif state == "ready":
            pass
        elif state == "blocked":
            sub.transition(SubtaskState.BLOCKED, by="harness")
        elif state == "failed":
            sub.transition(SubtaskState.RUNNING, by="harness")
            sub.transition(SubtaskState.FAILED, by="kernel")
        elif state == "superseded":
            sub.transition(SubtaskState.RUNNING, by="harness")
            sub.transition(SubtaskState.SUPERSEDED, by="kernel", force=True)
        self.store.save_subtask(sub)
        return sub

    def _hash_reader(self, rel_path: str) -> str:
        name = str(rel_path or "").rsplit("/", 1)[-1]
        p = self.job_dir / name
        if not p.is_file():
            return ""
        return hashlib.sha256(p.read_bytes()).hexdigest()

    def _owes(self, name: str) -> bool:
        reader = getattr(paths, "file_owes_work", None)
        self.assertTrue(callable(reader),
                        "the ONE reader of what a file owes must exist")
        return bool(reader(self.store, self.job_id, name,
                           company_id=self.cid,
                           hash_reader=self._hash_reader))

    # ---- the readers exist -----------------------------------------

    def test_the_one_reader_exists(self) -> None:
        self.assertTrue(callable(getattr(paths, "file_owes_work", None)))
        self.assertTrue(callable(getattr(paths, "piece_is_not_over", None)))
        self.assertTrue(
            callable(getattr(paths, "owed_declared_files", None)))
        self.assertTrue(
            callable(getattr(paths, "failed_piece_replacements", None)))

    # ---- one list: a piece that is not over owns its file ----------

    def test_a_piece_with_the_reviewer_still_owns_its_file(self) -> None:
        self._piece("app.ts", state="in_qc")
        live = paths.live_piece_files(self.store, self.job_id)
        self.assertIn("app.ts", live,
                      "a piece that is IN_QC is not over: it still owns "
                      "its file")

    def test_a_piece_waiting_for_a_worker_still_owns_its_file(self) -> None:
        self._piece("app.ts", state="ready")
        live = paths.live_piece_files(self.store, self.job_id)
        self.assertIn("app.ts", live,
                      "a READY piece is not over: it still owns its file")

    def test_a_piece_that_is_over_owns_nothing(self) -> None:
        self._piece("app.ts", state="failed")
        live = paths.live_piece_files(self.store, self.job_id)
        self.assertNotIn("app.ts", live)

    def test_the_one_list_is_the_one_list(self) -> None:
        reader = getattr(paths, "piece_is_not_over", None)
        self.assertTrue(callable(reader))
        for state in ("ready", "running", "in_qc", "blocked"):
            self.assertTrue(reader(state), state)
        for state in ("passed", "failed", "superseded", ""):
            self.assertFalse(reader(state), state)

    # ---- what a file owes ------------------------------------------

    def test_a_whole_file_with_no_rejection_owes_no_work(self) -> None:
        self.assertFalse(self._owes("README.md"))

    def test_a_file_that_is_not_on_disk_owes_work(self) -> None:
        self.assertTrue(self._owes("absent.ts"))

    def test_a_missing_file_whose_owner_is_over_is_still_owed(self) -> None:
        # The owner FAILED and never wrote the file. The packer does not
        # check that the declared files are in the archive -- it checks
        # that the archive matches the manifest -- so a missing declared
        # file has to be OWED, or the job ships a set with a hole in it
        # and says nothing about it.
        self._piece("absent.ts", state="failed")
        self.assertTrue(self._owes("absent.ts"),
                        "a file that was never written is owed, whoever "
                        "owned it")

    def test_a_file_that_was_cut_off_owes_work(self) -> None:
        self.assertTrue(self._owes("broken.ts"),
                        "a file that was cut off is not a deliverable")

    def test_a_file_the_reviewer_rejected_and_still_stands_owes_work(
            self) -> None:
        self._piece("app.ts", state="failed", verdict="fail",
                    notes=NOTES_ABOUT_THIS_FILE,
                    judged_hash=self._hash_reader("app.ts"))
        self.assertTrue(self._owes("app.ts"),
                        "a real rejection of bytes that are still on disk "
                        "is work the job still owes")

    def test_a_rejection_of_bytes_that_are_gone_owes_no_work(self) -> None:
        self._piece("app.ts", state="failed", verdict="fail",
                    notes=NOTES_ABOUT_THIS_FILE,
                    judged_hash=_sha("the bytes that were rejected"))
        self.assertFalse(self._owes("app.ts"),
                         "the file has been rewritten since the reviewer "
                         "ruled on it, so the rejection is history")

    def test_a_verdict_about_another_file_owes_no_work(self) -> None:
        self._piece("app.ts", state="failed", verdict="fail",
                    notes=NOTES_ABOUT_ANOTHER_FILE,
                    judged_hash=self._hash_reader("app.ts"))
        self.assertFalse(self._owes("app.ts"),
                         "a verdict about another file is not this file's "
                         "verdict")

    # ---- what the job owes -----------------------------------------

    def test_a_whole_delivered_file_that_nobody_owns_is_not_owed(self) -> None:
        # The file is whole, nobody rejected it, and every piece for it is
        # superseded -- so NO piece owns it. It is still DELIVERED.
        self._piece("app.ts", state="superseded")
        owed = paths.owed_declared_files(
            self.store, self.job_id, ["app.ts", "README.md"], self.cid)
        names = [str(o.get("file") or "") for o in owed]
        self.assertNotIn("app.ts", names,
                         "a whole file that nobody rejected is delivered, "
                         "whoever owns it")
        self.assertNotIn("README.md", names)

    def test_a_broken_file_is_owed(self) -> None:
        self._piece("broken.ts", state="superseded")
        owed = paths.owed_declared_files(
            self.store, self.job_id, ["broken.ts"], self.cid)
        names = [str(o.get("file") or "") for o in owed]
        self.assertIn("broken.ts", names,
                      "a file that was cut off is still owed")

    def test_a_missing_file_is_owed(self) -> None:
        owed = paths.owed_declared_files(
            self.store, self.job_id, ["absent.ts"], self.cid)
        names = [str(o.get("file") or "") for o in owed]
        self.assertIn("absent.ts", names)

    # ---- what the planner may plan again ----------------------------

    def _replacements(self, **kw: object) -> list:
        """The planner's reader, called the way the planner calls it.

        The old tree's reader cannot look at the disk -- it does not even
        take the company id -- so it cannot tell a file that owes work
        from a file that is delivered. The failure is an ASSERTION, so it
        says what is wrong instead of what is missing.
        """
        import inspect
        sig = inspect.signature(paths.failed_piece_replacements)
        self.assertIn(
            "company_id", sig.parameters,
            "the planner's reader must be able to take the company id, so "
            "it can see whether the file still owes work")
        return paths.failed_piece_replacements(self.store, self.job_id, **kw)

    def test_a_failed_piece_whose_file_owes_no_work_is_not_planned_again(
            self) -> None:
        self._piece("app.ts", state="failed")
        out = self._replacements(hash_reader=self._hash_reader,
                                 company_id=self.cid)
        self.assertEqual(out, [],
                         "a piece whose file is whole and unrejected owes "
                         "nothing, so it is not planned again")

    def test_a_failed_piece_whose_file_owes_work_is_planned_again(self) -> None:
        self._piece("broken.ts", state="failed")
        out = self._replacements(hash_reader=self._hash_reader,
                                 company_id=self.cid)
        self.assertTrue(out, "a file that was cut off must be worked on")
        self.assertTrue(any("broken.ts" in str(r.get("output_path") or "")
                            for r in out))

    def test_without_the_company_the_reader_keeps_every_piece(self) -> None:
        # The failure-reason caller cannot look at the disk, so it asks for
        # the list of failed pieces and gets all of them.
        self._piece("app.ts", state="failed")
        out = paths.failed_piece_replacements(
            self.store, self.job_id, hash_reader=self._hash_reader)
        self.assertTrue(out,
                        "without the company the reader cannot judge the "
                        "file, so it keeps every failed piece")

    # ---- the enforcement point --------------------------------------

    def _ctx(self) -> object:
        class _Bus:
            def __init__(self) -> None:
                self.crutch_counters: dict[str, int] = {}

        return SimpleNamespace(tasks=self.store, company_id=self.cid,
                               bus=_Bus())

    def test_the_plan_drops_an_item_for_a_file_that_owes_no_work(self) -> None:
        from agentkernel import tools
        drop = getattr(tools, "_plan_items_for_files_that_are_not_owed", None)
        self.assertTrue(callable(drop),
                        "the kernel must refuse to plan work that is not owed")

        items = [{
            "title": "Write app.ts",
            "assigned_to": "Programmer",
            "spec": {"output_path": "jobs/%s/app.ts" % self.job_id,
                     "revision_of": "old-piece"},
            "output_path": "jobs/%s/app.ts" % self.job_id,
        }]
        kept, dropped = drop(items, self._ctx(), self.job_id)
        self.assertEqual(kept, [],
                         "a plan may not plan work for a file that is whole "
                         "and that nobody has asked to change")
        self.assertEqual(list(dropped), ["old-piece"],
                         "the dropped piece is not superseded either")

    def test_the_plan_keeps_an_item_for_a_file_that_owes_work(self) -> None:
        from agentkernel import tools
        drop = getattr(tools, "_plan_items_for_files_that_are_not_owed", None)
        self.assertTrue(callable(drop))

        items = [{
            "title": "Write broken.ts",
            "assigned_to": "Programmer",
            "spec": {"output_path": "jobs/%s/broken.ts" % self.job_id},
            "output_path": "jobs/%s/broken.ts" % self.job_id,
        }]
        kept, dropped = drop(items, self._ctx(), self.job_id)
        self.assertEqual(len(kept), 1,
                         "a file that was cut off is still owed, so its "
                         "piece stays in the plan")
        self.assertEqual(list(dropped), [])

    def test_the_counter_is_registered(self) -> None:
        from agentkernel.bus import MessageBus
        bus = MessageBus(self.root / "messages.jsonl")
        self.assertIn("plan_dropped_for_a_file_that_is_not_owed",
                      bus.crutch_counters)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
