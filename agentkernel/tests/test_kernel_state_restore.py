"""v2.2.19: the bus must restore its persisted state across a restart.

Live symptom: every boot of the company subprocess logged

    _load_state: failed to load .../messages.kernel_state.json:
    'MessageBus' object has no attribute '_planning_active'

``_load_state()`` ran in the middle of ``MessageBus.__init__`` -- before
several of the dictionaries it restores were created. The restore
raised, the whole load was aborted, and the bus forgot EVERYTHING it
had learned: ``plan_locked``, ``existing_plans``, ``task_ceo_phase``,
``auto_delegated``, ``planning_active``, ``task_abandoned``,
``barrier_timeout_count`` and the crutch counters.

The consequences were not cosmetic: with ``auto_delegated`` empty the
kernel auto-delegated to the COO a second time for a task it had
already delegated, and with ``plan_locked`` empty the plan was
re-planned.
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel.bus import MessageBus  # noqa: E402


class TestKernelStateSurvivesARestart(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.log = Path(self.tmp.name) / "messages.jsonl"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_the_state_is_restored_on_a_new_bus(self) -> None:
        bus = MessageBus(self.log)
        bus._plan_locked["task-a"] = True
        bus._auto_delegated["task-a"] = True
        bus._planning_active["task-a"] = True
        bus._task_ceo_phase["task-a"] = "free"
        bus._task_abandoned["task-b"] = True
        bus._barrier_timeout_count["task-c"] = 2
        bus.crutch_counters["auto_delegate"] = 7
        bus._save_state()
        bus.close()

        # A fresh process: a new bus on the same log path.
        bus2 = MessageBus(self.log)
        try:
            self.assertTrue(bus2._plan_locked.get("task-a"),
                            "plan_locked must survive a restart")
            self.assertTrue(bus2._auto_delegated.get("task-a"),
                            "auto_delegated must survive a restart")
            self.assertTrue(bus2._planning_active.get("task-a"),
                            "planning_active must survive a restart")
            self.assertEqual(bus2._task_ceo_phase.get("task-a"), "free")
            self.assertTrue(bus2._task_abandoned.get("task-b"))
            self.assertEqual(bus2._barrier_timeout_count.get("task-c"), 2)
            self.assertEqual(bus2.crutch_counters.get("auto_delegate"), 7)
        finally:
            bus2.close()

    def test_the_state_file_is_actually_written(self) -> None:
        bus = MessageBus(self.log)
        bus._plan_locked["task-a"] = True
        bus._save_state()
        bus.close()
        state_file = self.log.with_name(self.log.stem + ".kernel_state.json")
        self.assertTrue(state_file.exists())
        data = json.loads(state_file.read_text())
        self.assertIn("plan_locked", data)
        self.assertIn("planning_active", data)

    def test_a_missing_state_file_is_not_fatal(self) -> None:
        bus = MessageBus(Path(self.tmp.name) / "nothing.jsonl")
        try:
            self.assertEqual(bus._plan_locked, {})
            self.assertEqual(bus._planning_active, {})
        finally:
            bus.close()

    def test_a_corrupt_state_file_does_not_break_the_boot(self) -> None:
        bus = MessageBus(self.log)
        bus.close()
        state_file = self.log.with_name(self.log.stem + ".kernel_state.json")
        state_file.write_text("{not json at all", encoding="utf-8")
        bus2 = MessageBus(self.log)
        try:
            self.assertEqual(bus2._plan_locked, {})
        finally:
            bus2.close()


if __name__ == "__main__":
    unittest.main()
