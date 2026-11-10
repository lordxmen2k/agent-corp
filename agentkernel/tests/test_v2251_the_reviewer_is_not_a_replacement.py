"""v2.2.251: A FAILED PIECE ASSIGNED TO A REVIEWER IS NOT A REPLACEMENT.

Live proof -- the LumiGreet job (8d350c8a), 2026-10-28 21:19:17, the
kernel's own log:

    the kernel could not plan the replacement for 8d350c8a: 1 piece(s) in
    this plan are assigned to an orchestrator: 'QC' (subtask 4). The
    reviewer is not a worker -- the kernel sends every finished piece to
    it by itself, so a piece assigned to it would wait for a verdict on
    itself.
    stall watchdog: giving up on task 8d350c8a -- the piece(s) 3776772c
    (.env.example), 82e00698 (backend/src/worker.ts) failed and no
    replacement was planned after 3 re-asks (limit 3)

The job had 27 of its 28 files on disk, two pieces with ONE actionable
defect each, and it DIED -- because the kernel's own rescue plan carried
a piece for the REVIEWER, the plan was refused as a whole, and the job
had nothing left to do.

    "jobs need to finnish there is no getting stuck unless its something
    like the API key stops working bots dont get to decide the completion
    of the job."
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel.paths import failed_piece_replacements  # noqa: E402
from agentkernel.task import Subtask, SubtaskState, Task  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402


class TestTheReviewerIsNotAReplacement(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self._old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = self._tmp.name
        self.addCleanup(self._restore_env)
        root = Path(self._tmp.name) / "companies" / "companies" / "c1"
        root.mkdir(parents=True, exist_ok=True)
        self.store = TaskStore(root / "tasks.json")
        self.task = Task.new("LumiGreet", spec={"brief": "build it"},
                             created_by="OWNER")
        self.store.save(self.task)

    def _restore_env(self) -> None:
        if self._old is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old

    def _failed(self, role: str, path: str) -> Subtask:
        piece = Subtask.new(parent_id=self.task.id, assigned_to=role,
                            title="write %s" % path,
                            spec={"output_path": "jobs/%s/%s" % (self.task.id,
                                                               path)})
        piece.state = SubtaskState.FAILED
        self.store.save_subtask(piece)
        return piece

    def test_a_failed_reviewer_piece_is_not_a_replacement(self) -> None:
        """THE FIX. The reviewer does not owe work a worker can do.

        The kernel sends every finished piece to the reviewer BY ITSELF, so
        a failed QC piece has nothing to replace -- and a plan that
        carries one is refused AS A WHOLE.
        """
        worker = self._failed("Programmer", "backend/src/worker.ts")
        self._failed("QC", "review of the set")
        out = failed_piece_replacements(self.store, self.task.id)
        ids = [r["subtask_id"] for r in out]
        self.assertIn(worker.id, ids, "the worker's replacement is missing")
        self.assertEqual(len(ids), 1,
                         "the reviewer's piece is in the replacement plan: %r"
                         % (out,))

    def test_the_reviewer_piece_is_not_even_named(self) -> None:
        """THE FIX. The plan carries no orchestrator role."""
        self._failed("Programmer", "backend/src/worker.ts")
        self._failed("QC", "review of the set")
        out = failed_piece_replacements(self.store, self.task.id)
        for entry in out:
            self.assertNotEqual(entry["role"], "QC",
                                "the review is in the replacement plan")

    def test_a_worker_piece_alone_still_replaces(self) -> None:
        """THE FIX. The rule does not touch the normal case."""
        worker = self._failed("Programmer", "backend/src/worker.ts")
        out = failed_piece_replacements(self.store, self.task.id)
        self.assertEqual([r["subtask_id"] for r in out], [worker.id])


if __name__ == "__main__":
    unittest.main()
