"""v2.2.156: a cut-off answer that carries a usable call is not thrown away.

Found LIVE on the deployed v2.2.155 build, by the measurement that
v2.2.155 made possible.

Task 9707f4b6 -- the Tico Coffee brew calculator. The COO's planning
response ran into the provider's 16,000-token output cap and came back
TRUNCATED. It carried a COMPLETE ``submit_plan`` call: the v2.2.155
chain keeps a cut-off answer exactly when it carries a usable action,
and this one was kept -- it is the AGENT's truncation branch that
fired, not the chain.

Then the agent threw that call away. The truncation branch ended the
model iteration with ``continue``, BEFORE the block that executes tool
calls, so the plan never landed. The turn went looking for files it had
never been given (read_file "README.md" -> file not found, "jobs/" ->
is a directory, twice), hit the four-consecutive-errors guard, and the
job died in "coo_assigned" with no pieces at all.

The rule: **a cut-off answer that carries a usable call is EXECUTED
FIRST, and the "you were cut off" continuation is sent AFTER the tool
result.** The message order stays the one the provider's contract
requires: assistant(tool_calls) -> tool(result) -> user(continuation).

The old case must keep working: a cut-off answer that carries NO usable
call (the model burned the budget THINKING and never got to the call)
still belongs to the agent, still gets the continuation, and is still
capped (v2.2.52).

The fault is injected at the TRANSPORT, like ``test_provider_faults``:
the real SDK, the real model client, the real HTTP stack.
"""
import asyncio
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel.agent import MAX_TURN_TRUNCATIONS  # noqa: E402
from agentkernel.bus import MessageBus  # noqa: E402
from agentkernel.message import Message, MessageKind  # noqa: E402
from agentkernel.model_client import RealModelClient  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_provider_faults import (  # noqa: E402
    _Faults,
    _provider_faults,
)

_FAULT_ENV = (
    "MINIMAX_API_KEY",
    "MINIMAX_BASE_URL",
    "AGENT_CORP_DATA",
    "AGENT_CALL_TIMEOUT",
    "AGENT_CALL_RETRIES",
    "AGENT_TURN_MODEL_BUDGET",
    "AGENT_MAX_IT_WRITER",
    "AGENT_MAX_ITERATIONS",
)

#: The file the cut-off answer asks the worker to read. Its content is
#: the marker the test looks for in the tool result -- proof that the
#: call RAN and that the model was shown what it asked for.
_NOTES = "the brew calculator needs a ratio slider"


def _completion(text: str = "", finish_reason: str = "stop",
                tool_calls: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """A well-formed OpenAI/MiniMax chat completion."""
    message: dict[str, Any] = {"role": "assistant", "content": text}
    if tool_calls:
        message["tool_calls"] = tool_calls
    return {
        "id": "chatcmpl-v2156",
        "object": "chat.completion",
        "created": 0,
        "model": "MiniMax-M3",
        "choices": [{
            "index": 0,
            "message": message,
            "finish_reason": finish_reason,
        }],
        "usage": {"prompt_tokens": 11, "completion_tokens": 16000,
                  "total_tokens": 16011},
    }


def _tool_call(name: str, arguments: dict[str, Any],
               call_id: str = "call_1") -> dict[str, Any]:
    """One tool call, in the provider's wire shape."""
    return {
        "id": call_id,
        "type": "function",
        "function": {"name": name, "arguments": json.dumps(arguments)},
    }


class _FakeBus(MessageBus):
    def __init__(self, path):
        super().__init__(path)
        self.published: list[Message] = []

    async def publish(self, msg: Message) -> None:
        self.published.append(msg)


class _V2156TestBase(unittest.TestCase):
    """An agent wired to the REAL model client, over a scripted provider."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._data = Path(self._tmp.name) / "data"
        self._saved = {k: os.environ.get(k) for k in _FAULT_ENV}
        os.environ["MINIMAX_API_KEY"] = "sk-test-v2156"
        # .invalid never resolves (RFC 2606): if the transport patch ever
        # failed, the request would fail fast instead of reaching a real
        # provider.
        os.environ["MINIMAX_BASE_URL"] = "https://provider.invalid/v1"
        os.environ["AGENT_CORP_DATA"] = str(self._data)
        os.environ.pop("AGENT_MAX_IT_WRITER", None)
        os.environ.pop("AGENT_MAX_ITERATIONS", None)
        # The company folder the worker reads from.
        workspace = self._data / "companies" / "c1" / "workspace"
        workspace.mkdir(parents=True, exist_ok=True)
        (workspace / "notes.md").write_text(_NOTES, encoding="utf-8")
        self.bus = _FakeBus(self._data / "messages.jsonl")

    def tearDown(self) -> None:
        for k, v in self._saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        try:
            self.bus.close()
        except Exception:  # noqa: BLE001
            pass
        self._tmp.cleanup()

    # -- helpers -----------------------------------------------------

    def _agent(self) -> Any:
        from agentkernel.agent import Agent, AgentConfig
        from agentkernel.meter import Meter
        cfg = AgentConfig(
            role="Writer",
            company_id="c1",
            system_prompt="test",
            inbox=asyncio.Queue(),
            model_chain=[],
            thinking_mode_override="off",
            max_tool_calls_per_turn=8,
            max_iterations=8,
            preferred_model="MiniMax-M3",
        )
        return Agent(
            config=cfg,
            bus=self.bus,
            tasks=None,
            meter=Meter(self._data / "meter.json"),
            model_client=RealModelClient(),
        )

    def _event(self) -> Message:
        return Message.new(
            from_role="OWNER",
            to_role="Writer",
            kind=MessageKind.REQUEST,
            body={"text": "read the notes and tell me what you found",
                  "task_id": "t1"},
            task_id="t1",
            company_id="c1",
        )

    @staticmethod
    def _roles(agent: Any) -> list[str]:
        return [str(m.get("role") or "") for m in agent.history]

    def _index_of(self, agent: Any, role: str, needle: str) -> int:
        """Where the first history entry of ``role`` carrying ``needle`` is."""
        for i, m in enumerate(agent.history):
            if str(m.get("role") or "") != role:
                continue
            if needle in str(m.get("content") or ""):
                return i
        return -1

    def _tool_messages(self, agent: Any) -> list[dict[str, Any]]:
        return [m for m in agent.history if str(m.get("role") or "") == "tool"]


class TestACutOffCallIsExecuted(_V2156TestBase):
    """THE live defect: the call inside a cut-off answer must run."""

    def _cut_off_with_a_call(self) -> _Faults:
        """The provider cuts the answer off, but the call arrived whole.

        This is the live shape: the model reached the tool call, the
        call's arguments arrived complete, and the provider stopped the
        answer right after -- so the kernel has a real action to take.
        """
        return _Faults([
            ("status", 200, _completion(
                "I will read the notes first.",
                finish_reason="length",
                tool_calls=[_tool_call("read_file", {"path": "notes.md"})],
            )),
            ("status", 200, _completion("the notes say the ratio needs a slider")),
        ])

    def test_the_call_inside_a_cut_off_answer_is_executed(self) -> None:
        """The plan (the call) must not be thrown away with the answer."""
        faults = self._cut_off_with_a_call()
        with _provider_faults(faults):
            agent = self._agent()
            asyncio.run(agent.think_and_act(self._event()))

        tool_messages = self._tool_messages(agent)
        self.assertTrue(
            tool_messages,
            "the call carried by the cut-off answer was never executed: "
            f"the history holds {[self._roles(agent)]}",
        )
        self.assertIn(
            _NOTES, str(tool_messages[0].get("content") or ""),
            "the call ran, but the worker was not shown what it read",
        )

    def test_the_continuation_comes_after_the_tool_result(self) -> None:
        """The provider's contract: a tool result answers a tool call.

        assistant(tool_calls) -> tool(result) -> user(continuation).

        Sending the continuation BEFORE the tool result would leave an
        assistant message with a tool call and no answer for it, and the
        provider rejects that shape.
        """
        faults = self._cut_off_with_a_call()
        with _provider_faults(faults):
            agent = self._agent()
            asyncio.run(agent.think_and_act(self._event()))

        assistant_at = -1
        for i, m in enumerate(agent.history):
            if str(m.get("role") or "") == "assistant" and m.get("tool_calls"):
                assistant_at = i
                break
        tool_at = self._index_of(agent, "tool", _NOTES)
        cut_off_at = self._index_of(agent, "user", "CUT OFF")

        self.assertNotEqual(assistant_at, -1,
                            "the cut-off answer is not in the history")
        self.assertNotEqual(tool_at, -1,
                            "the tool result is not in the history")
        self.assertNotEqual(cut_off_at, -1,
                            "the worker was never told it was cut off")
        self.assertLess(
            assistant_at, tool_at,
            "the tool result must answer the assistant's call",
        )
        self.assertLess(
            tool_at, cut_off_at,
            "the continuation must come AFTER the tool result, not before it",
        )

    def test_the_rescue_is_counted(self) -> None:
        """The kernel must be able to show that this rescue happened."""
        faults = self._cut_off_with_a_call()
        with _provider_faults(faults):
            agent = self._agent()
            asyncio.run(agent.think_and_act(self._event()))

        self.assertEqual(
            self.bus.crutch_counters.get("cut_off_action_executed"), 1,
            "the call carried by the cut-off answer was not counted",
        )
        self.assertEqual(
            self.bus.crutch_counters.get("model_response_truncated"), 1,
            "the cut-off answer was not counted as a cut-off",
        )


class TestACutOffWithoutACallStillBelongsToTheAgent(_V2156TestBase):
    """The old case must keep working (v2.2.52)."""

    def _cut_off_without_a_call(self) -> _Faults:
        """The model burned the budget THINKING and never got to a call.

        Nothing happened, so the answer belongs to the agent: the worker
        is told it was cut off and picks up where it stopped. The turn is
        capped, so a model that is cut off every time does not loop.
        """
        return _Faults([
            ("status", 200, _completion(
                "I will plan this into seven subtasks", finish_reason="length")),
        ])

    def test_the_worker_is_told_it_was_cut_off(self) -> None:
        faults = self._cut_off_without_a_call()
        with _provider_faults(faults):
            agent = self._agent()
            asyncio.run(agent.think_and_act(self._event()))

        self.assertGreaterEqual(
            self._index_of(agent, "user", "CUT OFF"), 0,
            "the worker was never told its answer had been cut off",
        )
        self.assertEqual(
            self._tool_messages(agent), [],
            "nothing happened, so no tool may have run",
        )
        self.assertFalse(
            self.bus.crutch_counters.get("cut_off_action_executed"),
            "there was no usable call, so nothing may be counted as a rescue",
        )

    def test_the_continuation_is_still_capped(self) -> None:
        faults = self._cut_off_without_a_call()
        with _provider_faults(faults):
            agent = self._agent()
            asyncio.run(agent.think_and_act(self._event()))

        self.assertEqual(
            len(faults.calls), MAX_TURN_TRUNCATIONS + 1,
            "the turn did not stop after the truncation cap",
        )
        self.assertTrue(agent._turn_stopped)
        self.assertIn("cut off", (agent._turn_stop_reason or "").lower())
        self.assertEqual(
            self.bus.crutch_counters.get("model_response_truncated"),
            MAX_TURN_TRUNCATIONS + 1,
            "a cut-off response is a model behaviour and must be counted",
        )


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
