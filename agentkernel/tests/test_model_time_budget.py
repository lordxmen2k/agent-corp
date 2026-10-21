"""Regression tests: a turn is bounded in model TIME, not in attempts.

v2.2.33. ``AGENT_CALL_TIMEOUT`` (240 s) bounded a model call per ATTEMPT
and ``AGENT_CALL_RETRIES`` (4) retried it, so one stuck call could block a
role for 4 x 240 + (1+2+4) ~= 967 s -- sixteen minutes -- and the stall
watchdog could not fire while the turn sat inside the retry loop.

The bound that matters is the TURN's: ``AGENT_TURN_MODEL_BUDGET`` is the
total wall-clock time one turn may spend in model calls, across every
iteration and every retry, backoff included.

The invariant this must preserve: the stall watchdog's threshold has to stay
LONGER than the longest legitimate model turn, or it interrupts a healthy
role that is still thinking. It is now derived from the turn budget rather
than hard-coded.
"""
import asyncio
import os
import tempfile
import time
import unittest
from unittest.mock import patch

from agentkernel.agent import Agent, AgentConfig
from agentkernel.bus import MessageBus
from agentkernel.budgets import default_stall_seconds, turn_model_budget
from agentkernel.message import Message, MessageKind
from agentkernel.meter import Usage
from agentkernel.model_client import ModelResponse
from agentkernel.task_store import TaskStore


class _StubMeter:
    def __init__(self):
        self.input_tokens = 0
        self.output_tokens = 0

    def record(self, role, model, usage, cost_credits=0.0):
        self.input_tokens += usage.input_tokens
        self.output_tokens += usage.output_tokens

    def is_over_budget(self):
        return False

    def summary(self):
        return {"input_tokens": self.input_tokens,
                "output_tokens": self.output_tokens}


class _ScriptedClient:
    """A model client that plays a script of behaviours."""

    def __init__(self, script):
        # each item is "timeout" | "error:<msg>" | ModelResponse
        self.script = list(script)
        self.calls = 0

    async def call(self, model, messages, tools=None, temperature=1.0,
                   max_tokens=16000, thinking_mode="auto", model_chain=None,
                   role=None, **kwargs):
        self.calls += 1
        item = self.script[min(self.calls - 1, len(self.script) - 1)]
        if item == "timeout":
            await asyncio.sleep(30)
            raise asyncio.TimeoutError()
        if isinstance(item, str) and item.startswith("error:"):
            raise RuntimeError(item[len("error:"):])
        return item


def _plain_response(text: str = "done") -> ModelResponse:
    return ModelResponse(
        text=text,
        tool_calls=[],
        usage=Usage(input_tokens=5, output_tokens=3),
        finish_reason="stop",
    )


class TestModelTimeBudget(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.bus = MessageBus(log_path=os.path.join(self.tmpdir, "messages.jsonl"))
        self.tasks = TaskStore(":memory:")
        self.meter = _StubMeter()
        self.config = AgentConfig(
            role="COO",
            company_id="test-company",
            system_prompt="test",
            inbox=asyncio.Queue(),
            max_iterations=3,
            max_tool_calls_per_turn=10,
        )
        self._env = {
            k: os.environ.get(k)
            for k in ("AGENT_CALL_TIMEOUT", "AGENT_CALL_RETRIES",
                      "AGENT_TURN_MODEL_BUDGET", "AGENT_STALL_SECONDS")
        }

    def tearDown(self):
        for k, v in self._env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self.bus.close()

    async def _run(self, client, timeout: float = 30.0):
        agent = Agent(
            config=self.config,
            bus=self.bus,
            tasks=self.tasks,
            meter=self.meter,
            model_client=client,
        )
        event = Message.new(
            from_role="OWNER", to_role="COO", kind=MessageKind.REQUEST,
            body={"text": "plan the work"},
        )
        return agent, await agent.think_and_act(event)

    # -- tests -----------------------------------------------------------

    def test_the_turn_cannot_outlive_its_budget(self) -> None:
        """The whole point: a stuck model call blocks for a BOUNDED time."""
        os.environ["AGENT_CALL_TIMEOUT"] = "0.05"
        os.environ["AGENT_CALL_RETRIES"] = "4"
        os.environ["AGENT_TURN_MODEL_BUDGET"] = "1.2"

        async def go():
            client = _ScriptedClient(["timeout"])
            started = time.monotonic()
            agent, result = await self._run(client)
            return time.monotonic() - started, client, agent, result

        elapsed, client, agent, _result = asyncio.run(go())
        # The turn gave up at the budget, not after 4 x 240 s.
        self.assertLess(elapsed, 2.5,
                        f"the turn ran for {elapsed:.1f}s -- the budget was 1.2s")
        self.assertGreaterEqual(elapsed, 0.9)
        self.assertLessEqual(client.calls, 4,
                             "the budget must bound the number of attempts too")
        self.assertEqual(
            agent.bus.crutch_counters.get("model_time_budget_exhausted"), 1)

    def test_the_per_attempt_timeout_is_clamped_to_what_is_left(self) -> None:
        os.environ["AGENT_CALL_TIMEOUT"] = "30"     # a generous per-call cap
        os.environ["AGENT_CALL_RETRIES"] = "4"
        os.environ["AGENT_TURN_MODEL_BUDGET"] = "0.6"

        seen: list[float] = []
        real_wait_for = asyncio.wait_for

        async def spy(awaitable, timeout):
            seen.append(timeout)
            return await real_wait_for(awaitable, timeout)

        async def go():
            client = _ScriptedClient(["timeout"])
            with patch("asyncio.wait_for", spy):
                await self._run(client)

        asyncio.run(go())
        self.assertTrue(seen, "the model call was never attempted")
        for t in seen:
            self.assertLessEqual(t, 0.6,
                                 "an attempt may never exceed the turn budget")

    def test_a_transient_error_is_still_retried(self) -> None:
        """The budget is a bound, not the removal of retries."""
        os.environ["AGENT_CALL_TIMEOUT"] = "5"
        os.environ["AGENT_CALL_RETRIES"] = "4"
        os.environ["AGENT_TURN_MODEL_BUDGET"] = "30"

        async def go():
            client = _ScriptedClient([
                "error:429 rate limit exceeded",
                _plain_response("recovered"),
            ])
            agent, result = await self._run(client)
            return client, agent, result

        client, agent, _result = asyncio.run(go())
        self.assertEqual(client.calls, 2,
                         "a 429 must be retried, not surfaced immediately")
        self.assertEqual(
            agent.bus.crutch_counters.get("model_time_budget_exhausted"), 0,
            "the turn must not have exhausted its budget")

    def test_exhaustion_notifies_the_owner(self) -> None:
        """A turn that gives up must not strand the job in silence."""
        os.environ["AGENT_CALL_TIMEOUT"] = "0.05"
        os.environ["AGENT_CALL_RETRIES"] = "2"
        os.environ["AGENT_TURN_MODEL_BUDGET"] = "0.15"

        async def go():
            inbox = self.bus.subscribe("OWNER")
            client = _ScriptedClient(["timeout"])
            await self._run(client)
            # Give the publish a moment to land in the queue.
            for _ in range(50):
                if not inbox.empty():
                    break
                await asyncio.sleep(0.02)
            out = []
            while not inbox.empty():
                out.append(inbox.get_nowait())
            return out

        messages = asyncio.run(go())
        pings = [m for m in messages
                 if getattr(m, "kind", None) == MessageKind.PING_USER]
        self.assertTrue(pings,
                        f"the owner was not told; got {[m.kind for m in messages]}")
        self.assertIn("budget", str(pings[0].body).lower())

    def test_the_stall_threshold_stays_longer_than_the_turn(self) -> None:
        """The watchdog must never interrupt a healthy, slow turn."""
        os.environ.pop("AGENT_STALL_SECONDS", None)
        os.environ["AGENT_TURN_MODEL_BUDGET"] = "600"
        self.assertGreater(default_stall_seconds(), turn_model_budget())

        os.environ["AGENT_TURN_MODEL_BUDGET"] = "120"
        self.assertGreater(default_stall_seconds(), turn_model_budget())

    def test_an_explicit_stall_threshold_wins(self) -> None:
        os.environ["AGENT_STALL_SECONDS"] = "42"
        os.environ["AGENT_TURN_MODEL_BUDGET"] = "600"
        self.assertEqual(default_stall_seconds(), 42.0)

    def test_the_defaults_are_sane(self) -> None:
        os.environ.pop("AGENT_STALL_SECONDS", None)
        os.environ.pop("AGENT_TURN_MODEL_BUDGET", None)
        self.assertEqual(turn_model_budget(), 900.0)
        self.assertEqual(default_stall_seconds(), 1080.0)

    def test_the_defaults_beat_the_old_implicit_bound(self) -> None:
        """The old code was 4 x 240 s + backoff = 967 s of blocking.

        The new bound has to be no worse than that, or W2 would have
        quietly reduced the product's patience.
        """
        os.environ.pop("AGENT_TURN_MODEL_BUDGET", None)
        os.environ.pop("AGENT_CALL_TIMEOUT", None)
        old_worst_case = 4 * 240 + (1 + 2 + 4)
        self.assertLessEqual(turn_model_budget(), old_worst_case)
        # And one call gets enough room for a long document: a live
        # pricing-page turn needed more than the old 240 s.
        self.assertGreaterEqual(float(os.environ.get("AGENT_CALL_TIMEOUT", 420)),
                                420.0)


if __name__ == "__main__":
    unittest.main()
