"""THE WORKER IS TOLD ABOUT ITS OWN FILE (v2.2.174).

Found LIVE on the deployed build, 2026-10-27: the Neuragreet web-app job
(task ``13f6a6c9``) wrote five of its six declared files and then looped
for an hour without shipping.

WHAT HAPPENED

The deliverable is a SET of six files and the plan splits it into pieces,
one per file. The kernel checks the whole SET for consistency, so it
found problems in files the piece does not own, and it told the worker of
ONE piece about the problems in ALL of them. Every five seconds::

    force-progress: the code deliverable for 13f6a6c9 does not hang
    together -- telling the worker instead of handing it over

said to the COPYWRITER, whose piece is README.md, about TWENTY-SIX dead
rules in ``styles.css``. The Copywriter rewrote README.md thirty-one
times, hit the tool cap, and the job shipped nothing.

Three defects, all in the same loop:

1. THE PROBLEMS WERE NOT SCOPED TO THE PIECE. A worker was told about
   files it does not own, so it could not do what it was told.

2. THE REJECTED BYTES WERE HANDED BACK TO THE REVIEWER. The hand-over
   gate compares the hash of the content the QC judged, and that hash is
   the hash of the WHOLE SET (v2.2.121). So the gate asked "did the SET
   change?" and answered "yes" when README.md appeared -- while
   ``styles.css`` was byte-for-byte the version the QC had rejected.

3. A FAILED PIECE BLOCKED THE SHIP GATE FOR EVER. The kernel replaced the
   four failed pieces, and the gate kept saying "task 13f6a6c9 has FAILED
   subtask; skipping" on every tick, because the pieces it had already
   replaced were still FAILED.

THE FIX

* A piece OWNS its files: its own output path, and every declared file
  whose path its brief asks it to write. The kernel answers only about
  those files.
* A piece carries the hash of ITS OWN FILE beside the hash of the set it
  was judged in, and "is this the version the QC rejected?" is answered
  with the FILE.
* A FAILED piece that a LATER piece has already replaced is a dead
  branch, not a blocker.

These tests fail on the old tree on the ASSERTION.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel.bus import _failed_piece_was_replaced  # noqa: E402
from agentkernel.tools import (problems_for_owned_files,  # noqa: E402
                                rejected_version_hash)


class _Finding:
    """The shape ``static_check`` returns."""

    def __init__(self, detail: str, file: str = "", severity: str = "error"):
        self.detail = detail
        self.file = file
        self.severity = severity


class TestTheWorkerIsToldAboutItsOwnFile(unittest.TestCase):
    """The kernel must answer about the files the piece owns."""

    def test_a_problem_in_another_file_is_not_this_piece_s_problem(self) -> None:
        findings = [
            _Finding("the stylesheet has a rule for 'btn' but nothing in "
                     "the page uses that class", file="styles.css"),
            _Finding("the script queries 'progress' but no element in the "
                     "page has that class", file="app.js"),
        ]
        problems = problems_for_owned_files(
            findings, {"README.md"}, ["index.html", "app.js", "styles.css",
                                       "README.md"])
        self.assertEqual(
            problems, [],
            "the Copywriter of the README must not be told about the "
            "stylesheet's dead rules -- it cannot fix them, and it spent "
            "thirty-one tool calls trying",
        )

    def test_the_owner_is_told_about_its_own_file(self) -> None:
        findings = [
            _Finding("the stylesheet has a rule for 'btn' but nothing in "
                     "the page uses that class", file="styles.css"),
        ]
        problems = problems_for_owned_files(
            findings, {"styles.css"}, ["index.html", "styles.css"])
        self.assertEqual(len(problems), 1)
        self.assertIn("stylesheet", problems[0])

    def test_the_piece_that_owns_the_folder_is_told_about_the_set(self) -> None:
        """The Integrator's packaging piece owns the whole set."""
        findings = [
            _Finding("the script queries 'progress' but no element in the "
                     "page has that class", file="app.js"),
            _Finding("the stylesheet has a rule for 'btn' but nothing in "
                     "the page uses that class", file="styles.css"),
        ]
        owned = {"index.html", "app.js", "styles.css"}
        problems = problems_for_owned_files(
            findings, owned, ["index.html", "app.js", "styles.css"])
        self.assertEqual(len(problems), 2)

    def test_a_problem_with_no_file_is_only_for_the_whole_set(self) -> None:
        findings = [_Finding("the page loads a file that is not in the "
                              "deliverable")]
        self.assertEqual(
            problems_for_owned_files(
                findings, {"README.md"},
                ["README.md", "app.js", "styles.css"]),
            [],
            "a problem with no file is a problem with the SET, and a piece "
            "that owns one file of the set cannot fix the set",
        )
        self.assertEqual(
            len(problems_for_owned_files(
                findings, {"README.md", "app.js"},
                ["README.md", "app.js"])),
            1,
            "the piece that owns the WHOLE set is told about it",
        )

    def test_a_warning_is_never_a_problem(self) -> None:
        findings = [_Finding("the page is a little sparse", file="app.js",
                             severity="warn")]
        self.assertEqual(
            problems_for_owned_files(findings, {"app.js"}, ["app.js"]), [])


class TestTheRejectedBytesAreRecognised(unittest.TestCase):
    """'Is this the version the QC rejected?' is answered with the FILE."""

    class _Old:
        def __init__(self, file_hash: str = "", set_hash: str = ""):
            self.qc_file_hash = file_hash
            self.qc_content_hash = set_hash

    def test_the_file_answers_it_even_when_the_set_moved(self) -> None:
        old = self._Old(file_hash="file-of-the-rejected-stylesheet",
                        set_hash="hash-of-the-set-at-the-verdict")
        self.assertEqual(
            rejected_version_hash(old, "file-of-the-rejected-stylesheet"),
            "hash-of-the-set-at-the-verdict",
            "the file is byte-for-byte what the QC rejected, so it must not "
            "be handed over again -- even though another file of the set "
            "changed. The hash REPORTED is the piece's own record of what "
            "the QC judged.",
        )

    def test_a_rewritten_file_is_not_the_rejected_version(self) -> None:
        old = self._Old(file_hash="file-of-the-rejected-stylesheet")
        self.assertEqual(
            rejected_version_hash(old, "the-worker-redid-the-file"), "",
            "the worker redid the work: the hand-over must go ahead",
        )

    def test_the_set_hash_is_the_fallback_for_the_older_pieces(self) -> None:
        old = self._Old(set_hash="hash-of-the-set")
        self.assertEqual(
            rejected_version_hash(old, "", "hash-of-the-set"),
            "hash-of-the-set",
        )
        self.assertEqual(rejected_version_hash(old, "", "another-hash"), "")

    def test_nothing_recorded_means_nothing_is_guessed(self) -> None:
        self.assertEqual(rejected_version_hash(self._Old(), "any-hash"), "")


class TestAFailedPieceThatWasReplacedIsNotABlocker(unittest.TestCase):
    """The ship gate must not wait for ever on a piece already replaced."""

    @staticmethod
    def _piece(pid: str, state: str, file: str, created: float) -> dict:
        return {
            "id": pid,
            "state": state,
            "created_at": created,
            "deliverable_path": file,
            "spec": {},
        }

    def test_a_replaced_failure_is_a_dead_branch(self) -> None:
        failed = self._piece("a", "failed", "jobs/t/styles.css", 10.0)
        replacement = self._piece("b", "running", "jobs/t/styles.css", 20.0)
        self.assertTrue(
            _failed_piece_was_replaced([failed, replacement], failed),
            "the stylesheet was handed to a new piece: the failed one is a "
            "dead branch and must not block the ship",
        )

    def test_a_failure_with_no_replacement_still_blocks(self) -> None:
        failed = self._piece("a", "failed", "jobs/t/styles.css", 10.0)
        other = self._piece("b", "running", "jobs/t/app.js", 20.0)
        self.assertFalse(
            _failed_piece_was_replaced([failed, other], failed),
            "no piece took the stylesheet over: the file is still owed and "
            "the gate must wait",
        )

    def test_an_earlier_piece_is_not_a_replacement(self) -> None:
        failed = self._piece("a", "failed", "jobs/t/styles.css", 20.0)
        older = self._piece("b", "running", "jobs/t/styles.css", 10.0)
        self.assertFalse(_failed_piece_was_replaced([failed, older], failed))

    def test_a_failed_replacement_does_not_clear_the_failure(self) -> None:
        failed = self._piece("a", "failed", "jobs/t/styles.css", 10.0)
        also_failed = self._piece("b", "failed", "jobs/t/styles.css", 20.0)
        self.assertFalse(
            _failed_piece_was_replaced([failed, also_failed], failed),
            "the replacement failed too: the file is still owed",
        )

    def test_a_piece_that_owns_no_single_file_is_not_a_replacement(self) -> None:
        failed = self._piece("a", "failed", "jobs/t/styles.css", 10.0)
        folder = self._piece("b", "running", "jobs/t/", 20.0)
        self.assertFalse(_failed_piece_was_replaced([failed, folder], failed))


if __name__ == "__main__":
    unittest.main()
