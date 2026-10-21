"""Regression tests for the agent loop-overrun fixes (v2.2.4).

Three real bugs shipped without a test, all visible in the live traces of
the 6-job run on company cd08aa95e7e7:

  1. ``read_messages`` was in every role's tool allowlist. It returns the
     whole bus log, so the model always had "one more thing to check", and
     the next thing it did was call read_messages again. Measured runs:
        Sales      on task 003d63e9 -> 8 consecutive read_messages calls
        Writer     on task c6770f04 -> 7 consecutive
        Integrator on task c6770f04 -> 5 consecutive
        CFO        on task b1314651 -> 4 consecutive
        Researcher / Engineer        -> 3 consecutive
     Those loops ate the whole 12-call per-turn tool budget before the
     role produced its one required output, so the CEO's barrier timed
     out three times and the job was ABANDONED.

  2. The stuck detector only fired for one-shot tools (write_file,
     update_task, send_message, ...). read_file / read_messages /
     run_python were excluded because "re-read after a write" is legal.
     But the CFO called read_file("meter.json") 423 times with IDENTICAL
     args on one task — 292 of those calls came back rejected with
     "turn already stopped (tool cap hit (12))". A legal re-read always
     has a different call in between, so N identical calls in a row is
     always a loop.

  3. After the tool cap forced the turn to stop, the code fell through
     to `continue` and fed the model ANOTHER iteration. The model called
     more tools, every one was rejected, and the turn produced a long
     tail of useless "you must end your turn NOW" errors instead of
     ending.

The tests below pin:
  - no role's allowlist contains read_messages
  - every role that used to fall through the "unknown role" fallback has
    an explicit allowlist
  - the repeat-prone stuck detector fires on 3 identical read calls
  - a stopped turn ends immediately instead of looping
"""
import asyncio
import sys
import unittest
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from agentkernel.bus import MessageBus
from agentkernel.message import Message, MessageKind
from agentkernel.model_client import ModelResponse, ToolCall
from agentkernel.prompts import ROLE_TOOL_ALLOWLIST


class TestToolAllowlists(unittest.TestCase):
    def test_no_role_can_call_read_messages(self):
        """read_messages is a loop magnet — no role may have it."""
        offenders = {
            role: sorted(tools)
            for role, tools in ROLE_TOOL_ALLOWLIST.items()
            if "read_messages" in tools
        }
        self.assertEqual(
            offenders, {},
            f"these roles can still call read_messages: {offenders}",
        )

    def test_every_roster_role_has_an_explicit_allowlist(self):
        """Worker roles with no entry used to get EVERY tool via the
        'unknown role' fallback in agent._available_tools."""
        roster = {
            "CEO", "CFO", "COO", "Designer", "Copywriter", "Integrator",
            "QC", "Sales", "Writer", "Researcher", "Engineer", "Marketer",
            "Programmer",
        }
        missing = sorted(r for r in roster if r not in ROLE_TOOL_ALLOWLIST)
        self.assertEqual(
            missing, [],
            f"roles with no explicit allowlist (they get every tool): {missing}",
        )

    def test_orchestrator_roles_keep_their_core_tools(self):
        """The allowlist tightening must not take away a role's job."""
        self.assertIn("send_message", ROLE_TOOL_ALLOWLIST["CEO"])
        self.assertIn("ping_user", ROLE_TOOL_ALLOWLIST["CEO"])
        self.assertIn("send_message", ROLE_TOOL_ALLOWLIST["CFO"])
        self.assertIn("read_file", ROLE_TOOL_ALLOWLIST["CFO"])
        self.assertIn("submit_plan", ROLE_TOOL_ALLOWLIST["COO"])
        self.assertIn("create_subtask", ROLE_TOOL_ALLOWLIST["COO"])
        self.assertIn("write_file", ROLE_TOOL_ALLOWLIST["Copywriter"])
        self.assertIn("write_file", ROLE_TOOL_ALLOWLIST["Writer"])
        self.assertIn("write_file", ROLE_TOOL_ALLOWLIST["Integrator"])
        # v2.2.15: the QC's job is to RULE, and it rules with qc_verdict.
        # read_file is deliberately gone: on the live run the QC read
        # the same deliverable three times in three model iterations
        # and the repeat guard ended the turn before it could rule, so
        # five of six jobs sat in qc_review with a finished deliverable
        # and no verdict. The kernel hands the QC the content
        # (deliverable_content) and checks the file itself.
        self.assertIn("qc_verdict", ROLE_TOOL_ALLOWLIST["QC"])
        self.assertNotIn("read_file", ROLE_TOOL_ALLOWLIST["QC"])
        self.assertIn("send_message", ROLE_TOOL_ALLOWLIST["Sales"])

    def test_workers_that_must_produce_output_can_write(self):
        """Every role that owns a deliverable needs write_file."""
        for role in ("Copywriter", "Writer", "Designer", "Engineer",
                     "Researcher", "Marketer", "Programmer", "Integrator"):
            self.assertIn(
                "write_file", ROLE_TOOL_ALLOWLIST[role],
                f"{role} owns a deliverable but cannot write files",
            )


class _FakeModel:
    """Minimal model client stand-in.

    ``responses`` is a list of what the model should return on each
    iteration. Each entry is a list of (tool_name, args) tuples. The
    model records how many times it was asked to produce a response, so
    a test can assert that a stopped turn does NOT keep calling it.
    """

    def __init__(self, responses: list[list[tuple[str, dict[str, Any]]]]):
        self._responses = list(responses)
        self.calls = 0

    async def call(self, **kwargs):
        self.calls += 1
        idx = min(self.calls - 1, len(self._responses) - 1)
        tools = self._responses[idx] if self._responses else []
        return ModelResponse(tool_calls=[ToolCall(n, a) for n, a in tools])


class _FakeBus(MessageBus):
    """MessageBus that records publishes without touching disk state."""

    def __init__(self, path):
        super().__init__(path)
        self.published: list[Message] = []

    async def publish(self, msg: Message) -> None:
        self.published.append(msg)


class TestRepeatProneStuckDetector(unittest.TestCase):
    """The CFO's 423x identical read_file must trip the detector."""

    def _build_agent(self, model, bus, role="CFO", max_tool_calls=12):
        import asyncio as _a
        import time as _t
        from agentkernel.agent import Agent, AgentConfig
        from agentkernel.meter import Meter
        cfg = AgentConfig(
            role=role,
            company_id="c1",
            system_prompt="test",
            inbox=_a.Queue(),
            model_chain=[],
            thinking_mode_override="off",
            max_tool_calls_per_turn=max_tool_calls,
        )
        meter = Meter(Path(f"/tmp/agent-corp-test-meter-{int(_t.time()*1000)}.json"))
        return Agent(config=cfg, bus=bus, tasks=None, meter=meter,
                     model_client=model)

    def _event(self, task_id: str = "t1") -> Message:
        return Message.new(
            from_role="OWNER",
            to_role="CFO",
            kind=MessageKind.REQUEST,
            body={"text": "quote this", "task_id": task_id},
            task_id=task_id,
            company_id="c1",
        )

    def test_three_identical_read_file_calls_break_the_turn(self):
        """read_file is re-callable, but NOT 3x in a row with the same args."""
        import time as _t
        bus = _FakeBus(Path(f"/tmp/agent-corp-test-repeat-{int(_t.time()*1000)}.jsonl"))
        # The model keeps asking for the same file, over and over.
        model = _FakeModel([[("read_file", {"path": "meter.json"})]] * 40)
        agent = self._build_agent(model, bus)
        asyncio.run(agent.think_and_act(self._event()))
        # The turn must end after the third identical call. Without the
        # guard this ran to the tool cap (30) and then kept going.
        self.assertLessEqual(
            model.calls, 3,
            f"model was called {model.calls} times; the repeat guard did not fire",
        )
        self.assertEqual(
            agent._turn_stopped, True,
            "turn should be stopped after 3 identical read calls",
        )

    def test_identical_read_messages_calls_break_the_turn(self):
        import time as _t
        bus = _FakeBus(Path(f"/tmp/agent-corp-test-repeat2-{int(_t.time()*1000)}.jsonl"))
        model = _FakeModel([[("read_messages", {"limit": 50})]] * 40)
        agent = self._build_agent(model, bus)
        asyncio.run(agent.think_and_act(self._event()))
        self.assertLessEqual(model.calls, 3,
                             f"model was called {model.calls} times")
        self.assertEqual(agent._turn_stopped, True)


class TestInlineDraftReadIsGuidedNotFatal(unittest.TestCase):
    """v2.2.30: a read of a file the kernel already gave the agent.

    The kernel hands a revising worker the previous draft inline. A read
    of that exact file is provably pointless -- the content is already
    in the agent's context -- and ending the turn there strands the
    job (live symptom: the Tico logo revision: the Designer read the
    draft three times, the turn ended, nothing was written, and the
    job could neither finish nor fail).

    A read of anything else still ends the turn: that is what stopped
    the CFO from calling read_file("meter.json") 423 times.
    """

    def _build_agent(self, model, bus, role="Designer", max_tool_calls=12):
        import asyncio as _a
        import time as _t
        from agentkernel.agent import Agent, AgentConfig
        from agentkernel.meter import Meter
        cfg = AgentConfig(
            role=role,
            company_id="c1",
            system_prompt="test",
            inbox=_a.Queue(),
            model_chain=[],
            thinking_mode_override="off",
            max_tool_calls_per_turn=max_tool_calls,
        )
        meter = Meter(Path(f"/tmp/agent-corp-test-inline-{int(_t.time()*1000)}.json"))
        return Agent(config=cfg, bus=bus, tasks=None, meter=meter,
                     model_client=model)

    def _event(self, draft_path: str) -> Message:
        return Message.new(
            from_role="HARNESS",
            to_role="Designer",
            kind=MessageKind.REQUEST,
            body={
                "text": "revise the brief",
                "task_id": "t1",
                "previous_draft": "the draft text",
                "previous_draft_path": draft_path,
            },
            task_id="t1",
            company_id="c1",
        )

    def test_reading_the_inline_draft_does_not_end_the_turn(self):
        import time as _t
        bus = _FakeBus(Path(f"/tmp/agent-corp-test-inline-{int(_t.time()*1000)}.jsonl"))
        draft = "jobs/t1/tico-logo.md"
        model = _FakeModel([[("read_file", {"path": draft})]] * 40)
        agent = self._build_agent(model, bus)
        asyncio.run(agent.think_and_act(self._event(draft)))
        self.assertGreater(model.calls, 3,
                           "the model must be given another chance to write")
        self.assertFalse(
            agent._turn_stopped,
            "a pointless read of an inline file must not end the turn",
        )

    def test_reading_any_other_file_still_ends_the_turn(self):
        import time as _t
        bus = _FakeBus(Path(f"/tmp/agent-corp-test-inline2-{int(_t.time()*1000)}.jsonl"))
        model = _FakeModel([[("read_file", {"path": "meter.json"})]] * 40)
        agent = self._build_agent(model, bus)
        asyncio.run(agent.think_and_act(self._event("jobs/t1/tico-logo.md")))
        self.assertTrue(
            agent._turn_stopped,
            "a read the agent actually needs must still end the turn",
        )


class TestStoppedTurnEndsImmediately(unittest.TestCase):
    """After a stop, the turn must end — not feed the model again."""

    def _build_agent(self, model, bus, role="CFO", max_tool_calls=2):
        import asyncio as _a
        import time as _t
        from agentkernel.agent import Agent, AgentConfig
        from agentkernel.meter import Meter
        cfg = AgentConfig(
            role=role,
            company_id="c1",
            system_prompt="test",
            inbox=_a.Queue(),
            model_chain=[],
            thinking_mode_override="off",
            max_tool_calls_per_turn=max_tool_calls,
        )
        meter = Meter(Path(f"/tmp/agent-corp-test-meter2-{int(_t.time()*1000)}.json"))
        return Agent(config=cfg, bus=bus, tasks=None, meter=meter,
                     model_client=model)

    def test_tool_cap_stops_the_turn_without_another_model_call(self):
        import time as _t
        bus = _FakeBus(Path(f"/tmp/agent-corp-test-cap-{int(_t.time()*1000)}.jsonl"))
        # Distinct args so the repeat guard does NOT fire; the tool cap
        # (2) is what must stop the turn.
        model = _FakeModel([
            [("read_file", {"path": "a.txt"}), ("read_file", {"path": "b.txt"}),
             ("read_file", {"path": "c.txt"})],
            [("read_file", {"path": "d.txt"})],
        ])
        agent = self._build_agent(model, bus)
        asyncio.run(agent.think_and_act(Message.new(
            from_role="OWNER", to_role="CFO", kind=MessageKind.REQUEST,
            body={"text": "quote", "task_id": "t1"}, task_id="t1",
            company_id="c1",
        )))
        self.assertTrue(agent._turn_stopped)
        self.assertEqual(
            model.calls, 1,
            f"model was called {model.calls} times; a stopped turn must "
            f"not ask the model again",
        )


if __name__ == "__main__":
    unittest.main()
