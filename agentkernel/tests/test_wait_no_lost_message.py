"""Test that _wait_for_event doesn't lose messages that arrive during the wait.

The v0.5.0 bug: asyncio.wait with timeout does NOT cancel pending tasks.
If a task completes AFTER the wait returns (e.g. on the very next event
loop iteration), the queue item is consumed but the result is never
delivered to the run loop. The next wait starts with an empty queue
and the message is lost.

This test reproduces the bug and verifies the fix.
"""
import asyncio
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

from agentkernel.bus import MessageBus
from agentkernel.message import Message, MessageKind
from agentkernel.agent import Agent, AgentConfig


class _MockClient:
    async def call(self, *args, **kwargs):
        from agentkernel.model_client import ModelResponse, Usage
        return ModelResponse(text='{"action": "respond", "message": "ok"}',
                             tool_calls=[], usage=Usage(0, 0))


class TestWaitNoLostMessage(unittest.TestCase):
    def test_message_during_wait_is_delivered(self):
        """A message published DURING the wait must be delivered to the
        agent. The v0.5.0 bug: asyncio.wait with timeout doesn't cancel
        pending tasks, so the inbox.get() task could consume the item
        AFTER the wait returns, silently losing the message."""
        async def go():
            bus = MessageBus(Path("/tmp/agent-corp-test-lost-msg.jsonl"))
            inbox = bus.subscribe("CEO")
            cfg = AgentConfig(
                role="CEO", company_id="c1", system_prompt="x",
                inbox=inbox, preferred_model="mock",
                max_iterations=1, tick_seconds=0.5,
                capabilities={"reasoning": ["mock"]},
            )
            agent = Agent(config=cfg, bus=bus, tasks=None, meter=None,
                          model_client=_MockClient())
            received = []

            # Override think_and_act to capture events
            original_taa = agent.think_and_act
            async def captured_taa(event):
                if event is not None:
                    received.append(event)
                return await original_taa(event)
            agent.think_and_act = captured_taa

            # Start the run loop
            run_task = asyncio.create_task(agent.run())
            await asyncio.sleep(0.5)  # let run loop start its first wait

            # Publish a message WHILE the run loop is in _wait_for_event
            msg = Message.new(
                from_role="OWNER", to_role="CEO", kind=MessageKind.REQUEST,
                body={"text": "test"}, task_id="t1", company_id="c1",
            )
            await bus.publish(msg)

            # Give the run loop time to process
            await asyncio.sleep(2.0)

            # Stop the run loop
            agent._stopped = True
            await asyncio.wait_for(run_task, timeout=2.0)

            # The message MUST be received
            self.assertEqual(len(received), 1, f"expected 1 event, got {len(received)}")
            self.assertEqual(received[0].from_role, "OWNER")
            self.assertEqual(received[0].to_role, "CEO")
            bus.close()
        asyncio.run(go())


if __name__ == "__main__":
    unittest.main()
