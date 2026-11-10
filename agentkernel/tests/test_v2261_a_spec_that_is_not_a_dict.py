"""v2.2.261: A PIECE'S SPEC IS A DICT, OR THE READERS DO NOT CRASH.

    "I asked you to fix it all why you give me excuses and unfinished jobs"

THE JOB WAS PARKED, AND EVERY ROUTE INTO IT WAS CLOSED.

The customer asked the LumiGreet job (8d350c8a) to carry on, and the
product's own resume answered:

    the job could not be resumed: the kernel could not plan a
    replacement for this job: it has no failed piece to replace, or the
    plan was refused

Underneath that answer was an exception, in the company log:

    could not read the failed pieces of 8d350c8a
    AttributeError: 'str' object has no attribute 'get'

THE CAUSE. Piece f128b7ae -- "URGENT: overwrite
frontend/public/manifest.webmanifest with" -- has a spec that is a
STRING:

    'URGENT - the manifest still on disk is the OLD rejected revision.
    Overwrite it now with write_file.'

The model put its instruction in the wrong field of the plan item, and
the kernel stored it as the piece's spec. Every reader that expected a
dict then raised -- and the rescue planner raised with them, so the
plan came back EMPTY, the resume said no, and the job sat with no way
in.

So:

1. A spec that is not a dict is a NOTE, and the text is kept -- it is
   the instruction for the worker.
2. No reader may raise on a piece whose spec is a string. One bad
   record must not close every door into the job.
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
from agentkernel.paths import (failed_piece_replacements,  # noqa: E402
                               notes_for_piece)
from agentkernel.task import Subtask, SubtaskState, Task  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402
from agentkernel.tools import ToolContext, _submit_plan  # noqa: E402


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


class TestASpecThatIsNotADict(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.h = _Harness(self.tmp.name)
        self.rel = "jobs/%s/frontend/public/manifest.webmanifest" % (
            self.h.task.id)
        # The piece the model made: its spec is a STRING.
        self.bad = Subtask.new(
            parent_id=self.h.task.id, assigned_to="Programmer",
            title="URGENT: overwrite frontend/public/manifest.webmanifest",
            spec="URGENT - the manifest still on disk is the OLD rejected "
                 "revision. Overwrite it now with write_file.")
        self.bad.state = SubtaskState.FAILED
        self.h.store.save_subtask(self.bad)

    def tearDown(self) -> None:
        self.h.bus.close()
        self.tmp.cleanup()

    def test_the_plan_reader_does_not_crash(self) -> None:
        """THE FIX. One bad record must not close every door."""
        out = failed_piece_replacements(self.h.store, self.h.task.id)
        self.assertIsInstance(out, list)
        self.assertEqual(1, len(out),
                         "the failed piece was not found: %r" % (out,))

    def test_the_notes_reader_does_not_crash(self) -> None:
        """THE FIX. The chain reader, too."""
        subs = list(self.h.store.all_subtasks(parent_id=self.h.task.id))
        notes = notes_for_piece(subs, self.bad.id)
        self.assertIsInstance(notes, str)

    def test_the_plan_keeps_the_instruction_the_model_wrote(self) -> None:
        """THE FIX. The text is the instruction -- it is not thrown away."""
        out = self.h.plan([{
            "title": "the manifest",
            "assigned_to": "Programmer",
            "final": False,
            "output_path": self.rel,
            "spec": ("URGENT - the manifest still on disk is the OLD "
                     "rejected revision. Overwrite it now with write_file."),
        }])
        self.assertFalse(out.get("error"), out.get("error"))
        pieces = [p for p in self.h.store.all_subtasks(parent_id=self.h.task.id)
                  if p.id != self.bad.id]
        self.assertEqual(1, len(pieces))
        spec = pieces[0].spec
        self.assertIsInstance(spec, dict,
                              "the piece was stored with a string spec")
        self.assertIn("OLD rejected revision", str(spec.get("brief") or ""),
                      "the instruction was thrown away")


if __name__ == "__main__":
    unittest.main()
