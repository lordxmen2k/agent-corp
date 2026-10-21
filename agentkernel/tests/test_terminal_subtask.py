"""v2.2.23: a terminal subtask is final.

Every worker prompt ends with "Call
update_task(task_id=<subtask_id>, status='delivered')". That call means
"my file is written and it is with QC" -- and the kernel hands the
deliverable to QC as soon as it is written, so the QC can rule BEFORE
the worker makes the call.

Live symptom: task 8b661d49 (MiraTent) was delivered correctly, and 21
seconds later the subtask history read ``passed -> in_qc by=Copywriter``.
A delivered task whose subtask is back in review is a corrupted record,
and it would have blocked the auto-deliver watchdog from ever shipping
the task.
"""
import asyncio
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel.bus import MessageBus  # noqa: E402
from agentkernel.task import Subtask, SubtaskState, Task  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402
from agentkernel.tools import ToolContext  # noqa: E402


class _StubState:
    def __init__(self) -> None:
        self.calls: list = []


class TestTerminalSubtaskIsFinal(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self._old_env = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)
        self.store = TaskStore(self.root / "tasks.json")
        self.task = Task.new("job", spec={}, created_by="test")
        self.store.save(self.task)
        self.sub = Subtask.new(parent_id=self.task.id, assigned_to="Copywriter",
                               title="Write the copy", spec={}, final=True)
        self.sub.transition(SubtaskState.RUNNING, by="harness")
        self.store.save_subtask(self.sub)
        self.bus = MessageBus(self.root / "messages.jsonl")
        self.ctx = ToolContext(
            role="Copywriter", company_id="c1", bus=self.bus, tasks=self.store,
            state=_StubState(), meter=None, current_task_id=self.task.id,
            current_subtask_id=self.sub.id,
        )

    def tearDown(self) -> None:
        self.bus.close()
        self.tmp.cleanup()
        if self._old_env is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old_env

    def _update(self, status: str) -> dict:
        from agentkernel.tools import _update_task
        return asyncio.new_event_loop().run_until_complete(
            _update_task.fn({"task_id": self.sub.id, "status": status}, self.ctx)
        )

    def test_a_passed_subtask_is_not_dragged_back_to_in_qc(self) -> None:
        self.sub.transition(SubtaskState.PASSED, by="QC", note="looks good")
        self.sub.last_verdict = "pass"
        self.store.save_subtask(self.sub)

        out = self._update("delivered")   # "delivered" aliases to in_qc
        self.assertEqual(self.store.get_subtask(self.sub.id).state,
                         SubtaskState.PASSED,
                         "a passed subtask must stay passed")
        self.assertTrue(out.get("ignored"))
        self.assertIn("already", out.get("note", ""))

    def test_a_failed_subtask_is_not_dragged_back_to_in_qc(self) -> None:
        self.sub.transition(SubtaskState.FAILED, by="QC", note="no")
        self.sub.last_verdict = "fail"
        self.store.save_subtask(self.sub)
        self._update("delivered")
        self.assertEqual(self.store.get_subtask(self.sub.id).state,
                         SubtaskState.FAILED)

    def test_a_superseded_subtask_is_not_dragged_back(self) -> None:
        self.sub.transition(SubtaskState.SUPERSEDED, by="kernel", note="revised")
        self.store.save_subtask(self.sub)
        self._update("delivered")
        self.assertEqual(self.store.get_subtask(self.sub.id).state,
                         SubtaskState.SUPERSEDED)

    def test_the_blocked_move_is_counted(self) -> None:
        self.sub.transition(SubtaskState.PASSED, by="QC", note="looks good")
        self.store.save_subtask(self.sub)
        before = self.bus.crutch_counters.get("terminal_subtask_backward_blocked", 0)
        self._update("delivered")
        after = self.bus.crutch_counters.get("terminal_subtask_backward_blocked", 0)
        self.assertEqual(after, before + 1)

    def test_a_running_subtask_can_still_move_to_in_qc(self) -> None:
        """The normal path must keep working."""
        out = self._update("delivered")
        self.assertEqual(self.store.get_subtask(self.sub.id).state,
                         SubtaskState.IN_QC)
        self.assertNotIn("ignored", out)

    def test_the_transition_helper_refuses_by_default(self) -> None:
        s = Subtask.new(parent_id="t", assigned_to="R", title="x", spec={})
        s.transition(SubtaskState.RUNNING, by="h")
        s.transition(SubtaskState.PASSED, by="QC")
        self.assertFalse(s.transition(SubtaskState.IN_QC, by="Copywriter"))
        self.assertEqual(s.state, SubtaskState.PASSED)
        self.assertTrue(s.transition(SubtaskState.IN_QC, by="kernel", force=True))
        self.assertEqual(s.state, SubtaskState.IN_QC)


if __name__ == "__main__":
    unittest.main()
