"""v2.2.342: THE STATUS DECIDES FIRST, AND A PHRASE NEVER OVERRULES IT.

Live proof -- the owner's own local LM Studio server, 2026-11-24.

The local server is llama.cpp launched as `--ctx-size 16384 --parallel 4
--kv-unified`: FOUR slots sharing ONE 16,384-token context. Two agents asked it
at the same moment, and the one whose neighbour was holding part of that
context was refused with HTTP 500 and the plain-text body "Context size has
been exceeded."

Then the same prompts -- 13,650 / 20,774 / 18,246 characters, sent one at a
time through a logging proxy -- all came back 200. The prompt was never too
big. The SERVER's shared context was partly used, and it said so with the
same words it uses for a prompt that genuinely does not fit.

That is the whole defect. A phrase is evidence of what a server SAID; it
is not a verdict, and a verdict may not overrule the status the server
actually sent.

* A 4xx overflow -- the real thing, llama.cpp's own JSON body -- stays
  PERMANENT: the request is wrong, and repeating it repeats the mistake.
* A 5xx -- the server's own state -- is TRANSIENT: the request may well
  work the next time, so it is worth retrying.
* A message with NO status at all falls to the phrase.

v2.2.341 put the phrase check BEFORE the status rule, which made a busy
slot fatal and killed work that was only waiting for the server to free
up. This file is the proof that the shipping build no longer does that.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel.model_client import classify_provider_error  # noqa: E402

#: The exact body llama.cpp's OpenAI-compatible server sends for a prompt
#: that genuinely does not fit the window. Measured, not imagined.
REAL_OVERFLOW_400 = (
    'Error code: 400 - {"error":{"code":400,"message":"request (20452 '
    'tokens) exceeds the available context size (16384 tokens)",'
    '"type":"exceed_context_size_error"}}'
)

#: The exact body the SAME server sends when its shared context is partly
#: used by a neighbour.
BUSY_SLOT_500 = (
    "Error code: 500 - Context size has been exceeded. "
    "Increase the context size or enable context shift"
)


class TestTheStatusDecidesFirst(unittest.TestCase):
    def test_a_busy_slot_500_is_transient(self) -> None:
        """THE DEFECT. A busy slot is the server's state, not a bad request.

        On the v2.2.341 tree this returns "permanent": the phrase check
        ran BEFORE the status rule, so the 500 was overruled by a phrase
        and work that was only waiting for the server to free up was
        killed. Here it must be transient, so it is retried.
        """
        exc = Exception(BUSY_SLOT_500)
        self.assertEqual(
            classify_provider_error(exc), "transient",
            "a busy server slot was filed as a fatal mistake")

    def test_a_real_overflow_400_is_still_permanent(self) -> None:
        """THE OLD CASE STILL WORKS. A prompt that does not fit is fatal.

        This is the genuine refusal -- llama.cpp's own JSON body with the
        token counts in it. The status rule has always called a 400
        permanent, and it still does: repeating a too-big request repeats
        the mistake.
        """
        exc = Exception(REAL_OVERFLOW_400)
        self.assertEqual(
            classify_provider_error(exc), "permanent",
            "a prompt that genuinely does not fit must not be retried")

    def test_a_plain_500_is_still_transient(self) -> None:
        """THE OLD CASE STILL WORKS. A 500 with no other reason is a hiccup."""
        exc = Exception("Error code: 500 - internal server error")
        self.assertEqual(classify_provider_error(exc), "transient")

    def test_the_phrase_with_no_status_is_permanent(self) -> None:
        """NO STATUS, NO OTHER EVIDENCE. The phrase is all there is.

        The rule still has teeth for a message that carries no status at
        all: if the only thing the provider said is that the context did
        not fit, then the request is wrong.
        """
        exc = Exception("Context size has been exceeded.")
        self.assertEqual(
            classify_provider_error(exc), "permanent",
            "a context refusal with no status must not be retried forever")

    def test_a_rate_limit_is_still_transient(self) -> None:
        """THE OLD CASE STILL WORKS. 429 is worth retrying."""
        exc = Exception("Error code: 429 - rate limit exceeded")
        self.assertEqual(classify_provider_error(exc), "transient")

    def test_a_refused_key_is_still_dead(self) -> None:
        """THE OLD CASE STILL WORKS. 401 ends the job."""
        exc = Exception("Error code: 401 - invalid api key")
        self.assertEqual(classify_provider_error(exc), "dead_key")

    def test_an_empty_plan_is_still_periodic(self) -> None:
        """THE OLD CASE STILL WORKS. 402 parks the job."""
        exc = Exception("Error code: 402 - insufficient balance")
        self.assertEqual(classify_provider_error(exc), "periodic")


if __name__ == "__main__":
    unittest.main()
