"""Regression tests: a response the provider CUT OFF is not a finished turn (v2.2.52).

Live symptom: the BlueWave API client (d1772d56) was 23 KB of good
document and then stopped mid-table in "## Configuration". The worker
wrote the file, handed it over, and the job sat in qc_review for two
and a half hours before anyone noticed.

The provider says when it cuts a response off -- ``finish_reason`` is
"length" on OpenAI and MiniMax, "max_tokens" on Anthropic -- and the
turn loop used to ignore it entirely. So a truncated response was
indistinguishable from a finished one: the worker believed it had
finished, wrote a partial file, and told the QC to review it.

The kernel now says so, and asks the worker to continue.
"""
import asyncio
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel import agent as agent_mod  # noqa: E402
from agentkernel.bus import MessageBus  # noqa: E402
from agentkernel.message import Message, MessageKind  # noqa: E402
from agentkernel.model_client import ModelResponse, ToolCall  # noqa: E402

# The cap is part of the fix, so on the old code it is absent. The
# tests below then fail BEHAVIOURALLY -- the turn ends on a truncated
# response -- instead of erroring on an import.
MAX_TURN_TRUNCATIONS = getattr(agent_mod, "MAX_TURN_TRUNCATIONS", 3)
_is_truncated = getattr(agent_mod, "_is_truncated", None)


class _FakeModel:
    """A model client whose responses can be marked as truncated."""

    def __init__(self, finish_reasons: list[str]):
        self._finish_reasons = list(finish_reasons)
        self.calls = 0

    async def call(self, **kwargs):
        self.calls += 1
        idx = min(self.calls - 1, len(self._finish_reasons) - 1)
        return ModelResponse(
            text="Here is the first half of the document.",
            finish_reason=self._finish_reasons[idx],
        )


class _FakeBus(MessageBus):
    def __init__(self, path):
        super().__init__(path)
        self.published: list[Message] = []

    async def publish(self, msg: Message) -> None:
        self.published.append(msg)


class TestTheTruncationReasons(unittest.TestCase):
    def test_the_provider_reasons_are_recognised(self) -> None:
        self.assertIsNotNone(
            _is_truncated,
            "the kernel has no way to tell a truncated response from a "
            "finished one",
        )
        for reason in ("length", "max_tokens", "max_output_tokens",
                       "LENGTH", " length "):
            self.assertTrue(_is_truncated(reason), reason)

    def test_a_finished_response_is_not_truncated(self) -> None:
        for reason in ("stop", "tool_calls", "end_turn", "", "error"):
            self.assertFalse(_is_truncated(reason), reason)


class TestATruncatedResponseIsNotAFinishedTurn(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.bus = _FakeBus(Path(self.tmp.name) / "messages.jsonl")
        self.model = None

    def tearDown(self) -> None:
        try:
            self.bus.close()
        except Exception:  # noqa: BLE001
            pass
        self.tmp.cleanup()

    def _agent(self, model):
        from agentkernel.agent import Agent, AgentConfig
        from agentkernel.meter import Meter
        cfg = AgentConfig(
            role="Writer", company_id="c1", system_prompt="test",
            inbox=asyncio.Queue(), model_chain=[], thinking_mode_override="off",
            max_tool_calls_per_turn=8,
        )
        meter = Meter(Path(self.tmp.name) / "meter.json")
        return Agent(config=cfg, bus=self.bus, tasks=None, meter=meter,
                     model_client=model)

    def _event(self) -> Message:
        return Message.new(
            from_role="OWNER", to_role="Writer", kind=MessageKind.REQUEST,
            body={"text": "write the press kit", "task_id": "t1"},
            task_id="t1", company_id="c1",
        )

    def test_a_truncated_response_does_not_end_the_turn(self) -> None:
        """The worker is asked to continue, not left to believe it is done."""
        model = _FakeModel(["length", "length", "stop"])
        agent = self._agent(model)
        asyncio.run(agent.think_and_act(self._event()))
        self.assertGreater(
            model.calls, 1,
            "the turn ended on a truncated response: the worker believes "
            "it finished a document that was cut off",
        )

    def test_the_worker_is_told_it_was_cut_off(self) -> None:
        model = _FakeModel(["length", "stop"])
        agent = self._agent(model)
        asyncio.run(agent.think_and_act(self._event()))
        said = [str(m.get("content") or "") for m in agent.history
                if m.get("role") == "user"]
        self.assertTrue(
            any("CUT OFF" in s for s in said),
            "the worker was never told its output was cut off",
        )

    def test_the_truncation_is_counted(self) -> None:
        model = _FakeModel(["length", "stop"])
        agent = self._agent(model)
        asyncio.run(agent.think_and_act(self._event()))
        self.assertGreaterEqual(
            self.bus.crutch_counters.get("model_response_truncated", 0), 1,
            "a truncated response is a model behaviour and must be counted",
        )

    def test_a_model_that_keeps_getting_cut_off_ends_the_turn(self) -> None:
        """A turn that loops forever is worse than a turn that ends with
        a reason."""
        model = _FakeModel(["length"] * 40)
        agent = self._agent(model)
        asyncio.run(agent.think_and_act(self._event()))
        self.assertLessEqual(
            model.calls, MAX_TURN_TRUNCATIONS + 2,
            f"the model was called {model.calls} times; the truncation cap "
            f"did not fire",
        )
        self.assertTrue(agent._turn_stopped)
        self.assertIn("cut off", (agent._turn_stop_reason or "").lower())

    def test_a_finished_response_still_ends_the_turn(self) -> None:
        """The guard must not change a normal turn."""
        model = _FakeModel(["stop"] * 5)
        agent = self._agent(model)
        asyncio.run(agent.think_and_act(self._event()))
        self.assertEqual(model.calls, 1)
        self.assertEqual(
            self.bus.crutch_counters.get("model_response_truncated", 0), 0,
        )

    def test_the_old_loop_ignored_the_finish_reason(self) -> None:
        """The old behaviour, kept as the proof that this was the bug.

        The old loop ended the turn on the FIRST response, whatever the
        provider said about it -- so a truncated response was
        indistinguishable from a finished one.
        """
        model = _FakeModel(["length", "stop"])
        agent = self._agent(model)
        asyncio.run(agent.think_and_act(self._event()))
        if _is_truncated is not None:
            self.assertTrue(_is_truncated("length"))
        self.assertGreater(
            model.calls, 1,
            "the turn ended on the truncated response: the old loop "
            "stopped after the first one",
        )
        self.assertGreaterEqual(getattr(agent, "_truncations", 0), 1)


if __name__ == "__main__":
    unittest.main()
