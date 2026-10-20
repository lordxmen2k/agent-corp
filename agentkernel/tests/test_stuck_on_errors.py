"""Test v3 stuck-on-errors detection.

The model gets stuck in a loop calling the same tool with the same args
and getting errors back. The kernel should break the loop after 3
consecutive error responses with the same (tool, args) signature.
"""

# v2.2.4: force UTF-8 stdout so the status glyphs this test prints
# (U+2713 / U+2717 / U+2192) survive the cp1252 Windows console codec.
try:
    from .utf8_console import _force_utf8  # type: ignore
except ImportError:  # running as a top-level module
    from utf8_console import _force_utf8  # type: ignore
_force_utf8()

import asyncio
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

from agentkernel.bus import MessageBus
from agentkernel.task import Task, TaskState
from agentkernel.task_store import TaskStore
from agentkernel.message import Message, MessageKind
from agentkernel.tools import ToolContext
from agentkernel.model_client import ModelResponse, Usage, ToolCall
from agentkernel.agent import Agent, AgentConfig
from agentkernel.meter import Meter


class _MockClient:
    def __init__(self):
        self.responses = []

    async def call(self, model, messages, tools=None, thinking_mode="auto",
                   model_chain=None, role=None, **kwargs):
        if not self.responses:
            return ModelResponse(text="no more responses", tool_calls=[], usage=Usage(0, 0))
        return self.responses.pop(0)


def setup():
    bus = MessageBus(Path("/tmp/agent-corp-test-stuck.jsonl"))
    td = Path("/tmp/agent-corp-test-stuck-data")
    td.mkdir(exist_ok=True)
    tasks = TaskStore(td / "tasks.json")
    t = Task.new(title="test", spec={"brief": "x"}, created_by="OWNER")
    t.id = "task-1"
    tasks._cache[t.id] = t
    tasks.save(t)
    meter = Meter(td / "meter.json")
    inbox = bus.subscribe("CEO")
    cfg = AgentConfig(
        role="CEO", company_id="c1", system_prompt="x",
        inbox=inbox, preferred_model="mock",
        max_iterations=10,
        capabilities={"reasoning": ["mock"], "tools": ["write_file"]},
    )
    agent = Agent(config=cfg, bus=bus, tasks=tasks, meter=meter, model_client=_MockClient())
    agent.current_task_id = t.id
    event = Message.new(
        from_role="OWNER", to_role="CEO", kind=MessageKind.REQUEST,
        body={"spec": {"brief": "x"}, "task_id": "task-1"},
        task_id="task-1", company_id="c1",
    )
    return bus, agent, event


class TestStuckOnErrors(unittest.TestCase):
    def test_four_consecutive_errors_break_loop(self):
        """Model produces 4 same tool calls that all return errors.
        After the 4th error, the loop should break (task_complete=False)."""
        async def go():
            bus, agent, event = setup()
            client = agent.model_client
            bad_call = ToolCall(name="write_file", arguments={
                "path": "/tmp/agent-corp-test-stuck-data/x.md",
                "content": "y",
            })
            for _ in range(4):
                client.responses.append(ModelResponse(
                    text="",
                    tool_calls=[bad_call],
                    usage=Usage(20, 20),
                ))
            result = await agent.think_and_act(event)
            # After 4 consecutive error results, the loop should break.
            self.assertFalse(result.task_complete, "loop should break, not auto-deliver")
            bus.close()
        asyncio.run(go())

    def test_alternating_errors_break_loop(self):
        """Model alternates between two error-producing calls. After
        4 errors, the loop should still break."""
        async def go():
            bus, agent, event = setup()
            client = agent.model_client
            call_a = ToolCall(name="write_file", arguments={
                "path": "/tmp/agent-corp-test-stuck-data/a.md",
                "content": "a",
            })
            call_b = ToolCall(name="write_file", arguments={
                "path": "/tmp/agent-corp-test-stuck-data/b.md",
                "content": "b",
            })
            for _ in range(2):
                client.responses.append(ModelResponse(
                    text="",
                    tool_calls=[call_a, call_b],
                    usage=Usage(20, 20),
                ))
            result = await agent.think_and_act(event)
            self.assertFalse(result.task_complete, "alternating errors should also break")
            bus.close()
        asyncio.run(go())

    def test_mixed_results_dont_trigger(self):
        """3 errors followed by a success should NOT trigger stuck-on-errors.
        The success resets the counter."""
        async def go():
            bus, agent, event = setup()
            client = agent.model_client
            for i in range(3):
                client.responses.append(ModelResponse(
                    text="",
                    tool_calls=[ToolCall(name="write_file", arguments={
                        "path": f"/tmp/agent-corp-test-stuck-data/x{i}.md",
                        "content": f"err{i}",
                    })],
                    usage=Usage(20, 20),
                ))
            # Then a different successful call (text, no tool call)
            client.responses.append(ModelResponse(
                text='{"action": "respond", "message": "done"}',
                tool_calls=[],
                usage=Usage(20, 20),
            ))
            result = await agent.think_and_act(event)
            self.assertTrue(result.task_complete,
                            "model returned text → task_complete=True")
            bus.close()
        asyncio.run(go())


if __name__ == "__main__":
    unittest.main()
