"""Tests for v3 CEO phase enforcement.

The CEO's flow in v3 is:
  free → (fans out to Sales/CFO) → fanning_out
  fanning_out → (barrier_complete) → delegated
  delegated → (sends to COO) → free
  free → (final, ships) → shipping

In `delegated` phase, the CEO must NOT re-fan to Sales/CFO; the kernel
enforces this and returns an error if the model tries.
"""
import asyncio
import os
import sys
import unittest
from pathlib import Path

# Make repo root importable
REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

from agentkernel.bus import MessageBus
from agentkernel.message import Message, MessageKind
from agentkernel.tools import _send_message as _send_message_tool, ToolContext


def make_ctx(role: str = "CEO", bus: MessageBus | None = None, company_id: str = "c1"):
    return ToolContext(
        role=role,
        company_id=company_id,
        bus=bus or MessageBus(Path("/tmp/agent-corp-test-phase.jsonl")),
        tasks=None,
        state={},
        meter=None,
    )


class TestCEOPhase(unittest.TestCase):
    def setUp(self) -> None:
        # Use a unique path per test to avoid persisted state
        # from previous runs (v3.7 added kernel_state.json
        # persistence that survives across test invocations).
        import time as _t
        p = Path(f"/tmp/agent-corp-test-phase-{int(_t.time()*1000)}-{id(self)}.jsonl")
        self.bus = MessageBus(p)
        self.task_id = "task-1"
        self.ctx = make_ctx(bus=self.bus)

    def _send(self, to: str, text: str = "hi") -> dict:
        return asyncio.run(_send_message_tool.fn(
            {"to": to, "kind": "request", "body": {"text": text}, "task_id": self.task_id},
            self.ctx,
        ))

    def test_initial_phase_is_free(self):
        self.assertEqual(self.bus.get_ceo_phase(self.task_id), "free")

    def test_fanning_out_after_first_request(self):
        """When CEO sends the first request, phase becomes fanning_out."""
        self._send("Sales", "vet this")
        self.assertEqual(self.bus.get_ceo_phase(self.task_id), "fanning_out")

    def test_fanning_out_blocks_resend_to_same_role(self):
        """While fanning_out, sending again to the same role is blocked."""
        self._send("Sales", "vet this")
        result = self._send("Sales", "vet again")
        self.assertIn("error", result)
        self.assertIn("already sent to Sales", result["error"])

    def test_delegated_phase_refan_is_recovered_not_blocked(self):
        """After barrier_complete the CEO sits in 'delegated' phase.

        v3.7 changed this from a hard block to a *recovery*. Previously
        the kernel returned {"error": "v3 phase error: ..."} whenever the
        model re-fanned to Sales/CFO. That error counted toward the
        agent.py 4-consecutive-error tripwire, so a model that re-fanned
        three or four times (which MiniMax-M3.x does routinely) got its
        whole turn killed and the task auto-failed at the CEO gate.

        Now the kernel returns a non-error status with
        ``already_delegated``/``phase_recovery`` and no ``error`` key, so
        the tripwire can never fire on this path. The model is told to
        end its turn and wait for COO.
        """
        self.bus._auto_delegated[self.task_id] = True
        self._send("Sales", "vet this")
        reply = Message.new(
            from_role="Sales",
            to_role="CEO",
            kind=MessageKind.RESPONSE,
            body={"text": "green"},
            task_id=self.task_id,
        )
        asyncio.run(self.bus.publish(reply))
        self.assertEqual(self.bus.get_ceo_phase(self.task_id), "delegated")

        # Re-fan to Sales: recovered, NOT an error.
        result = self._send("Sales", "vet again")
        self.assertNotIn(
            "error", result,
            "v3.7 recovery must never return an error key, or the "
            "4-consecutive-error tripwire kills the CEO again",
        )
        self.assertTrue(result.get("phase_recovery"))
        self.assertTrue(result.get("already_delegated"))
        self.assertIn("COO", result.get("note", ""))

        # Re-fan to CFO: after recovery the phase was reset to 'free', so this
        # is a fresh fan-out, not a repeat. The important guarantee is
        # that it is never an error.
        result = self._send("CFO", "quote again")
        self.assertNotIn("error", result)
        self.assertNotIn("phase_recovery", result)
        self.assertEqual(self.bus.get_ceo_phase(self.task_id), "fanning_out")

    def test_delegated_phase_auto_delegates_when_planning_not_started(self):
        """When planning has not started and no plan is locked, the
        recovery path should synthesise a COO delegation itself rather
        than waiting for the model to remember to do it."""
        self.bus._auto_delegated[self.task_id] = True
        self._send("Sales", "vet this")
        reply = Message.new(
            from_role="Sales",
            to_role="CEO",
            kind=MessageKind.RESPONSE,
            body={"text": "green"},
            task_id=self.task_id,
        )
        asyncio.run(self.bus.publish(reply))
        self.assertEqual(self.bus.get_ceo_phase(self.task_id), "delegated")
        self.assertFalse(self.bus.is_planning_active(self.task_id))

        result = self._send("Sales", "vet again")

        # The kernel delegated to COO on the CEO's behalf.
        self.assertTrue(self.bus.is_planning_active(self.task_id))
        self.assertEqual(
            getattr(self.bus, "crutch_counters", {}).get("v3_phase_recovery", 0), 1,
            "recovery counter should record exactly one auto-delegation",
        )
        self.assertNotIn("error", result)

    def test_sending_to_coo_resets_phase(self):
        """When the CEO sends to COO in delegated phase, phase resets
        to free. The kernel's auto-delegate also resets to free, so
        the test pins the auto-delegated flag to exercise the
        manual path (model sends to COO itself)."""
        self.bus._auto_delegated[self.task_id] = True  # disable auto-delegate for this test
        self._send("Sales", "vet this")
        reply = Message.new(
            from_role="Sales",
            to_role="CEO",
            kind=MessageKind.RESPONSE,
            body={"text": "green"},
            task_id=self.task_id,
        )
        asyncio.run(self.bus.publish(reply))
        self.assertEqual(self.bus.get_ceo_phase(self.task_id), "delegated")
        # Send to COO
        self._send("COO", "plan this")
        self.assertEqual(self.bus.get_ceo_phase(self.task_id), "free")
        # Now re-fan to Sales should be allowed
        result = self._send("Sales", "follow up")
        self.assertNotIn("error", result)


if __name__ == "__main__":
    unittest.main()
