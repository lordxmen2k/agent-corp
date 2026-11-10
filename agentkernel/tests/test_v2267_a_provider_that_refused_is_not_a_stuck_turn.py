"""v2.2.267: A PROVIDER THAT REFUSED IS NOT A STUCK TURN.

    "OWNER to CEO - request
     CEO to OWNER
     (CEO could not make progress: think_and_act exited via stuck
     detection with no tool calls completed. Auto-failing the request.)"

WHAT THE MESSAGE SAID. That the model made no progress, that the turn
was detected as stuck, and that the request was AUTO-FAILED.

WHAT HAD HAPPENED. The provider refused the call -- the minimax
account was out of plan quota (HTTP 402) -- so the kernel PARKED the
job (v2.2.145) and resumed it by itself. Nothing was stuck, and
nothing was failed.

Live proof -- the LumiGreet job (8d350c8a), 2026-10-29. The
Programmer's turns were all refused with HTTP 402 and EVERY one of
them was published to the owner with the words above. The customer
pasted that message and called it garbage.

THE TWO FACTS ARE DIFFERENT. The REASON says why the turn ended. The
OUTCOME says what happens to the request now:

* the account is out of quota  -> the job is parked and resumes itself
* the credential was refused    -> the job ends

Without the outcome, both were told the same way, and the one that
was a WINDOW was told it had been auto-failed.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel.agent import (Agent,  # noqa: E402
                               _ActResult,
                               _provider_refusal_reason,
                               _unfinished_request_body)
from agentkernel.model_client import ProviderKeyDead  # noqa: E402


class _Stub:
    """The three attributes the helper touches."""

    _turn_stopped = False
    _turn_stop_reason = None
    _turn_outcome = None


class TestTheReasonAndTheOutcome(unittest.TestCase):
    def test_a_refused_credential_says_the_credential_was_refused(self) -> None:
        """THE FIX. The reason carries the cause."""
        exc = ProviderKeyDead("minimax", model="MiniMax-M3.1-Flash",
                              detail="the token plan limit",
                              status=401, verdict="dead_key")
        reason = _provider_refusal_reason(exc, "dead_key")
        self.assertIn("minimax", reason)
        self.assertIn("401", reason)
        self.assertIn("refused", reason)

    def test_an_exhausted_quota_says_the_quota_is_exhausted(self) -> None:
        """THE FIX. The reason carries the cause."""
        exc = ProviderKeyDead("minimax", model="MiniMax-M3.1-Flash",
                              detail="the token plan usage limit",
                              status=402, verdict="periodic")
        reason = _provider_refusal_reason(exc, "periodic")
        self.assertIn("minimax", reason)
        self.assertIn("402", reason)
        self.assertIn("quota", reason)

    def test_the_outcome_is_told(self) -> None:
        """THE FIX. The customer is told what happens to the request."""
        body = _unfinished_request_body(
            "Programmer",
            "the minimax account is out of quota for now (HTTP 402)",
            "the job is parked and the kernel resumes it by itself when "
            "the provider answers again")
        self.assertIn("out of quota", body["text"])
        self.assertIn("parked", body["text"])
        self.assertNotIn("could not make progress", body["text"])
        self.assertNotIn("Auto-failing the request", body["text"])
        self.assertFalse(body.get("stuck"))

    def test_a_dead_credential_is_not_told_the_next_turn_picks_it_up(self) -> None:
        """THE FIX. A job whose credential was refused ENDS."""
        body = _unfinished_request_body(
            "CEO",
            "the minimax credential was refused (HTTP 401)",
            "the job ends, because the provider cannot be asked any more")
        self.assertIn("the job ends", body["text"])
        self.assertNotIn("the next turn picks it up", body["text"])
        self.assertNotIn("could not make progress", body["text"])

    def test_a_real_stall_keeps_the_old_words(self) -> None:
        """THE FIX. The case the message was written for."""
        body = _unfinished_request_body("CEO", "")
        self.assertIn("could not make progress", body["text"])
        self.assertIn("Auto-failing the request", body["text"])
        self.assertTrue(body.get("stuck"))


class TestTheTurnEndsWithTheReason(unittest.TestCase):
    def test_the_turn_carries_the_reason_and_the_outcome(self) -> None:
        """THE FIX. The reason is not lost on the way out."""
        stub = _Stub()
        result = Agent._end_turn_with_reason(
            stub,
            "the minimax account is out of quota for now (HTTP 402)",
            "the job is parked and the kernel resumes it by itself")
        self.assertIsInstance(result, _ActResult)
        self.assertEqual("the minimax account is out of quota for now "
                         "(HTTP 402)", result.turn_stop_reason)
        self.assertEqual("the job is parked and the kernel resumes it "
                         "by itself", result.turn_outcome)
        self.assertEqual(result.turn_stop_reason, stub._turn_stop_reason)
        self.assertEqual(result.turn_outcome, stub._turn_outcome)

    def test_the_message_the_run_loop_publishes(self) -> None:
        """THE FIX. The end-to-end words, from the result to the body."""
        stub = _Stub()
        result = Agent._end_turn_with_reason(
            stub,
            "the minimax account is out of quota for now (HTTP 402)",
            "the job is parked and the kernel resumes it by itself when "
            "the provider answers again")
        body = _unfinished_request_body("Programmer", result.turn_stop_reason,
                                        result.turn_outcome)
        self.assertIn("ended the turn", body["text"])
        self.assertIn("out of quota", body["text"])
        self.assertIn("parked", body["text"])
        self.assertNotIn("could not make progress", body["text"])
        self.assertNotIn("Auto-failing the request", body["text"])


if __name__ == "__main__":
    unittest.main()
