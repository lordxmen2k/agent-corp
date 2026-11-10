"""v2.2.254: A PIECE ASSIGNED TO A REVIEWER IS NOT A STALLED WORKER.

The stall detector reported every RUNNING piece with no
``deliverable_path`` as "the worker never produced a file". The REVIEWER
never produces a file -- it produces a VERDICT -- so a QC piece waiting
for the review to finish was reported as a stalled worker.

And the give-up path fails EVERY running piece of the job when it gives
up -- so one stalled QC piece killed the workers.

Live proof -- the LumiGreet job (8d350c8a), the piece history of the
piece for tests/integration/api.test.ts, 2026-10-28:

    {"from": "running", "to": "failed", "by": "kernel",
     "note": "no progress: QC never produced the file after 3 re-asks
              (limit 3)"}

The Programmer's piece was failed by the QC's stall. The file was never
written, because the piece was killed before the worker got to it.
"""
from __future__ import annotations

import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel.stall import stalled_tasks  # noqa: E402


def _task(state: str = "in_progress", changed_at: float | None = None) -> dict:
    at = time.time() - 900.0 if changed_at is None else changed_at
    return {
        "id": "task-1",
        "state": state,
        "created_at": at,
        "updated_at": at,
        "history": [{"at": at, "from": "submitted", "to": state}],
    }


def _piece(role: str, deliverable_path: str = "", state: str = "running") -> dict:
    return {
        "id": "sub-%s" % role,
        "parent_id": "task-1",
        "assigned_to": role,
        "state": state,
        "deliverable_path": deliverable_path,
        "title": "the piece",
    }


class TestTheReviewerIsNotAStalledWorker(unittest.TestCase):
    def test_a_running_qc_piece_is_not_a_stalled_worker(self) -> None:
        """THE FIX. The reviewer never produces a file -- it rules."""
        tasks = [_task()]
        subs = [_piece("QC")]
        items = stalled_tasks(tasks, subs, now=time.time(),
                              stall_seconds=420.0, running_stall_seconds=600.0)
        self.assertEqual(
            [i for i in items if i.get("reason") == "the worker never "
                                                      "produced a file"],
            [], "a QC piece was reported as a worker that never produced a "
               "file: %r" % (items,))

    def test_a_running_worker_piece_with_no_file_is_still_a_stall(self) -> None:
        """THE FIX. The rule does not touch the real case."""
        tasks = [_task()]
        subs = [_piece("Programmer")]
        items = stalled_tasks(tasks, subs, now=time.time(),
                              stall_seconds=420.0, running_stall_seconds=600.0)
        self.assertTrue(
            [i for i in items if i.get("reason") == "the worker never "
                                                      "produced a file"],
            "the stall rule did not fire for the worker, so this test would "
            "prove nothing: %r" % (items,))

    def test_a_worker_piece_that_has_a_file_is_not_a_stall(self) -> None:
        """THE FIX. A piece that produced its file is not stalled."""
        tasks = [_task()]
        subs = [_piece("Programmer", "jobs/task-1/README.md")]
        items = stalled_tasks(tasks, subs, now=time.time(),
                              stall_seconds=420.0, running_stall_seconds=600.0)
        self.assertEqual(
            [i for i in items if i.get("reason") == "the worker never "
                                                      "produced a file"],
            [], "a piece with a file was reported as a stall: %r" % (items,))


if __name__ == "__main__":
    unittest.main()
