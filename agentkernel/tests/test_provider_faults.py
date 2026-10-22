"""Provider fault injection: the kernel's defences, exercised for real.

Every other test in this suite hands the kernel a model client that
BEHAVES -- a fake that returns exactly what the test wants. So the
kernel's defences against a misbehaving provider had never run end to
end:

  * the retry on a transient HTTP error (429/5xx),
  * the cap on that retry (``AGENT_CALL_RETRIES``),
  * the per-call timeout (``AGENT_CALL_TIMEOUT``),
  * the "the provider cut me off" path (``finish_reason == "length"``),
  * what happens when the provider returns something that is not a
    model answer at all.

This file injects the fault at the TRANSPORT -- the lowest HTTP layer
the OpenAI SDK sends through -- so the real SDK, the real model client,
the real agent loop and the real ``finish_reason`` handling all run.
Nothing above the socket is faked: the SDK parses the error, the model
client routes it, the agent retries it.

Two details make the test meaningful:

  * The transport patched is whichever one the installed OpenAI SDK
    sends through: ``httpx2.AsyncHTTPTransport`` (openai >= 3.x) or
    ``httpx.AsyncHTTPTransport`` (openai 1.x/2.x). The SDK builds its
    own client, so the SDK's own parsing, error typing and retry
    logic all still run.
  * The SDK's OWN retry is switched off (``max_retries=0``, the
    documented way to do it). The SDK retries a 500 twice by itself;
    if that stays on it absorbs the fault and the kernel's retry loop
    is never reached -- which is precisely the defence under test.

No network, no API key, no live provider: the base URL points at
``.invalid`` (RFC 2606, never resolvable) and the patched transport
never touches a socket.
"""
import asyncio
import contextlib
import importlib
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel import agent as agent_mod  # noqa: E402
from agentkernel.agent import MAX_TURN_TRUNCATIONS  # noqa: E402
from agentkernel.bus import MessageBus  # noqa: E402
from agentkernel.message import Message, MessageKind  # noqa: E402
from agentkernel.model_client import RealModelClient  # noqa: E402

# Every env var the fault tests touch, so one test cannot leak into
# the next.
_FAULT_ENV = (
    "MINIMAX_API_KEY",
    "MINIMAX_BASE_URL",
    "AGENT_CALL_TIMEOUT",
    "AGENT_CALL_RETRIES",
    "AGENT_TURN_MODEL_BUDGET",
    "AGENT_MAX_IT_WRITER",
    "AGENT_MAX_ITERATIONS",
)


# ---------- the scripted provider ----------

def _status(code: int, body: dict[str, Any] | None = None) -> tuple:
    """A provider answer with an HTTP status code."""
    return ("status", code, body if body is not None else {})


def _raw(content: bytes) -> tuple:
    """A 200 whose body is not what the SDK expects."""
    return ("raw", content)


# The provider accepts the request and then never answers.
_HANG = ("hang",)


def _completion(text: str, finish_reason: str = "stop") -> dict[str, Any]:
    """A well-formed OpenAI/MiniMax chat completion."""
    return {
        "id": "chatcmpl-fault-injection",
        "object": "chat.completion",
        "created": 0,
        "model": "MiniMax-M3",
        "choices": [{
            "index": 0,
            "message": {"role": "assistant", "content": text},
            "finish_reason": finish_reason,
        }],
        "usage": {"prompt_tokens": 11, "completion_tokens": 7,
                  "total_tokens": 18},
    }


class _Faults:
    """The script the fake provider follows.

    The LAST step repeats forever: a provider that is down stays down,
    and a test that expected fewer calls than the script allows fails
    on the call count rather than hanging.
    """

    def __init__(self, steps: list[tuple]) -> None:
        self._steps = list(steps)
        self.calls: list[str] = []

    def next_step(self) -> tuple:
        if not self._steps:
            raise AssertionError("the provider was called with an empty script")
        step = self._steps[0]
        if len(self._steps) > 1:
            self._steps.pop(0)
        return step


def _transport_candidates() -> list[tuple[Any, Any]]:
    """The HTTP transports the OpenAI SDK might be sending through."""
    out: list[tuple[Any, Any]] = []
    for name in ("httpx2", "httpx"):
        try:
            mod = importlib.import_module(name)
        except ImportError:  # pragma: no cover - depends on the env
            continue
        cls = getattr(mod, "AsyncHTTPTransport", None)
        if cls is not None:
            out.append((mod, cls))
    return out


@contextlib.contextmanager
def _patched_transport(faults: _Faults):
    """Make the provider misbehave at the transport."""
    patches = []
    for mod, cls in _transport_candidates():
        async def handler(self, request, _mod=mod):
            faults.calls.append(str(request.url))
            await request.aread()
            step = faults.next_step()
            kind = step[0]
            if kind == "hang":
                # The provider accepts the request and goes quiet. The
                # caller's timeout is the only thing that can end this.
                await asyncio.sleep(3600)
                raise AssertionError("the transport was cancelled, not released")
            if kind == "raw":
                return _mod.Response(200, content=step[1], request=request)
            return _mod.Response(step[1], json=step[2], request=request)
        patches.append(mock.patch.object(cls, "handle_async_request", handler))
    for p in patches:
        p.start()
    try:
        yield
    finally:
        for p in reversed(patches):
            p.stop()


@contextlib.contextmanager
def _no_sdk_retries():
    """Switch the OpenAI SDK's own retry off.

    The SDK retries a 500 twice by itself (``DEFAULT_MAX_RETRIES = 2``).
    Left on, it absorbs the fault and the kernel's retry loop never sees
    it -- so the retry under test would never run.
    """
    import openai
    original = openai.AsyncOpenAI.__init__

    def _init(self, *args, **kwargs):
        kwargs["max_retries"] = 0
        original(self, *args, **kwargs)

    with mock.patch.object(openai.AsyncOpenAI, "__init__", _init):
        yield


@contextlib.contextmanager
def _provider_faults(steps: list[tuple] | _Faults):
    """Run the block with a misbehaving provider underneath."""
    faults = steps if isinstance(steps, _Faults) else _Faults(steps)
    with _no_sdk_retries(), _patched_transport(faults):
        yield faults


async def _no_backoff_sleep(seconds: float, turn_budget: float,
                            spent: float) -> float:
    """The retry backoff, charged to the turn budget but not waited out.

    The real backoff sleeps 1 + 2 + 4 s across a capped retry run.
    Waiting it out for real would cost the suite more than the tests
    are worth; the budget accounting is identical either way.
    """
    return max(0.0, min(float(seconds), max(0.0, turn_budget - spent)))


class _FakeBus(MessageBus):
    def __init__(self, path):
        super().__init__(path)
        self.published: list[Message] = []

    async def publish(self, msg: Message) -> None:
        self.published.append(msg)


class _FaultTestBase(unittest.TestCase):
    """An agent wired to the REAL model client, over a broken provider."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.bus = _FakeBus(Path(self.tmp.name) / "messages.jsonl")
        self._saved_env = {k: os.environ.get(k) for k in _FAULT_ENV}
        os.environ["MINIMAX_API_KEY"] = "test-key-not-real"
        # .invalid never resolves (RFC 2606): if the transport patch
        # ever failed, the request would fail fast instead of reaching
        # a real provider.
        os.environ["MINIMAX_BASE_URL"] = "https://provider.invalid/v1"
        os.environ.pop("AGENT_MAX_IT_WRITER", None)
        os.environ.pop("AGENT_MAX_ITERATIONS", None)
        self._sleep_patch = mock.patch.object(
            agent_mod, "_sleep_against_budget", _no_backoff_sleep)
        self._sleep_patch.start()

    def tearDown(self) -> None:
        self._sleep_patch.stop()
        for k, v in self._saved_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        try:
            self.bus.close()
        except Exception:  # noqa: BLE001
            pass
        self.tmp.cleanup()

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
            meter=Meter(Path(self.tmp.name) / "meter.json"),
            model_client=RealModelClient(),
        )

    def _event(self) -> Message:
        return Message.new(
            from_role="OWNER",
            to_role="Writer",
            kind=MessageKind.REQUEST,
            body={"text": "write the press kit", "task_id": "t1"},
            task_id="t1",
            company_id="c1",
        )

    def _pings(self) -> list[Message]:
        return [m for m in self.bus.published if m.kind == MessageKind.PING_USER]

    def _assistant_texts(self, agent: Any) -> list[str]:
        return [str(m.get("content") or "") for m in agent.history
                if m.get("role") == "assistant"]

    def _user_texts(self, agent: Any) -> list[str]:
        return [str(m.get("content") or "") for m in agent.history
                if m.get("role") == "user"]


class TestATransientProviderErrorIsRetried(_FaultTestBase):
    """A 500 or a 429 must not cost the turn."""

    def test_a_500_is_retried_and_the_turn_recovers(self) -> None:
        os.environ["AGENT_CALL_RETRIES"] = "4"
        faults = _Faults([
            _status(500, {"error": {"message": "upstream is down"}}),
            _status(200, _completion("recovered")),
        ])
        with _provider_faults(faults) as f:
            with self.assertLogs("agentkernel", level="WARNING") as logs:
                agent = self._agent()
                result = asyncio.run(agent.think_and_act(self._event()))
        self.assertEqual(
            len(f.calls), 2,
            "the kernel did not retry the failed model call",
        )
        self.assertTrue(
            any("transient error" in line for line in logs.output),
            f"the failure was not classified as transient: {logs.output}",
        )
        self.assertTrue(result.task_complete)
        self.assertIn("recovered", self._assistant_texts(agent))
        self.assertEqual(
            self._pings(), [],
            "a failure that recovered must not page the owner",
        )

    def test_a_429_is_retried_and_the_turn_recovers(self) -> None:
        os.environ["AGENT_CALL_RETRIES"] = "4"
        faults = _Faults([
            _status(429, {"error": {"message": "rate limit exceeded"}}),
            _status(200, _completion("recovered from the rate limit")),
        ])
        with _provider_faults(faults) as f:
            with self.assertLogs("agentkernel", level="WARNING") as logs:
                agent = self._agent()
                result = asyncio.run(agent.think_and_act(self._event()))
        self.assertEqual(
            len(f.calls), 2,
            "the kernel did not retry the rate-limited model call",
        )
        self.assertTrue(
            any("transient error" in line for line in logs.output),
            f"the rate limit was not classified as transient: {logs.output}",
        )
        self.assertTrue(result.task_complete)
        self.assertIn("recovered from the rate limit",
                      self._assistant_texts(agent))
        self.assertEqual(self._pings(), [])


class TestTheRetryCapIsHonoured(_FaultTestBase):
    """A provider that stays down must not be retried forever."""

    def test_a_permanent_500_stops_at_the_configured_cap(self) -> None:
        os.environ["AGENT_CALL_RETRIES"] = "3"
        faults = _Faults([
            _status(500, {"error": {"message": "still down"}}),
        ])
        with _provider_faults(faults) as f:
            agent = self._agent()
            result = asyncio.run(agent.think_and_act(self._event()))
        self.assertEqual(
            len(f.calls), 3,
            "the kernel retried past its configured cap",
        )
        self.assertFalse(
            result.task_complete,
            "a turn that never got an answer must not claim it finished",
        )
        self.assertTrue(
            self._pings(),
            "the owner was never told the model call failed",
        )

    def test_the_default_cap_is_four(self) -> None:
        """With nothing configured, the cap is the documented four."""
        os.environ.pop("AGENT_CALL_RETRIES", None)
        faults = _Faults([
            _status(503, {"error": {"message": "service unavailable"}}),
        ])
        with _provider_faults(faults) as f:
            agent = self._agent()
            asyncio.run(agent.think_and_act(self._event()))
        self.assertEqual(
            len(f.calls), 4,
            "the default retry cap is not the documented four",
        )


class TestACutOffResponseIsNotAFinishedTurn(_FaultTestBase):
    """A provider that cut the answer off has not finished the turn."""

    def test_a_cut_off_response_is_continued_and_the_continuation_is_capped(self) -> None:
        faults = _Faults([
            _status(200, _completion("half a document", finish_reason="length")),
        ])
        with _provider_faults(faults) as f:
            agent = self._agent()
            asyncio.run(agent.think_and_act(self._event()))
        self.assertEqual(
            len(f.calls), MAX_TURN_TRUNCATIONS + 1,
            "the turn did not stop after the truncation cap",
        )
        self.assertTrue(agent._turn_stopped)
        self.assertIn("cut off", (agent._turn_stop_reason or "").lower())
        self.assertEqual(
            self.bus.crutch_counters.get("model_response_truncated"),
            MAX_TURN_TRUNCATIONS + 1,
            "a cut-off response is a model behaviour and must be counted",
        )

    def test_the_worker_is_told_it_was_cut_off(self) -> None:
        faults = _Faults([
            _status(200, _completion("half a document", finish_reason="length")),
        ])
        with _provider_faults(faults):
            agent = self._agent()
            asyncio.run(agent.think_and_act(self._event()))
        self.assertTrue(
            any("CUT OFF" in t for t in self._user_texts(agent)),
            "the worker was never told its answer had been cut off",
        )


class TestAStuckProviderIsTimedOut(_FaultTestBase):
    """A provider that never answers must not hold the turn forever."""

    def test_a_hanging_provider_hits_the_per_call_timeout(self) -> None:
        os.environ["AGENT_CALL_TIMEOUT"] = "0.2"
        os.environ["AGENT_CALL_RETRIES"] = "2"
        faults = _Faults([_HANG])
        started = time.monotonic()
        with _provider_faults(faults) as f:
            with self.assertLogs("agentkernel", level="WARNING") as logs:
                agent = self._agent()
                result = asyncio.run(agent.think_and_act(self._event()))
        elapsed = time.monotonic() - started
        self.assertEqual(
            len(f.calls), 2,
            "the timed-out call was not retried",
        )
        self.assertLess(
            elapsed, 5.0,
            "the turn was not bounded by the per-call timeout",
        )
        self.assertTrue(
            any("model call timeout" in line for line in logs.output),
            f"the per-call timeout never fired: {logs.output}",
        )
        self.assertFalse(result.task_complete)
        self.assertTrue(self._pings(), "the owner was never told the call hung")


class TestAMalformedProviderResponse(_FaultTestBase):
    """Garbage from the provider is not an answer."""

    def test_a_malformed_body_is_surfaced_not_treated_as_an_answer(self) -> None:
        os.environ["AGENT_CALL_RETRIES"] = "2"
        faults = _Faults([_raw(b"this is not json at all")])
        with _provider_faults(faults) as f:
            agent = self._agent()
            result = asyncio.run(agent.think_and_act(self._event()))
        self.assertFalse(
            result.task_complete,
            "a malformed provider response was taken for a model answer",
        )
        self.assertEqual(
            self._assistant_texts(agent), [],
            "the provider error was fed back to the loop as an answer",
        )
        self.assertTrue(
            self._pings(),
            "the owner was never told the provider sent garbage",
        )
        self.assertEqual(
            len(f.calls), 1,
            "a malformed body is a hard failure, not a transient one",
        )

    def test_an_empty_body_is_surfaced_not_treated_as_an_answer(self) -> None:
        os.environ["AGENT_CALL_RETRIES"] = "2"
        faults = _Faults([_raw(b"")])
        with _provider_faults(faults) as f:
            agent = self._agent()
            result = asyncio.run(agent.think_and_act(self._event()))
        self.assertFalse(
            result.task_complete,
            "an empty provider response was taken for a model answer",
        )
        self.assertEqual(
            self._assistant_texts(agent), [],
            "the provider error was fed back to the loop as an answer",
        )
        self.assertTrue(
            self._pings(),
            "the owner was never told the provider sent nothing",
        )
        self.assertEqual(
            len(f.calls), 1,
            "an empty body is a hard failure, not a transient one",
        )


class TestTheModelClientSurfacesProviderErrors(unittest.TestCase):
    """The client must not swallow a provider error.

    The agent's retry loop only fires on a RAISED exception. A client
    that turns a 500 into a normal-looking response takes the kernel's
    retry, its timeout accounting and its owner notification with it.
    """

    def setUp(self) -> None:
        self._saved_env = {k: os.environ.get(k) for k in _FAULT_ENV}
        os.environ["MINIMAX_API_KEY"] = "test-key-not-real"
        os.environ["MINIMAX_BASE_URL"] = "https://provider.invalid/v1"

    def tearDown(self) -> None:
        for k, v in self._saved_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def test_a_500_is_raised_to_the_caller(self) -> None:
        faults = _Faults([
            _status(500, {"error": {"message": "upstream is down"}}),
        ])
        with _provider_faults(faults):
            client = RealModelClient()
            with self.assertRaises(Exception) as ctx:
                asyncio.run(client.call(
                    model="MiniMax-M3",
                    messages=[{"role": "user", "content": "hi"}],
                ))
        self.assertIn("500", str(ctx.exception))

    def test_the_model_chain_still_gets_its_turn(self) -> None:
        """A failed primary must still hand over to the chain."""
        faults = _Faults([
            _status(500, {"error": {"message": "upstream is down"}}),
            _status(200, _completion("answered by the fallback model")),
        ])
        with _provider_faults(faults) as f:
            client = RealModelClient()
            resp = asyncio.run(client.call(
                model="MiniMax-M3",
                messages=[{"role": "user", "content": "hi"}],
                model_chain=[{"model_id": "MiniMax-M3-1", "prefer": "off"}],
            ))
        self.assertEqual(len(f.calls), 2)
        self.assertEqual(resp.text, "answered by the fallback model")

    def test_a_primary_failure_is_not_lost_to_a_keyless_fallback(self) -> None:
        """The failure worth retrying is the one that RAISED.

        If the primary model is down (a 500) and the fallback model has
        no key, the chain is exhausted. The caller must still be handed
        the primary's exception -- otherwise the kernel's retry loop
        never fires and the turn consumes a "missing key" as if it were
        an answer.
        """
        faults = _Faults([
            _status(500, {"error": {"message": "upstream is down"}}),
        ])
        saved = os.environ.pop("OPENAI_API_KEY", None)
        try:
            with _provider_faults(faults):
                client = RealModelClient()
                with self.assertRaises(Exception) as ctx:
                    asyncio.run(client.call(
                        model="MiniMax-M3",
                        messages=[{"role": "user", "content": "hi"}],
                        model_chain=[{"model_id": "gpt-4o", "prefer": "off"}],
                    ))
        finally:
            if saved is not None:
                os.environ["OPENAI_API_KEY"] = saved
        self.assertIn("500", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
