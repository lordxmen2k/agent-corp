"""v2.2.303: a REVISION of a packaging piece does not own the job's entry.

THE GAP v2.2.302 LEFT
---------------------

v2.2.302 fixed the NEW plan: a packaging piece that is created by a plan
is given the JOB FOLDER instead of the job's entry.

But a REPLACEMENT carries the failed piece's own file -- "a replacement
that writes a different file is a different job" -- and that path was
not changed. So when the packaging piece failed and the COO re-planned
it, the revision came back with the ENTRY.

Live proof -- the customer's LumiGreet job (8d350c8a), measured on the
deployed v2.2.302 build. The plan the COO made carried:

    "Rebuild and prove the customer package (deliverable.zip +
     regenerated manifest)"
    output_path: jobs/8d350c8a-.../compose.yaml

So the entry was owned by the shipper of the package again -- the one
piece in the job whose own brief says "do not rewrite another piece's
source file" -- and the job could not ship.

THE FIX
-------

A replacement of a packaging piece owns the JOB FOLDER, and the entry,
which nobody owns, is OWED (v2.2.224) -- so the kernel plans a piece
that writes it.

WHAT THIS TEST PROVES
---------------------
1. A replacement of a failed PACKAGING piece owns the JOB FOLDER.
2. A replacement of a failed ordinary piece STILL owns its own file.
3. A job with no declared files keeps the old behaviour exactly.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel.paths import failed_piece_replacements  # noqa: E402
from agentkernel.task import Subtask, SubtaskState, Task  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402

TASK_ID = "8d350c8a-39b8-4680-9aeb-b1727c11b4fe"

DECLARED = [
    "package.json",
    "README.md",
    "backend/src/server.ts",
    "compose.yaml",
]

PACKAGING_ASSIGNMENT = (
    "Rebuild and prove the customer package from the ACTUAL tree on disk, "
    "and hand over the proof.\n\n"
    "Deliverables you own (you may write these, and only these):\n"
    "- deliverable.zip at the job root (rebuilt from the real tree).\n"
    "- deliverable.zip.manifest.json at the job root (regenerated FROM the "
    "zip you just built).\n"
    "- a package report md at jobs/%s/package-report.md.\n\n"
    "Your job is to assemble and verify, not to rewrite other people's "
    "files." % TASK_ID
)

PACKAGING_BRIEF = (
    "Rebuild the customer package from the ACTUAL tree on disk and prove "
    "it: (a) the deliverable.zip at the job root, (b) a regenerated "
    "deliverable.zip.manifest.json, (c) a short package report.\n\n"
    "Do not rewrite another piece's source file. If you find a defect in "
    "one (for example a non-YAML compose.yaml), list it with its path and "
    "what it should be -- defects are listed, not papered over."
)


class TestTheRevisionOfAPackagingPiece(unittest.TestCase):
    """v2.2.303."""

    def setUp(self) -> None:
        import tempfile
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.tmp.cleanup)
        self.store = TaskStore(Path(self.tmp.name) / "tasks.json")
        self.task = Task.new("LumiGreet: the working web app", spec={
            "deliverable_spec": {
                "required_files": list(DECLARED),
                "entry": "compose.yaml",
                "package_format": "zip",
            }}, created_by="test")
        self.store.save(self.task)

    def _failed(self, spec: dict) -> Subtask:
        sub = Subtask.new(self.task.id, "Integrator", "the package", spec)
        sub.state = SubtaskState.FAILED
        sub.last_notes = "the deliverable is a SET and these files could " \
                         "not be produced after 3 asks each"
        self.store.save_subtask(sub)
        return sub

    def _replacement(self, spec: dict) -> dict:
        out = failed_piece_replacements(self.store, self.task.id)
        self.assertEqual(len(out), 1, out)
        return out[0]

    def test_a_revision_of_a_packaging_piece_owns_the_job_folder(self) -> None:
        """The defect: the revision came back with the ENTRY."""
        self._failed({
            "brief": PACKAGING_BRIEF,
            "assignment": PACKAGING_ASSIGNMENT,
            "output_path": "jobs/%s/compose.yaml" % TASK_ID,
        })
        path = self._replacement({})["output_path"]
        self.assertNotEqual(
            path, "jobs/%s/compose.yaml" % TASK_ID,
            "the revision of the packaging piece owns the job's ENTRY: %s"
            % path)
        self.assertTrue(
            path.endswith("/"),
            "the replacement of a packaging piece owns the JOB FOLDER: %s"
            % path)

    def test_a_revision_of_an_ordinary_piece_still_owns_its_file(self) -> None:
        """The old case still holds."""
        self._failed({
            "brief": "Write compose.yaml to jobs/%s/compose.yaml." % TASK_ID,
            "output_path": "jobs/%s/compose.yaml" % TASK_ID,
        })
        path = self._replacement({})["output_path"]
        self.assertEqual(path, "jobs/%s/compose.yaml" % TASK_ID)


class TestTheJobWithNoDeclaredFiles(unittest.TestCase):
    """v2.2.303 -- the old case, exactly: nothing declared, nothing changes."""

    def setUp(self) -> None:
        import tempfile
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.tmp.cleanup)
        self.store = TaskStore(Path(self.tmp.name) / "tasks.json")
        self.task = Task.new("a job with no declared files", spec={},
                             created_by="test")
        self.store.save(self.task)
        sub = Subtask.new(self.task.id, "Writer", "a note", {
            "brief": "You own notes.md.",
            "output_path": "jobs/%s/notes.md" % self.task.id,
        })
        sub.state = SubtaskState.FAILED
        self.store.save_subtask(sub)

    def test_the_replacement_still_carries_its_own_file(self) -> None:
        out = failed_piece_replacements(self.store, self.task.id)
        self.assertEqual(len(out), 1, out)
        self.assertEqual(out[0]["output_path"],
                         "jobs/%s/notes.md" % self.task.id)


if __name__ == "__main__":
    unittest.main()
