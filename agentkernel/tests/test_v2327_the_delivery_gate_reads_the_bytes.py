"""THE DELIVERY GATE READS THE BYTES, AND A SPENT CAP IS REPORTED (v2.2.327).

Found LIVE, in the customer's own job (company ``b0882d0f5ac3``, job
``44c4247c-b201-4c5f-aa68-6a773cb85135``), measured on the deployed
v2.2.325 build on 2026-11-22.

WHAT HAPPENED
-------------

Twenty-nine of the thirty declared files were whole and owned. The job
could not ship, and the reason was in two readers that disagreed with
the delivery gate.

**1. The gate asked "is the file THERE?" -- and a truncated file IS
there.** The whole-file rule (v2.2.322) was enforced at the PIECE hand
over and nowhere else, so a declared file that was cut off in the middle
of an expression -- ``tests/e2e/flows.spec.ts``, 35,672 bytes with eight
unclosed brackets -- was a file the customer would have received.

**2. A file that spent its refusal cap was still OWED.** The cap ends
the file's rework (v2.2.325): the replacement planner does not plan it
again, and the plan may not revive it. So the file was not going to be
worked on -- and "owed" is what the job WAITS for. The owed reader
reported it, the ship gate read the FAILED piece that owned it as "still
owed" (bus.py: ``_failed_piece_is_still_owed``), and the job sat with
twenty-eight finished files and no way out.

Live proof, measured on the deployed build: six files had spent their
cap, and two of them -- ``frontend/src/App.tsx`` (30,578 bytes, whole)
and ``backend/src/server.ts`` (15,201 bytes, whole) -- were owned by no
live piece. The job waited for pieces that could not be planned.

"jobs need to finnish there is no getting stuck unless its something like
the API key stops working bots dont get to decide the completion of the
job."

THE RULE
--------

1. **The delivery gate reads the bytes.** A declared file that is not a
   whole file is not deliverable -- and the reader is
   ``complete.file_incomplete_reason``, the SAME reader the owed-file
   reader and the write gate ask, so the three cannot disagree about
   which files are broken.

2. **A file that spent its cap is REPORTED, not owed.** The cap's
   promise is kept in full: the file is not planned again, the ship
   gate does not wait for a piece that cannot exist, and the job says
   so -- in the failure reason, which names the exhausted files.

These tests fail on the old tree on the ASSERTION and not on an import.
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel import bus as bus_mod  # noqa: E402
from agentkernel import paths as job_paths  # noqa: E402
from agentkernel import tools as tools_mod  # noqa: E402
from agentkernel.task import Subtask, SubtaskState, Task  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402

CID = "co-v2327"
NAME = "frontend/src/App.tsx"
#: A file that was cut off in the middle of an expression.
TRUNCATED = "export function App() {\n  return (\n    <div>hello\n"
WHOLE = "export function App() {\n  return (\n    <div>hello</div>\n  );\n}\n"


class _Job:
    """A company, a job, a piece, and the file on disk."""

    def __init__(self, case: unittest.TestCase, content: str,
                 piece_state: SubtaskState = SubtaskState.FAILED,
                 exhausted: bool = False) -> None:
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        case.addCleanup(lambda: tmp.cleanup())
        old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = tmp.name
        case.addCleanup(_Job._restore_env, old)
        root = Path(tmp.name) / "companies" / CID
        (root / "workspace" / "jobs").mkdir(parents=True, exist_ok=True)
        self.store = TaskStore(root / "tasks.json")
        self.job = Task.new(
            "job",
            spec={"deliverable_spec": {"required_files": [NAME],
                                       "entry": NAME}},
            created_by="OWNER")
        self.store.save(self.job)
        path = job_paths.job_dir(CID, self.job.id) / NAME
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        self.piece = Subtask.new(
            parent_id=self.job.id, assigned_to="Programmer",
            title="write %s" % NAME,
            spec={"output_path": "jobs/%s/%s" % (self.job.id, NAME)})
        self.piece.state = piece_state
        # v2.2.333. THIS PIECE WAS REALLY REJECTED.
        #
        # The ship gate holds a job for a piece the reviewer rejected --
        # for ITS OWN file, with the file on disk still the one they
        # rejected. A piece with no verdict and no notes was never
        # rejected for anything, and holding the job on it is the "open
        # for ever" defect (v2.2.333): the PLANNER, which reads the
        # bytes, says the file is finished, and the two readers would
        # disagree for ever.
        #
        # So this fixture carries a REAL rejection, and the two tests
        # below are about the cap alone: one piece that spent it, one
        # that did not.
        self.piece.last_verdict = "fail"
        self.piece.last_notes = ("DEFECT: %s does not close the component, "
                                 "so the build fails at the end of the file."
                                 % NAME)
        self.piece.qc_file_hash = tools_mod._file_content_hash(
            CID, self.job.id, "jobs/%s/%s" % (self.job.id, NAME))
        if exhausted:
            # v2.2.328. The rule is read, not written: the cap is spent
            # under the CURRENT rule, and a mark made under a superseded
            # one is history.
            self.piece.notes = [{"kind": "revision_exhausted",
                                 "at": 1.0, "by": "harness",
                                 "reason": "the cap was spent",
                                 "rule": job_paths.REVISION_REFUSAL_RULE}]
        self.store.save_subtask(self.piece)
        self.spec = {"deliverable_spec": {"required_files": [NAME],
                                          "entry": NAME}}

    @staticmethod
    def _restore_env(old: str | None) -> None:
        if old is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = old


class TestTheDeliveryGateReadsTheBytes(unittest.TestCase):
    """Rule 1. A file that is there but not WHOLE is not deliverable."""

    def test_a_truncated_declared_file_is_not_deliverable(self) -> None:
        job = _Job(self, TRUNCATED)
        missing = tools_mod.missing_deliverable_files(CID, job.job.id,
                                                       job.spec)
        self.assertIn(NAME, missing,
                      "a declared file that was cut off in the middle of an "
                      "expression is not the file the customer asked for: the "
                      "delivery gate must read the bytes, not the names")

    def test_a_whole_declared_file_is_deliverable(self) -> None:
        """THE OLD CASE. A whole file is deliverable."""
        job = _Job(self, WHOLE)
        missing = tools_mod.missing_deliverable_files(CID, job.job.id,
                                                       job.spec)
        self.assertEqual([], missing)

    def test_a_missing_declared_file_is_not_deliverable(self) -> None:
        job = _Job(self, WHOLE)
        (job_paths.job_dir(CID, job.job.id) / NAME).unlink()
        missing = tools_mod.missing_deliverable_files(CID, job.job.id,
                                                       job.spec)
        self.assertIn(NAME, missing)

    def test_a_file_that_is_not_source_code_is_never_blocked(self) -> None:
        """THE OLD CASE. The reader has nothing to say about a README."""
        job = _Job(self, WHOLE)
        readme = job_paths.job_dir(CID, job.job.id) / "README.md"
        readme.write_text("closing braces }}} in prose\n", encoding="utf-8")
        job.spec["deliverable_spec"]["required_files"] = [NAME, "README.md"]
        missing = tools_mod.missing_deliverable_files(CID, job.job.id,
                                                       job.spec)
        self.assertEqual([], missing,
                         "a Markdown file is not bracket structure: the "
                         "reader must not block the delivery on prose")


class TestASpentCapIsReportedNotOwed(unittest.TestCase):
    """Rule 2. The job must not wait for a piece that cannot be planned."""

    def test_a_file_that_spent_its_cap_is_not_owed(self) -> None:
        job = _Job(self, TRUNCATED, piece_state=SubtaskState.SUPERSEDED,
                   exhausted=True)
        owed = job_paths.owed_declared_files(
            job.store, job.job.id, [NAME], company_id=CID)
        self.assertEqual([], owed,
                         "the cap ended this file's rework, so the job is "
                         "not waiting for it: it is REPORTED, not owed")

    def test_a_file_that_did_not_spend_its_cap_is_still_owed(self) -> None:
        """THE OLD CASE. A broken file with no cap spent is still owed."""
        job = _Job(self, TRUNCATED, piece_state=SubtaskState.SUPERSEDED)
        owed = job_paths.owed_declared_files(
            job.store, job.job.id, [NAME], company_id=CID)
        self.assertIn(NAME, [o.get("file") for o in owed])

    def test_a_failed_piece_that_spent_its_cap_does_not_block_the_ship(
            self) -> None:
        """THE LIVE CASE. The gate refused to ship a finished job."""
        job = _Job(self, WHOLE, piece_state=SubtaskState.FAILED,
                   exhausted=True)
        reader = getattr(bus_mod, "_failed_piece_is_still_owed", None)
        self.assertIsNotNone(reader, "the ship gate has no reader")
        owed = reader(CID, job.job.id, job.piece)
        self.assertFalse(owed,
                         "a piece whose file spent the refusal cap holds the "
                         "job for ever: the cap ends the file's rework, so "
                         "the ship gate must not wait for it")

    def test_a_failed_piece_that_did_not_spend_its_cap_still_blocks(
            self) -> None:
        """THE OLD CASE. The gate never ships a job on a guess."""
        job = _Job(self, WHOLE, piece_state=SubtaskState.FAILED)
        reader = getattr(bus_mod, "_failed_piece_is_still_owed", None)
        self.assertIsNotNone(reader, "the ship gate has no reader")
        owed = reader(CID, job.job.id, job.piece)
        self.assertTrue(owed,
                        "a failed piece with no cap spent still holds the "
                        "ship gate: the work may still be owed")

    def test_the_exhausted_reader_reads_a_dict_too(self) -> None:
        """The ship gate reads its pieces as plain rows, not as objects."""
        reader = getattr(job_paths, "piece_is_exhausted", None)
        self.assertIsNotNone(reader, "there is no reader for the cap")
        self.assertTrue(reader({"notes": [{"kind": "revision_exhausted"}]}),
                        "the reader must read a piece that came off the "
                        "store as a plain row")
        self.assertFalse(reader({"notes": [{"kind": "something_else"}]}))


if __name__ == "__main__":
    unittest.main()
