"""v2.2.291 -- THE FILE IS THE PATH INSIDE THE JOB FOLDER.

THE LIVE DEFECT
---------------
The customer's LumiGreet job (8d350c8a) had TWO failed pieces that
owned the same file -- "backend/migrations/001_initial.sql" (28041195
and df68c9a0) -- and the ship gate skips a job that has a FAILED piece.

So the job needed a re-plan. And the re-plan could never work, for two
reasons the old code had baked in:

1. The plan lock refused the re-plan, because the kernel inferred
   "is this a revision?" by comparing the plan's output_path with the
   failed piece's path BY BASENAME. One file, several failed attempts,
   one match: the plan was taken for a revision of the FIRST one, and
   the SECOND one stayed FAILED for ever.

2. Even the matching was wrong. "backend/migrations/001_initial.sql"
   and "seed/001_initial.sql" are two DIFFERENT files, and the basename
   said they were the same.

WHAT THIS TEST PROVES
---------------------
* Every FAILED piece that owned the file is found, not just the first.
* The key is the path inside the job folder, so two files with the same
  basename are two files.
* A path in ANOTHER job's folder is not this job's file at all.
* The list is ordered oldest first, so the LAST one is the direct
  predecessor the new piece replaces.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel import tools  # noqa: E402
from agentkernel.task import Subtask, SubtaskState  # noqa: E402

JOB = "job-000000001"


def _failed(sub_id: str, path: str, created_at: float) -> Subtask:
    return Subtask(
        id=sub_id, parent_id=JOB, assigned_to="Programmer",
        title="the migration",
        spec={"output_path": "jobs/%s/%s" % (JOB, path),
              "brief": "Write the migration."},
        state=SubtaskState.FAILED, created_at=created_at, updated_at=created_at,
        deliverable_path="jobs/%s/%s" % (JOB, path),
        last_notes="the worker did not redo the work the QC asked for",
    )


def _reader(testcase: unittest.TestCase):
    """The ONE reader for "the failed pieces that owned this file".

    The assertion is the point: on a kernel that has no such reader the
    test must fail on the ASSERTION, not on a missing attribute.
    """
    testcase.assertTrue(
        hasattr(tools, "failed_pieces_for_a_file"),
        "the kernel must have ONE reader for 'the failed pieces of this "
        "file'")
    return tools.failed_pieces_for_a_file


class TestEveryFailedPieceOfTheFileIsFound(unittest.TestCase):
    """THE FIX. One file, several failed attempts, ALL of them replaced."""

    def test_two_failed_pieces_of_one_file_are_both_found(self) -> None:
        """THE LIVE DEFECT. The customer's job, exactly."""
        reader = _reader(self)
        subs = [
            _failed("piece-0000001", "backend/migrations/001_initial.sql", 10.0),
            _failed("piece-0000002", "backend/migrations/001_initial.sql", 20.0),
        ]
        out = "jobs/%s/backend/migrations/001_initial.sql" % JOB

        found = reader(JOB, subs, out)

        self.assertEqual(2, len(found),
                         "both failed attempts at the file must be found: %d"
                         % len(found))
        self.assertEqual(["piece-0000001", "piece-0000002"],
                         [s.id for s in found])

    def test_the_last_one_is_the_direct_predecessor(self) -> None:
        """The worker replaces the MOST RECENT attempt; the older one is
        superseded with it."""
        reader = _reader(self)
        subs = [
            _failed("piece-0000002", "backend/migrations/001_initial.sql", 20.0),
            _failed("piece-0000001", "backend/migrations/001_initial.sql", 10.0),
        ]
        out = "jobs/%s/backend/migrations/001_initial.sql" % JOB

        found = reader(JOB, subs, out)

        self.assertEqual(["piece-0000001", "piece-0000002"],
                         [s.id for s in found],
                         "oldest first: the last one is the predecessor")

    def test_a_plan_that_names_the_file_without_the_folder_finds_it(self) -> None:
        """The plan may name the file as "backend/src/x.ts" and the piece
        as "jobs/<job>/backend/src/x.ts". Those are the SAME file."""
        reader = _reader(self)
        subs = [_failed("piece-0000001", "backend/src/config.ts", 10.0)]

        found = reader(JOB, subs, "backend/src/config.ts")

        self.assertEqual(1, len(found),
                         "the same file, spelled the two ways it is spelled")


class TestTheBasenameIsNotTheFile(unittest.TestCase):
    """THE FIX. A basename is not a file."""

    def test_two_files_with_the_same_basename_are_two_files(self) -> None:
        reader = _reader(self)
        subs = [_failed("piece-0000001",
                        "backend/migrations/001_initial.sql", 10.0)]

        found = reader(JOB, subs,
                       "jobs/%s/seed/001_initial.sql" % JOB)

        self.assertEqual([], found,
                         "seed/001_initial.sql is NOT "
                         "backend/migrations/001_initial.sql")

    def test_a_path_in_another_job_is_not_this_job(self) -> None:
        reader = _reader(self)
        subs = [_failed("piece-0000001",
                        "backend/migrations/001_initial.sql", 10.0)]

        found = reader("job-OTHER", subs,
                       "jobs/job-OTHER/backend/migrations/001_initial.sql")

        self.assertEqual([], found,
                         "a piece of another job is not this job's piece")


class TestTheOldCaseStillWorks(unittest.TestCase):
    """A change that widens a feature must prove the old case still works."""

    def test_one_failed_piece_is_still_found(self) -> None:
        reader = _reader(self)
        subs = [_failed("piece-0000001", "frontend/public/manifest.webmanifest",
                        10.0)]

        found = reader(JOB, subs,
                       "jobs/%s/frontend/public/manifest.webmanifest" % JOB)

        self.assertEqual(1, len(found))

    def test_no_failed_pieces_means_no_replacement(self) -> None:
        reader = _reader(self)
        self.assertEqual([], reader(JOB, [], "a.ts"))

    def test_a_path_with_no_folder_is_no_file(self) -> None:
        reader = _reader(self)
        self.assertEqual([], reader(JOB, [], ""))


if __name__ == "__main__":
    unittest.main()
