"""THE PLAN DEDUPE MATCHES FILES, NOT TITLE WORDS (v2.2.241).

THE LIVE INCIDENT (LumiGreet job 8d350c8a, measured on the v2.2.240 build).

The plan lock reuses an existing piece when the plan's item is "the same
piece", and it decides that on TITLE-WORD OVERLAP. A title that ends in
boilerplate -- "X -- owed by the job (no owner)" -- shares every word of
that boilerplate with every other title of the same shape, so the overlap
was 0.8 across pieces that write COMPLETELY DIFFERENT files.

The job owed twenty-six files. The resume planned all twenty-six, and
the lock stamped every one of them onto ONE piece -- the PASSED
package.json piece::

    submit_plan: reused subtask e4516d9c now carries the plan's newest spec
    submit_plan: refused to dispatch subtask e4516d9c -- the READY
    transition was refused (state=passed). The plan does not dispatch it.
    the replacement plan for 8d350c8a dispatched nothing

The job then sat with twenty-six files owed, four pieces, and no plan
that could move. A job that cannot move is a job that never finishes.

So a reuse needs the FILE to match. When both sides name a file and the
files differ, they are not the same piece, whatever their titles have in
common.

These tests fail on the old tree on the ASSERTION.
"""

from __future__ import annotations

import asyncio
import shutil
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

from agentkernel.bus import MessageBus  # noqa: E402
from agentkernel.task import Subtask, SubtaskState, Task  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402
from agentkernel.tools import ToolContext, _submit_plan  # noqa: E402

JOB = "task-1"


def _ctx(bus: MessageBus, tasks: TaskStore) -> ToolContext:
    return ToolContext(role="COO", company_id="c1", bus=bus, tasks=tasks,
                        state={}, meter=None)


class TestTheDedupeMatchesFiles(unittest.TestCase):
    _counter = 0

    def setUp(self) -> None:
        TestTheDedupeMatchesFiles._counter += 1
        td = Path("/tmp/agent-corp-test-v2241-%d"
                  % TestTheDedupeMatchesFiles._counter)
        if td.exists():
            shutil.rmtree(td)
        td.mkdir(parents=True)
        self.td = td
        self.bus = MessageBus(td / "messages.jsonl")
        self.tasks = TaskStore(td / "tasks.json")
        self.task = Task.new(title="t", spec={"brief": "b"}, created_by="OWNER")
        self.task.id = JOB
        self.tasks.save(self.task)
        self.ctx = _ctx(self.bus, self.tasks)
        # A piece that PASSED, for package.json. The live job had exactly
        # this: two passed pieces, and a plan for twenty-six other files.
        self.passed = Subtask.new(
            parent_id=JOB, assigned_to="Programmer",
            title="package.json -- owed by the job (no owner)",
            spec={"output_path": "jobs/%s/package.json" % JOB})
        self.passed.state = SubtaskState.PASSED
        self.tasks.save_subtask(self.passed)

    def tearDown(self) -> None:
        try:
            self.bus.close()
        except Exception:  # noqa: BLE001
            pass
        shutil.rmtree(self.td, ignore_errors=True)

    def _plan(self, names: list[str]) -> dict:
        items = [{
            "title": "%s -- owed by the job (no owner)" % name,
            "assigned_to": "Programmer",
            "final": False,
            "output_path": "jobs/%s/%s" % (JOB, name),
            "spec": {"output_path": "jobs/%s/%s" % (JOB, name),
                     "owed_by_job": True,
                     "requirements": ["%s produced" % name]},
        } for name in names]
        loop = asyncio.new_event_loop()
        try:
            return loop.run_until_complete(_submit_plan.fn(
                {"task_id": JOB, "subtasks": items}, self.ctx))
        finally:
            loop.close()

    def test_two_items_for_two_files_make_two_pieces(self) -> None:
        out = self._plan(["frontend/index.html", "frontend/src/App.tsx"])
        live = [s for s in self.tasks.all_subtasks(parent_id=JOB)
                if s.state != SubtaskState.SUPERSEDED]
        paths = sorted(str((s.spec or {}).get("output_path") or "")
                       for s in live)
        self.assertEqual(3, len(live),
                         "each file must get its own piece: %s" % paths)
        self.assertIn("jobs/%s/frontend/index.html" % JOB, paths)
        self.assertIn("jobs/%s/frontend/src/App.tsx" % JOB, paths)

    def test_the_passed_piece_is_not_stamped_with_another_files_spec(self) -> None:
        self._plan(["frontend/index.html", "frontend/src/App.tsx"])
        piece = self.tasks.get_subtask(self.passed.id)
        self.assertEqual("jobs/%s/package.json" % JOB,
                         str((piece.spec or {}).get("output_path") or ""),
                         "the passed piece must keep its own file")

    def test_the_plan_dispatches_something(self) -> None:
        out = self._plan(["frontend/index.html", "frontend/src/App.tsx"])
        dispatched = list(out.get("dispatched") or [])
        deferred = list(out.get("deferred") or [])
        self.assertTrue(dispatched or deferred,
                        "a plan that dispatches nothing is not a plan: %s"
                        % out)

    def test_the_same_file_still_reuses_its_piece(self) -> None:
        # The rule the dedupe exists for: the SAME file is the SAME piece.
        out = self._plan(["package.json"])
        live = [s for s in self.tasks.all_subtasks(parent_id=JOB)
                if s.state != SubtaskState.SUPERSEDED]
        self.assertEqual(1, len(live),
                         "the piece for a file is not duplicated: %s"
                         % [s.title for s in live])


if __name__ == "__main__":
    unittest.main()
