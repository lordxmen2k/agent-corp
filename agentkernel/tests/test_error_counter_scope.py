"""v2.2.27: the consecutive-error counter is per TURN.

The counter was only ever cleared when a tool call SUCCEEDED, so an
agent that ended a previous turn on a bad streak stayed poisoned
forever: the next event's first tool call pushed the count to 4, the
guard broke the turn immediately, and the event was consumed and
dropped without the work being done.

Live symptom: the Designer received the Tico logo REVISION dispatch at
02:45:19 and the log read

    v3 stuck-on-errors: Designer got 4 consecutive error results.
    Breaking the loop so the next wakeup can drive a different action.

one second later. The revision subtask was left "running" forever and
the job could neither finish nor fail.

The counter measures "the model is not reading the errors", which is a
statement about THIS turn. A new event is a new turn.
"""
import asyncio
import json
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel.agent import Agent, AgentConfig  # noqa: E402
from agentkernel.message import Message, MessageKind  # noqa: E402
from agentkernel.meter import Meter  # noqa: E402
from agentkernel.model_client import ModelResponse, ToolCall  # noqa: E402


class _FakeBus:
    def __init__(self, path: Path) -> None:
        self.log_path = path
        self.published: list[Message] = []
        self.crutch_counters: dict[str, int] = {}

    async def publish(self, msg: Message) -> None:
        self.published.append(msg)

    def get_wakeup_queue(self, role: str):
        import asyncio as _a
        return _a.Queue()

    def subscribe(self, role: str):
        import asyncio as _a
        return _a.Queue()

    def mark_planning_active(self, task_id: str) -> None:
        pass

    def clear_planning_active(self, task_id: str) -> None:
        pass

    def is_plan_locked(self, task_id: str) -> bool:
        return False

    def is_planning_active(self, task_id: str) -> bool:
        return False

    def get_ceo_phase(self, task_id: str) -> str:
        return "free"

    def set_ceo_phase(self, task_id: str, phase: str) -> None:
        pass

    def replay(self, limit: int = 50, task_id: str | None = None) -> list:
        return []

    def has_open_barrier(self, task_id: str) -> bool:
        return False

    def is_task_in_flight(self, task_id: str) -> bool:
        return False


class _FakeModel:
    """Returns a scripted sequence of tool-call batches."""

    def __init__(self, batches):
        self.batches = list(batches)
        self.calls = 0

    async def call(self, **kwargs) -> ModelResponse:
        if self.calls < len(self.batches):
            batch = self.batches[self.calls]
        else:
            batch = []
        self.calls += 1
        return ModelResponse(
            text="",
            tool_calls=[ToolCall(name=n, arguments=a) for n, a in batch],
        )


def _agent(model, bus, role="Designer", max_tool_calls=6):
    cfg = AgentConfig(
        role=role,
        company_id="c1",
        system_prompt="test",
        inbox=asyncio.Queue(),
        model_chain=[],
        thinking_mode_override="off",
        max_tool_calls_per_turn=max_tool_calls,
    )
    meter = Meter(Path(f"/tmp/agent-corp-test-err-{int(time.time()*1000)}.json"))
    return Agent(config=cfg, bus=bus, tasks=None, meter=meter,
                 model_client=model)


def _event(task_id="t1") -> Message:
    return Message.new(
        from_role="HARNESS",
        to_role="Designer",
        kind=MessageKind.REQUEST,
        body={"text": "write the brief", "subtask_id": "s1",
              "task_id": task_id},
        task_id=task_id,
        company_id="c1",
    )


class TestErrorCounterIsPerTurn(unittest.TestCase):
    def test_a_new_turn_starts_with_an_empty_error_counter(self) -> None:
        bus = _FakeBus(Path(f"/tmp/agent-corp-test-err-{int(time.time()*1000)}.jsonl"))
        # A bad streak left over from a PREVIOUS turn.
        model = _FakeModel([[("read_file", {"path": "a.txt"})]])
        agent = _agent(model, bus)
        agent._consecutive_errors = [True, True, True]

        asyncio.run(agent.think_and_act(_event()))
        # The stale streak is gone. Only THIS turn's own errors remain
        # (one read_file on a missing file), not 4.
        self.assertLessEqual(
            len(agent._consecutive_errors), 1,
            "a new turn must not inherit the previous turn's error streak",
        )

    def test_a_poisoned_agent_can_still_work_on_the_next_event(self) -> None:
        """The bug: the FIRST tool call of the next turn broke the loop."""
        bus = _FakeBus(Path(f"/tmp/agent-corp-test-err2-{int(time.time()*1000)}.jsonl"))
        model = _FakeModel([[("read_file", {"path": "a.txt"})]])
        agent = _agent(model, bus)
        agent._consecutive_errors = [True, True, True, True]

        asyncio.run(agent.think_and_act(_event()))
        # The turn must not have been broken by the stale streak: the
        # model was called and the turn ended normally.
        self.assertGreaterEqual(model.calls, 1)
        self.assertFalse(agent._turn_stopped,
                         "a stale error streak must not stop the new turn")

    def test_four_errors_in_one_turn_still_break_it(self) -> None:
        """The guard must still work inside a turn."""
        bus = _FakeBus(Path(f"/tmp/agent-corp-test-err3-{int(time.time()*1000)}.jsonl"))
        model = _FakeModel([
            [("read_file", {"path": "a.txt"})],
            [("read_file", {"path": "b.txt"})],
            [("read_file", {"path": "c.txt"})],
            [("read_file", {"path": "d.txt"})],
            [("read_file", {"path": "e.txt"})],
        ])
        agent = _agent(model, bus)
        asyncio.run(agent.think_and_act(_event()))
        # read_file on a missing file returns an error result, so the
        # counter fills up and the loop breaks.
        self.assertLessEqual(model.calls, 5)


if __name__ == "__main__":
    unittest.main()
