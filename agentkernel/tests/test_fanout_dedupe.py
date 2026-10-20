"""Regression tests for the duplicate-fan-out fix (v2.2.5).

Live bug on company cd08aa95e7e7, task 1cbfccba (Bolt brand voice):

    18:57:11  Sales -> CEO   VERDICT: YELLOW
    18:57:25  Sales -> CEO   VERDICT: GREEN
    18:57:59  Sales -> CEO   VERDICT: YELLOW

Three different verdicts from Sales for ONE brief, and two quotes from
the CFO. Whichever verdict won the race decided the job. This is the
"internal turf war" the product must not have.

Root cause: the CEO's fan-out barrier had a 60s timeout. Sales and CFO
each take 40-60s per reply when several tasks are queued, so the barrier
timed out mid-flight. The late reply then matched no OPEN barrier, so
`_record_barrier_reply` returned False and the CEO was never told it had
an answer. The CEO re-fanned out, and the guard that blocks a duplicate
request only looked at OPEN barriers — a new barrier was opened for the
re-ask, so nothing stopped it.

Two structural fixes, both pinned here:

  1. The bus records every advisor reply per task, whether or not it
     matched a barrier (`get_task_responders`). A repeat request to an
     advisor that already answered is refused, and the refusal hands
     back the reply the CEO already has, so it can never deadlock.

  2. The CEO's turn ends as soon as it has asked BOTH Sales and CFO.
     The v3 workflow says "FAN OUT ... make both calls ... Then END
     TURN"; the model was not ending the turn and kept re-sending.

  3. The fan-out barrier timeout went 60s -> 180s so a realistic slow
     advisor does not trip the timeout in the first place.
"""
import asyncio
import json
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel.bus import MessageBus  # noqa: E402
from agentkernel.message import Message, MessageKind  # noqa: E402
from agentkernel.tools import ToolContext  # noqa: E402


def _resp(frm: str, task_id: str, text: str) -> Message:
    return Message.new(
        from_role=frm,
        to_role="CEO",
        kind=MessageKind.RESPONSE,
        body={"text": text},
        task_id=task_id,
        company_id="c1",
    )


class _StubTasks:
    def get_subtask(self, _sid: str) -> None:
        return None


class _StubState:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []


class TestResponderRegistry(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.bus = MessageBus(Path(self.tmp.name) / "messages.jsonl")

    def tearDown(self) -> None:
        self.bus.close()
        self.tmp.cleanup()

    def test_reply_after_barrier_timeout_is_still_recorded(self) -> None:
        """A late reply that matched no open barrier must still count."""
        task = "t-late"
        # No barrier is open for this task at all.
        self.assertEqual(self.bus.get_task_responders(task), {})
        consumed = self.bus._record_barrier_reply(
            _resp("Sales", task, "VERDICT: GREEN"))
        # Not consumed by a barrier ...
        self.assertFalse(consumed)
        # ... but recorded, so the CEO is not asked again.
        self.assertIn("Sales", self.bus.get_task_responders(task))
        self.assertIn("GREEN", self.bus.get_task_responders(task)["Sales"])

    def test_responders_are_per_task(self) -> None:
        """One task's answer must not suppress another task's fan-out."""
        self.bus._record_barrier_reply(_resp("Sales", "t-1", "GREEN"))
        self.assertIn("Sales", self.bus.get_task_responders("t-1"))
        self.assertNotIn("Sales", self.bus.get_task_responders("t-2"))

    def test_reply_text_is_truncated(self) -> None:
        self.bus._record_barrier_reply(_resp("CFO", "t-big", "x" * 9999))
        self.assertLessEqual(len(self.bus.get_task_responders("t-big")["CFO"]), 2000)


class TestDuplicateFanoutBlocked(unittest.TestCase):
    """The CEO must not ask the same advisor twice for one task."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.bus = MessageBus(Path(self.tmp.name) / "messages.jsonl")
        self.ctx = ToolContext(
            role="CEO",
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

    def _send(self, to: str, text: str, task_id: str = "t-1") -> dict[str, Any]:
        from agentkernel.tools import _send_message
        loop = asyncio.new_event_loop()
        try:
            return loop.run_until_complete(
                _send_message.fn(
                    {"to": to, "kind": "request", "body": {"text": text},
                     "task_id": task_id},
                    self.ctx,
                )
            )
        finally:
            loop.close()

    def test_second_request_to_sales_is_refused(self) -> None:
        first = self._send("Sales", "please review this brief")
        self.assertNotIn("error", first)
        # Sales answers (late — no barrier was open).
        self.bus._record_barrier_reply(_resp("Sales", "t-1", "VERDICT: GREEN"))
        # The CEO tries to ask again.
        second = self._send("Sales", "please review this brief")
        self.assertIn("error", second)
        self.assertTrue(second.get("already_replied"))
        # The refusal hands back the reply so the CEO is never stuck.
        self.assertIn("GREEN", second.get("reply_text", ""))
        self.assertEqual(self.bus.crutch_counters["duplicate_fanout_blocked"], 1)

    def test_other_task_is_unaffected(self) -> None:
        self.bus._record_barrier_reply(_resp("Sales", "t-1", "VERDICT: GREEN"))
        self.ctx.current_task_id = "t-2"
        out = self._send("Sales", "fresh brief for another task", task_id="t-2")
        self.assertNotIn("error", out)

    def test_missing_task_id_falls_back_to_current_task(self) -> None:
        """A model that omits task_id must not key the barrier on ''.

        Keying on '' made every task share one barrier, so the second
        task's fan-out looked like a duplicate of the first task's.
        """
        from agentkernel.tools import _send_message
        self.ctx.current_task_id = "t-9"
        loop = asyncio.new_event_loop()
        try:
            out = loop.run_until_complete(
                _send_message.fn(
                    {"to": "Sales", "kind": "request",
                     "body": {"text": "brief"}},
                    self.ctx,
                )
            )
        finally:
            loop.close()
        self.assertNotIn("error", out)
        barriers = [b for b in self.bus._barriers.values() if b.task_id == "t-9"]
        self.assertTrue(barriers, "barrier must be keyed on the current task")
        self.assertFalse([b for b in self.bus._barriers.values() if b.task_id == ""],
                         "no barrier may be keyed on an empty task id")

    def test_owner_is_never_blocked(self) -> None:
        """The CEO must always be able to ask the human a question."""
        self.bus._record_barrier_reply(_resp("Sales", "t-1", "VERDICT: GREEN"))
        out = self._send("OWNER", "I need one clarification")
        self.assertNotIn("error", out)

    def test_fanout_barrier_timeout_is_generous(self) -> None:
        """A slow advisor must not trip the barrier timeout.

        The timeout was 60s while Sales/CFO each take 40-60s per reply
        when several tasks are queued. That mismatch is what produced
        the duplicate verdicts in the first place.
        """
        out = self._send("Sales", "brief")
        self.assertNotIn("error", out)
        barriers = [b for b in self.bus._barriers.values() if b.task_id == "t-1"]
        self.assertTrue(barriers, "expected a barrier to be opened")
        self.assertGreaterEqual(
            barriers[0].timeout_s, 180.0,
            "fan-out barrier timeout must tolerate a slow advisor",
        )


class TestCeoDelegationCarriesFilename(unittest.TestCase):
    """`deliverable_filename` in the spec was read by nothing."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.bus = MessageBus(Path(self.tmp.name) / "messages.jsonl")

    def tearDown(self) -> None:
        self.bus.close()
        self.tmp.cleanup()

    def test_delegation_body_includes_deliverable_filename(self) -> None:
        class _Task:
            title = "Write a landing page"
            spec = {"text": "write it",
                    "deliverable_filename": "flowsync-landing-page.md"}
        self.bus.set_task_lookup(lambda _tid: _Task())
        body = self.bus._build_coo_delegation_body(
            task_id="t-1",
            barrier_id="b-1",
            reason="barrier_complete",
            received=[],
            reply_summary=[],
        )
        self.assertEqual(body["deliverable_filename"], "flowsync-landing-page.md")
        self.assertIn("flowsync-landing-page.md", body["text"])

    def test_missing_filename_is_blank_not_a_crash(self) -> None:
        class _Task:
            title = "Write a landing page"
            spec = {"text": "write it"}
        self.bus.set_task_lookup(lambda _tid: _Task())
        body = self.bus._build_coo_delegation_body(
            task_id="t-1", barrier_id="b-1", reason="barrier_complete",
            received=[], reply_summary=[],
        )
        self.assertEqual(body["deliverable_filename"], "")


if __name__ == "__main__":
    unittest.main()
