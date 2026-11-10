"""A PIECE THE REVIEWER REJECTED IS NOT DROPPED (v2.2.179).

Found LIVE on the deployed build, 2026-10-27: the Neuragreet web-app job
(task ``13f6a6c9``) lost the reviewer's verdict.

WHAT HAPPENED

The reviewer rejected the Programmer's piece at 06:58:50 with three
precise, correct fixes: index.html never links manifest.webmanifest, the
advance button is not labelled the way the brief names it, and the
sign-in notice contradicts what the app actually does.

Fifteen seconds later the plan reconciler logged::

    plan-reconcile: task 13f6a6c9 -- superseded 1 orphan piece(s): c18352de

The reconciler drops the pieces the current plan does not name, and it
drops a FAILED piece because a failed piece blocks the delivery gate for
ever. But a rejection is not "the work is over": the file on disk was not
acceptable, and the plan dropping the piece did not make it acceptable.
The verdict was the only record of what was wrong with the deliverable,
and it went with the piece.

THE FIX

A rejection survives as long as the file is byte-for-byte what the
reviewer rejected. When the worker rewrites the file, the bytes differ,
the old piece really is history, and it can be dropped.

These tests fail on the old tree on the ASSERTION.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel import plan_reconcile, tools  # noqa: E402


class _Sub:
    """A piece, in the shape the reconciler reads."""

    def __init__(self, verdict: str = "fail", file_hash: str = "rejected",
                 path: str = "jobs/t1/index.html"):
        self.id = "piece-1"
        self.state = "failed"
        self.last_verdict = verdict
        self.qc_file_hash = file_hash
        self.deliverable_path = path
        self.spec = {"output_path": path}


class TestARejectionIsNotDropped(unittest.TestCase):
    """The reviewer's verdict is work that is still owed."""

    def setUp(self) -> None:
        self._real = tools._file_content_hash
        self.hash = "rejected"
        tools._file_content_hash = lambda *a, **k: self.hash

    def tearDown(self) -> None:
        tools._file_content_hash = self._real

    def test_an_unchanged_rejected_file_still_owes_work(self) -> None:
        self.assertTrue(
            plan_reconcile._rejection_still_owes(_Sub(), "company", "t1"),
            "the file on disk is byte-for-byte what the reviewer rejected: "
            "the piece must stay alive so a replan replaces it WITH the "
            "reviewer's notes",
        )

    def test_a_rewritten_file_is_history(self) -> None:
        self.hash = "the-worker-redid-it"
        self.assertFalse(
            plan_reconcile._rejection_still_owes(_Sub(), "company", "t1"),
            "the file changed: the old piece is history and may be dropped",
        )

    def test_a_piece_the_reviewer_passed_is_not_a_debt(self) -> None:
        self.assertFalse(plan_reconcile._rejection_still_owes(
            _Sub(verdict="pass"), "company", "t1"))

    def test_a_piece_with_no_file_hash_is_not_a_debt(self) -> None:
        """Judged before the file hash existed: the record cannot say."""
        self.assertFalse(plan_reconcile._rejection_still_owes(
            _Sub(file_hash=""), "company", "t1"))

    def test_a_piece_that_owns_no_file_is_not_a_debt(self) -> None:
        self.assertFalse(plan_reconcile._rejection_still_owes(
            _Sub(path="jobs/t1/"), "company", "t1"))


if __name__ == "__main__":
    unittest.main()
