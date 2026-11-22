"""A SCRIPT'S PATH IS RELATIVE TO THE JOB FOLDER (v2.2.321).

Found LIVE on the customer's own job, measured on the deployed v2.2.320
build, 2026-11-22: the LumiGreet job
``44c4247c-b201-4c5f-aa68-6a773cb85135`` (Software Developer Corp
``b0882d0f5ac3``).

WHAT HAPPENED
-------------

The job owes three PWA icons, and a PNG is BINARY: ``write_file`` writes
text, so the icons are written by a SCRIPT (``run_python``), which runs with
the JOB FOLDER as its working directory.

The owed-file brief said -- and this is the kernel's own sentence:

    This file is BINARY: write_file writes text, so it cannot produce this
    file. Use run_python -- it runs in this job's own folder -- to write the
    real bytes to that exact path ...

"that exact path" was the CANONICAL path, ``jobs/<id>/<rel>``, which is a
path from the COMPANY root. So the Programmer put that string in its script
and the script wrote the file to::

    <job folder>/jobs/44c4247c-.../frontend/public/icons/icon-512.png

A path that names the job folder TWICE. Two of the three icons landed
correctly; the third landed here, and the package the customer would have
received carried the icon inside a nested ``jobs/`` tree while the DECLARED
file was not there at all.

THE RULE
--------

**A script's path is relative to the job folder.** The kernel names the
canonical path because that is the path the TOOLS take; a script runs
inside the job folder, so the path inside it is the job-relative one. The
guidance has to say which is which.

**And a path that names the job folder twice is the same file.** The
package is the job's own tree: a member under ``jobs/`` is not part of it,
and when the second segment is THIS job's id it is a file the job owes --
so it ships at the path the job owes.

These tests fail on the old tree on the ASSERTION.
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

from agentkernel import package as pkg  # noqa: E402
from agentkernel import agent as agent_mod  # noqa: E402

JOB = "44c4247c-b201-4c5f-aa68-6a773cb85135"
ICON = "frontend/public/icons/icon-512.png"


def _reader(name):
    """The reader under test, or None. NEVER a bare import.

    A test that fails on an IMPORT proves nothing about the fix, so the
    name is looked up at run time and the test fails on the ASSERTION.
    """
    return getattr(agent_mod, name, None)


class TestTheScriptPath(unittest.TestCase):
    """THE PATH A SCRIPT USES."""

    def test_the_reader_exists(self) -> None:
        self.assertIsNotNone(_reader("_script_relative_path"),
                             "the kernel needs ONE reader of the path a "
                             "script uses")

    def test_the_canonical_path_becomes_the_job_relative_one(self) -> None:
        reader = _reader("_script_relative_path")
        self.assertIsNotNone(reader)
        self.assertEqual(ICON, reader("jobs/%s/%s" % (JOB, ICON)),
                         "a script runs in the job folder, so the path inside "
                         "it is the job-relative one")

    def test_a_job_relative_path_is_unchanged(self) -> None:
        reader = _reader("_script_relative_path")
        self.assertIsNotNone(reader)
        self.assertEqual(ICON, reader(ICON),
                         "a path that is already relative stays relative")

    def test_a_path_with_no_jobs_prefix_is_unchanged(self) -> None:
        reader = _reader("_script_relative_path")
        self.assertIsNotNone(reader)
        self.assertEqual("frontend/vite.config.ts",
                         reader("frontend/vite.config.ts"),
                         "the reader only removes the job prefix")


class TestTheGuidance(unittest.TestCase):
    """THE BRIEF MUST NAME THE PATH A SCRIPT USES."""

    def test_the_binary_note_names_the_job_relative_path(self) -> None:
        note_fn = _reader("_binary_file_note")
        self.assertIsNotNone(note_fn)
        note = note_fn(ICON)
        self.assertIn(ICON, note,
                      "the brief must name the path the script writes to")
        self.assertNotIn("jobs/%s/%s" % (JOB, ICON), note,
                         "the brief must not name the canonical path for a "
                         "script: the script would write it into a nested "
                         "folder named jobs")

    def test_the_binary_note_says_the_path_is_relative(self) -> None:
        note_fn = _reader("_binary_file_note")
        self.assertIsNotNone(note_fn)
        note = note_fn(ICON)
        self.assertIn("RELATIVE", note.upper(),
                      "the brief must say the path is relative to the job "
                      "folder, because that is where the script runs")

    def test_the_how_to_write_sentence_names_the_script_path(self) -> None:
        how_fn = _reader("_how_to_write_the_file")
        self.assertIsNotNone(how_fn)
        how = how_fn("jobs/%s/%s" % (JOB, ICON))
        self.assertIn(ICON, how,
                      "the guidance must name the path the script writes to")
        self.assertNotIn("jobs/%s/%s" % (JOB, ICON), how,
                         "the canonical path inside a script lands the file "
                         "in a nested folder named jobs")

    def test_a_text_file_is_still_written_with_write_file(self) -> None:
        """The old case still works: a source file is written as text."""
        how_fn = _reader("_how_to_write_the_file")
        self.assertIsNotNone(how_fn)
        how = how_fn("jobs/%s/backend/src/server.ts" % JOB)
        self.assertIn("write_file(path=", how,
                      "a text file is written with write_file")
        self.assertNotIn("run_python", how,
                         "a text file does not need a script")

    def test_a_lockfile_is_still_resolved_not_typed(self) -> None:
        """The old case still works: the resolver writes the lockfile."""
        how_fn = _reader("_how_to_write_the_file")
        self.assertIsNotNone(how_fn)
        how = how_fn("jobs/%s/package-lock.json" % JOB)
        self.assertIn("npm_lockfile", how,
                      "a lockfile is the resolver's output")


class TestThePackage(unittest.TestCase):
    """THE PACKAGE IS THE JOB'S OWN TREE."""

    def setUp(self) -> None:
        self._tmp = tempfile.mkdtemp(prefix="v2321-")
        # The packer packs the JOB FOLDER, so the root IS the job folder.
        self.root = Path(self._tmp)
        (self.root / "frontend" / "public" / "icons").mkdir(parents=True,
                                                             exist_ok=True)
        # The file the worker wrote at the DOUBLED path.
        doubled = self.root / "jobs" / JOB
        (doubled / "frontend" / "public" / "icons").mkdir(parents=True,
                                                          exist_ok=True)
        (doubled / "frontend" / "public" / "icons"
         / "icon-512.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"x" * 32)
        (self.root / "compose.yaml").write_text("services: {}\n",
                                                encoding="utf-8")

    def _members(self, job_id: str = JOB) -> list:
        """The packer's member list, with the job id.

        A packer that cannot be told which job this is CANNOT re-root a
        doubled path -- so that is an ASSERTION failure, not a TypeError
        the test does not understand.
        """
        reader = pkg._safe_members
        try:
            return reader(self.root, (), (), job_id=job_id)
        except TypeError as exc:
            raise AssertionError(
                "the packer must be able to re-root a path that names the "
                "job folder twice, so it has to be told which job this is: "
                "%s" % exc) from exc

    def test_the_doubled_path_ships_at_the_path_the_job_owes(self) -> None:
        members = self._members()
        rels = [rel for _path, rel in members]
        self.assertIn(ICON, rels,
                      "a path that names the job folder twice is the same "
                      "file: it ships at the path the job owes")

    def test_the_nested_job_tree_does_not_ship(self) -> None:
        members = self._members()
        rels = [rel for _path, rel in members]
        for rel in rels:
            self.assertFalse(rel.startswith("jobs/"),
                             "the package is the job's own tree: %s is not "
                             "part of it" % rel)

    def test_the_right_path_wins_when_both_are_there(self) -> None:
        right = self.root / "frontend" / "public" / "icons"
        (right / "icon-512.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"y" * 8)
        members = self._members()
        rels = [rel for _path, rel in members]
        self.assertEqual(1, rels.count(ICON),
                         "the customer gets ONE file: the one at the "
                         "declared path")

    def test_a_job_that_is_not_this_one_does_not_ship(self) -> None:
        """A nested path under another job's id is not part of the tree."""
        other = self.root / "jobs" / "other-job"
        other.mkdir(parents=True, exist_ok=True)
        (other / "stray.txt").write_text("x", encoding="utf-8")
        members = self._members()
        rels = [rel for _path, rel in members]
        self.assertNotIn("jobs/other-job/stray.txt", rels,
                         "another job's folder is not part of this package")

    def test_the_old_case_still_holds(self) -> None:
        """A package with no doubled path is unchanged."""
        members = pkg._safe_members(self.root, (), ())
        rels = [rel for _path, rel in members]
        self.assertIn("jobs/%s/%s" % (JOB, ICON), rels,
                      "without the job id the reader cannot re-root, and "
                      "the old behaviour stands")
        self.assertIn("compose.yaml", rels,
                      "the job's own files still ship")


if __name__ == "__main__":
    unittest.main()
