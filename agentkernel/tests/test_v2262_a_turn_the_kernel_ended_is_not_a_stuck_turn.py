"""v2.2.262: A TURN THE KERNEL ENDED ON PURPOSE IS NOT A STUCK TURN.

    "All this is your garbage, nothing works:"
    (the customer's screen, full of)
    "CEO to OWNER (CEO could not make progress: think_and_act exited via
    stuck detection with no tool calls completed. Auto-failing the
    request.)"

WHAT THE MESSAGE SAID. That the MODEL made no progress and the request
was auto-failed.

WHAT HAD HAPPENED. The kernel had ended the turn ON PURPOSE -- the
script refusal (v2.2.255), the tool cap, the budget guard, the fan-out
being complete -- and the reason was sitting right there in
``_turn_stop_reason``. The run loop published the same words for every
one of them.

Live proof -- the LumiGreet job (8d350c8a), 2026-10-29: 81 of these
messages in one run, and every one of them was a turn the KERNEL had
ended. The customer's screen showed a product that keeps failing; the
log showed a product that keeps deciding, on purpose, and saying so.

So the message says what ACTUALLY happened. The request is still
answered -- the barrier has to complete -- but it is not told the model
made no progress when the kernel is the one that stopped.

A turn that really did stall keeps the old words. That is the case the
message was written for.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel.agent import (_ActResult,  # noqa: E402
                               _unfinished_request_body)


class TestTheMessageSaysWhatHappened(unittest.TestCase):
    def test_a_turn_the_kernel_ended_is_not_reported_as_stuck(self) -> None:
        """THE FIX. The customer's screen."""
        body = _unfinished_request_body(
            "CEO",
            "the worker ran scripts instead of writing its file, after the "
            "kernel refused them once")
        self.assertNotIn("could not make progress", body["text"])
        self.assertNotIn("Auto-failing the request", body["text"])
        self.assertIn("ended the turn", body["text"])
        self.assertIn("refused them once", body["text"])
        self.assertFalse(body.get("stuck"))
        self.assertTrue(body.get("turn_stopped"))

    def test_a_real_stall_keeps_the_old_words(self) -> None:
        """THE FIX. The case the message was written for."""
        body = _unfinished_request_body("CEO", "")
        self.assertIn("could not make progress", body["text"])
        self.assertIn("Auto-failing the request", body["text"])
        self.assertTrue(body.get("stuck"))

    def test_the_result_carries_the_reason(self) -> None:
        """THE FIX. The reason is not lost on the way out."""
        r = _ActResult(new_messages=[], task_complete=False)
        self.assertEqual("", r.turn_stop_reason)
        r2 = _ActResult(new_messages=[], task_complete=False,
                        turn_stop_reason="tool cap hit (4)")
        self.assertEqual("tool cap hit (4)", r2.turn_stop_reason)


if __name__ == "__main__":
    unittest.main()
