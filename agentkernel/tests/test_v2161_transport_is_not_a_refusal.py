"""v2.2.161: A TRANSPORT ERROR IS NOT A REFUSED CREDENTIAL.

Found LIVE on the deployed v2.2.160 build, by the final measurement.

The v2.2.160 run scored five briefs and every one of them came back
``0.000 ... the job did not ship (state: failed)`` -- in twenty-four
minutes, with no timeouts at all. The reason is in the company's log::

    ERROR provider key refused: the minimax API key was refused
    (model MiniMax-M3): Attempted to read or stream some content, but
    the content has already been streamed. For requests, this could be
    due to passing a generator as request content, and then receiving a
    redirect response or a secondary request as part of an
    authentication flow. For responses, this could be due to attempting
    to stream the response content more than once.

**The provider never refused anything.** That is an httpx error, and
httpx's own ADVICE TEXT mentions "an authentication flow" -- and the
classifier's list of "the key was rejected" words contained the bare
word ``authentication``. So a transport failure was read as a refused
credential, and the consequences were catastrophic and immediate:

* the job ENDED -- ``task 8fd60762 FAILED: the provider refused the
  credential`` -- five times, in ninety seconds each;
* the provider was BLOCKED, so the whole company stopped;
* the OWNER WAS TOLD THEIR KEY WAS DEAD.

And the key was fine. A probe against the same provider, in the same
container, seconds later: *"the call answered in 2.1s ... VERDICT: the
quota window is OPEN"*.

Two defects, and the second one is the reason the first one was so
expensive:

1. **The classifier read a REFUSAL out of a message that merely
   mentioned authentication.** The phrase list now holds the provider's
   REFUSAL words, and the transport question is asked BEFORE the phrase
   lists.
2. **The body and the SDK's iterator are mutually exclusive.**
   ``_read_stream_frames`` read the response body AND, when that came
   back empty, went on to iterate the same stream. httpx refuses to
   read a response it has already streamed, so the second read raised
   the very error the first read had swallowed -- and THAT is what the
   classifier was handed.

The old cases must keep working: a real 401 is still a dead key, a real
402 is still a periodic limit, and a rate limit is still transient.
"""
import asyncio
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel.model_client import (RealModelClient,
                                      classify_provider_error)  # noqa: E402

#: httpx's own message, verbatim from the deployed product's log.
HTTPX_STREAMED = (
    "Attempted to read or stream some content, but the content has "
    "already been streamed. For requests, this could be due to passing "
    "a generator as request content, and then receiving a redirect "
    "response or a secondary request as part of an authentication flow."
    "For responses, this could be due to attempting to stream the "
    "response content more than once."
)


class _FakeStatus(Exception):
    """An error that carries an HTTP status, the way the SDK does."""

    def __init__(self, message: str, status_code: int) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.response = None


class _FakeResponse:
    def __init__(self, body: bytes = b"", consumed: bool = False) -> None:
        self._body = body
        self._consumed = consumed
        self.reads = 0

    async def aread(self) -> bytes:
        self.reads += 1
        if self._consumed:
            raise RuntimeError(HTTPX_STREAMED)
        return self._body


class _FakeStream:
    """The SDK's Stream: a response plus an iterator over the frames."""

    def __init__(self, response: _FakeResponse, frames: list) -> None:
        self.response = response
        self._frames = frames
        self.iterated = False

    def __aiter__(self):
        async def _gen():
            self.iterated = True
            for f in self._frames:
                yield f

        return _gen()


class TestATransportErrorIsNotARefusal(unittest.TestCase):
    """THE live defect: httpx's advice text read as a dead key."""

    def test_the_httpx_stream_error_is_transient(self) -> None:
        self.assertEqual(
            classify_provider_error(RuntimeError(HTTPX_STREAMED)),
            "transient",
            "a request whose content was already streamed is not a "
            "refused credential")

    def test_a_message_that_mentions_authentication_is_not_a_dead_key(self) -> None:
        """The word alone must never be a refusal."""
        for text in (
            "a secondary request as part of an authentication flow",
            "authentication failed to reach the provider",
            "the connection was closed during the authentication handshake",
        ):
            self.assertNotEqual(
                classify_provider_error(RuntimeError(text)),
                "dead_key",
                "%r must not be read as a refused credential" % (text,))

    def test_a_refusal_still_is_a_dead_key(self) -> None:
        """The old case: the provider really refused the key."""
        self.assertEqual(
            classify_provider_error(
                _FakeStatus("invalid_api_key", 401)),
            "dead_key")
        self.assertEqual(
            classify_provider_error(
                _FakeStatus("Authentication error", 403)),
            "dead_key")
        self.assertEqual(
            classify_provider_error(
                RuntimeError("invalid_api_key")),
            "dead_key")
        self.assertEqual(
            classify_provider_error(
                RuntimeError("authentication_error")),
            "dead_key")


class TestTheOldVerdictsStillHold(unittest.TestCase):
    """A change that widens a feature must also prove the old case works."""

    def test_a_payment_refusal_is_still_periodic(self) -> None:
        self.assertEqual(
            classify_provider_error(
                _FakeStatus("insufficient_balance_error", 402)),
            "periodic")
        self.assertEqual(
            classify_provider_error(
                RuntimeError("The Token Plan usage limit has been reached")),
            "periodic")

    def test_a_rate_limit_is_still_transient(self) -> None:
        self.assertEqual(
            classify_provider_error(
                _FakeStatus("rate limit", 429)),
            "transient")
        self.assertEqual(
            classify_provider_error(RuntimeError("rate limit exceeded")),
            "transient")

    def test_a_bad_request_is_still_permanent(self) -> None:
        self.assertEqual(
            classify_provider_error(
                _FakeStatus("bad request", 400)),
            "permanent")

    def test_an_unknown_model_is_still_not_a_dead_key(self) -> None:
        from agentkernel.model_client import is_unknown_model_error
        self.assertTrue(is_unknown_model_error(
            RuntimeError("unknown model 'x' (2013)")))
        self.assertNotEqual(
            classify_provider_error(RuntimeError("unknown model 'x' (2013)")),
            "dead_key")


class TestTheBodyAndTheIteratorAreExclusive(unittest.TestCase):
    """The second defect: reading the body AND iterating the stream."""

    def _frames(self, stream) -> list:
        loop = asyncio.new_event_loop()
        try:
            return loop.run_until_complete(
                RealModelClient._read_stream_frames(stream))
        finally:
            loop.close()

    def test_a_consumed_body_does_not_get_read_twice(self) -> None:
        """The read failed: the SDK's iterator is the way, not aread()."""
        response = _FakeResponse(consumed=True)
        stream = _FakeStream(response, [{"choices": [{"delta": {"content": "hi"}}]}])
        frames = self._frames(stream)
        self.assertEqual(len(frames), 1,
                         "the SDK's iterator must still be used")
        self.assertEqual(response.reads, 1,
                         "the body must not be read a second time")

    def test_an_empty_body_is_not_followed_by_the_iterator(self) -> None:
        """The body was read and it was empty: the stream is consumed."""
        response = _FakeResponse(body=b"")
        stream = _FakeStream(response, [{"choices": [{"delta": {"content": "hi"}}]}])
        frames = self._frames(stream)
        self.assertEqual(frames, [],
                         "a consumed response must not be iterated")
        self.assertFalse(stream.iterated,
                         "httpx refuses to read a response it has already "
                         "streamed")

    def test_a_real_body_is_used(self) -> None:
        """The ordinary case still works."""
        response = _FakeResponse(body=b'{"choices": [{"message": {}}]}')
        stream = _FakeStream(response, [])
        frames = self._frames(stream)
        self.assertEqual(len(frames), 1)
        self.assertFalse(stream.iterated)


if __name__ == "__main__":
    unittest.main()
