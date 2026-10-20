"""Regression test: the CEO must not act on a stale task id (v2.2.6).

Live bug on company cd08aa95e7e7, fresh round of the 6-job verification:

    23:27:49  CEO wakes for task c9fa662b (FlowSync landing page)
    23:29:20  CEO -> Sales  request  task_id=877ab8e3   <-- WRONG TASK
    23:29:20  CEO -> CFO    request  task_id=877ab8e3   <-- WRONG TASK

877ab8e3 was a task from the PREVIOUS round (already retired). The CEO's
history spans every task it has ever seen, and the model picked a stale
id out of that history.

The damage:
  * the barrier was opened on the retired task, so the live task
    (c9fa662b) never got a fan-out and sat in "submitted" forever
  * Sales and CFO were asked to vet the wrong brief
  * the CEO's turn (2 minutes of model time) was spent on a dead task

The CEO is woken for ONE task at a time, so every message it sends in
that turn belongs to that task. The kernel enforces that rather than
trusting the model's id.
"""
import asyncio
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel.bus import MessageBus  # noqa: E402
from agentkernel.tools import ToolContext  # noqa: E402


class _StubTasks:
    def get_subtask(self, _sid: str) -> None:
        return None


class _StubState:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []


class TestCeoStaleTaskIdCorrected(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.bus = MessageBus(Path(self.tmp.name) / "messages.jsonl")
        self.sales_q = self.bus.subscribe("Sales")
        self.cfo_q = self.bus.subscribe("CFO")
        self.qc_q = self.bus.subscribe("QC")
        self.ctx = ToolContext(
            role="CEO",
            company_id="c1",
            bus=self.bus,
            tasks=_StubTasks(),
            state=_StubState(),
            meter=None,
            current_task_id="c9fa662b-live",
        )

    def tearDown(self) -> None:
        self.bus.close()
        self.tmp.cleanup()

    def _send(self, to: str, task_id: str) -> dict[str, Any]:
        from agentkernel.tools import _send_message
        loop = asyncio.new_event_loop()
        try:
            return loop.run_until_complete(
                _send_message.fn(
                    {"to": to, "kind": "request",
                     "body": {"text": "please review this brief"},
                     "task_id": task_id},
                    self.ctx,
                )
            )
        finally:
            loop.close()

    def test_stale_task_id_is_corrected(self) -> None:
        out = self._send("Sales", "877ab8e3-stale-retired")
        self.assertNotIn("error", out)
        self.assertEqual(self.bus.crutch_counters["ceo_task_id_corrected"], 1)
        # The message must carry the CEO's CURRENT task.
        self.assertFalse(self.sales_q.empty())
        msg = self.sales_q.get_nowait()
        self.assertEqual(msg.task_id, "c9fa662b-live")

    def test_barrier_is_opened_on_the_current_task(self) -> None:
        """A barrier on the wrong task is what left the live task stuck."""
        self._send("Sales", "877ab8e3-stale-retired")
        barriers = [b for b in self.bus._barriers.values()
                    if b.task_id == "c9fa662b-live"]
        self.assertTrue(barriers, "barrier must be on the live task")
        stale = [b for b in self.bus._barriers.values()
                 if b.task_id == "877ab8e3-stale-retired"]
        self.assertFalse(stale, "no barrier may be opened on the stale task")

    def test_correct_task_id_is_left_alone(self) -> None:
        out = self._send("Sales", "c9fa662b-live")
        self.assertNotIn("error", out)
        self.assertEqual(self.bus.crutch_counters["ceo_task_id_corrected"], 0)

    def test_non_ceo_roles_are_unaffected(self) -> None:
        """A worker legitimately uses the PARENT task id while its
        current task is the subtask id. Only the CEO is corrected."""
        self.ctx.role = "Copywriter"
        self.ctx.current_task_id = "subtask-123"
        out = self._send("QC", "parent-task-456")
        self.assertNotIn("error", out)
        self.assertEqual(self.bus.crutch_counters["ceo_task_id_corrected"], 0)
        msg = self.qc_q.get_nowait()
        # The message keeps the model's task id.
        self.assertEqual(msg.task_id, "parent-task-456")


if __name__ == "__main__":
    unittest.main()
