"""A cancelled TURN is not a dead agent, and a dead agent is not a target.

v2.2.102.

THE LIVE DEFECT
---------------
The Verdem Coffee job (``dc1c9104``) and the Tico Coffee revision
(``fd52ea79``) both stalled with nobody working on them. The log shows
what happened::

    05:05:30,595 put: msg.id=e0db46dd to=Programmer q.id=... qsize_before=0
    05:05:30,595 put-ok: ... qsize_after=1
    05:05:30,881 _wait[Programmer]: inbox timeout (qsize=0)

A message was put on the Programmer's queue and 286 ms later the queue
was empty again. The message was GONE -- never logged, never counted,
never delivered. The job sat with nobody working on it for ever.

THE CAUSE
---------
Three things lined up.

1. **A cancelled turn killed the agent.** The agent's run loop treated
   every ``CancelledError`` as "the agent is done" and broke out. But a
   ``CancelledError`` raised INSIDE a turn -- by an inner wait, by a
   model client that gave up -- means the turn ended and nothing more.
   The agent loop was ending anyway, and nobody noticed.
2. **The dead agent stayed subscribed.** The bus keeps one queue per
   agent instance and hands the next message to the first IDLE queue.
   A dead agent's queue is idle, so it kept winning the pool dispatch.
3. **The dead agent's orphaned pending get swallowed the message.** The
   pending get was deliberately left alive on cancellation ("leave the
   pending get alone and let it go"), so it took the next message off
   the queue and held it for ever, with nobody left to read it.

THE RULE
--------
* A cancelled TURN is not a dead agent: the agent goes back to waiting.
* An agent that stops RELEASES its inbox, so the bus stops delivering to
  a queue nobody will read.
* A message the pending get is holding when the agent stops is
  re-published, so the work is not lost with the agent.
* The pending get is never CANCELLED: ``asyncio.wait`` never cancels
  what it waits for, so a message that arrives during the timeout
  window is still there when the agent looks again.
"""
from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel.agent import (  # noqa: E402
    Agent, AgentConfig, _ActResult,
)
from agentkernel.bus import MessageBus, Message, MessageKind  # noqa: E402
from agentkernel.model_client import (  # noqa: E402
    ModelResponse, Usage,
)
from agentkernel.task_store import TaskStore  # noqa: E402


class _NeverModel:
    """A model client that must never be called by these tests."""

    async def complete(self, *a: Any, **k: Any) -> ModelResponse:  # noqa: ANN401
        raise AssertionError("the model must not be called")


class TestACancelledTurnIsNotADeadAgent(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.bus = MessageBus(self.root / "messages.jsonl")
        self.store = TaskStore(self.root / "tasks.json")
        self.inbox = self.bus.subscribe("Programmer")
        self.cfg = AgentConfig(role="Programmer", company_id="c1",
                               system_prompt="", inbox=self.inbox,
                               preferred_model="mock", max_iterations=2)
        self.agent = Agent(config=self.cfg, bus=self.bus, tasks=self.store,
                           meter=None, model_client=_NeverModel())

    def tearDown(self) -> None:
        try:
            self.bus.close()
        except Exception:  # noqa: BLE001
            pass
        self._tmp.cleanup()

    def _run_agent(self, fake: Any) -> asyncio.Task:
        self.agent.think_and_act = fake  # type: ignore[assignment]
        return asyncio.get_event_loop().create_task(self.agent.run())

    def test_the_agent_survives_a_cancelled_turn(self):
        """The old code ended the agent's loop on a cancelled turn."""
        seen: list[int] = []

        async def fake(event: Any = None) -> _ActResult:
            seen.append(1)
            if len(seen) == 1:
                raise asyncio.CancelledError()
            return _ActResult(new_messages=[], task_complete=True)

        async def scenario() -> None:
            task = self._run_agent(fake)
            await asyncio.sleep(0.05)
            self.assertFalse(task.done(),
                             "the agent must be alive before anything")
            # The first message: the turn it produces is CANCELLED.
            self.inbox.put_nowait(Message.new(
                from_role="harness", to_role="Programmer",
                kind=MessageKind.REQUEST, body={"text": "first"}))
            for _ in range(40):
                await asyncio.sleep(0.02)
                if len(seen) >= 1:
                    break
            await asyncio.sleep(0.05)
            # The old code ended the agent's loop here.
            self.assertFalse(task.done(),
                             "a cancelled TURN must not end the agent")
            # The second message: it must be worked on.
            self.inbox.put_nowait(Message.new(
                from_role="harness", to_role="Programmer",
                kind=MessageKind.REQUEST, body={"text": "again"}))
            for _ in range(40):
                await asyncio.sleep(0.02)
                if len(seen) >= 2:
                    break
            self.agent.stop()
            await asyncio.sleep(0.05)
            task.cancel()
            try:
                await task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass

        asyncio.run(scenario())
        self.assertGreaterEqual(len(seen), 2,
                                "the agent must have picked up the next "
                                "message after the cancelled turn")

    def test_a_stopped_agent_releases_its_inbox(self):
        """The bus must not keep delivering to a dead agent's queue.

        The pool dispatch hands a message to the first IDLE queue, so a
        dead agent's queue kept winning -- and the message was swallowed
        there.
        """
        async def fake(event: Any = None) -> _ActResult:
            return _ActResult(new_messages=[], task_complete=True)

        async def scenario() -> None:
            task = self._run_agent(fake)
            await asyncio.sleep(0.05)
            self.agent.stop()
            await asyncio.sleep(0.05)
            task.cancel()
            try:
                await task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
            await asyncio.sleep(0.05)

        asyncio.run(scenario())
        live = self.bus._subscribers.get("Programmer", [])
        self.assertNotIn(self.inbox, live,
                         "a stopped agent must release its inbox -- the "
                         "bus was delivering to a queue nobody reads")


class TestThePendingGetIsNeverCancelled(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.bus = MessageBus(self.root / "messages.jsonl")
        self.store = TaskStore(self.root / "tasks.json")
        self.inbox = self.bus.subscribe("Programmer")
        self.cfg = AgentConfig(role="Programmer", company_id="c1",
                               system_prompt="", inbox=self.inbox,
                               preferred_model="mock", max_iterations=2)
        self.agent = Agent(config=self.cfg, bus=self.bus, tasks=self.store,
                           meter=None, model_client=_NeverModel())

    def tearDown(self) -> None:
        try:
            self.bus.close()
        except Exception:  # noqa: BLE001
            pass
        self._tmp.cleanup()

    def test_a_message_that_arrives_in_the_window_is_delivered(self):
        """A message that arrives during the timeout window is not lost."""
        self.cfg.tick_seconds = 0.01

        async def scenario() -> Message | None:
            first = await self.agent._wait_for_event()
            self.assertIsNone(first, "nothing is waiting yet")
            pending = self.agent._pending_inbox_get
            self.assertIsNotNone(pending, "the pending get must exist")
            self.assertFalse(pending.done(),
                             "the pending get must still be alive")
            self.assertFalse(pending.cancelled(),
                             "the pending get must NEVER be cancelled -- a "
                             "cancelled Queue.get() loses the message it "
                             "already took off the queue")
            # The message arrives in the window the agent was waiting in.
            self.inbox.put_nowait(Message.new(
                from_role="harness", to_role="Programmer",
                kind=MessageKind.REQUEST, body={"text": "hello"}))
            for _ in range(40):
                await asyncio.sleep(0.01)
                if pending.done():
                    break
            return await self.agent._wait_for_event()

        got = asyncio.run(scenario())
        self.assertIsNotNone(got, "the message must be delivered")
        self.assertEqual("hello", (got.body or {}).get("text"))


if __name__ == "__main__":
    unittest.main()
