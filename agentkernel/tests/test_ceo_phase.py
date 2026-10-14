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

    def test_delegated_phase_blocks_refan(self):
        """After barrier_complete, the CEO is briefly in 'delegated'
        phase, but the kernel auto-delegates to COO and resets the
        phase to 'free' for follow-up actions. So the test must
        capture the phase BEFORE the auto-delegation runs.

        For the manual case (model sends to COO itself), phase
        transitions to 'free' via set_ceo_phase('free') in tools.py.
        The test exercises the rare manual case where the model
        hasn't sent to COO yet but the auto-delegate hasn't fired
        (e.g. the bus is in a test mode where the resolver is
        missing)."""
        # CEO opens a barrier
        self._send("Sales", "vet this")
        # Simulate barrier completion by sending a response.
        # The auto-delegate will try to fire and set phase='free'.
        # To test the manual 'delegated' lock, we patch the bus
        # so the auto-delegate no-ops.
        self.bus._auto_delegated[self.task_id] = True
        reply = Message.new(
            from_role="Sales",
            to_role="CEO",
            kind=MessageKind.RESPONSE,
            body={"text": "green"},
            task_id=self.task_id,
        )
        asyncio.run(self.bus.publish(reply))
        # Phase is now 'delegated' (we pre-set the auto-delegated
        # flag so the kernel doesn't reset it).
        self.assertEqual(self.bus.get_ceo_phase(self.task_id), "delegated")
        # Re-fan to Sales should fail
        result = self._send("Sales", "vet again")
        self.assertIn("error", result)
        self.assertIn("v3 phase error", result["error"])
        self.assertIn("COO", result["error"])
        # Re-fan to CFO should also fail
        result = self._send("CFO", "quote again")
        self.assertIn("error", result)
        self.assertIn("v3 phase error", result["error"])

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
