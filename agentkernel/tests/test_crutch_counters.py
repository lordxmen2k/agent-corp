"""Tests for the crutch counters in MessageBus.

Crutch counters log how often the kernel has to cover for the model.
High counts mean the prompts are not carrying their share.
"""
import asyncio
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from agentkernel.bus import MessageBus


class TestCrutchCounters(unittest.TestCase):
    def setUp(self):
        self.tmpdir = Path(tempfile.mkdtemp(prefix="ac-test-crutch-"))
        self.bus = MessageBus(self.tmpdir / "messages.jsonl")

    def test_crutches_start_at_zero(self):
        for k, v in self.bus.crutch_counters.items():
            self.assertEqual(v, 0, f"{k} should start at 0")

    def test_all_known_crutches_initialized(self):
        expected = {
            "auto_delegate",
            "planning_dedupe_block",
            "sales_red_decline",
            "deterministic_qc_fail",
            "deterministic_qc_check",
            "max_tool_calls_cap",
            "turn_stopped_forced",
            "revision_cap_escalation",
            "parent_id_normalized",
            "auto_delivered_slow_ceo",
            "stall_detection_force_stop",
            "task_abandoned_barrier_cap",
            "repeat_prone_guard",
            "duplicate_fanout_blocked",
            "ceo_fanout_turn_end",
            "role_turn_end_on_send",
            "ceo_task_id_corrected",
            "duplicate_write_blocked",
            # v2.2.12
            "backward_phase_blocked",
            # v2.2.41
            "phase_write_refused",
            # v2.2.42
            "stall_recovery_gave_up",
            "stale_task_id_corrected",
            # v2.2.18
            "duplicate_qc_verdict_blocked",
            "stall_recovery_redelegate",
            # v2.2.23
            "terminal_subtask_backward_blocked",
            # v2.2.26
            "deliverable_path_corrected",
            # v2.2.32
            "draft_kept_best",
            "draft_replaced",
            "draft_rejected",
            # v2.2.33
            "model_time_budget_exhausted",
            # v2.2.34
            "all_final_passed_duplicate_blocked",
            # v2.2.35
            "crutch_budget_exceeded",
            "delivery_blocked_by_budget",
        }
        self.assertEqual(set(self.bus.crutch_counters.keys()), expected)

    def test_crutches_persist_to_kernel_state(self):
        self.bus.crutch_counters["auto_delegate"] = 5
        self.bus.crutch_counters["sales_red_decline"] = 2
        self.bus._save_state()

        # Reload into a fresh bus
        bus2 = MessageBus(self.tmpdir / "messages.jsonl")
        self.assertEqual(bus2.crutch_counters["auto_delegate"], 5)
        self.assertEqual(bus2.crutch_counters["sales_red_decline"], 2)
        # New counters not in saved state should stay at default
        self.assertEqual(bus2.crutch_counters["revision_cap_escalation"], 0)


if __name__ == "__main__":
    unittest.main()
