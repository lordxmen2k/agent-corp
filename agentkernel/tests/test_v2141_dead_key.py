"""v2.2.141: a dead API key is FLAGGED, and the kernel stops forcing it.

The live proof that this file exists: the OpenAI key depleted while a
job was running. The writer chain went on calling ``api.openai.com``
after the provider had already refused the credential, because nothing
in the kernel could tell "the key is dead" from "the network
hiccuped". Every one of those requests cost the customer money and
could not have succeeded.

Two things were wrong, and this file pins both down:

  1. THE RETRY POLICY WAS NOT THE KERNEL'S. The OpenAI SDK retries by
     itself (``max_retries=2``) and so does Anthropic. One kernel
     attempt could put THREE requests on the wire; four attempts could
     put TWELVE there. The SDK cannot read the error -- the kernel
     can -- so the SDK's retry was pure waste.

  2. A REFUSAL OF THE CREDENTIAL WAS NOT DISTINGUISHABLE FROM A BLIP.
     A 401 and a 403 are permanent. Retrying them cannot succeed.

     v2.2.145 splits the refusals further: an out-of-quota answer is a
     PERIODIC limit (the window resets), not a dead key. The wire
     behaviour is identical -- one request, provider blocked, owner
     told once -- but the JOB's fate differs, and that is proved in
     ``test_v2145_periodic_limit.py``.

The fault is injected at the TRANSPORT, exactly like
``test_provider_faults``: the real SDK, the real model client, the
real agent loop. Nothing above the socket is faked.

And the SDK's own retry is deliberately LEFT ON here. ``test_provider_faults``
switches it off so that IT can test the kernel's retry. This file
wants the opposite: if a request reaches the wire twice, that is a
FAILURE -- the kernel is supposed to own the policy now.

No network, no real key: the base URL points at ``.invalid`` (RFC 2606,
never resolvable) and the patched transport never touches a socket.
"""
import asyncio
import contextlib
import os
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel import agent as agent_mod  # noqa: E402
from agentkernel.agent import Agent, AgentConfig  # noqa: E402
from agentkernel.bus import MessageBus  # noqa: E402
from agentkernel.message import Message, MessageKind  # noqa: E402
from agentkernel.meter import Meter  # noqa: E402
from agentkernel.model_client import RealModelClient  # noqa: E402
from test_provider_faults import (  # noqa: E402
    _completion,
    _FakeBus,
    _Faults,
    _no_backoff_sleep,
    _patched_transport,
    _status,
)

# The v2.2.141 names are imported defensively on purpose. A test that
# cannot even be collected proves nothing about the OLD code -- the
# point is to run the SAME test file against both trees and see the
# individual checks fail. So a missing name is a missing name, and the
# tests that need it fail (loudly) instead of the file erroring out.
try:
    from agentkernel.model_client import (  # noqa: E402
        DEAD_PROVIDERS,
        ProviderKeyDead,
        classify_provider_error,
    )
except ImportError:  # pragma: no cover - the pre-v2.2.141 tree
    DEAD_PROVIDERS = None  # type: ignore[assignment]
    ProviderKeyDead = None  # type: ignore[assignment]
    classify_provider_error = None  # type: ignore[assignment]

# Every env var this file touches, so one test cannot leak into the
# next.
_FAULT_ENV = (
    "MINIMAX_API_KEY",
    "MINIMAX_BASE_URL",
    "OPENAI_API_KEY",
    "AGENT_CALL_TIMEOUT",
    "AGENT_CALL_RETRIES",
    "AGENT_TURN_MODEL_BUDGET",
    "AGENT_DEAD_KEY_COOLDOWN",
    "AGENT_MAX_ITERATIONS",
)

#: The provider rejected the credential.
_KEY_REJECTED = _status(401, {
    "error": {
        "message": "Incorrect API key provided: sk-live-AAAABBBBCCCCDDDD",
        "type": "invalid_request_error",
        "param": None,
        "code": "invalid_api_key",
    },
})

#: The account is out of quota. A 429, and a PERIODIC one: the window
#: resets on its own. (v2.2.145 split this away from the dead-key
#: verdict -- see the note in the classifier tests below.)
_OUT_OF_QUOTA = _status(429, {
    "error": {
        "message": ("You exceeded your current quota, please check your "
                    "plan and billing details."),
        "type": "insufficient_quota",
        "param": None,
        "code": "insufficient_quota",
    },
})

#: A plain rate limit: worth retrying, and NOT a dead key.
_RATE_LIMITED = _status(429, {
    "error": {
        "message": ("Rate limit reached for MiniMax-M3 in requests per min. "
                    "Limit: 1000, Used: 1000."),
        "type": "requests",
        "param": None,
        "code": "rate_limit_exceeded",
    },
})


@contextlib.contextmanager
def _provider_faults(steps: list[tuple] | _Faults):
    """A misbehaving provider, with the SDK's OWN retry LEFT ON."""
    faults = steps if isinstance(steps, _Faults) else _Faults(steps)
    with _patched_transport(faults):
        yield faults


class _DeadKeyTestBase(unittest.TestCase):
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
        os.environ.pop("AGENT_MAX_ITERATIONS", None)
        # The registry is PROCESS-WIDE on purpose, so it has to be
        # clean between tests: a provider blocked by one test must not
        # be silently skipped by the next.
        self._clear_registry()
        self._sleep_patch = mock.patch.object(
            agent_mod, "_sleep_against_budget", _no_backoff_sleep)
        self._sleep_patch.start()

    @staticmethod
    def _clear_registry() -> None:
        if DEAD_PROVIDERS is not None:
            DEAD_PROVIDERS.clear()

    def tearDown(self) -> None:
        self._sleep_patch.stop()
        self._clear_registry()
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

    def _agent(self, model: str = "MiniMax-M3") -> Any:
        cfg = AgentConfig(
            role="Writer",
            company_id="c1",
            system_prompt="test",
            inbox=asyncio.Queue(),
            model_chain=[],
            thinking_mode_override="off",
            max_tool_calls_per_turn=8,
            max_iterations=8,
            preferred_model=model,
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

    def _ping_text(self) -> str:
        return " ".join(
            f"{m.body.get('reason', '')} {m.body.get('suggested_action', '')}"
            for m in self._pings()
        )


class TestADeadKeyIsNotRetried(_DeadKeyTestBase):
    """A refusal of the CREDENTIAL must not be retried."""

    def test_an_out_of_quota_account_costs_exactly_one_request(self) -> None:
        """One refusal, one request. Not three, and not twelve.

        Before this: the SDK retried the 429 twice on its own, and the
        kernel's retry loop then did it again four times -- twelve
        requests against an account that had already said no.
        """
        os.environ["AGENT_CALL_RETRIES"] = "4"
        faults = _Faults([_OUT_OF_QUOTA])
        with _provider_faults(faults) as f:
            agent = self._agent()
            result = asyncio.run(agent.think_and_act(self._event()))
        self.assertEqual(
            len(f.calls), 1,
            "the kernel kept forcing requests against a dead credential",
        )
        self.assertFalse(
            result.task_complete,
            "a turn with no answer must not claim it finished",
        )

    def test_a_rejected_key_costs_exactly_one_request(self) -> None:
        os.environ["AGENT_CALL_RETRIES"] = "4"
        faults = _Faults([_KEY_REJECTED])
        with _provider_faults(faults) as f:
            agent = self._agent()
            asyncio.run(agent.think_and_act(self._event()))
        self.assertEqual(
            len(f.calls), 1,
            "the kernel kept calling a provider whose key was rejected",
        )

    def test_the_sdk_is_given_no_retries_of_its_own(self) -> None:
        """The KERNEL owns the retry policy.

        The SDK's own default is two retries. If the SDK is allowed to
        retry, one kernel attempt can put three requests on the wire,
        and the kernel cannot read the error that says why.
        """
        import openai
        captured: dict[str, Any] = {}
        original = openai.AsyncOpenAI.__init__

        def _init(self, *args, **kwargs):
            captured.update(kwargs)
            original(self, *args, **kwargs)

        faults = _Faults([_status(200, _completion("hello"))])
        with mock.patch.object(openai.AsyncOpenAI, "__init__", _init):
            with _provider_faults(faults):
                client = RealModelClient()
                asyncio.run(client.call(
                    model="MiniMax-M3",
                    messages=[{"role": "user", "content": "hi"}],
                ))
        self.assertEqual(
            captured.get("max_retries"), 0,
            "the SDK is still allowed to retry behind the kernel's back",
        )


class TestADeadKeyIsFlagged(_DeadKeyTestBase):
    """If an API key is not working, FLAG it."""

    def test_the_owner_is_told_the_key_is_dead(self) -> None:
        os.environ["AGENT_CALL_RETRIES"] = "4"
        faults = _Faults([_OUT_OF_QUOTA])
        with _provider_faults(faults):
            agent = self._agent()
            asyncio.run(agent.think_and_act(self._event()))
        text = self._ping_text().lower()
        self.assertTrue(self._pings(), "the owner was never told")
        self.assertIn("key", text,
                      f"the owner was not told about the KEY: {text}")
        self.assertIn("minimax", text,
                      f"the owner was not told WHICH provider: {text}")

    def test_the_outage_is_counted(self) -> None:
        os.environ["AGENT_CALL_RETRIES"] = "4"
        faults = _Faults([_OUT_OF_QUOTA])
        with _provider_faults(faults):
            agent = self._agent()
            asyncio.run(agent.think_and_act(self._event()))
        # v2.2.145. The out-of-quota fixture is the PERIODIC verdict now
        # (an exhausted window, not a broken key), so it is counted by
        # the periodic counter. The dead-key counter counts the 401.
        self.assertEqual(
            self.bus.crutch_counters.get("provider_periodic_limit"), 1,
            "the outage was not counted",
        )
        self.assertEqual(
            self.bus.crutch_counters.get("provider_dead_key"), 0,
            "a periodic limit was counted as a dead key",
        )

    def test_a_rejected_key_is_counted_as_a_dead_key(self) -> None:
        """The other half of the split: a 401 IS a dead key."""
        os.environ["AGENT_CALL_RETRIES"] = "4"
        faults = _Faults([_KEY_REJECTED])
        with _provider_faults(faults):
            agent = self._agent()
            asyncio.run(agent.think_and_act(self._event()))
        self.assertEqual(
            self.bus.crutch_counters.get("provider_dead_key"), 1,
            "the dead key was not counted",
        )

    def test_the_outage_is_charged_to_the_job_that_hit_it(self) -> None:
        """The job that lost its provider needs a human, so it is parked."""
        os.environ["AGENT_CALL_RETRIES"] = "4"
        faults = _Faults([_OUT_OF_QUOTA])
        with _provider_faults(faults):
            agent = self._agent()
            asyncio.run(agent.think_and_act(self._event()))
        self.assertEqual(
            self.bus.crutch_counters.by_name("t1").get("provider_periodic_limit"), 1,
            "the job that hit the provider limit was not charged for it",
        )
        self.assertEqual(
            self.bus.crutch_risk_total_for("t1"), 1,
            "a job that lost its provider is not a deliverable-risk job",
        )

    def test_the_owner_is_told_once_per_outage(self) -> None:
        """One dead key, one page. Not one page per agent."""
        os.environ["AGENT_CALL_RETRIES"] = "4"
        faults = _Faults([_OUT_OF_QUOTA])
        with _provider_faults(faults):
            agent = self._agent()
            asyncio.run(agent.think_and_act(self._event()))
            second = self._agent()
            asyncio.run(second.think_and_act(self._event()))
        self.assertEqual(
            len(self._pings()), 1,
            "the operator was paged more than once for one dead key",
        )

    def test_the_key_never_reaches_the_operator(self) -> None:
        """A provider's error body can echo the key it rejected."""
        os.environ["AGENT_CALL_RETRIES"] = "4"
        faults = _Faults([_KEY_REJECTED])
        with _provider_faults(faults):
            agent = self._agent()
            asyncio.run(agent.think_and_act(self._event()))
        text = self._ping_text()
        self.assertNotIn("sk-live-AAAABBBBCCCCDDDD", text,
                         "the rejected key was shown to the operator")


class TestADeadProviderIsNotCalledAgain(_DeadKeyTestBase):
    """A provider whose key was refused is not called again."""

    def test_the_second_job_makes_no_request_at_all(self) -> None:
        os.environ["AGENT_CALL_RETRIES"] = "4"
        faults = _Faults([_OUT_OF_QUOTA])
        with _provider_faults(faults) as f:
            agent = self._agent()
            asyncio.run(agent.think_and_act(self._event()))
            calls_after_first = len(f.calls)
            second = self._agent()
            asyncio.run(second.think_and_act(self._event()))
        self.assertEqual(
            calls_after_first, 1,
            "the first job should have cost exactly one request",
        )
        self.assertEqual(
            len(f.calls), 1,
            "the second job put another request on the wire for a dead key",
        )

    def test_the_chain_falls_through_to_a_provider_that_can_answer(self) -> None:
        """The dead provider is skipped; the fallback still works.

        The fallback has to be a DIFFERENT provider: the models of one
        provider share one key, so a dead key takes the whole provider
        down with it.
        """
        os.environ["AGENT_CALL_RETRIES"] = "4"
        os.environ["OPENAI_API_KEY"] = "test-key-not-real"
        faults = _Faults([
            _OUT_OF_QUOTA,
            _status(200, _completion("answered by the other provider")),
        ])
        with _provider_faults(faults) as f:
            client = RealModelClient()
            resp = asyncio.run(client.call(
                model="MiniMax-M3",
                messages=[{"role": "user", "content": "hi"}],
                model_chain=[{"model_id": "gpt-4o", "prefer": "off"}],
            ))
        self.assertEqual(len(f.calls), 2)
        self.assertEqual(resp.text, "answered by the other provider")

    def test_a_dead_key_takes_the_whole_provider_down(self) -> None:
        """The models of one provider share one key.

        So a dead key is not a dead MODEL: it is a dead provider. A
        chain of MiniMax models cannot fall through to each other, and
        pretending otherwise would put the request on the wire anyway.
        """
        os.environ["AGENT_CALL_RETRIES"] = "4"
        faults = _Faults([_OUT_OF_QUOTA])
        with _provider_faults(faults) as f:
            client = RealModelClient()
            with self.assertRaises(Exception):
                asyncio.run(client.call(
                    model="MiniMax-M3",
                    messages=[{"role": "user", "content": "hi"}],
                    model_chain=[{"model_id": "MiniMax-M2.7", "prefer": "off"}],
                ))
        self.assertEqual(
            len(f.calls), 1,
            "a second model on the same key was called after the key died",
        )

    def test_the_dead_provider_is_skipped_on_the_next_job(self) -> None:
        """And the SKIP costs nothing: no request, no attempt."""
        os.environ["AGENT_CALL_RETRIES"] = "4"
        os.environ["OPENAI_API_KEY"] = "test-key-not-real"
        faults = _Faults([
            _OUT_OF_QUOTA,
            _status(200, _completion("answered by the other provider")),
        ])
        with _provider_faults(faults) as f:
            client = RealModelClient()
            asyncio.run(client.call(
                model="MiniMax-M3",
                messages=[{"role": "user", "content": "hi"}],
                model_chain=[{"model_id": "gpt-4o", "prefer": "off"}],
            ))
            before = self._minimax_calls(f)
            asyncio.run(client.call(
                model="MiniMax-M3",
                messages=[{"role": "user", "content": "hi"}],
                model_chain=[{"model_id": "gpt-4o", "prefer": "off"}],
            ))
            after = self._minimax_calls(f)
        self.assertGreater(before, 0, "the provider was never called at all")
        self.assertEqual(
            after, before,
            "the dead provider was called again on the next job",
        )

    @staticmethod
    def _minimax_calls(faults: _Faults) -> int:
        """How many requests went to the MiniMax base URL."""
        return sum(1 for url in faults.calls if "provider.invalid" in url)


class TestTheOldCaseStillWorks(_DeadKeyTestBase):
    """A change that WIDENS a feature must also prove the old case.

    The classifier now says "dead key" about some errors it used to
    call transient. If it says it about the wrong ones, the company
    stops working when it should not.
    """

    def test_a_plain_rate_limit_is_still_retried(self) -> None:
        os.environ["AGENT_CALL_RETRIES"] = "4"
        faults = _Faults([
            _RATE_LIMITED,
            _status(200, _completion("recovered from the rate limit")),
        ])
        with _provider_faults(faults) as f:
            agent = self._agent()
            result = asyncio.run(agent.think_and_act(self._event()))
        self.assertEqual(
            len(f.calls), 2,
            "a rate limit was treated as a dead key",
        )
        self.assertTrue(result.task_complete)
        self.assertEqual(
            self.bus.crutch_counters.get("provider_dead_key"), 0,
            "a rate limit was counted as a dead key",
        )

    def test_a_500_is_still_retried(self) -> None:
        os.environ["AGENT_CALL_RETRIES"] = "4"
        faults = _Faults([
            _status(500, {"error": {"message": "upstream is down"}}),
            _status(200, _completion("recovered")),
        ])
        with _provider_faults(faults) as f:
            agent = self._agent()
            result = asyncio.run(agent.think_and_act(self._event()))
        self.assertEqual(len(f.calls), 2,
                         "a 500 was treated as a dead key")
        self.assertTrue(result.task_complete)

    def test_a_healthy_provider_is_never_counted_as_dead(self) -> None:
        os.environ["AGENT_CALL_RETRIES"] = "4"
        faults = _Faults([
            _status(200, _completion("hello")),
        ])
        with _provider_faults(faults) as f:
            agent = self._agent()
            asyncio.run(agent.think_and_act(self._event()))
        self.assertEqual(len(f.calls), 1)
        self.assertEqual(
            self.bus.crutch_counters.get("provider_dead_key"), 0,
        )


class TestTheClassifier(unittest.TestCase):
    """The ONE place that decides what a provider error means."""

    def _exc(self, status: int, message: str = "", code: str = "") -> Exception:
        exc = Exception(f"Error code: {status} - {{'error': {{'message': {message!r}}}}}")
        exc.status_code = status  # type: ignore[attr-defined]
        exc.code = code  # type: ignore[attr-defined]
        return exc

    def test_a_401_is_a_dead_key(self) -> None:
        self.assertEqual(
            classify_provider_error(self._exc(401, "Incorrect API key provided")),
            "dead_key",
        )

    def test_a_403_is_a_dead_key(self) -> None:
        self.assertEqual(
            classify_provider_error(self._exc(403, "not allowed")),
            "dead_key",
        )

    def test_an_out_of_quota_429_is_a_periodic_limit(self) -> None:
        """v2.2.145: an exhausted quota is a WINDOW, not a dead key.

        The owner's rule: "some providers have daily weekly and monthly
        limits so when requests are made if an api key comes back on its
        own then it should be fine to keep going keep that in mind."

        So the verdict is "periodic": the provider is still blocked and
        the owner is still told (the job is not forced against a
        refused account), but the JOB behind it is parked and resumes
        when the window resets -- instead of being killed by a limit
        that was always going to end on its own.
        """
        self.assertEqual(
            classify_provider_error(self._exc(
                429, "You exceeded your current quota", "insufficient_quota")),
            "periodic",
        )

    def test_a_rejected_key_is_still_a_dead_key(self) -> None:
        """The case that ENDS a job. A 401 does not fix itself."""
        self.assertEqual(
            classify_provider_error(self._exc(401, "Incorrect API key provided")),
            "dead_key",
        )

    def test_a_plain_rate_limit_is_not_a_dead_key(self) -> None:
        """This one matters: the company runs on ONE provider.

        If a rate limit were read as a dead key, the whole company
        would block itself the first time it hit a busy minute.
        """
        self.assertEqual(
            classify_provider_error(self._exc(
                429, "Rate limit reached for MiniMax-M3 in requests per min")),
            "transient",
        )

    def test_a_500_is_transient(self) -> None:
        self.assertEqual(
            classify_provider_error(self._exc(500, "upstream is down")),
            "transient",
        )

    def test_a_429_without_a_quota_signal_is_transient(self) -> None:
        self.assertEqual(
            classify_provider_error(self._exc(429, "too many requests")),
            "transient",
        )

    def test_a_400_is_permanent(self) -> None:
        self.assertEqual(
            classify_provider_error(self._exc(400, "malformed request")),
            "permanent",
        )

    def test_a_connection_failure_is_transient(self) -> None:
        self.assertEqual(
            classify_provider_error(
                Exception("[Errno -5] No address associated with hostname")),
            "transient",
        )


class TestTheRegistry(unittest.TestCase):
    """The registry is process-wide, and it has a cooldown."""

    def setUp(self) -> None:
        self._clear()
        os.environ.pop("AGENT_DEAD_KEY_COOLDOWN", None)

    def tearDown(self) -> None:
        self._clear()
        os.environ.pop("AGENT_DEAD_KEY_COOLDOWN", None)

    @staticmethod
    def _clear() -> None:
        if DEAD_PROVIDERS is not None:
            DEAD_PROVIDERS.clear()

    def test_a_marked_provider_is_blocked(self) -> None:
        DEAD_PROVIDERS.mark("minimax", "MiniMax-M3", "refused", 401)
        self.assertIsNotNone(DEAD_PROVIDERS.blocked("minimax"))
        self.assertIsNone(DEAD_PROVIDERS.blocked("openai"))

    def test_the_cooldown_lets_one_probe_through(self) -> None:
        """An operator who fixes the key does not have to restart."""
        os.environ["AGENT_DEAD_KEY_COOLDOWN"] = "0"
        DEAD_PROVIDERS.mark("minimax", "MiniMax-M3", "refused", 401)
        self.assertIsNone(
            DEAD_PROVIDERS.blocked("minimax"),
            "the provider stays blocked forever after a cooldown",
        )

    def test_the_report_is_claimed_once(self) -> None:
        DEAD_PROVIDERS.mark("minimax", "MiniMax-M3", "refused", 401)
        self.assertTrue(DEAD_PROVIDERS.claim_report("minimax"))
        self.assertFalse(DEAD_PROVIDERS.claim_report("minimax"))

    def test_a_second_refusal_does_not_open_a_second_report(self) -> None:
        """One outage, one page -- however many agents walk into it."""
        DEAD_PROVIDERS.mark("minimax", "MiniMax-M3", "refused", 401)
        DEAD_PROVIDERS.claim_report("minimax")
        DEAD_PROVIDERS.mark("minimax", "MiniMax-M3", "refused again", 401)
        self.assertEqual(DEAD_PROVIDERS.unreported(), [])

    def test_the_dead_key_is_redacted(self) -> None:
        DEAD_PROVIDERS.mark("minimax", "MiniMax-M3",
                             "Incorrect API key provided: sk-live-SECRETSECRET",
                             401)
        episode = DEAD_PROVIDERS.snapshot()[0]
        self.assertNotIn("sk-live-SECRETSECRET", episode["detail"])


class TestTheDeadKeyException(unittest.TestCase):
    def test_it_describes_itself_for_an_operator(self) -> None:
        dead = ProviderKeyDead("minimax", "MiniMax-M3",
                                detail="out of quota", status=429)
        text = dead.describe().lower()
        self.assertIn("minimax", text)
        self.assertIn("429", text)
        self.assertIn("quota", text)

    def test_it_redacts_the_key_it_was_given(self) -> None:
        dead = ProviderKeyDead("minimax", "MiniMax-M3",
                                detail="Incorrect API key provided: sk-live-SECRET")
        self.assertNotIn("sk-live-SECRET", dead.describe())


if __name__ == "__main__":
    unittest.main()
