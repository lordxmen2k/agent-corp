"""v2.2.302: the shipper of a PACKAGED job does not own the job's entry.

THE LIVE DEFECT
---------------

The customer's LumiGreet job (8d350c8a) declared 28 files. On the
deployed build, 27 of them were on disk and correct -- and the 28th,
the ENTRY ``compose.yaml``, could never be written, because the piece
that OWNED it was the packaging piece, whose own brief said:

    Do not rewrite another piece's source file. If you find a defect in
    one (for example a non-YAML compose.yaml, or a manifest whose
    icons[] paths disagree with frontend/public/sw.js's SHELL_ASSETS),
    list it with its path and what it should be -- defects are listed,
    not papered over.

and whose assignment said:

    Deliverables you own (you may write these, and only these):
    - deliverable.zip at the job root
    - deliverable.zip.manifest.json at the job root
    - a package report md at jobs/<task>/package-report.md

So the job's entry was owned by the one piece in the job that was
FORBIDDEN to write it. The kernel asked that piece for the file three
times, the piece failed with "the deliverable is a SET and these files
could not be produced after 3 asks each", and the job could not ship.

WHERE IT CAME FROM
------------------

``tools._pin_deliverable_filename`` (v2.2.9) pins the job's declared
deliverable onto the FINAL piece -- so the COO cannot name the wrong
file. It OVERWROTE the packaging piece's own path with the job's entry,
and that is what made the packaging piece the owner of a file of the
set.

THE FIX
-------

A piece that delivers the PACKAGE owns the archive and the manifest --
and the kernel builds both at delivery -- so it owns NO file of the set
the customer asked for, and the ENTRY belongs to the piece that WRITES
it. The packaging piece owns the JOB FOLDER (v2.2.182): it is a check,
not a file.

WHAT THIS TEST PROVES
---------------------
1. A packaging final piece does NOT get the job's entry.
2. A plain final piece STILL gets it (v2.2.9 is not broken).
3. A final piece that claims a declared file STILL gets it.
4. The entry is OWED when only a packaging piece owns it -- so the
   kernel plans a piece that writes it.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel.paths import owed_declared_files  # noqa: E402
from agentkernel.task import Subtask, SubtaskState, Task  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402
from agentkernel.tools import _pin_deliverable_filename  # noqa: E402

try:  # the reader v2.2.302 adds; the OLD tree does not have it
    from agentkernel.paths import piece_is_a_packaging_piece  # noqa: E402
except ImportError:  # pragma: no cover - the old tree
    piece_is_a_packaging_piece = None  # type: ignore[assignment]

TASK_ID = "8d350c8a-39b8-4680-9aeb-b1727c11b4fe"

DECLARED = [
    "package.json",
    "README.md",
    "backend/src/server.ts",
    "compose.yaml",
]

#: The packaging piece, word for word from the live job.
PACKAGING_ASSIGNMENT = (
    "Rebuild and prove the customer package from the ACTUAL tree on disk, "
    "and hand over the proof.\n\n"
    "Deliverables you own (you may write these, and only these):\n"
    "- deliverable.zip at the job root (rebuilt from the real tree).\n"
    "- deliverable.zip.manifest.json at the job root (regenerated FROM the "
    "zip you just built).\n"
    "- a package report md at jobs/8d350c8a-39b8-4680-9aeb-b1727c11b4fe/"
    "package-report.md.\n\n"
    "The package must contain the whole product -- not a picture of one. "
    "Your job is to assemble and verify, not to rewrite other people's "
    "files."
)

PACKAGING_BRIEF = (
    "Rebuild the customer package from the ACTUAL tree on disk and prove "
    "it: (a) the deliverable.zip at the job root, (b) a regenerated "
    "deliverable.zip.manifest.json, (c) a short package report.\n\n"
    "Do not rewrite another piece's source file. If you find a defect in "
    "one (for example a non-YAML compose.yaml, or a manifest whose "
    "icons[] paths disagree with frontend/public/sw.js's SHELL_ASSETS), "
    "list it with its path and what it should be -- defects are listed, "
    "not papered over."
)


class _Task:
    """A job whose contract is a PACKAGE of four files."""

    spec = {
        "text": "build it",
        "deliverable_filename": "compose.yaml",
        "deliverable_spec": {
            "required_files": list(DECLARED),
            "entry": "compose.yaml",
            "package_format": "zip",
        },
    }


class TestThePackagingPieceDoesNotOwnTheEntry(unittest.TestCase):
    """v2.2.302."""

    def test_a_packaging_final_piece_does_not_get_the_entry(self) -> None:
        """The defect: the entry was owned by the packaging piece."""
        spec = _pin_deliverable_filename(
            {"brief": PACKAGING_BRIEF,
             "assignment": PACKAGING_ASSIGNMENT,
             "output_path": "jobs/%s/deliverable.zip" % TASK_ID},
            _Task(), TASK_ID, final=True)
        self.assertNotEqual(
            spec.get("output_path"), "jobs/%s/compose.yaml" % TASK_ID,
            "the packaging piece was given the job's ENTRY: %s"
            % spec.get("output_path"))

    def test_a_plain_final_piece_still_gets_the_entry(self) -> None:
        """v2.2.9 is not broken: the pin still corrects the COO."""
        spec = _pin_deliverable_filename(
            {"brief": "Write compose.yaml to jobs/%s/compose.yaml. "
                      "The job declared this file." % TASK_ID,
             "output_path": "deliverable.md"},
            _Task(), TASK_ID, final=True)
        self.assertEqual(spec.get("output_path"),
                         "jobs/%s/compose.yaml" % TASK_ID)

    def test_a_final_piece_that_claims_the_entry_still_gets_it(self) -> None:
        """A piece that CLAIMS a declared file owns it."""
        spec = _pin_deliverable_filename(
            {"brief": "You own compose.yaml and README.md for this job.",
             "output_path": "deliverable.md"},
            _Task(), TASK_ID, final=True)
        self.assertEqual(spec.get("output_path"),
                         "jobs/%s/compose.yaml" % TASK_ID)


class TestTheOwnershipReader(unittest.TestCase):
    """v2.2.302 -- the reader that tells the two apart."""

    def _reader(self):
        """The reader, or a clean FAILURE saying it is not there yet."""
        self.assertIsNotNone(
            piece_is_a_packaging_piece,
            "the reader that tells a PACKAGING piece from a piece that "
            "writes a file does not exist yet, so the packaging piece "
            "still owns the job's entry")
        return piece_is_a_packaging_piece

    def test_the_packaging_piece_is_a_packaging_piece(self) -> None:
        self.assertTrue(self._reader()(
            {"brief": PACKAGING_BRIEF,
             "assignment": PACKAGING_ASSIGNMENT}, DECLARED))

    def test_a_plain_piece_is_not_a_packaging_piece(self) -> None:
        self.assertFalse(self._reader()(
            {"brief": "Write compose.yaml to jobs/x/compose.yaml."},
            DECLARED))

    def test_a_piece_that_claims_a_declared_file_is_not_packaging(self) -> None:
        self.assertFalse(self._reader()(
            {"brief": "You own compose.yaml for this job."}, DECLARED))


class TestTheEntryIsOwedWhenOnlyThePackagingPieceOwnsIt(unittest.TestCase):
    """v2.2.302 -- a file no piece owns is OWED, and the kernel plans it."""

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

    def _add(self, spec: dict, state: SubtaskState = SubtaskState.RUNNING
             ) -> Subtask:
        sub = Subtask.new(self.task.id, "Integrator", "the package", spec)
        sub.state = state
        self.store.save_subtask(sub)
        return sub

    def test_the_entry_is_owed_when_only_the_packaging_piece_owns_it(
            self) -> None:
        """The live shape: the packaging piece is the only live piece."""
        job = self.task.id
        self._add({"brief": PACKAGING_BRIEF,
                   "assignment": PACKAGING_ASSIGNMENT,
                   "output_path": "jobs/%s/compose.yaml" % job})
        owed = owed_declared_files(self.store, self.task.id, DECLARED)
        names = [str(o.get("file") or "") for o in owed]
        self.assertIn(
            "compose.yaml", names,
            "the entry is not owed, so nothing will write it: %s" % names)

    def test_the_entry_is_not_owed_when_a_real_piece_owns_it(self) -> None:
        """The old case: a piece that writes the file owns it."""
        job = self.task.id
        self._add({"brief": "Write compose.yaml to jobs/%s/compose.yaml."
                             % job,
                   "output_path": "jobs/%s/compose.yaml" % job})
        owed = owed_declared_files(self.store, self.task.id, DECLARED)
        names = [str(o.get("file") or "") for o in owed]
        self.assertNotIn(
            "compose.yaml", names,
            "the entry is owed even though a piece owns it: %s" % names)


if __name__ == "__main__":
    unittest.main()
