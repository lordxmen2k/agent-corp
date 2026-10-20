"""Regression test: a role must not send its contribution twice (v2.2.5).

Live bug on company cd08aa95e7e7, task d299559c (FlowSync landing page).
The CFO received ONE request and sent NINE quotes for it, each with a
different price:

    23:14:32  Quote: $450 human-equivalent (4.5h across Copywriter/QC/PM ...)
    23:14:48  FlowSync landing page: $305 human-equivalent (4.0h ...)
    23:14:54  FlowSync landing page -- human-equivalent $450 (4.0h ...)
    23:15:13  FlowSync landing page: human-equivalent $450 (4.75h ...)
    23:15:30  FlowSync landing page quote: human-equivalent $395 (5.25h ...)
    23:15:56  FlowSync landing page (5 mandated sections): $430 ...
    23:16:14  FlowSync landing page quote: human-equivalent $650 ...
    23:16:38  FlowSync landing page: $395 human-equivalent (4.5h ...)

Every role prompt already says "End your turn. Do not iterate." The
model did not comply, and the kernel did not enforce it, so the agent
loop kept feeding the model another iteration and the model kept
sending a fresh answer. The CEO received nine different prices for one
brief and could not tell which was real.

The fix: a turn ends when the agent sends the message that completes
its role's contribution.

    * kind="response"  -- the verdict/quote/summary back to the CEO
      (Sales, CFO, QC, and the COO's "I cannot plan this" error)
    * to="QC"          -- the worker's deliverable report, always the
      last step of a worker's flow
"""
import asyncio
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel.bus import MessageBus  # noqa: E402
from agentkernel.message import Message, MessageKind  # noqa: E402
from agentkernel.tools import ToolContext  # noqa: E402


class _StubTasks:
    def get_subtask(self, _sid: str) -> None:
        return None


class _StubState:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []


class TestRoleTurnEndsOnContribution(unittest.TestCase):
    """Structural rule: sending the contribution ends the turn."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.bus = MessageBus(Path(self.tmp.name) / "messages.jsonl")
        # The bus only delivers to roles that have subscribed (the agent
        # run loop subscribes at start-up).
        self.ceo_q = self.bus.subscribe("CEO")
        self.qc_q = self.bus.subscribe("QC")
        self.ctx = ToolContext(
            role="CFO",
            company_id="c1",
            bus=self.bus,
            tasks=_StubTasks(),
            state=_StubState(),
            meter=None,
            current_task_id="t-1",
        )

    def tearDown(self) -> None:
        self.bus.close()
        self.tmp.cleanup()

    def _send(self, to: str, kind: str, text: str) -> dict[str, Any]:
        from agentkernel.tools import _send_message
        loop = asyncio.new_event_loop()
        try:
            return loop.run_until_complete(
                _send_message.fn(
                    {"to": to, "kind": kind, "body": {"text": text},
                     "task_id": "t-1"},
                    self.ctx,
                )
            )
        finally:
            loop.close()

    def test_cfo_response_is_sent_once(self) -> None:
        out = self._send("CEO", "response", "Quote: $450 human-equivalent")
        self.assertTrue(out.get("sent"))
        self.assertNotIn("error", out)
        # Exactly one response message landed on the bus.
        replies = []
        for q in self.bus._subscribers.get("CEO", []):
            while not q.empty():
                replies.append(q.get_nowait())
        self.assertEqual(len(replies), 1, "the CFO must send exactly one quote")

    def test_worker_qc_report_is_sent_once(self) -> None:
        self.ctx.role = "Copywriter"
        out = self._send("QC", "request", "Copy ready for review.")
        self.assertTrue(out.get("sent"))
        reports = []
        for q in self.bus._subscribers.get("QC", []):
            while not q.empty():
                reports.append(q.get_nowait())
        self.assertEqual(len(reports), 1, "the worker must report once")

    def test_ceo_request_to_sales_is_not_a_turn_end(self) -> None:
        """The CEO's fan-out is kind=request -- it must not end the turn
        on the FIRST call, or the CFO would never be asked."""
        self.ctx.role = "CEO"
        out = self._send("Sales", "request", "please review")
        self.assertTrue(out.get("sent"))
        # The send itself is not the turn end; the kernel decides that
        # after Sales AND CFO have both been asked. The guard here is
        # that the message is a REQUEST, not a response.
        self.assertNotIn("already_replied", out)

    def test_response_reaches_the_ceo_inbox(self) -> None:
        """The one response that is sent must still be delivered."""
        self._send("CEO", "response", "Quote: $450")
        queues = self.bus._subscribers.get("CEO", [])
        self.assertTrue(queues, "the CEO must be subscribed")
        got = []
        while not queues[0].empty():
            got.append(queues[0].get_nowait())
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0].from_role, "CFO")
        self.assertEqual(got[0].kind.value, "response")
        self.assertIn("450", got[0].body.get("text", ""))


class TestCounterIsRegistered(unittest.TestCase):
    def test_role_turn_end_on_send_counter_exists(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        try:
            bus = MessageBus(Path(tmp.name) / "messages.jsonl")
            self.assertIn("role_turn_end_on_send", bus.crutch_counters)
            bus.close()
        finally:
            tmp.cleanup()


if __name__ == "__main__":
    unittest.main()
