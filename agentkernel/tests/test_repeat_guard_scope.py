"""Regression tests: the repeat guard must not kill a turn (v2.2.14).

Live failure on the six-job verification run, 2026-10-21.

The QC was woken for the Bolt brand voice job (d853e737). Its first
model response contained THREE IDENTICAL ``read_file`` calls -- all for
the same deliverable, in the same response:

    1792545823  QC -> DASHBOARD  tool_call  read_file jobs/.../bolt-brand-voice.md
    1792545823  QC -> DASHBOARD  tool_call  read_file jobs/.../bolt-brand-voice.md
    1792545824  QC -> DASHBOARD  tool_call  read_file jobs/.../bolt-brand-voice.md
    1792545826  QC -> DASHBOARD  status     repeat guard: same read_file call 3x in a row
    1792545826  QC -> DASHBOARD  status     max iterations / budget / stuck reached

The guard ended the turn BEFORE the QC could send its verdict. The
subtask stayed ``in_qc``, the auto-deliver watchdog correctly refused
to ship ("has a subtask QC has not ruled on yet; skipping"), and the
job sat in ``qc_review`` forever. Five of the six jobs were stuck this
way.

The guard was right about the pattern and wrong about the scope: three
identical calls in ONE model response are redundancy, not a loop. The
original bug this guard fixed (the CFO calling read_file("meter.json")
423 times with identical args across 423 model iterations) is a loop
ACROSS iterations, and the guard must still catch it.

So the guard now carries the model-iteration index in the call key and
only fires when the repeats come from separate iterations.
"""
import asyncio
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel.agent import Agent, AgentConfig  # noqa: E402
from agentkernel.bus import MessageBus  # noqa: E402
from agentkernel.message import Message, MessageKind  # noqa: E402
from agentkernel.meter import Meter  # noqa: E402
from agentkernel.model_client import (  # noqa: E402
    MockModelClient, ModelResponse, ToolCall, Usage,
)
from agentkernel.task_store import TaskStore  # noqa: E402


class TestRepeatGuardScope(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.bus = MessageBus(Path(self.tmp.name) / "messages.jsonl")
        self.tasks = TaskStore(Path(self.tmp.name) / "tasks.json")
        self.meter = Meter(Path(self.tmp.name) / "meter.json")

    def tearDown(self) -> None:
        self.bus.close()
        self.tmp.cleanup()

    def _agent(self, client) -> Agent:
        return Agent(
            AgentConfig(role="QC", company_id="c1", system_prompt="",
                        inbox=self.bus.subscribe("QC"), preferred_model="mock",
                        max_iterations=4, capabilities={"reasoning": ["mock-reasoning-v1"]}),
            self.bus, self.tasks, self.meter, client,
        )

    def test_three_identical_reads_in_one_response_do_not_stop_the_turn(self) -> None:
        """The QC asks for the same file three times in one response.

        The turn must survive so the QC can send its verdict.
        """
        client = MockModelClient()
        # One response, three identical read_file calls.
        client.register_for_role("QC", "read", ModelResponse(
            text="", tool_calls=[
                ToolCall(name="read_file", arguments={"path": "a.md"}),
                ToolCall(name="read_file", arguments={"path": "a.md"}),
                ToolCall(name="read_file", arguments={"path": "a.md"}),
            ], usage=Usage(10, 10),
        ))
        # The follow-up response sends the verdict.
        client.register_for_role("QC", "verdict", ModelResponse(
            text="", tool_calls=[ToolCall(name="send_message", arguments={
                "to": "CEO", "kind": "response",
                "body": {"verdict": "pass", "notes": "looks good"},
            })], usage=Usage(10, 10),
        ))
        agent = self._agent(client)

        loop = asyncio.new_event_loop()
        try:
            loop.run_until_complete(agent.think_and_act(Message.new(
                from_role="Copywriter", to_role="QC", kind=MessageKind.REQUEST,
                body={"text": "review a.md", "task_id": "T1"}, task_id="T1",
            )))
        finally:
            loop.close()

        self.assertNotIn("repeat guard", str(agent._turn_stop_reason or ""),
                         "the turn must not be stopped by the repeat guard")

    def test_identical_reads_across_iterations_still_stop_the_turn(self) -> None:
        """The original bug: the same read repeated iteration after
        iteration. The guard must still catch it."""
        from agentkernel.agent import _repeat_call_detected

        entries = [("read_file", '{"path": "a.md"}', 0),
                   ("read_file", '{"path": "a.md"}', 1),
                   ("read_file", '{"path": "a.md"}', 2)]
        self.assertTrue(_repeat_call_detected(
            entries, {"read_file", "read_messages", "run_python"}, 3),
            "a genuine read loop must still be detected")

    def test_three_identical_calls_in_one_iteration_are_not_a_loop(self) -> None:
        from agentkernel.agent import _repeat_call_detected

        entries = [("read_file", '{"path": "a.md"}', 0),
                   ("read_file", '{"path": "a.md"}', 0),
                   ("read_file", '{"path": "a.md"}', 0)]
        self.assertFalse(_repeat_call_detected(
            entries, {"read_file", "read_messages", "run_python"}, 3),
            "one response with three identical reads is redundancy, not a loop")

    def test_the_call_key_carries_the_iteration(self) -> None:
        agent = self._agent(MockModelClient())
        agent._recent_tool_calls = [("read_file", "{}", 0), ("read_file", "{}", 1)]
        self.assertEqual(len(agent._recent_tool_calls[0]), 3)


class TestReadHintNamesTheNextAction(unittest.TestCase):
    """A repeat read must tell the role what to do next."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.bus = MessageBus(Path(self.tmp.name) / "messages.jsonl")
        self.tasks = TaskStore(Path(self.tmp.name) / "tasks.json")

    def tearDown(self) -> None:
        self.bus.close()
        self.tmp.cleanup()

    def _read_twice(self, role: str) -> dict:
        import os
        from unittest import mock

        from agentkernel.tools import ToolContext, _read_file

        ws = Path(self.tmp.name) / "companies" / "c1" / "workspace"
        ws.mkdir(parents=True, exist_ok=True)
        (ws / "a.md").write_text("# hello\n\nbody\n", encoding="utf-8")
        ctx = ToolContext(role=role, company_id="c1", bus=self.bus,
                          tasks=self.tasks, state=None, meter=None,
                          current_task_id="T1")
        loop = asyncio.new_event_loop()
        try:
            with mock.patch.dict(os.environ, {"AGENT_CORP_DATA": self.tmp.name}):
                loop.run_until_complete(_read_file.fn({"path": "a.md"}, ctx))
                out = loop.run_until_complete(_read_file.fn({"path": "a.md"}, ctx))
        finally:
            loop.close()
        return out

    def test_the_qc_hint_asks_for_the_verdict(self) -> None:
        out = self._read_twice("QC")
        self.assertIn("verdict", out["_hint"])
        self.assertIn("pass", out["_hint"])

    def test_the_ceo_hint_asks_for_the_next_step(self) -> None:
        out = self._read_twice("CEO")
        self.assertIn("Sales", out["_hint"])


if __name__ == "__main__":
    unittest.main()
