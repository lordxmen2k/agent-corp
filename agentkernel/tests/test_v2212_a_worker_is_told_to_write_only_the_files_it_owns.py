"""A WORKER IS TOLD TO WRITE ONLY THE FILES IT OWNS (v2.2.212).

THE BUG (live, 2026-10-27, the LumiGreet job).

The plan gave four pieces to four roles. The WRITER owned README.md.
The Writer asked for ``app.js``, ``index.html``, ``sw.js`` and
``manifest.webmanifest`` -- files that belong to the Programmer's piece
-- and the kernel answered, for every one of them:

    file not found: jobs/6c9ecc95.../app.js -- you have not written it
    yet
    note: "This is YOUR job's deliverable and it does not exist on disk
           yet -- you have not written it. Write it now with
           write_file(path=..., content=...)"

"YOUR job's deliverable" was the lie. The check was "is this path
inside YOUR job's folder?" -- and every file of the job is inside the
job's folder. So the kernel told the WRITER to write the Programmer's
files. A worker told to write a file it does not own writes it, and
then two roles write the same file.

These tests fail on the old tree on the ASSERTION.
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

from agentkernel import tools  # noqa: E402


class TestAWorkerIsToldToWriteOnlyTheFilesItOwns(unittest.TestCase):
    """v2.2.212. THE CORRECTION IS SCOPED TO THE PIECE."""

    def _root(self, tmp: str) -> Path:
        root = Path(tmp)
        job = root / "workspace" / "jobs" / "mine-1111"
        job.mkdir(parents=True)
        (job / "README.md").write_text("# mine", encoding="utf-8")
        return root

    def test_a_file_the_piece_owns_is_still_called_its_own(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self._root(tmp)
            out = tools._file_not_found(
                root, "jobs/mine-1111/README.md", "jobs/mine-1111/README.md",
                [], task_id="mine-1111", role="Writer",
                owned_names=["README.md"])
            self.assertTrue(out.get("not_written_yet"),
                            "the piece's own unwritten file was not named")

    def test_a_file_another_piece_owns_is_not_the_pieces_own(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self._root(tmp)
            out = tools._file_not_found(
                root, "jobs/mine-1111/app.js", "jobs/mine-1111/app.js",
                [], task_id="mine-1111", role="Writer",
                owned_names=["README.md"])
            self.assertFalse(out.get("not_written_yet"),
                             "the Writer was told to write the Programmer's "
                             "app.js")
            self.assertNotIn("you have not written it yet",
                             str(out.get("error") or ""))

    def test_when_the_kernel_does_not_know_the_pieces_files_it_stays_loose(self):
        """Not knowing is not the same as knowing the file is somebody's."""
        with tempfile.TemporaryDirectory() as tmp:
            root = self._root(tmp)
            out = tools._file_not_found(
                root, "jobs/mine-1111/app.js", "jobs/mine-1111/app.js",
                [], task_id="mine-1111", role="Writer", owned_names=None)
            self.assertTrue(out.get("not_written_yet"),
                            "the loose rule must still hold when the kernel "
                            "cannot tell")


if __name__ == "__main__":
    unittest.main()
