"""v2.2.143: a provider that says "your plan is exhausted" is HEARD.

(v2.2.145: the verdict word moved from "dead key" to "periodic" -- an
exhausted plan window resets by itself. See the note in the class
below. Everything this file proves about the WIRE is unchanged.)

The live proof that this file exists is the MiniMax account's own
answer, captured from the deployed product on 2026-10-24::

    HTTP 402
    {"type": "error",
     "error": {"type": "insufficient_balance_error",
               "message": "The Token Plan usage limit has been reached. To
                           avoid interruption, please upgrade your plan or
                           buy credits and turn on auto consumption. (2067)",
               "http_code": "402"},
     "request_id": "072bce983d168e703177240eae2eb91d"}

v2.2.141 taught the kernel to read a refusal of the CREDENTIAL as a
dead key -- 401, 403, out of quota -- so the owner is paged once per
outage and the provider is blocked instead of being called again. This
provider says the same thing in its own words, and the classifier did
not hear it:

* 402 was not in ``DEAD_KEY_STATUS`` (it was 401 and 403 only);
* the provider's code is ``insufficient_balance_error`` -- the
  underscore form -- and the list had ``insufficient balance`` with a
  SPACE, so it did not match;
* its message ("The Token Plan usage limit has been reached ... upgrade
  your plan or buy credits") was in no list at all.

So the answer was classified **"permanent"**. The turn ended (it was
not retried, which is why the account was not drained further), but the
provider was NOT blocked and the owner was NOT told -- so every job
after it made the same doomed call, and nobody knew why. On the
deployed product the symptom was a job that sat there for ninety
minutes and a machine with hundreds of half-open connections to the
provider.

The fix is one list, in one place: the classifier learns the payment
wording the provider actually uses.

And the old cases are proved here too, because the company runs on ONE
provider: a false "dead key" reading would block the whole company. A
rate limit is still transient and still retried.
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import unittest
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel.model_client import (  # noqa: E402
    RealModelClient,
    classify_provider_error,
)
from test_provider_faults import _Faults, _completion, _status  # noqa: E402
from test_v2141_dead_key import (  # noqa: E402
    _DeadKeyTestBase,
    _provider_faults,
)

#: The body the provider actually sent, verbatim (the request id and all).
_PAYMENT_BODY: dict[str, Any] = {
    "type": "error",
    "error": {
        "type": "insufficient_balance_error",
        "message": ("The Token Plan usage limit has been reached. To avoid "
                    "interruption, please upgrade your plan or buy credits "
                    "and turn on auto consumption. (2067)"),
        "http_code": "402",
    },
    "request_id": "072bce983d168e703177240eae2eb91d",
}

#: The same thing, as a transport fault.
_PAYMENT_REFUSED = _status(402, _PAYMENT_BODY)

#: A plain rate limit. The OLD case: worth retrying, and NOT a dead key.
_RATE_LIMITED = _status(429, {
    "error": {
        "message": ("Rate limit reached for MiniMax-M3 in requests per min. "
                    "Limit: 1000, Used: 1000."),
        "type": "requests",
        "param": None,
        "code": "rate_limit_exceeded",
    },
})


def _sdk_error(status: int, body: dict[str, Any]) -> BaseException:
    """The exception the OpenAI SDK raises for that response.

    Built from the real SDK, so the classifier sees the real object --
    the real ``status_code`` and the real ``body`` -- instead of a
    string that happens to look like the provider's answer.
    """
    import httpx
    from openai import APIStatusError

    request = httpx.Request("POST", "https://api.minimax.io/v1/chat/completions")
    response = httpx.Response(status, request=request, json=body)
    return APIStatusError(
        f"Error code: {status} - {json.dumps(body)}",
        response=response, body=body,
    )


class TestThePaymentRefusalIsAPeriodicLimit(unittest.TestCase):
    """The classifier, against the provider's real body.

    v2.2.145 UPDATE. The VERDICT WORD moved, and the owner's rule is
    why:

        "some providers have daily weekly and monthly limits so when
         requests are made if an api key comes back on its own then it
         should be fine to keep going keep that in mind."

    A 402 "The Token Plan usage limit has been reached" is a WINDOW
    that resets, not a key that broke. v2.2.143 read it as a dead key
    (which was a real improvement over "permanent" -- the provider was
    blocked and the owner was told), and v2.2.144 then ended the JOB on
    it, which killed work that had nothing wrong with it.

    So the verdict is now "periodic". Everything this file proves
    about the WIRE is unchanged: the provider's wording is recognised,
    the provider is blocked, the owner is told, exactly one request
    goes out, and one page per outage. The JOB's fate is proved in
    ``test_v2145_periodic_limit.py``.
    """

    def test_the_providers_own_wording_is_a_periodic_limit(self) -> None:
        """THE gap: the 402 the provider actually sends.

        Before this the verdict was "permanent": the turn ended, but
        the provider was never blocked and the owner was never told.
        """
        exc = _sdk_error(402, _PAYMENT_BODY)
        self.assertEqual(
            classify_provider_error(exc), "periodic",
            f"the provider's own payment refusal was read as "
            f"{classify_provider_error(exc)!r}",
        )

    def test_a_402_is_a_periodic_limit_whatever_the_body_says(self) -> None:
        """402 is Payment Required. The status alone says it."""
        exc = _sdk_error(402, {"error": {"message": "nothing useful"}})
        self.assertEqual(
            classify_provider_error(exc), "periodic",
            "a 402 was not read as a periodic limit",
        )

    def test_the_payment_code_alone_is_a_periodic_limit(self) -> None:
        """Even without the 402, the provider's code says it."""
        exc = _sdk_error(400, {
            "error": {"type": "insufficient_balance_error",
                      "message": "no balance"}})
        self.assertEqual(
            classify_provider_error(exc), "periodic",
            "the provider's own error code was not read as a periodic limit",
        )

    def test_the_payment_message_alone_is_a_periodic_limit(self) -> None:
        """And so does its message -- which is what a human would read."""
        exc = _sdk_error(400, {
            "error": {"type": "something_new",
                      "message": ("The Token Plan usage limit has been reached. "
                                  "Please upgrade your plan or buy credits and "
                                  "turn on auto consumption.")}})
        self.assertEqual(
            classify_provider_error(exc), "periodic",
            "the provider's own sentence was not read as a periodic limit",
        )


class TestTheOldCasesStillWork(unittest.TestCase):
    """A change that WIDENS a feature must also prove the old case.

    The company runs on ONE provider, so a false "dead key" reading
    blocks the whole company. A rate limit is still transient.
    """

    def test_a_plain_rate_limit_is_still_transient(self) -> None:
        exc = _sdk_error(429, {
            "error": {"message": ("Rate limit reached for MiniMax-M3 in "
                                  "requests per min. Limit: 1000, Used: 1000."),
                      "type": "requests",
                      "code": "rate_limit_exceeded"}})
        self.assertEqual(
            classify_provider_error(exc), "transient",
            "a rate limit was read as a dead key",
        )

    def test_a_500_is_still_transient(self) -> None:
        exc = _sdk_error(500, {"error": {"message": "upstream is down"}})
        self.assertEqual(
            classify_provider_error(exc), "transient",
            "a 500 was read as a dead key",
        )

    def test_a_400_is_still_permanent(self) -> None:
        exc = _sdk_error(400, {"error": {"message": "bad request"}})
        self.assertEqual(
            classify_provider_error(exc), "permanent",
            "a 400 was read as a dead key",
        )

    def test_a_quota_that_is_exhausted_is_still_a_periodic_limit(self) -> None:
        """The v2.2.141 case, re-read: out of quota is a WINDOW.

        It is still NOT transient (a retry inside the window cannot
        succeed) and it is still not a dead key (the window resets).
        """
        exc = _sdk_error(429, {
            "error": {"message": ("You exceeded your current quota, please "
                                  "check your plan and billing details."),
                      "type": "insufficient_quota",
                      "code": "insufficient_quota"}})
        self.assertEqual(
            classify_provider_error(exc), "periodic",
            "an exhausted quota stopped being recognised",
        )


class TestAPaymentRefusalStopsTheRequests(_DeadKeyTestBase):
    """And the machinery of v2.2.141 acts on it."""

    def test_the_payment_refusal_costs_exactly_one_request(self) -> None:
        """One refusal, one request -- not four, and not twelve."""
        os.environ["AGENT_CALL_RETRIES"] = "4"
        faults = _Faults([_PAYMENT_REFUSED])
        with _provider_faults(faults) as f:
            agent = self._agent()
            result = asyncio.run(agent.think_and_act(self._event()))
        self.assertEqual(
            len(f.calls), 1,
            "the kernel kept forcing requests against an account that has "
            "no balance",
        )
        self.assertFalse(result.task_complete,
                         "a turn with no answer must not claim it finished")

    def test_the_owner_is_told_the_account_cannot_pay(self) -> None:
        """If an API key is not working, FLAG it and say so."""
        os.environ["AGENT_CALL_RETRIES"] = "4"
        faults = _Faults([_PAYMENT_REFUSED])
        with _provider_faults(faults):
            agent = self._agent()
            asyncio.run(agent.think_and_act(self._event()))
        text = self._ping_text().lower()
        self.assertTrue(self._pings(), "the owner was never told")
        self.assertIn("minimax", text,
                      f"the owner was not told WHICH provider: {text}")

    def test_the_outage_is_counted(self) -> None:
        os.environ["AGENT_CALL_RETRIES"] = "4"
        faults = _Faults([_PAYMENT_REFUSED])
        with _provider_faults(faults):
            agent = self._agent()
            asyncio.run(agent.think_and_act(self._event()))
        # v2.2.145. The payment refusal is the PERIODIC verdict now, so
        # it is counted by the periodic counter. The outage is counted
        # exactly once either way -- what changed is which kind of
        # outage it is.
        self.assertEqual(
            self.bus.crutch_counters.get("provider_periodic_limit"), 1,
            "the payment refusal was not counted as a periodic limit",
        )
        self.assertEqual(
            self.bus.crutch_counters.get("provider_dead_key", 0), 0,
            "the payment refusal was counted as a dead key",
        )

    def test_the_next_job_puts_no_request_on_the_wire(self) -> None:
        """THE point of blocking the provider.

        An exhausted account will refuse every call, so the second job
        must not make one: it costs the customer money and cannot
        succeed.
        """
        os.environ["AGENT_CALL_RETRIES"] = "4"
        faults = _Faults([_PAYMENT_REFUSED])
        with _provider_faults(faults) as f:
            agent = self._agent()
            asyncio.run(agent.think_and_act(self._event()))
            after_first = len(f.calls)
            second = self._agent()
            asyncio.run(second.think_and_act(self._event()))
        self.assertEqual(after_first, 1,
                         "the first job should have cost exactly one request")
        self.assertEqual(
            len(f.calls), 1,
            "the second job put another request on the wire for an account "
            "that has no balance",
        )

    def test_the_owner_is_told_once_per_outage(self) -> None:
        os.environ["AGENT_CALL_RETRIES"] = "4"
        faults = _Faults([_PAYMENT_REFUSED])
        with _provider_faults(faults):
            agent = self._agent()
            asyncio.run(agent.think_and_act(self._event()))
            second = self._agent()
            asyncio.run(second.think_and_act(self._event()))
        self.assertEqual(
            len(self._pings()), 1,
            "the operator was paged more than once for one outage",
        )


if __name__ == "__main__":
    unittest.main()
