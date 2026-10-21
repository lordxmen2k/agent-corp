"""Deadline test: a task with a deadline in the past is auto-declined
on the next think_and_act, even if work was being done."""

from __future__ import annotations

# v2.2.4: force UTF-8 stdout so the status glyphs this test prints
# (U+2713 / U+2717 / U+2192) survive the cp1252 Windows console codec.
try:
    from .utf8_console import _force_utf8  # type: ignore
except ImportError:  # running as a top-level module
    from utf8_console import _force_utf8  # type: ignore
_force_utf8()

import asyncio
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel.agent import Agent, AgentConfig
from agentkernel.bus import MessageBus
from agentkernel.message import Message, MessageKind, OWNER
from agentkernel.meter import Meter
from agentkernel.model_client import MockModelClient, ModelResponse, ToolCall, Usage
from agentkernel.task import Task, TaskState
from agentkernel.task_store import TaskStore
from agentkernel import task_flow


def _make_scenario(client: MockModelClient) -> None:
    """CEO scenario that does a simple write_file and waits."""
    client.register_for_role("CEO", "[OWNER → CEO]", ModelResponse(
        text="", tool_calls=[
            ToolCall(name="send_message", arguments={
                "to": "CFO", "kind": "request", "task_id": "ROOT",
                "body": {"text": "quote it"},
            }),
        ], usage=Usage(100, 50),
    ))
    # Default fallback
    client.register("[", ModelResponse(
        text='{"action": "respond", "message": "Done."}',
        usage=Usage(50, 20),
    ))


class TestDeadline(unittest.IsolatedAsyncioTestCase):
    async def test_past_deadline_auto_declines(self):
        td = Path(tempfile.mkdtemp(prefix="acp-deadline-"))
        cid = "co-test"
        bus = MessageBus(td / cid / "messages.jsonl")
        tasks = TaskStore(td / cid / "tasks.json")
        meter = Meter(td / cid / "meter.json")
        client = MockModelClient()
        _make_scenario(client)
        inbox = bus.subscribe("CEO")
        cfg = AgentConfig(role="CEO", company_id=cid, system_prompt="",
                           inbox=inbox, preferred_model="mock", max_iterations=2,
                           capabilities={"reasoning": ["mock-reasoning-v1"]})
        agent = Agent(cfg, bus, tasks, meter, client)

        # Set the deadline 1 second in the PAST
        t = Task.new(title="overdue job", spec={"brief": "x"}, created_by="OWNER")
        t.id = "ROOT"
        t.deadline_at = time.time() - 1.0
        tasks.save(t)
        agent.current_task_id = t.id

        msg = Message.new("OWNER", "CEO", MessageKind.REQUEST,
                          {"title": "overdue", "spec": t.spec, "task_id": t.id})
        result = await agent.think_and_act(msg)

        cur = tasks.get("ROOT")
        self.assertEqual(cur.state, TaskState.DECLINED)
        # A pings/notification message should be in result.new_messages
        self.assertGreater(len(result.new_messages), 0)
        self.assertEqual(result.new_messages[0].to_role, OWNER)
        self.assertEqual(result.new_messages[0].body.get("reason"), "deadline reached")

    async def test_future_deadline_does_not_trigger(self):
        """A task with a future deadline should NOT be auto-declined."""
        td = Path(tempfile.mkdtemp(prefix="acp-deadline-future-"))
        cid = "co-test"
        bus = MessageBus(td / cid / "messages.jsonl")
        tasks = TaskStore(td / cid / "tasks.json")
        meter = Meter(td / cid / "meter.json")
        client = MockModelClient()
        _make_scenario(client)
        inbox = bus.subscribe("CEO")
        cfg = AgentConfig(role="CEO", company_id=cid, system_prompt="",
                           inbox=inbox, preferred_model="mock", max_iterations=2,
                           capabilities={"reasoning": ["mock-reasoning-v1"]})
        agent = Agent(cfg, bus, tasks, meter, client)

        t = Task.new(title="future job", spec={"brief": "y"}, created_by="OWNER")
        t.id = "ROOT"
        t.deadline_at = time.time() + 3600  # 1 hour from now
        tasks.save(t)
        agent.current_task_id = t.id

        msg = Message.new("OWNER", "CEO", MessageKind.REQUEST,
                          {"title": "future", "spec": t.spec, "task_id": t.id})
        result = await agent.think_and_act(msg)

        cur = tasks.get("ROOT")
        # The point of this test is the DEADLINE: the task must not be
        # declined. v2.2.11 made the CEO's fan-out move the task out of
        # "submitted" into the quoting phase, so "unchanged" is no
        # longer the right assertion -- "not declined, and moving
        # forward" is.
        self.assertNotIn(cur.state, (TaskState.DECLINED, TaskState.FAILED))
        self.assertGreater(
            task_flow.rank(cur.state),
            task_flow.rank(TaskState.SUBMITTED),
            "the task should have advanced out of 'submitted'",
        )

    async def test_no_deadline_means_no_check(self):
        """A task without a deadline (0.0) should never auto-decline."""
        td = Path(tempfile.mkdtemp(prefix="acp-deadline-none-"))
        cid = "co-test"
        bus = MessageBus(td / cid / "messages.jsonl")
        tasks = TaskStore(td / cid / "tasks.json")
        meter = Meter(td / cid / "meter.json")
        client = MockModelClient()
        _make_scenario(client)
        inbox = bus.subscribe("CEO")
        cfg = AgentConfig(role="CEO", company_id=cid, system_prompt="",
                           inbox=inbox, preferred_model="mock", max_iterations=2,
                           capabilities={"reasoning": ["mock-reasoning-v1"]})
        agent = Agent(cfg, bus, tasks, meter, client)

        t = Task.new(title="open-ended", spec={"brief": "z"}, created_by="OWNER")
        t.id = "ROOT"
        # No deadline set (0.0)
        tasks.save(t)
        agent.current_task_id = t.id

        msg = Message.new("OWNER", "CEO", MessageKind.REQUEST,
                          {"title": "open", "spec": t.spec, "task_id": t.id})
        result = await agent.think_and_act(msg)

        cur = tasks.get("ROOT")
        self.assertNotEqual(cur.state, TaskState.DECLINED)


if __name__ == "__main__":
    unittest.main()
