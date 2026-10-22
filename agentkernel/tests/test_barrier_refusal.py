"""An open BARRIER is a correction, not a failure.

v2.2.76. The Verdem Coffee job stalled in "quoting" for ever.

The CEO fanned out to Sales and CFO at 22:08:49 (both sent). It fanned
out AGAIN at 22:09:01, and the barrier refused both calls with "you
already sent to Sales in this turn and the barrier is still open. Stop
sending and end your turn -- the harness will wake you when all expected
replies land."

The refusal was returned as an ERROR. Four refusals later the
stuck-on-errors tripwire fired at 22:09:16 and killed the CEO's turn --
and the job never moved again.

A correction is not a failure. The refusal now:
  * says what to do (it already did),
  * ends the turn, because the harness wakes the agent when the replies
    land, and
  * does NOT count toward the tripwire.

These tests fail on the old code.
"""
from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel.bus import MessageBus  # noqa: E402
from agentkernel.message import Message, MessageKind  # noqa: E402
from agentkernel.task import Task  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402
from agentkernel.tools import (  # noqa: E402
    ToolContext,
    _send_message as _send_message_tool,
)


class _State:
    calls: list = []


class TestABarrierRefusalIsNotAFailure(unittest.TestCase):
    def setUp(self):
        # A unique path per test: the kernel persists its state (the
        # guidance counters) in a sidecar next to the message log, and a
        # shared path would carry the previous run's counts into this one.
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.bus = MessageBus(self.root / "messages.jsonl")
        self.store = TaskStore(self.root / "tasks.json")
        self.bus.set_task_store(self.store)
        self.task_id = "task-barrier"
        self.task = Task.new("job", spec={"brief": "x"}, created_by="OWNER")
        self.store.save(self.task)
        self.task_id = self.task.id

    def tearDown(self):
        try:
            self.bus.close()
        except Exception:  # noqa: BLE001
            pass
        self._tmp.cleanup()

    def _ctx(self) -> ToolContext:
        return ToolContext(
            role="CEO", company_id="c1", bus=self.bus, tasks=self.store,
            state=_State(), meter=None, current_task_id=self.task_id,
        )

    def _send(self, to: str) -> dict:
        return asyncio.run(_send_message_tool.fn(
            {"to": to, "kind": "request",
             "body": {"text": "please advise"}, "task_id": self.task_id},
            self._ctx(),
        ))

    def test_the_refusal_is_not_an_error(self):
        """An error result counts toward the tripwire; this must not."""
        first = self._send("Sales")
        self.assertTrue(first.get("sent"), first)
        second = self._send("Sales")
        self.assertNotIn("error", second,
                         "a barrier refusal is a correction, not a failure: "
                         "%s" % second)
        self.assertTrue(second.get("barrier_open"), second)
        self.assertEqual("Sales", second.get("waiting_on"), second)

    def test_the_refusal_tells_the_agent_to_stop(self):
        first = self._send("Sales")
        self.assertTrue(first.get("sent"), first)
        second = self._send("Sales")
        note = str(second.get("note") or "")
        self.assertIn("end your turn", note, second)

    def test_the_refusal_ends_the_turn(self):
        """The agent must not keep calling tools after the refusal."""
        from agentkernel.agent import Agent, AgentConfig
        from agentkernel.model_client import ModelResponse, ToolCall
        from agentkernel.meter import Meter, Usage

        class _FanOut:
            """A model that keeps trying to fan out."""

            def __init__(self):
                self.calls = 0

            async def call(self, *a, **k):
                self.calls += 1
                return ModelResponse(
                    text="",
                    tool_calls=[ToolCall(name="send_message", arguments={
                        "to": "Sales", "kind": "request",
                        # The text differs every time, so the repeat
                        # detector does not fire first -- the BARRIER is
                        # what refuses, which is the live situation.
                        "body": {"text": "advice? (try %d)" % self.calls}})],
                    usage=Usage(input_tokens=10, output_tokens=5),
                    model="mock", finish_reason="stop")

        client = _FanOut()
        cfg = AgentConfig(role="CEO", company_id="c1",
                          system_prompt="ceo", inbox=self.bus.subscribe("CEO"),
                          preferred_model="mock", max_iterations=8)
        agent = Agent(config=cfg, bus=self.bus, tasks=self.store,
                      meter=Meter(self.root / "meter.json"),
                      model_client=client)
        agent.current_task_id = self.task_id
        asyncio.run(agent.think_and_act(Message.new(
            from_role="OWNER", to_role="CEO", kind=MessageKind.REQUEST,
            body={"text": "new job"}, task_id=self.task_id)))
        self.assertLessEqual(
            client.calls, 2,
            "the turn must end on the barrier refusal, not keep fanning out "
            "(%d model calls)" % client.calls)
        self.assertTrue(agent._turn_stopped,
                        "the turn must be stopped by the refusal")
        self.assertIn("waiting on",
                      str(agent._turn_stop_reason or ""))


if __name__ == "__main__":
    unittest.main()
