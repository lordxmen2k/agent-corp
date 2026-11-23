"""THE GATE MUST SEE WHAT THE PLANNER SEES.

v2.2.338. Found LIVE, in the customer's own job (company ``b0882d0f5ac3``,
job ``44c4247c-b201-4c5f-aa68-6a773cb85135``), measured on the deployed
v2.2.337 build on 2026-11-23.

THE JOB HAD EVERYTHING AND WAS STILL BLOCKED.

* ALL THIRTY declared files were whole on disk.
* The v2.2.337 reader said the job owed **NOTHING**.
* And the ship gate logged, every fifteen seconds::

      auto-deliver: task 44c4247c has FAILED subtask; skipping

WHY THE TWO READERS DISAGREED

They read **DIFFERENT DATA**. The gate builds each piece as a dict with
five fields -- ``id``, ``state``, ``deliverable_path``, ``spec``,
``title`` -- and the reader of "is this piece's rejection still owed"
needs FOUR more:

* ``notes`` -- where the refusal cap is recorded. Without it the gate
  cannot see that the file spent its chances (v2.2.327), so an
  **exhausted** piece reads as a live debt;
* ``last_verdict`` -- whether the REVIEWER failed it. Without it the
  reader takes the branch "it was not the reviewer who failed it", and
  says the work is still owed;
* ``last_notes`` and ``qc_file_hash`` -- what the reviewer said, and
  which BYTES they judged (the v2.2.235 hash test).

Measured on that job, piece ``5db1921d`` (README.md)::

    THE GATE'S DICT  -> still owed: True   (the job is blocked)
    THE REAL OBJECT  -> still owed: False  (the file spent its cap)

THE RULE

A piece's **RECORD** carries every fact the readers of a piece read, and
there is ONE builder -- ``paths.piece_record`` -- so the shape of the
record is written down in one place and cannot drift away from the
readers again.

These tests fail on the old tree on the ASSERTION and not on an import:
the old tree had no such builder, and the gate built its own lossy dict.
"""

from __future__ import annotations

import hashlib
import inspect
import os
import tempfile
import unittest
from pathlib import Path

from agentkernel import bus as bus_mod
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


class TestTheRecordCarriesTheFacts(unittest.TestCase):
    """A piece's record carries every fact the readers of a piece read."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.cid = "co-record"
        self._old_data = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)

        self.store = TaskStore(self.root / "companies" / self.cid / "tasks.json")
        self.task = Task.new("job", spec={}, created_by="test")
        self.store.save(self.task)
        self.job_id = self.task.id

        self.job_dir = (self.root / "companies" / self.cid / "workspace"
                        / "jobs" / self.job_id)
        self.job_dir.mkdir(parents=True, exist_ok=True)
        (self.job_dir / "README.md").write_text(
            "# The readme\n\n" + ("word " * 40), encoding="utf-8")
        (self.job_dir / "app.ts").write_text("export const a = 1;\n",
                                             encoding="utf-8")

    def tearDown(self) -> None:
        if self._old_data is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old_data
        self.tmp.cleanup()

    # ---- helpers ---------------------------------------------------

    def _piece(self, name: str, state: str = "failed",
               verdict: str = "", notes: str = "",
               judged_hash: str = "",
               exhausted: bool = False) -> Subtask:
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
        elif state == "failed":
            sub.transition(SubtaskState.RUNNING, by="harness")
            sub.transition(SubtaskState.FAILED, by="kernel")
        if exhausted:
            sub.notes = [{"kind": "revision_exhausted",
                          "at": 1795451408.5141442,
                          "rule": paths.REVISION_REFUSAL_RULE}]
        self.store.save_subtask(sub)
        return sub

    def _hash_reader(self, rel_path: str) -> str:
        name = str(rel_path or "").rsplit("/", 1)[-1]
        p = self.job_dir / name
        if not p.is_file():
            return ""
        return hashlib.sha256(p.read_bytes()).hexdigest()

    def _record(self, piece: Subtask) -> dict:
        builder = getattr(paths, "piece_record", None)
        self.assertTrue(callable(builder),
                        "there must be ONE builder for the record of a "
                        "piece, so the record and the readers cannot drift")
        return builder(piece)

    # ---- the builder -----------------------------------------------

    def test_the_one_builder_exists(self) -> None:
        self.assertTrue(callable(getattr(paths, "piece_record", None)))

    def test_the_record_carries_every_fact_the_readers_read(self) -> None:
        piece = self._piece("README.md", verdict="fail",
                             notes=NOTES_ABOUT_THIS_FILE,
                             judged_hash=self._hash_reader("README.md"))
        record = self._record(piece)
        for field in getattr(paths, "PIECE_RECORD_FIELDS", ()):
            self.assertIn(field, record,
                          "the record does not carry %r, and a reader that "
                          "needs it will answer a different question" % field)

    def test_the_record_keeps_the_pieces_own_facts(self) -> None:
        piece = self._piece("README.md", verdict="fail",
                             notes=NOTES_ABOUT_THIS_FILE,
                             judged_hash=_sha("the rejected bytes"))
        record = self._record(piece)
        self.assertEqual(piece.id, record.get("id"))
        self.assertEqual(piece.state.value, record.get("state"))
        self.assertEqual(piece.last_verdict, record.get("last_verdict"))
        self.assertEqual(piece.last_notes, record.get("last_notes"))
        self.assertEqual(piece.qc_file_hash, record.get("qc_file_hash"))
        self.assertEqual(piece.notes, record.get("notes"))
        self.assertEqual(piece.created_at, record.get("created_at"))
        self.assertEqual(piece.spec.get("output_path"),
                         (record.get("spec") or {}).get("output_path"))

    # ---- the reader and the record agree ---------------------------

    def test_an_exhausted_piece_reads_the_same_through_the_record(self) -> None:
        """THE LIVE CASE. The refusal cap is in the piece's NOTES, and the
        gate's record did not carry them -- so the gate could not see that
        the file had spent its chances."""
        piece = self._piece("README.md", exhausted=True)
        record = self._record(piece)
        self.assertTrue(paths.piece_is_exhausted(piece))
        self.assertTrue(paths.piece_is_exhausted(record),
                        "the record must carry the refusal cap: a piece "
                        "that spent the file's chances is not a debt")
        self.assertFalse(
            paths.failed_piece_is_still_owed(record, self.job_id,
                                             hash_reader=self._hash_reader,
                                             company_id=self.cid),
            "an exhausted piece is not owed a rework, and the gate must "
            "see that")

    def test_a_rewritten_file_reads_the_same_through_the_record(self) -> None:
        """The rejection of bytes that are GONE is history, and the gate
        must see it."""
        piece = self._piece("app.ts", verdict="fail",
                             notes=NOTES_ABOUT_THIS_FILE,
                             judged_hash=_sha("the bytes that were rejected"))
        record = self._record(piece)
        self.assertEqual(
            paths.failed_piece_is_still_owed(piece, self.job_id,
                                             hash_reader=self._hash_reader,
                                             company_id=self.cid),
            paths.failed_piece_is_still_owed(record, self.job_id,
                                             hash_reader=self._hash_reader,
                                             company_id=self.cid),
            "the record and the piece must answer the SAME question")

    def test_a_real_rejection_reads_the_same_through_the_record(self) -> None:
        piece = self._piece("app.ts", verdict="fail",
                             notes=NOTES_ABOUT_THIS_FILE,
                             judged_hash=self._hash_reader("app.ts"))
        record = self._record(piece)
        self.assertTrue(
            paths.failed_piece_is_still_owed(record, self.job_id,
                                             hash_reader=self._hash_reader,
                                             company_id=self.cid),
            "a real rejection of bytes that are still on disk is still owed, "
            "and the gate must see it")
        self.assertEqual(
            paths.failed_piece_is_still_owed(piece, self.job_id,
                                             hash_reader=self._hash_reader,
                                             company_id=self.cid),
            paths.failed_piece_is_still_owed(record, self.job_id,
                                             hash_reader=self._hash_reader,
                                             company_id=self.cid))

    def test_a_verdict_about_another_file_reads_the_same(self) -> None:
        piece = self._piece("app.ts", verdict="fail",
                             notes=NOTES_ABOUT_ANOTHER_FILE,
                             judged_hash=self._hash_reader("app.ts"))
        record = self._record(piece)
        self.assertEqual(
            paths.failed_piece_is_still_owed(piece, self.job_id,
                                             hash_reader=self._hash_reader,
                                             company_id=self.cid),
            paths.failed_piece_is_still_owed(record, self.job_id,
                                             hash_reader=self._hash_reader,
                                             company_id=self.cid))

    # ---- the gate uses it ------------------------------------------

    def test_the_watchdog_builds_the_record_with_the_one_builder(self) -> None:
        """The gate must not hand-build the record of a piece.

        It used to: five fields, and the reader needed four more. So the
        gate could not see the refusal cap, and the job was blocked by a
        debt that did not exist.
        """
        src = inspect.getsource(bus_mod.MessageBus._auto_deliver_watchdog)
        self.assertIn("piece_record", src,
                      "the watchdog must build the record with the ONE "
                      "builder")
        self.assertNotIn('"deliverable_path":', src,
                         "the watchdog must not hand-build the record: a "
                         "hand-built record is how the gate lost the "
                         "refusal cap, the verdict and the hash")

    def test_the_gate_and_the_planner_agree_on_an_exhausted_piece(self) -> None:
        """THE WHOLE POINT: the gate and the planner ask ONE reader, and
        they are handed the SAME facts."""
        piece = self._piece("README.md", exhausted=True)
        record = self._record(piece)
        gate = bus_mod._failed_piece_is_still_owed(self.cid, self.job_id,
                                                    record)
        planner = paths.failed_piece_is_still_owed(
            record, self.job_id, hash_reader=self._hash_reader,
            company_id=self.cid)
        self.assertEqual(gate, planner,
                         "the gate and the planner must answer the SAME "
                         "question about the same piece")
        self.assertFalse(gate,
                         "an exhausted piece is not a debt, and the job "
                         "must not be blocked by it")


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
