"""v2.2.263: A NEW PIECE FOR A FILE TAKES THE FILE FROM THE PIECE THAT OWNS IT.

    "I asked you to fix it all why you give me excuses and unfinished jobs"

THE LIVE PROOF -- the LumiGreet job (8d350c8a), 2026-10-29. Five files
had TWO live pieces each, four of them "passed" and "failed" side by
side:

    frontend/index.html
       b268c2ab passed   created 1793206398
       72cf2b45 failed   created 1793268045
    prompts/first-30.md
       086d7ac8 passed   created 1793206401
       1c50f282 failed   created 1793268045
    .env.example
       5002f385 passed   created 1793220872
       1c0dd245 failed   created 1793268045
    backend/src/worker.ts
       181fc671 passed   created 1793222824
       9565bfe7 failed   created 1793268045

And the reason the new pieces failed is in the traces:

    Programmer write_file: jobs/8d350c8a/.../frontend/index.html has
    already shipped: the QC passed that deliverable. A delivered file is
    final and must not be overwritten.

The new piece was told to redo the file, wrote it, and was refused by
the kernel -- because the piece that HAD shipped the file was still
there, still owning it, and still PASSED.

One file, one owner. The new piece takes the file from the old one.
"""
from __future__ import annotations

import asyncio
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel.bus import MessageBus  # noqa: E402
from agentkernel.task import Subtask, SubtaskState, Task  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402
from agentkernel.tools import (ToolContext, _settled_deliverable_path,  # noqa: E402
                               _submit_plan)


class _Stub:
    def get(self, *_a: Any, **_k: Any) -> Any:
        return None


class _Harness:
    def __init__(self, tmp: str):
        self.store = TaskStore(Path(tmp) / "tasks.json")
        self.task = Task.new("job", spec={}, created_by="test")
        self.store.save(self.task)
        self.bus = MessageBus(Path(tmp) / "messages.jsonl")

    def ctx(self) -> ToolContext:
        return ToolContext(
            role="COO", company_id="c1", bus=self.bus, tasks=self.store,
            state=_Stub(), meter=None, current_task_id=self.task.id,
            current_subtask_id=None, turn_written_paths=set(),
        )

    def plan(self, subtasks: list[dict[str, Any]]) -> dict[str, Any]:
        ctx = self.ctx()
        loop = asyncio.new_event_loop()
        try:
            return loop.run_until_complete(_submit_plan.fn(
                {"task_id": self.task.id, "subtasks": subtasks}, ctx))
        finally:
            loop.close()


class TestOneFileOneOwner(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.h = _Harness(self.tmp.name)
        self.rel = "jobs/%s/frontend/index.html" % self.h.task.id
        # The piece that SHIPPED the file.
        self.shipped = Subtask.new(
            parent_id=self.h.task.id, assigned_to="Programmer",
            title="frontend/index.html -- owed by the job (no owner)",
            spec={"output_path": self.rel})
        self.shipped.state = SubtaskState.PASSED
        self.shipped.deliverable_path = self.rel
        self.h.store.save_subtask(self.shipped)

    def tearDown(self) -> None:
        self.h.bus.close()
        self.tmp.cleanup()

    def _item(self) -> dict[str, Any]:
        return {
            "title": "frontend/index.html -- owed by the job (no owner)",
            "assigned_to": "Programmer",
            "final": False,
            "output_path": self.rel,
            "spec": {
                "output_path": self.rel,
                "revision_of": self.shipped.id,
                "qc_feedback": "the page loads a file that is not in the set",
                "brief": "Redo frontend/index.html at %s." % self.rel,
            },
        }

    def test_the_new_piece_takes_the_file_from_the_old_one(self) -> None:
        """THE FIX. One file, one owner."""
        self.h.plan([self._item()])
        again = self.h.store.get_subtask(self.shipped.id)
        self.assertEqual(SubtaskState.SUPERSEDED, again.state,
                         "the file has two owners")

    def test_the_file_is_writable_again(self) -> None:
        """THE FIX. The new owner may write the file it owns."""
        self.h.plan([self._item()])
        ctx = self.h.ctx()
        settled = _settled_deliverable_path(ctx, self.h.task.id, self.rel)
        self.assertEqual("", settled,
                         "the file is still final: it cannot be written")

    def test_a_piece_that_is_still_working_keeps_its_file(self) -> None:
        """THE FIX. The rule is NARROW: only a piece that is OVER."""
        # A piece that FAILED (the one the plan revises) and a piece that
        # is still WORKING on the same file.
        failed = Subtask.new(
            parent_id=self.h.task.id, assigned_to="Programmer",
            title="frontend/index.html (attempt 2)",
            spec={"output_path": self.rel})
        failed.state = SubtaskState.FAILED
        self.h.store.save_subtask(failed)
        self.shipped.state = SubtaskState.RUNNING
        self.h.store.save_subtask(self.shipped)
        item = self._item()
        item["spec"]["revision_of"] = failed.id
        self.h.plan([item])
        again = self.h.store.get_subtask(self.shipped.id)
        self.assertEqual(SubtaskState.RUNNING, again.state,
                         "a working piece lost its file")


if __name__ == "__main__":
    unittest.main()
