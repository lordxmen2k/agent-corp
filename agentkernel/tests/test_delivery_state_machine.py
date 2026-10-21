"""Regression tests: a task is not delivered before QC has ruled (v2.2.8).

Three linked bugs, found on the live company while verifying the six
deliverable jobs end to end.

1. Every worker prompt says:
       "Call update_task(task_id=<subtask_id>, status="delivered")"
   but ``SubtaskState`` has no "delivered" member -- the call returned an
   error and the subtask stayed in "running" forever. Live subtasks
   showed state=running, last_verdict="" even after the file was on disk.

2. The auto-deliver watchdog treated a subtask that was not FAILED,
   READY or BLOCKED as "done". A subtask in "running" (worker has not
   handed over) or "in_qc" (QC is reviewing) passed that test, so the
   watchdog shipped the task BEFORE QC ever looked at the file. The
   dashboard then flapped: the watchdog marked it delivered, and the
   live flow's next update_task put it back to "quoting".

3. ``Task.transition`` had no terminal-state guard, so a delivered task
   could be moved back to a non-terminal state by a confused agent.

Fixes: "delivered" is accepted as a synonym for IN_QC; the watchdog
skips tasks whose subtasks QC has not ruled on; a terminal task does
not move back unless an operator forces it.
"""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel.task import Subtask, SubtaskState, Task, TaskState  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402


class TestSubtaskDeliveredAlias(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.store = TaskStore(Path(self.tmp.name) / "tasks.json")
        self.task = Task.new("t", spec={}, created_by="test")
        self.store.save(self.task)
        self.sub = Subtask.new(
            parent_id=self.task.id,
            assigned_to="Copywriter",
            title="Write copy",
            spec={"output_path": "jobs/x/deliverable.md"},
            final=True,
        )
        self.store.save_subtask(self.sub)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_delivered_is_accepted(self) -> None:
        """The worker prompts say status="delivered". It must not error."""
        import asyncio

        from agentkernel.bus import MessageBus
        from agentkernel.tools import ToolContext

        bus = MessageBus(Path(self.tmp.name) / "messages.jsonl")
        try:
            ctx = ToolContext(
                role="Copywriter",
                company_id="c1",
                bus=bus,
                tasks=self.store,
                state=type("S", (), {"calls": []})(),
                meter=None,
                current_task_id=self.sub.id,
            )
            from agentkernel.tools import _update_task
            out = asyncio.new_event_loop().run_until_complete(
                _update_task.fn(
                    {"task_id": self.sub.id, "status": "delivered",
                     "note": "copy done"},
                    ctx,
                )
            )
            self.assertNotIn("error", out)
            self.assertEqual(out["state"], SubtaskState.IN_QC.value)
        finally:
            bus.close()

    def test_in_qc_means_qc_has_not_ruled(self) -> None:
        self.assertNotIn(SubtaskState.IN_QC, SubtaskState.terminal())
        self.assertIn(SubtaskState.PASSED, SubtaskState.terminal())


class TestAutoDeliverWaitsForQc(unittest.TestCase):
    """The watchdog must not ship a task QC has not reviewed."""

    def test_running_and_in_qc_subtasks_block_auto_delivery(self) -> None:
        import inspect

        from agentkernel.bus import MessageBus
        src = inspect.getsource(MessageBus._auto_deliver_watchdog)
        self.assertIn("SubtaskState.RUNNING.value", src)
        self.assertIn("SubtaskState.IN_QC.value", src)
        # And the guard must come BEFORE the auto-deliver write.
        guard = src.index("SubtaskState.IN_QC.value")
        deliver = src.index("Auto-deliver!")
        self.assertLess(guard, deliver,
                        "the QC guard must run before the auto-delivery")


class TestTerminalTaskDoesNotMoveBack(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.store = TaskStore(Path(self.tmp.name) / "tasks.json")
        self.task = Task.new("t", spec={}, created_by="test")
        self.store.save(self.task)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_delivered_task_stays_delivered(self) -> None:
        self.task.transition(TaskState.DELIVERED, by="CEO", note="shipped")
        self.assertEqual(self.task.state, TaskState.DELIVERED)
        ok = self.task.transition(TaskState.QUOTING, by="CEO", note="revert")
        self.assertFalse(ok, "a delivered task must not move back")
        self.assertEqual(self.task.state, TaskState.DELIVERED)
        # The rejection is recorded, not silent.
        self.assertIn("REJECTED", self.task.history[-1]["note"])

    def test_force_overrides_the_guard(self) -> None:
        self.task.transition(TaskState.DELIVERED, by="CEO")
        ok = self.task.transition(TaskState.RETIRED, by="OWNER",
                                  note="retired by user", force=True)
        self.assertTrue(ok)
        self.assertEqual(self.task.state, TaskState.RETIRED)

    def test_retire_works_on_a_delivered_task(self) -> None:
        self.task.transition(TaskState.DELIVERED, by="CEO")
        self.assertTrue(self.store.retire(self.task.id))
        self.assertEqual(self.store.get(self.task.id).state, TaskState.RETIRED)

    def test_non_terminal_transitions_still_work(self) -> None:
        ok = self.task.transition(TaskState.QUOTING, by="CFO")
        self.assertTrue(ok)
        self.assertEqual(self.task.state, TaskState.QUOTING)
        ok = self.task.transition(TaskState.QUOTED, by="CFO")
        self.assertTrue(ok)
        self.assertEqual(self.task.state, TaskState.QUOTED)


class TestDeliverableFilenameIsPinned(unittest.TestCase):
    """The task's declared deliverable file name must be the one produced.

    Live: the COO used "flowsync-landing-page.md" on task 5441bfc7 but
    fell back to "deliverable.md" on 195759d4. The kernel now pins the
    name on the final subtask instead of trusting the plan.
    """

    def test_final_subtask_gets_the_declared_filename(self) -> None:
        from agentkernel.tools import _pin_deliverable_filename

        class _Task:
            spec = {"text": "write it", "deliverable_filename": "tico-logo.md"}

        spec = _pin_deliverable_filename(
            {"output_path": "deliverable.md"}, _Task(), "t-123", final=True)
        self.assertEqual(spec["output_path"], "jobs/t-123/tico-logo.md")

    def test_non_final_subtask_keeps_its_own_path(self) -> None:
        from agentkernel.tools import _pin_deliverable_filename

        class _Task:
            spec = {"deliverable_filename": "tico-logo.md"}

        spec = _pin_deliverable_filename(
            {"output_path": "deliverable_copy.md"}, _Task(), "t-123", final=False)
        self.assertEqual(spec["output_path"], "deliverable_copy.md")

    def test_no_declared_filename_is_a_no_op(self) -> None:
        from agentkernel.tools import _pin_deliverable_filename

        class _Task:
            spec = {"text": "write it"}

        spec = _pin_deliverable_filename(
            {"output_path": "deliverable.md"}, _Task(), "t-123", final=True)
        self.assertEqual(spec["output_path"], "deliverable.md")

    def test_idempotent(self) -> None:
        from agentkernel.tools import _pin_deliverable_filename

        class _Task:
            spec = {"deliverable_filename": "tico-logo.md"}

        once = _pin_deliverable_filename(
            {"output_path": "x.md"}, _Task(), "t-123", final=True)
        twice = _pin_deliverable_filename(once, _Task(), "t-123", final=True)
        self.assertEqual(once["output_path"], twice["output_path"])


if __name__ == "__main__":
    unittest.main()
