"""v2.2.274: A REQUEST THAT NAMES THE FILE GETS THE FILE.

    (the reviewer's notes on the LumiGreet job, 8d350c8a)
    "NO deliverable_content in this request: the body carries only
     brief/output_path/qc_feedback -- QC cannot read the disk, so the
     full byte-exact text of <path> must be pasted into the re-filed
     request."

WHAT HAPPENED. The worker handed the reviewer its own BRIEF -- the
piece's spec -- and the spec calls the file "output_path". The kernel
looked for "deliverable_path", found nothing, attached no content, and
the reviewer was asked to judge a file it cannot read. So it failed the
piece, and the notes said the same omission had already failed the
manifest job TWICE.

THE RULE. The file the request NAMES is the file the reviewer gets.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel import tools  # noqa: E402


class _Sub:
    def __init__(self, deliverable_path: str = "") -> None:
        self.deliverable_path = deliverable_path
        self.parent_id = "task-1"
        self.spec = {}


class _Tasks:
    def __init__(self, sub) -> None:
        self._sub = sub

    def get_subtask(self, sub_id):
        return self._sub


class _Ctx:
    def __init__(self, sub) -> None:
        self.tasks = _Tasks(sub)
        self.role = "Programmer"
        self.current_task_id = "task-1"


class TestTheFileTheRequestNames(unittest.TestCase):
    def test_the_output_path_becomes_the_deliverable_path(self) -> None:
        """THE FIX. The worker's brief names the file."""
        body = {"text": "ready for review",
                "subtask_id": "sub-1",
                "output_path": "jobs/task-1/frontend/public/manifest.webmanifest",
                "brief": "the brief",
                "qc_feedback": "the notes"}
        ctx = _Ctx(_Sub("jobs/task-1/frontend/public/manifest.webmanifest"))
        tools._name_the_file_in_a_review_request(ctx, body)
        self.assertEqual("jobs/task-1/frontend/public/manifest.webmanifest",
                         body["deliverable_path"])

    def test_the_pieces_own_path_is_the_fallback(self) -> None:
        """THE FIX. The request named no file; the piece knows its own."""
        body = {"text": "ready for review", "subtask_id": "sub-1"}
        ctx = _Ctx(_Sub("jobs/task-1/frontend/index.html"))
        tools._name_the_file_in_a_review_request(ctx, body)
        self.assertEqual("jobs/task-1/frontend/index.html",
                         body["deliverable_path"])

    def test_a_request_that_names_a_file_is_left_alone(self) -> None:
        """THE FIX. The worker's own path wins."""
        body = {"text": "ready for review",
                "subtask_id": "sub-1",
                "deliverable_path": "jobs/task-1/compose.yaml"}
        ctx = _Ctx(_Sub("jobs/task-1/frontend/index.html"))
        tools._name_the_file_in_a_review_request(ctx, body)
        self.assertEqual("jobs/task-1/compose.yaml", body["deliverable_path"])

    def test_a_request_with_no_file_at_all_is_not_invented(self) -> None:
        """THE FIX. The kernel does not make up a file."""
        body = {"text": "ready for review", "subtask_id": "sub-1"}
        ctx = _Ctx(_Sub(""))
        tools._name_the_file_in_a_review_request(ctx, body)
        self.assertNotIn("deliverable_path", body)


if __name__ == "__main__":
    unittest.main()
