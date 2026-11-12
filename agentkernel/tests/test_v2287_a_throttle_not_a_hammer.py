"""A THROTTLE, NOT A HAMMER. (v2.2.287)

Live proof -- the deployed product, 2026-11-12.

MiniMax answered::

    Error code: 429 - Token Plan rate limit reached: Upgrade your
    Token Plan or switch to pay-as-you-go API usage. (2062)

and the kernel's only answer was to RETRY it -- ``2 ** attempt``
seconds, four attempts -- which is the one thing the provider said not
to do. MiniMax's own words for error 2062 are: "Please lower your
request rate and concurrency and retry."

Every agent in the company calls the SAME provider with the SAME key,
so the limit that matters is the limit on the KEY. A per-agent limiter
would let twenty agents each stay inside their own budget and the key
would still be hammered.

The limits MiniMax publishes for MiniMax-M3 and MiniMax-M3.1-Flash
(https://platform.minimax.io/docs/guides/rate-limits, read 2026-11-12)
are RPM = 200 and TPM = 10,000,000. The kernel counts REQUESTS: the
client cannot know a prompt's token count before it sends it, so the
token ceiling stays with the provider and the request ceiling is held
here, where it CAN be.

TWO THINGS THIS MUST NOT BREAK:

* ``classify_provider_error`` keeps its FOUR verdicts. A rate limit is
  a TRANSIENT failure that deserves a LONG wait, and the classifier
  cannot say "long" -- so the throttle asks its own question
  (``is_rate_limit_error``) and does the waiting.
* The offline runs and the test suite need a switch that says "do not
  throttle me". ``AGENT_PROVIDER_RPM=0`` is that switch: zero means OFF,
  not "send nothing".

These checks fail on the old tree, on the ASSERTION and not on an
import.
"""

from __future__ import annotations

import asyncio
import os
import time
import unittest

from agentkernel import model_client  # noqa: E402


def _must_have(name: str):
    """A name the old tree does not have -- as an ASSERTION, not an import."""
    try:
        return getattr(model_client, name)
    except AttributeError:
        raise AssertionError(
            "model_client.%s must exist: the client has to slow ITSELF "
            "down, because the provider's answer to a rate limit is to "
            "lower the request rate" % name)


class _Env:
    """Set the throttle's switches for the duration of a test."""

    def __init__(self, **values) -> None:
        self.values = values
        self._old: dict[str, str | None] = {}

    def __enter__(self) -> "_Env":
        for key, value in self.values.items():
            self._old[key] = os.environ.get(key)
            os.environ[key] = str(value)
        return self

    def __exit__(self, *exc) -> None:
        for key, old in self._old.items():
            if old is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = old


#: The provider's own words, verbatim from the live answer.
THE_LIVE_2062 = (
    "Error code: 429 - Token Plan rate limit reached: Upgrade your Token "
    "Plan or switch to pay-as-you-go API usage. (2062)"
)


class TestTheThrottleHoldsTheRequestRate(unittest.TestCase):
    """The client waits for room instead of asking again at full speed."""

    def test_the_rate_window_holds_the_requests_apart(self) -> None:
        """Two requests a minute means two requests a minute."""
        ProviderThrottle = _must_have("ProviderThrottle")
        with _Env(AGENT_PROVIDER_RPM="2", AGENT_PROVIDER_RATE_WINDOW="1.0",
                  AGENT_PROVIDER_MAX_CONCURRENCY="0",
                  AGENT_THROTTLE_MAX_WAIT="10"):
            throttle = ProviderThrottle("minimax")
            started = time.monotonic()
            for _ in range(4):
                slot = asyncio.run(throttle.acquire())
                slot.release()
            took = time.monotonic() - started
        self.assertGreaterEqual(
            took, 1.0,
            "four requests at two a minute must take at least a second -- "
            "the third and the fourth must WAIT for the window, not be "
            "sent at the same speed as the first two")

    def test_the_concurrency_cap_holds_the_requests_apart(self) -> None:
        """The provider's advice names concurrency too."""
        ProviderThrottle = _must_have("ProviderThrottle")
        with _Env(AGENT_PROVIDER_RPM="0", AGENT_PROVIDER_MAX_CONCURRENCY="1",
                  AGENT_PROVIDER_RATE_WINDOW="60",
                  AGENT_THROTTLE_MAX_WAIT="10"):
            throttle = ProviderThrottle("minimax")
            overlaps: list[str] = []
            live = {"n": 0}
            asyncio.run(_run_three(throttle, overlaps, live))
        self.assertEqual(
            [], overlaps,
            "with a cap of one, two requests must never be on the wire at "
            "the same time")

    def test_one_provider_does_not_slow_another_down(self) -> None:
        """The window and the cap are per PROVIDER."""
        ProviderThrottle = _must_have("ProviderThrottle")
        with _Env(AGENT_PROVIDER_RPM="1", AGENT_PROVIDER_RATE_WINDOW="5.0",
                  AGENT_PROVIDER_MAX_CONCURRENCY="0",
                  AGENT_THROTTLE_MAX_WAIT="10"):
            busy = ProviderThrottle("minimax")
            other = ProviderThrottle("openai")
            slot = asyncio.run(busy.acquire())
            started = time.monotonic()
            slot2 = asyncio.run(other.acquire())
            took = time.monotonic() - started
            slot.release()
            slot2.release()
        self.assertLess(
            took, 1.0,
            "a busy provider must not slow a different provider down")

    def test_the_throttle_can_be_switched_off(self) -> None:
        """The offline runs and the test suite need to say so."""
        ProviderThrottle = _must_have("ProviderThrottle")
        with _Env(AGENT_PROVIDER_RPM="0", AGENT_PROVIDER_MAX_CONCURRENCY="0"):
            throttle = ProviderThrottle("minimax")
            started = time.monotonic()
            for _ in range(20):
                slot = asyncio.run(throttle.acquire())
                slot.release()
            took = time.monotonic() - started
        self.assertLess(
            took, 1.0,
            "zero means OFF: the operator who wants the old behaviour must "
            "be able to ask for it")

    def test_the_wait_is_bounded(self) -> None:
        """A call that cannot get a slot is REFUSED, not left waiting."""
        ProviderThrottle = _must_have("ProviderThrottle")
        ProviderThrottleRefused = _must_have("ProviderThrottleRefused")
        with _Env(AGENT_PROVIDER_RPM="1", AGENT_PROVIDER_RATE_WINDOW="30.0",
                  AGENT_PROVIDER_MAX_CONCURRENCY="0",
                  AGENT_THROTTLE_MAX_WAIT="0.2"):
            throttle = ProviderThrottle("minimax")
            slot = asyncio.run(throttle.acquire())
            refused = False
            try:
                asyncio.run(throttle.acquire())
            except ProviderThrottleRefused as exc:
                refused = True
                self.assertEqual(429, exc.status_code,
                                 "the refusal must read as TRANSIENT to the "
                                 "agent's retry loop")
            finally:
                slot.release()
        self.assertTrue(
            refused,
            "a turn that waits for ever is a company that stopped: the "
            "wait must be bounded and the call must be refused")


async def _run_three(throttle, overlaps: list, live: dict) -> None:
    async def _one(tag: str) -> None:
        slot = await throttle.acquire()
        live["n"] += 1
        if live["n"] > 1:
            overlaps.append(tag)
        await asyncio.sleep(0.05)
        live["n"] -= 1
        slot.release()
    await asyncio.gather(_one("a"), _one("b"), _one("c"))


class TestTheThrottleAnswersTheProvider(unittest.TestCase):
    """A rate limit is a signal to slow down, not a hiccup to retry."""

    def test_the_live_2062_is_recognised_as_a_rate_limit(self) -> None:
        is_rate_limit_error = _must_have("is_rate_limit_error")
        self.assertTrue(
            is_rate_limit_error(Exception(THE_LIVE_2062)),
            "the provider's own words must be recognised")
        self.assertTrue(
            is_rate_limit_error(Exception("Error code: 429 - too many requests")),
            "an HTTP 429 must be recognised")

    def test_other_errors_are_not_rate_limits(self) -> None:
        is_rate_limit_error = _must_have("is_rate_limit_error")
        self.assertFalse(
            is_rate_limit_error(Exception("Error code: 401 - invalid api key")),
            "a dead key is not a rate limit")
        self.assertFalse(
            is_rate_limit_error(Exception("Error code: 400 - bad request")),
            "a bad request is not a rate limit")

    def test_the_classifier_keeps_its_four_verdicts(self) -> None:
        """The classifier's contract does not change. The throttle asks
        its own question on purpose."""
        classify = model_client.classify_provider_error
        self.assertEqual("transient", classify(Exception(THE_LIVE_2062)),
                         "the live 2062 is transient: it is worth another "
                         "try -- but the throttle decides HOW LONG")
        self.assertEqual("dead_key", classify(Exception("Error code: 401")),
                         "a refused credential is still dead")
        self.assertEqual("periodic", classify(Exception("Error code: 402")),
                         "an exhausted window is still periodic")
        self.assertEqual("permanent",
                         classify(Exception("Error code: 400 - bad request")),
                         "a bad request is still permanent")

    def test_the_whole_company_pauses_when_the_provider_says_no(self) -> None:
        """The penalty sits on the SHARED throttle.

        One agent discovers the limit; every other agent waits too --
        because the limit belongs to the KEY, not to the agent that
        happened to trip over it.
        """
        ProviderThrottle = _must_have("ProviderThrottle")
        with _Env(AGENT_PROVIDER_RPM="1000", AGENT_PROVIDER_RATE_WINDOW="60",
                  AGENT_PROVIDER_MAX_CONCURRENCY="100",
                  AGENT_THROTTLE_MAX_WAIT="10",
                  AGENT_RATE_LIMIT_BACKOFF="0.4"):
            throttle = ProviderThrottle("minimax")

            async def _both() -> tuple[float, float]:
                started = time.monotonic()
                backoff = asyncio.create_task(
                    throttle.back_off_after_rate_limit(Exception(THE_LIVE_2062)))
                # The other agent arrives WHILE the company is pausing.
                await asyncio.sleep(0.05)
                other_started = time.monotonic()
                slot = await throttle.acquire()
                waited = time.monotonic() - other_started
                slot.release()
                await backoff
                return time.monotonic() - started, waited

            backoff, waited = asyncio.run(_both())
        self.assertGreaterEqual(
            backoff, 0.3,
            "the client must WAIT after the provider refused the rate -- "
            "the old code answered a 429 with a one-second retry")
        self.assertGreaterEqual(
            waited, 0.1,
            "the pause belongs to the whole company: another agent must "
            "wait too, not carry on at full speed")


if __name__ == "__main__":
    unittest.main()
