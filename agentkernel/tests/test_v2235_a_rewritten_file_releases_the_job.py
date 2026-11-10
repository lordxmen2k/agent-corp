"""A REWRITTEN FILE RELEASES THE JOB (v2.2.235).

THE BUG (found live, 2026-10-28, the Neuragreet web-app job 13f6a6c9).

The Programmer DID the work the reviewer asked for: the file on disk no
longer carried the active-state hook the reviewer rejected. But the two
revisions of that piece FAILED anyway -- they were handed over before
the rewrite landed -- and the ship gate logged

    auto-deliver: task 13f6a6c9 has FAILED subtask; skipping

every fifteen seconds, for ever, with six correct files on disk and no
way out.

The reconciler already knew the rule (v2.2.174): "a rejection survives
as long as the file is byte-for-byte what the reviewer rejected". The
SHIP GATE did not know it.

These tests fail on the old tree on the ASSERTION.
"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

from agentkernel import bus  # noqa: E402
from agentkernel.tools import _file_content_hash  # noqa: E402

CID = "co-v2235"
TID = "task-v2235"


class TestTheRewrittenFile(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.mkdtemp(prefix="v2235-")
        self._old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = self._tmp
        self.addCleanup(self._restore_env)
        root = Path(self._tmp) / "companies" / "companies" / CID
        self.folder = root / "workspace" / "jobs" / TID
        self.folder.mkdir(parents=True, exist_ok=True)
        self.file = self.folder / "index.html"
        self.file.write_text("<html>the work was done</html>",
                              encoding="utf-8")

    def _restore_env(self) -> None:
        if self._old is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old

    def _piece(self, verdict: str = "fail", hash_: str = "") -> dict:
        return {
            "id": "p1",
            "parent_id": TID,
            "state": "failed",
            "assigned_to": "Programmer",
            "last_verdict": verdict,
            "last_notes": "the reviewer rejected this file",
            "qc_file_hash": hash_,
            "deliverable_path": "jobs/%s/index.html" % TID,
            "spec": {"output_path": "jobs/%s/index.html" % TID},
        }

    def _hash_now(self) -> str:
        return _file_content_hash(CID, TID, "jobs/%s/index.html" % TID)

    def test_a_file_that_was_rewritten_is_not_owed(self) -> None:
        piece = self._piece(hash_="a-hash-of-the-rejected-version")
        self.assertFalse(
            bus._failed_piece_is_still_owed(CID, TID, piece),
            "the file on disk is not the version that was rejected: the "
            "work was done and the rejection is history")

    def test_a_file_that_is_still_the_rejected_one_is_owed(self) -> None:
        piece = self._piece(hash_=self._hash_now())
        self.assertTrue(
            bus._failed_piece_is_still_owed(CID, TID, piece),
            "the file on disk IS the version that was rejected: the work is "
            "still owed")

    def test_a_piece_without_a_hash_is_owed(self) -> None:
        piece = self._piece(hash_="")
        self.assertTrue(
            bus._failed_piece_is_still_owed(CID, TID, piece),
            "the gate never ships a job on a guess")

    def test_a_piece_the_reviewer_did_not_fail_is_owed(self) -> None:
        piece = self._piece(verdict="", hash_="something")
        self.assertTrue(
            bus._failed_piece_is_still_owed(CID, TID, piece),
            "a piece that failed for another reason is not a rejection of "
            "a file, and it still has to be dealt with")

    def test_a_missing_file_is_owed(self) -> None:
        self.file.unlink()
        piece = self._piece(hash_="a-hash")
        self.assertTrue(
            bus._failed_piece_is_still_owed(CID, TID, piece),
            "a file that is gone is work that is still owed")


if __name__ == "__main__":
    unittest.main()
