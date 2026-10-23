"""The read-loop guidance is CAPPED: a correction the model ignores is a loop.

v3.9. THE LIVE DEFECT: the Tico Coffee landing page (task
``fd52ea79``), the revision piece ``bb885f64``.

The kernel hands a revising worker the previous draft INLINE. Reading
that file again is provably pointless -- the content is already in the
model's context -- so the repeat guard tells the model to stop and lets
the turn go on. That was right ONCE.

The live trace: 18 model iterations, 15 identical
``read_file(styles.css)`` calls, 6 ``run_python`` calls, ~10 minutes,
ending at "turn ended after stop reason: tool cap hit (30)". The guard
fired SIX times and each time only said "do NOT call read_file again",
so the turn ran to the tool cap with the change made on disk and never
handed over.

A correction the model IGNORES is not information any more -- it is a
loop. So the guidance is given AT MOST TWICE in one turn, and the
THIRD time the guard fires on the inline path the turn ENDS, with a
reason.

The turn that ends this way is NOT a model failure: it adds nothing to
the error counter and it does not trip the consecutive-error wire --
the same rule the other turn-stop reasons follow.
"""
from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel.agent import Agent, AgentConfig  # noqa: E402
from agentkernel.message import Message, MessageKind  # noqa: E402
from agentkernel.meter import Meter  # noqa: E402
from test_loop_guards import _FakeBus, _FakeModel  # reuse the fakes


GUIDANCE = "Do NOT call read_file again"


class TestTheInlineReadLoopIsCapped(unittest.TestCase):
    """The guard must stop, not keep talking."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self._old_env = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)
        # The force-progress takeover is a DIFFERENT mechanism, with its
        # own tests. It fires after six model iterations, and the capped
        # turn reaches that count, so it is pushed out of the way here to
        # keep this file about the repeat guard alone.
        self._old_force = os.environ.get("AGENT_FORCE_PROGRESS_AT")
        os.environ["AGENT_FORCE_PROGRESS_AT"] = "1000"
        self.draft = "jobs/t1/tico-logo.md"
        # The draft is a REAL file: a read that SUCCEEDS produces no
        # error result, so the consecutive-error tripwire cannot end the
        # turn before the repeat guard does. What ends the turn here
        # must be the cap.
        draft_file = (self.root / "companies" / "c1" / "workspace" / self.draft)
        draft_file.parent.mkdir(parents=True, exist_ok=True)
        draft_file.write_text("the draft the model already has",
                              encoding="utf-8")
        self.bus = _FakeBus(self.root / "messages.jsonl")
        self.model = _FakeModel([[("read_file", {"path": self.draft})]] * 40)

    def tearDown(self) -> None:
        try:
            self.bus.close()
        except Exception:  # noqa: BLE001
            pass
        if self._old_env is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old_env
        if self._old_force is None:
            os.environ.pop("AGENT_FORCE_PROGRESS_AT", None)
        else:
            os.environ["AGENT_FORCE_PROGRESS_AT"] = self._old_force
        self.tmp.cleanup()

    def _agent(self) -> Agent:
        cfg = AgentConfig(
            role="Designer", company_id="c1", system_prompt="test",
            inbox=asyncio.Queue(), model_chain=[],
            thinking_mode_override="off",
            max_tool_calls_per_turn=30,
            max_iterations=40,
        )
        meter = Meter(self.root / "meter.json")
        return Agent(config=cfg, bus=self.bus, tasks=None, meter=meter,
                     model_client=self.model)

    def _event(self) -> Message:
        return Message.new(
            from_role="HARNESS", to_role="Designer",
            kind=MessageKind.REQUEST,
            body={"text": "revise the brief", "task_id": "t1",
                  "previous_draft": "the draft text",
                  "previous_draft_path": self.draft},
            task_id="t1", company_id="c1",
        )

    def _run(self) -> Agent:
        agent = self._agent()
        asyncio.run(agent.think_and_act(self._event()))
        return agent

    def _guidance_count(self, agent: Agent) -> int:
        return sum(1 for h in agent.history
                   if str(h.get("content") or "").startswith(GUIDANCE))

    # -- the cap --------------------------------------------------------
    def test_the_turn_ends_after_the_cap(self) -> None:
        """The turn must END, not run on to the tool cap.

        Without the cap this ran 18 iterations and ~10 minutes, and the
        deliverable was never handed over.
        """
        agent = self._run()
        self.assertTrue(agent._turn_stopped,
                        "the turn must end when the model keeps re-reading "
                        "the inline draft")
        self.assertLessEqual(
            self.model.calls, 12,
            f"the model was called {self.model.calls} times; the inline "
            f"read loop was not capped",
        )

    def test_the_reason_says_the_repeat_guard(self) -> None:
        """A turn that ends has to say WHY, where a human can read it."""
        agent = self._run()
        reason = str(agent._turn_stop_reason or "")
        self.assertIn("repeat guard", reason,
                      f"the turn must say the repeat guard ended it: {reason}")

    def test_the_guidance_is_given_at_most_twice(self) -> None:
        """Two corrections. The third time, the turn ends."""
        agent = self._run()
        count = self._guidance_count(agent)
        self.assertLessEqual(
            count, 2,
            f"the guidance was given {count} times; it must be capped at 2",
        )
        self.assertEqual(
            2, count,
            "the guidance must still be given -- twice -- before the turn "
            "ends",
        )

    def test_the_ended_turn_is_not_a_model_failure(self) -> None:
        """It is the LOOP that is the failure, not the model's last call.

        The other turn-stop reasons do not touch the error counter
        either: an ended turn must not poison the NEXT turn.
        """
        agent = self._run()
        self.assertEqual(
            [], list(getattr(agent, "_consecutive_errors", []) or []),
            "the capped turn must not count as a model error",
        )
        self.assertNotIn("error", str(agent._turn_stop_reason or "").lower(),
                         "the stop reason must not be an error")

    def test_the_log_says_why_the_turn_ended(self) -> None:
        """The reason must be visible in the log, like the other stops."""
        with self.assertLogs("agentkernel", level="WARNING") as caught:
            self._run()
        text = "\n".join(caught.output)
        self.assertIn("repeat guard", text,
                      f"the log must say why the turn ended: {text}")


class TestAReadThatIsNotTheInlineDraftStillEndsTheTurn(unittest.TestCase):
    """The cap must not soften the rule for a read the worker NEEDS.

    This is what stopped the CFO from calling ``read_file("meter.json")``
    423 times.
    """

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self._old_force = os.environ.get("AGENT_FORCE_PROGRESS_AT")
        os.environ["AGENT_FORCE_PROGRESS_AT"] = "1000"
        self.bus = _FakeBus(self.root / "messages.jsonl")
        self.model = _FakeModel([[("read_file", {"path": "meter.json"})]] * 40)

    def tearDown(self) -> None:
        try:
            self.bus.close()
        except Exception:  # noqa: BLE001
            pass
        if self._old_force is None:
            os.environ.pop("AGENT_FORCE_PROGRESS_AT", None)
        else:
            os.environ["AGENT_FORCE_PROGRESS_AT"] = self._old_force
        self.tmp.cleanup()

    def test_an_ordinary_repeated_read_still_ends_the_turn(self) -> None:
        cfg = AgentConfig(
            role="Designer", company_id="c1", system_prompt="test",
            inbox=asyncio.Queue(), model_chain=[],
            thinking_mode_override="off",
            max_tool_calls_per_turn=30, max_iterations=40,
        )
        agent = Agent(config=cfg, bus=self.bus, tasks=None,
                      meter=Meter(self.root / "meter.json"),
                      model_client=self.model)
        event = Message.new(
            from_role="HARNESS", to_role="Designer",
            kind=MessageKind.REQUEST,
            body={"text": "revise the brief", "task_id": "t1",
                  "previous_draft": "the draft text",
                  "previous_draft_path": "jobs/t1/tico-logo.md"},
            task_id="t1", company_id="c1",
        )
        asyncio.run(agent.think_and_act(event))
        self.assertTrue(agent._turn_stopped,
                        "a read the agent actually needs must still end the "
                        "turn")


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
