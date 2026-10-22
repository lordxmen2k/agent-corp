"""A message must not be lost when the wait times out (v2.2.79).

The live failure this pins: the Verdem Coffee job (83f44f0f) stalled
with the Programmer idle and the job unable to finish.

    23:19:34  auto hand-off: subtask 5aef3e89 is not finished yet --
              2 declared file(s) still missing: styles.css, app.js
    23:19:34  put: msg.id=b4431b1a to=Programmer qsize_before=0
    23:19:34  put-ok: msg.id=b4431b1a to=Programmer qsize_after=1
    23:19:34  asked Programmer to finish the deliverable set for
              5aef3e89 -- missing: styles.css, app.js
    23:19:35  _wait[Programmer]: inbox timeout (qsize=0)

The message was put on the Programmer's queue and one second later the
queue was EMPTY and the message had never been delivered. The agent had
been waiting with

    await asyncio.wait_for(self.config.inbox.get(), timeout=deadline)

When the timeout fired at the same moment the message arrived, the
cancellation landed on the `get()` AFTER it had already taken the item
off the queue. The message was gone -- not logged, not counted, never
delivered -- and the worker went back to sleep.

A fast path (`get_nowait()` first) had been added earlier to dodge
HALF of this race: it covers a message that arrives BEFORE the get()
is called, and not a message that arrives while the get() is blocked.

The rule: the pending get is never cancelled. It is shielded from the
wait's timeout and reused by the next wait.

These tests fail on the old code.
"""
from __future__ import annotations

import asyncio
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel.bus import MessageBus  # noqa: E402
from agentkernel.message import Message, MessageKind  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402


class _RacyQueue(asyncio.Queue):
    """A queue whose ``get()`` takes the item off the queue and then
    waits -- the window between the pop and the return.

    This is the state the agent was in when its wait timed out: the
    ``get()`` had already removed the item from the queue, and the
    cancellation landed before it could be returned. A cancelled
    ``get()`` in that state LOSES the message.
    """

    def __init__(self):
        super().__init__()
        self.released = asyncio.Event()

    async def get(self):  # type: ignore[override]
        item = await super().get()
        await self.released.wait()
        return item


class TestAMessageIsNotLost(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.store = TaskStore(self.root / "tasks.json")
        self.bus = MessageBus(self.root / "messages.jsonl")
        self.bus.set_task_store(self.store)
        self.inbox: asyncio.Queue = _RacyQueue()

    def tearDown(self):
        try:
            self.bus.close()
        except Exception:  # noqa: BLE001
            pass
        self._tmp.cleanup()

    def _agent(self):
        from agentkernel.agent import Agent, AgentConfig
        from agentkernel.meter import Meter

        class _NoModel:
            async def call(self, *a, **k):
                raise AssertionError("the model must not be called")

        cfg = AgentConfig(
            role="Programmer", company_id="c1", system_prompt="p",
            inbox=self.inbox, preferred_model="mock",
            tick_seconds=0.05,
        )
        return Agent(config=cfg, bus=self.bus, tasks=self.store,
                     meter=Meter(self.root / "meter.json"),
                     model_client=_NoModel())

    def _msg(self, text: str) -> Message:
        return Message.new(from_role="HARNESS", to_role="Programmer",
                           kind=MessageKind.REQUEST, body={"text": text})

    def test_a_message_that_arrives_during_the_timeout_is_still_delivered(self):
        """THE DEFECT: the message was swallowed by the cancelled get()."""
        agent = self._agent()

        async def scenario():
            # The agent waits; the message arrives while its wait is
            # about to time out.
            wait = asyncio.ensure_future(agent._wait_for_event())
            await asyncio.sleep(0.02)
            await self.inbox.put(self._msg("write styles.css and app.js"))
            await asyncio.sleep(0.05)
            first = await wait
            # The get() now returns the item it took off the queue.
            self.inbox.released.set()
            second = await agent._wait_for_event()
            return first, second

        first, second = asyncio.run(scenario())
        got = first if first is not None else second
        self.assertIsNotNone(
            got, "the message was LOST: the wait timed out and the "
                 "message was never delivered")
        self.assertEqual("write styles.css and app.js",
                         str((got.body or {}).get("text")))

    def test_the_pending_get_is_never_cancelled(self):
        """The mechanism, not just the outcome.

        After a timeout there must still be a pending get: that is
        what keeps a message that arrives during the timeout window
        reachable.
        """
        agent = self._agent()

        async def scenario():
            await agent._wait_for_event()   # times out, no message
            pending = getattr(agent, "_pending_inbox_get", None)
            cancelled = bool(pending.cancelled()) if pending else True
            return pending, cancelled

        pending, cancelled = asyncio.run(scenario())
        self.assertIsNotNone(
            pending, "there is no pending get -- a message that arrives "
                     "during the timeout window would be lost")
        self.assertFalse(cancelled, "the pending get was cancelled")
        pending.cancel()


if __name__ == "__main__":
    unittest.main()
