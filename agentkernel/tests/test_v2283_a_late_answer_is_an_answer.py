"""A LATE ANSWER IS AN ANSWER. (v2.2.283)

Live proof -- the customer's Neuragreet job, measured on 2026-11-11.

The CEO fanned out to Sales and CFO at +7.9 s. Both made their first
tool call within a minute (CFO at +36.0 s, Sales at +62.9 s) -- but the
model calls that carried their VERDICTS were slow, and the barrier
window closed at +480 s. The kernel then auto-delegated to the COO with:

    "Replies from ['HARNESS'].
     **HARNESS** (fail): (Sales did not respond in time -- auto-failing
     the barrier)
     **HARNESS** (fail): (CFO did not respond in time -- auto-failing
     the barrier)"

Two things are wrong with that:

* it is a LIE -- both roles DID answer; their answers landed after the
  window closed;
* and the answers were DROPPED. The COO was planning without the two
  verdicts the CEO had asked for, and the CEO had to notice the gap and
  forward the recovered verdicts by hand (it did, 19.4 s later, in a
  message titled "PLAN INPUT ADDENDUM").

So the kernel did the work the CEO had to do by hand, and the kernel
said something false while doing it.

The fix: a reply that arrives after its barrier closed is still an
answer. The barrier's record is corrected to hold the REAL reply, the
planner is told (the COO is already planning -- it must not plan without
the verdict), and the timeout text says what actually happened: the
window closed.

These checks fail on the old tree, on the ASSERTION and not on an
import.
"""

from __future__ import annotations

import asyncio
import tempfile
import unittest
from pathlib import Path

from agentkernel.bus import MessageBus
from agentkernel.message import Message, MessageKind
from agentkernel.task import Task
from agentkernel.task_store import TaskStore


class TestALateAnswerIsAnAnswer(unittest.TestCase):
    """A reply that lands after the barrier window is not thrown away."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.bus = MessageBus(self.root / "messages.jsonl")
        self.store = TaskStore(self.root / "tasks.json")
        self.bus.set_task_store(self.store)
        self.task = Task.new("job", spec={"brief": "the brief"},
                             created_by="OWNER")
        self.store.save(self.task)
        self.task_id = self.task.id
        self.coo = self.bus.subscribe("COO")

    def tearDown(self) -> None:
        try:
            self.bus.close()
        except Exception:  # noqa: BLE001
            pass
        self.tmp.cleanup()

    # -- helpers ----------------------------------------------------------

    def _drain(self, q) -> list:
        out = []
        while not q.empty():
            out.append(q.get_nowait())
        return out

    async def _close_the_window(self) -> None:
        """Open a barrier and let it time out."""
        self.bid = self.bus.open_barrier(
            self.task_id, {"Sales", "CFO"}, timeout_s=600.0)
        self.bus._force_complete_barrier(self.bid, reason="timeout")
        await asyncio.sleep(0.05)

    async def _late_reply(self, role: str = "Sales") -> None:
        await self.bus.publish(Message.new(
            from_role=role, to_role="CEO", kind=MessageKind.RESPONSE,
            body={"text": "green -- one caveat on the sponsor layer",
                  "verdict": "green"},
            task_id=self.task_id))
        await asyncio.sleep(0.05)

    # -- the checks -------------------------------------------------------

    def test_the_late_answer_reaches_the_planner(self) -> None:
        """THE FIX: the COO is planning without a verdict it asked for.
        The kernel tells it, the way the CEO had to by hand."""
        async def scenario():
            await self._close_the_window()
            self._drain(self.coo)      # the delegation itself
            await self._late_reply()
            return self._drain(self.coo)

        msgs = asyncio.run(scenario())
        addenda = [m for m in msgs
                   if "ADDENDUM" in str((m.body or {}).get("text", ""))]
        self.assertTrue(
            addenda,
            "the late answer was dropped: the planner is still working "
            "without the verdict the CEO asked for (the CEO had to forward "
            "it by hand on the live job)")
        body = addenda[0].body or {}
        self.assertIn("green -- one caveat on the sponsor layer",
                      str(body.get("text", "")),
                      "the addendum does not carry the answer that arrived")

    def test_the_barrier_record_holds_the_real_answer(self) -> None:
        """The barrier's summary must not keep the synthesized timeout in
        place of a reply that actually arrived."""
        async def scenario():
            await self._close_the_window()
            await self._late_reply()

        asyncio.run(scenario())
        b = self.bus._barriers.get(self.bid)
        self.assertIsNotNone(b)
        recorded = b.by_sender.get("Sales")
        self.assertIsNotNone(recorded)
        body = recorded.body if isinstance(recorded.body, dict) else {}
        self.assertFalse(
            body.get("timed_out"),
            "the barrier still records Sales as timed out, although Sales "
            "answered: the record is a lie about what happened")
        self.assertIn("green", str(body.get("text", "")),
                      "the barrier did not keep the real reply")

    def test_the_timeout_text_does_not_claim_they_never_answered(self) -> None:
        """"did not respond in time" is false when they answered late."""
        async def scenario():
            await self._close_the_window()

        asyncio.run(scenario())
        b = self.bus._barriers.get(self.bid)
        fake = b.by_sender.get("CFO")
        body = fake.body if isinstance(fake.body, dict) else {}
        text = str(body.get("text", ""))
        self.assertNotIn(
            "did not respond", text.lower(),
            "the kernel told the planner a role never answered, when the "
            "only truth is that the window closed: %s" % text)
        self.assertIn("within the window", text.lower(),
                      "the text must say what actually happened: %s" % text)

    def test_a_reply_inside_the_window_is_not_forwarded_twice(self) -> None:
        """THE OLD CASE MUST NOT CHANGE: a reply that arrives in time is
        part of the delegation, not an addendum."""
        async def scenario():
            self.bid = self.bus.open_barrier(
                self.task_id, {"Sales"}, timeout_s=600.0)
            await self.bus.publish(Message.new(
                from_role="Sales", to_role="CEO", kind=MessageKind.RESPONSE,
                body={"text": "green", "verdict": "green"},
                task_id=self.task_id))
            await asyncio.sleep(0.05)
            return self._drain(self.coo)

        msgs = asyncio.run(scenario())
        addenda = [m for m in msgs
                   if "ADDENDUM" in str((m.body or {}).get("text", ""))]
        self.assertFalse(
            addenda,
            "a reply that arrived inside the window was forwarded a second "
            "time as an addendum: the planner would count the same verdict "
            "twice")


if __name__ == "__main__":
    unittest.main()
