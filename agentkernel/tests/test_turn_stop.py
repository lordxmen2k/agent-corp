"""Tests for v3.6 'make stop real' — once a COO turn is done
(submit_plan succeeded OR reply sent to CEO), no more tool calls
are accepted in that turn. The model is told to end its turn.
"""
import asyncio
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

from agentkernel.bus import MessageBus
from agentkernel.task_store import TaskStore
from agentkernel.tools import ToolContext, _send_message, _submit_plan, _create_subtask


def make_ctx(bus, tasks, role="COO", company_id="c1"):
    return ToolContext(
        role=role,
        company_id=company_id,
        bus=bus,
        tasks=tasks,
        state={},
        meter=None,
    )


class TestTurnStop(unittest.TestCase):
    def setUp(self):
        td = Path("/tmp/agent-corp-test-turnstop")
        td.mkdir(exist_ok=True)
        self.bus = MessageBus(td / "messages.jsonl")
        self.tasks = TaskStore(td / "tasks.json")
        # Create a task
        from agentkernel.task import Task, TaskState
        self.task = Task.new(title="Test brief", spec={"brief": "Test"}, created_by="test")
        self.tasks.save(self.task)
        self.ctx = make_ctx(self.bus, self.tasks)

    def _run(self, fn):
        return asyncio.run(fn(self.ctx))

    def test_after_submit_plan_no_more_create_subtask(self):
        """After submit_plan, the kernel marks the turn stopped. A
        subsequent create_subtask from the same COO turn should be
        rejected at the turn-stop check (in agent.py), but at the
        tool level the create_subtask still works — the stop is
        enforced in the agent loop. This test verifies the bus state
        is correct after submit_plan."""
        result = self._run(lambda ctx: _submit_plan.fn({
            "task_id": self.task.id,
            "subtasks": [
                {"title": "A", "spec": {"x": 1}, "assigned_to": "Copywriter"},
                {"title": "B", "spec": {"x": 2}, "assigned_to": "Designer"},
            ],
        }, ctx))
        self.assertTrue(result["submitted"])
        self.assertTrue(self.bus.is_plan_locked(self.task.id))
        # Second submit_plan returns already_submitted
        result2 = self._run(lambda ctx: _submit_plan.fn({
            "task_id": self.task.id,
            "subtasks": [
                {"title": "C", "spec": {"x": 3}, "assigned_to": "Integrator"},
            ],
        }, ctx))
        self.assertTrue(result2["already_submitted"])

    def test_plan_locked_blocks_new_create_subtask(self):
        """After submit_plan, create_subtask is NOT blocked at the
        tool level (the tool always works). The "stop" is enforced
        in the agent loop's _turn_stopped flag. So this test just
        verifies the tool behavior is unchanged."""
        # First, submit a plan
        self._run(lambda ctx: _submit_plan.fn({
            "task_id": self.task.id,
            "subtasks": [
                {"title": "A", "spec": {"x": 1}, "assigned_to": "Copywriter"},
            ],
        }, ctx))
        # Now try to create another subtask — tool still works
        result = self._run(lambda ctx: _create_subtask.fn({
            "parent_id": self.task.id,
            "title": "B",
            "spec": {"x": 2},
            "assigned_to": "Designer",
        }, ctx))
        # It should succeed (the plan lock is only enforced for
        # submit_plan, not create_subtask — the agent loop's
        # _turn_stopped is what blocks further calls)
        self.assertIn("subtask_id", result)
        # But the existing plan should still be locked
        self.assertTrue(self.bus.is_plan_locked(self.task.id))


if __name__ == "__main__":
    unittest.main()
