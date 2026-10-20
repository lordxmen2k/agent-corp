"""Tests for v3 planning-request dedupe.

The kernel's auto-delegate and the CEO's own delegation can both fire
for the same task. Without dedupe, COO gets TWO planning requests and
creates two sets of subtasks. The kernel should:
- Mark planning_active when the first request is published
- Reject the second (kernel or CEO) with "already planning"
- Reject any further request with "plan already locked" once
  submit_plan is called
"""

# v2.2.4: force UTF-8 stdout so the status glyphs this test prints
# (U+2713 / U+2717 / U+2192) survive the cp1252 Windows console codec.
try:
    from .utf8_console import _force_utf8  # type: ignore
except ImportError:  # running as a top-level module
    from utf8_console import _force_utf8  # type: ignore
_force_utf8()

import asyncio
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

from agentkernel.bus import MessageBus
from agentkernel.message import Message, MessageKind
from agentkernel.tools import _send_message, _submit_plan, ToolContext
from agentkernel.task_store import TaskStore
from agentkernel.task import Task


class TestPlanningDedupe(unittest.TestCase):
    def setUp(self):
        import time as _t
        suffix = f"{int(_t.time()*1000)}-{id(self)}"
        self.bus = MessageBus(Path(f"/tmp/agent-corp-test-dedupe-{suffix}.jsonl"))
        self.tasks = TaskStore(Path(f"/tmp/agent-corp-test-dedupe-{suffix}-tasks.json"))
        self.task = Task.new(title="t", spec={"brief": "b"}, created_by="OWNER")
        self.task.id = "task-1"
        self.tasks._cache[self.task.id] = self.task
        self.tasks.save(self.task)

    def _ctx(self, role="CEO"):
        return ToolContext(
            role=role, company_id="c1", bus=self.bus,
            tasks=self.tasks, state={}, meter=None,
        )

    def test_ceo_delegate_to_coo_succeeds(self):
        """CEO→COO is the user delegation, not a duplicate. The CEO can
        always delegate to COO. The dedupe is at the kernel's auto-
        delegate level, not at the CEO's send_message level. A second
        CEO→COO in the same think_and_act is still blocked by the
        open-barrier one-fan-out-per-turn rule."""
        ctx = self._ctx("CEO")
        result = asyncio.run(_send_message.fn({
            "to": "COO", "kind": "request",
            "body": {"text": "plan this"},
            "task_id": "task-1",
        }, ctx))
        self.assertNotIn("error", result)

    def test_after_submit_plan_locks_subsequent_blocked(self):
        """After submit_plan, the plan is locked. The CEO's delegate
        returns already_planned with the existing ids."""
        coo_ctx = self._ctx("COO")
        # COO submits a plan
        plan_result = asyncio.run(_submit_plan.fn({
            "task_id": "task-1",
            "subtasks": [
                {"title": "A", "spec": {"x": 1}, "assigned_to": "Copywriter"},
            ],
        }, coo_ctx))
        self.assertTrue(plan_result["submitted"])
        self.assertTrue(self.bus.is_plan_locked("task-1"))
        self.assertFalse(self.bus.is_planning_active("task-1"))
        # CEO tries to delegate again
        ceo_ctx = self._ctx("CEO")
        result = asyncio.run(_send_message.fn({
            "to": "COO", "kind": "request",
            "body": {"text": "plan this"},
            "task_id": "task-1",
        }, ceo_ctx))
        self.assertTrue(result.get("already_planned"))
        self.assertEqual(len(result["subtask_ids"]), 1)


if __name__ == "__main__":
    unittest.main()
