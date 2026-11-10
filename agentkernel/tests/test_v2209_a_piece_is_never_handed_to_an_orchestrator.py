"""A PIECE IS NEVER HANDED TO AN ORCHESTRATOR (v2.2.209).

THE BUG (live, 2026-10-27, the LumiGreet job 8205de8f).

The COO's plan had two pieces:

    1. "Build the complete LumiGreet Clique-tier MVP"  -> Engineer
    2. "QC: verify the LumiGreet deliverable ..."       -> QC

The kernel ACCEPTED it. The Engineer wrote the files, the second piece
woke up, and the job died with the reason "Probing for the copywriter
subtask id so I can record the QC verdict."

Why it was accepted: the plan's validation asked whether the role HAS
an agent, and QC does. But ``agentkernel.roster`` says the opposite in
so many words:

    ORCHESTRATOR_ROLES = ("CEO", "CFO", "Sales", "COO", "QC")
    "They are never a subtask target: the CEO, CFO, COO, QC and Sales
     talk to each other, they do not get work handed to them."

The rule was written down and never enforced. And a piece handed to the
REVIEWER is a deadlock: the kernel routes a finished piece to QC by
itself, so a piece assigned to QC waits for a verdict on itself.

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
from agentkernel.task import Task  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402
from agentkernel.tools import ToolContext, _submit_plan  # noqa: E402


class TestAPieceIsNeverHandedToAnOrchestrator(unittest.TestCase):
    """v2.2.209. THE REVIEWER IS NOT A WORKER."""

    _counter = 0

    def setUp(self):
        TestAPieceIsNeverHandedToAnOrchestrator._counter += 1
        td = Path("/tmp/agent-corp-test-orch-%d" % TestAPieceIsNeverHandedToAnOrchestrator._counter)
        if td.exists():
            shutil.rmtree(td)
        td.mkdir(parents=True, exist_ok=True)
        self.bus = MessageBus(td / "messages.jsonl")
        self.tasks = TaskStore(td / "tasks.json")
        self.task = Task.new(title="t", spec={"brief": "b"}, created_by="OWNER")
        self.task.id = "task-1"
        self.tasks._cache[self.task.id] = self.task
        self.tasks.save(self.task)
        self.ctx = ToolContext(role="COO", company_id="c1", bus=self.bus,
                               tasks=self.tasks, state={}, meter=None)

    def _run(self, fn):
        return asyncio.run(fn(self.ctx))

    def _plan(self, role):
        return self._run(lambda ctx: _submit_plan.fn({
            "task_id": "task-1",
            "subtasks": [
                {"title": "Build the thing", "spec": {"x": 1},
                 "assigned_to": "Engineer"},
                {"title": "QC: verify the deliverable", "spec": {"x": 2},
                 "assigned_to": role},
            ],
        }, ctx))

    def test_a_piece_for_the_reviewer_is_refused(self):
        result = self._plan("QC")
        self.assertNotIn("submitted", result)
        self.assertIn("error", result)
        self.assertIn("QC", result["error"])
        self.assertTrue(result.get("correctable"),
                        "the refusal must say how to fix it")

    def test_the_refusal_names_the_way_out(self):
        result = self._plan("QC")
        self.assertIn("assignable_roles", result)
        self.assertTrue(result["assignable_roles"],
                        "the refusal names no role to assign instead")
        self.assertNotIn("QC", result["assignable_roles"])

    def test_no_piece_was_created(self):
        self._plan("QC")
        self.assertEqual(len(self.tasks.all_subtasks(parent_id="task-1")), 0,
                         "the plan was refused but a piece was created anyway")

    def test_the_refusal_is_counted(self):
        self._plan("QC")
        self.assertEqual(
            self.bus.crutch_counters.get("orchestrator_assignment_refused"), 1,
            "the refusal was not counted")

    def test_every_orchestrator_is_refused(self):
        for role in ("CEO", "CFO", "Sales", "COO", "QC"):
            with self.subTest(role=role):
                TestAPieceIsNeverHandedToAnOrchestrator._counter += 1
                td = Path("/tmp/agent-corp-test-orch-%d"
                          % TestAPieceIsNeverHandedToAnOrchestrator._counter)
                if td.exists():
                    shutil.rmtree(td)
                td.mkdir(parents=True, exist_ok=True)
                self.bus = MessageBus(td / "messages.jsonl")
                self.tasks = TaskStore(td / "tasks.json")
                self.task = Task.new(title="t", spec={"brief": "b"},
                                     created_by="OWNER")
                self.task.id = "task-1"
                self.tasks._cache[self.task.id] = self.task
                self.tasks.save(self.task)
                self.ctx = ToolContext(role="COO", company_id="c1",
                                       bus=self.bus, tasks=self.tasks,
                                       state={}, meter=None)
                result = self._plan(role)
                self.assertNotIn("submitted", result,
                                 "%s was accepted as a work target" % role)

    def test_a_worker_role_is_still_accepted(self):
        """The rule must not break the normal plan."""
        result = self._run(lambda ctx: _submit_plan.fn({
            "task_id": "task-1",
            "subtasks": [
                {"title": "Build the thing", "spec": {"x": 1},
                 "assigned_to": "Engineer"},
                {"title": "Write the README", "spec": {"x": 2},
                 "assigned_to": "Report Writer"},
            ],
        }, ctx))
        self.assertTrue(result.get("submitted"), result)
        self.assertEqual(result["subtask_count"], 2)


if __name__ == "__main__":
    unittest.main()
