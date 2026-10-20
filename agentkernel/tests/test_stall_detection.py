"""Tests for v0.8.2 stall detection and idempotent turn-stop.

When the model gets the same idempotent return (already_submitted or
already_exists) from a tool, the kernel must force-stop the turn to
prevent a "model keeps calling the same tool" loop. Also, if the same
idempotent return fires 2x in a row, force-stop.

These tests exercise the v3.8 stall detection logic in agent.py.
"""

import asyncio
import json
import unittest
from unittest.mock import patch

from agentkernel.agent import Agent, AgentConfig
from agentkernel.bus import MessageBus
from agentkernel.message import Message, MessageKind
from agentkernel.meter import Usage
from agentkernel.task_store import TaskStore
from agentkernel.model_client import ModelResponse, ToolCall


class _StubModelClient:
    """Returns scripted tool-call sequences. Matches ModelClient protocol."""

    def __init__(self, responses):
        self._responses = list(responses)
        self.calls = 0

    async def call(self, model, messages, tools=None, temperature=1.0,
                   max_tokens=16000, thinking_mode="auto", model_chain=None,
                   role=None, **kwargs):
        r = self._responses[self.calls]
        self.calls += 1
        return r


class _StubMeter:
    """Records token usage without persisting."""

    def __init__(self):
        self.input_tokens = 0
        self.output_tokens = 0

    def record(self, role, model, usage, cost_credits=0.0):
        self.input_tokens += usage.input_tokens
        self.output_tokens += usage.output_tokens

    def is_over_budget(self):
        return False

    def summary(self):
        return {"input_tokens": self.input_tokens, "output_tokens": self.output_tokens}


def _make_response(tool_calls):
    return ModelResponse(
        text=None,
        tool_calls=[ToolCall(name=name, arguments=args) for name, args in tool_calls],
        usage=Usage(input_tokens=10, output_tokens=5),
        finish_reason="tool_calls",
    )


class TestIdempotentTurnStop(unittest.TestCase):
    """When a tool returns already_submitted or already_exists, force turn stop."""

    def setUp(self):
        import tempfile, os
        self.tmpdir = tempfile.mkdtemp()
        self.bus = MessageBus(log_path=os.path.join(self.tmpdir, "messages.jsonl"))
        self.bus.crutch_counters  # ensure initialised
        self.tasks = TaskStore(":memory:")
        self.meter = _StubMeter()
        self.config = AgentConfig(
            role="COO",
            company_id="test-company",
            system_prompt="test",
            inbox=asyncio.Queue(),
            max_iterations=10,
            max_tool_calls_per_turn=20,
        )

    async def _run_turn_with_responses(self, responses, tool_results):
        """Patch _execute_tool to return a scripted result, then run the agent."""
        client = _StubModelClient(responses)
        agent = Agent(
            config=self.config,
            bus=self.bus,
            tasks=self.tasks,
            meter=self.meter,
            model_client=client,
        )
        with patch.object(agent, "_execute_tool", side_effect=tool_results):
            event = Message.new(
                from_role="OWNER",
                to_role="COO",
                kind=MessageKind.REQUEST,
                body={"text": "plan the work"},
            )
            result = await agent.think_and_act(event)
        return agent, result

    def test_already_submitted_forces_turn_stop(self):
        """If submit_plan returns already_submitted=True, _turn_stopped must be set."""

        async def go():
            resp = _make_response([
                ("submit_plan",
                 {"task_id": "t1",
                  "subtasks": [{"title": "x", "assigned_to": "Copywriter",
                                "spec": {}}]}),
            ])
            agent, result = await self._run_turn_with_responses(
                [resp],
                [{"already_submitted": True, "subtask_ids": ["s1"]}],
            )
            self.assertTrue(agent._turn_stopped,
                            "turn must be stopped when submit_plan returns already_submitted")
            # Either the "submit_plan succeeded" path or the
            # "idempotent return from submit_plan (already_submitted)"
            # path is acceptable. Both force turn stop.
            self.assertIn("submit_plan", agent._turn_stop_reason)
            # crutch counter incremented
            self.assertEqual(self.bus.crutch_counters["turn_stopped_forced"], 1)

        asyncio.run(go())

    def test_already_exists_forces_turn_stop(self):
        """If create_subtask returns already_exists=True, _turn_stopped must be set."""

        async def go():
            resp = _make_response([
                ("create_subtask",
                 {"task_id": "t1", "title": "Write copy",
                  "assigned_to": "Copywriter", "spec": {}}),
            ])
            agent, result = await self._run_turn_with_responses(
                [resp],
                [{"already_exists": True, "subtask_id": "s1"}],
            )
            self.assertTrue(agent._turn_stopped,
                            "turn must be stopped when create_subtask returns already_exists")
            self.assertIn("idempotent return from create_subtask", agent._turn_stop_reason)
            self.assertIn("already_exists", agent._turn_stop_reason)
            self.assertEqual(self.bus.crutch_counters["turn_stopped_forced"], 1)

        asyncio.run(go())

    def test_legitimate_tool_call_does_not_stop_turn(self):
        """A successful tool call (not idempotent) must NOT force-stop the turn."""

        async def go():
            resp = _make_response([
                ("read_messages", {"limit": 5}),
            ])
            agent, result = await self._run_turn_with_responses(
                [resp],
                [{"messages": []}],  # not idempotent
            )
            self.assertFalse(agent._turn_stopped,
                             "turn must NOT be stopped for a normal tool result")

        asyncio.run(go())


class TestCrutchCounterInitialized(unittest.TestCase):
    """The new stall_detection_force_stop counter is in the bus init dict."""

    def test_counter_present(self):
        import tempfile, os
        tmp = tempfile.mkdtemp()
        bus = MessageBus(log_path=os.path.join(tmp, "messages.jsonl"))
        self.assertIn("stall_detection_force_stop", bus.crutch_counters)
        self.assertEqual(bus.crutch_counters["stall_detection_force_stop"], 0)


if __name__ == "__main__":
    unittest.main()
