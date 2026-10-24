"""v2.2.132: the trace of a call, and the answer as it is written.

v2.2.132. The dashboard could show that a job ran and what it produced.
It could not show WHY: there was no record of which model answered, how
many tokens that cost, how long it took, or which tool call failed.
LangSmith has that record. We did not.

These are the regression net for the two things that were missing:

  * a SPAN per model call -- with the model, the token counts and the
    duration -- and a span per tool call, durable on disk;
  * a STREAMED answer that is the SAME answer the ordinary call gives,
    and a provider that cannot stream still yielding the text.

They fail on the old code: there was no ``agentkernel.tracing`` at all,
so the first import fails, and the streaming path did not exist.

The provider is faked at the TRANSPORT -- the lowest HTTP layer the
OpenAI SDK sends through -- so the real SDK, the real model client, the
real chunk parsing and the real span writing all run. Nothing above the
socket is faked.
"""
from __future__ import annotations

import asyncio
import contextlib
import importlib
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel import tracing  # noqa: E402
from agentkernel.model_client import (ModelResponse, RealModelClient,  # noqa: E402
                                      StreamChunk)

COMPANY_ID = "co-trace"
TASK_ID = "task-trace"


# ---------- the scripted provider ----------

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


def _completion(text: str, prompt_tokens: int = 13,
                completion_tokens: int = 5) -> dict[str, Any]:
    """A well-formed OpenAI/MiniMax chat completion."""
    return {
        "id": "chatcmpl-trace",
        "object": "chat.completion",
        "created": 0,
        "model": "MiniMax-M3",
        "choices": [{
            "index": 0,
            "message": {"role": "assistant", "content": text},
            "finish_reason": "stop",
        }],
        "usage": {"prompt_tokens": prompt_tokens,
                  "completion_tokens": completion_tokens,
                  "total_tokens": prompt_tokens + completion_tokens},
    }


def _sse(pieces: list[str], prompt_tokens: int = 13,
         completion_tokens: int = 5) -> str:
    """The provider's stream, in the OpenAI chunk shape.

    MiniMax's chatcompletion_v2 streams the same ``delta.content``
    shape; its ANSWER shape uses ``message.content``. The kernel reads
    both, and the tests below prove it.
    """
    frames: list[dict[str, Any]] = []
    for piece in pieces:
        frames.append({
            "id": "chatcmpl-trace",
            "object": "chat.completion.chunk",
            "created": 0,
            "model": "MiniMax-M3",
            "choices": [{"index": 0, "delta": {"content": piece},
                         "finish_reason": None}],
        })
    frames.append({
        "id": "chatcmpl-trace",
        "object": "chat.completion.chunk",
        "created": 0,
        "model": "MiniMax-M3",
        "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": prompt_tokens,
                  "completion_tokens": completion_tokens},
    })
    return "".join("data: " + json.dumps(f) + "\n\n" for f in frames) + "data: [DONE]\n\n"


@contextlib.contextmanager
def _provider(answer: str = "the answer", pieces: list[str] | None = None,
              prompt_tokens: int = 13, completion_tokens: int = 5):
    """A provider that answers, streamed or not."""
    calls: list[dict[str, Any]] = []

    patches = []
    for _mod, cls in _transport_candidates():
        async def handler(self, request, _mod=_mod):
            await request.aread()
            body = request.content.decode("utf-8", errors="replace")
            streaming = '"stream":true' in body.replace(" ", "")
            calls.append({"url": str(request.url), "stream": streaming,
                          "body": body})
            # A call that takes a moment, so the duration is a real number
            # and not a rounding error.
            await asyncio.sleep(0.005)
            if streaming:
                payload = _sse(pieces if pieces is not None else [answer],
                               prompt_tokens, completion_tokens)
                return _mod.Response(200, content=payload.encode("utf-8"),
                                     headers={"content-type": "text/event-stream"},
                                     request=request)
            return _mod.Response(200, json=_completion(answer, prompt_tokens,
                                                        completion_tokens),
                                 request=request)
        patches.append(mock.patch.object(cls, "handle_async_request", handler))
    for patch in patches:
        patch.start()
    try:
        yield calls
    finally:
        for patch in patches:
            patch.stop()


async def _collect(stream) -> list[StreamChunk]:
    out: list[StreamChunk] = []
    async for chunk in stream:
        out.append(chunk)
    return out


# ---------- the tests ----------

class _TraceTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self._old: dict[str, str | None] = {}
        for name, value in (
            ("AGENT_CORP_DATA", self.tmp.name),
            ("MINIMAX_API_KEY", "test-key-not-a-real-one"),
            ("MINIMAX_BASE_URL", "https://api.minimax.invalid/v1"),
            ("COMPANY_ID", ""),
            ("AGENT_CORP_TASK_ID", ""),
        ):
            self._old[name] = os.environ.get(name)
            if value:
                os.environ[name] = value
            else:
                os.environ.pop(name, None)

    def tearDown(self) -> None:
        for name, value in self._old.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value
        self.tmp.cleanup()

    def _call(self, client: RealModelClient, **kwargs: Any):
        return asyncio.run(client.call(
            "MiniMax-M3", [{"role": "user", "content": "write the brief"}],
            role=kwargs.pop("role", "Copywriter"),
            task_id=kwargs.pop("task_id", TASK_ID),
            company_id=kwargs.pop("company_id", COMPANY_ID),
            **kwargs,
        ))


class TestAModelCallIsTraced(_TraceTestCase):
    """A model call leaves a span behind: the model, the tokens, the time."""

    def test_the_span_records_the_model_the_tokens_and_the_duration(self) -> None:
        with _provider("the answer", prompt_tokens=13, completion_tokens=5):
            resp = self._call(RealModelClient())

        self.assertEqual(resp.text, "the answer")
        spans = tracing.spans_for_task(COMPANY_ID, TASK_ID)
        self.assertEqual(len(spans), 1,
                         "the model call left no span behind")
        span = spans[0]
        self.assertEqual(span["kind"], "model_call")
        self.assertEqual(span["model"], "MiniMax-M3")
        self.assertEqual(span["role"], "Copywriter")
        self.assertEqual(span["task_id"], TASK_ID)
        self.assertEqual(span["company_id"], COMPANY_ID)
        self.assertEqual(span["input_tokens"], 13)
        self.assertEqual(span["output_tokens"], 5)
        self.assertGreater(span["duration_ms"], 0.0,
                           "the span did not record how long the call took")
        self.assertFalse(span["failed"])
        self.assertEqual(span["error"], "")

    def test_the_span_survives_a_restart(self) -> None:
        """The span is on disk, not in a memory that dies with the process."""
        with _provider("the answer"):
            self._call(RealModelClient())

        directory = (Path(self.tmp.name) / "companies" / COMPANY_ID
                     / "traces" / TASK_ID)
        self.assertTrue(directory.is_dir(),
                        f"the span was not written to {directory}")
        written = sorted(directory.glob("*.json"))
        self.assertEqual(len(written), 1)
        with written[0].open(encoding="utf-8") as f:
            span = json.load(f)
        self.assertEqual(span["model"], "MiniMax-M3")
        self.assertEqual(span["input_tokens"], 13)

    def test_a_failed_call_says_so(self) -> None:
        """A call that failed is a span that says it failed."""
        client = RealModelClient()

        async def boom(*_args, **_kwargs):
            raise RuntimeError("the provider exploded")

        with mock.patch.object(client, "_call_minimax", boom):
            with self.assertRaises(RuntimeError):
                self._call(client)
        spans = tracing.spans_for_task(COMPANY_ID, TASK_ID)
        self.assertEqual(len(spans), 1)
        self.assertTrue(spans[0]["failed"])
        self.assertIn("the provider exploded", spans[0]["error"])


class TestAToolCallIsTraced(_TraceTestCase):
    """A tool call leaves a span behind too."""

    def test_the_span_records_the_tool_the_role_and_the_duration(self) -> None:
        async def write_file(args, ctx):
            return {"ok": True, "path": args.get("path")}

        result = asyncio.run(tracing.tool_call(
            "write_file", write_file, {"path": "jobs/x/out.md"}, None,
            role="Copywriter", task_id=TASK_ID, company_id=COMPANY_ID))
        self.assertEqual(result, {"ok": True, "path": "jobs/x/out.md"})

        spans = tracing.spans_for_task(COMPANY_ID, TASK_ID)
        self.assertEqual(len(spans), 1)
        span = spans[0]
        self.assertEqual(span["kind"], "tool_call")
        self.assertEqual(span["name"], "write_file")
        self.assertEqual(span["role"], "Copywriter")
        self.assertEqual(span["task_id"], TASK_ID)
        self.assertEqual(span["company_id"], COMPANY_ID)
        self.assertFalse(span["failed"])
        self.assertGreaterEqual(span["duration_ms"], 0.0)

    def test_a_tool_that_raises_is_a_span_that_failed(self) -> None:
        async def broken(args, ctx):
            raise RuntimeError("the disk is full")

        with self.assertRaises(RuntimeError):
            asyncio.run(tracing.tool_call(
                "write_file", broken, {}, None, role="Copywriter",
                task_id=TASK_ID, company_id=COMPANY_ID))
        spans = tracing.spans_for_task(COMPANY_ID, TASK_ID)
        self.assertEqual(len(spans), 1)
        self.assertTrue(spans[0]["failed"])
        self.assertIn("the disk is full", spans[0]["error"])

    def test_a_tool_that_returns_an_error_is_a_span_that_failed(self) -> None:
        async def refused(args, ctx):
            return {"error": "the deliverable contract forbids that path"}

        result = asyncio.run(tracing.tool_call(
            "write_file", refused, {}, None, role="Copywriter",
            task_id=TASK_ID, company_id=COMPANY_ID))
        self.assertIn("error", result)
        spans = tracing.spans_for_task(COMPANY_ID, TASK_ID)
        self.assertTrue(spans[0]["failed"])
        self.assertIn("forbids", spans[0]["error"])


class TestTheTraceNeverCarriesASecret(_TraceTestCase):
    """A trace is a log. A log is where a secret ends up by accident."""

    def test_a_key_in_an_error_is_redacted(self) -> None:
        async def leaky(args, ctx):
            raise RuntimeError("call failed with api_key=sk-abcdef1234567890")

        with self.assertRaises(RuntimeError):
            asyncio.run(tracing.tool_call(
                "write_file", leaky, {}, None, role="Copywriter",
                task_id=TASK_ID, company_id=COMPANY_ID))
        spans = tracing.spans_for_task(COMPANY_ID, TASK_ID)
        self.assertNotIn("sk-abcdef1234567890", spans[0]["error"])
        self.assertIn("[redacted]", spans[0]["error"])

    def test_a_bearer_token_is_redacted(self) -> None:
        text = tracing.redact("Authorization: Bearer abcdef0123456789")
        self.assertNotIn("abcdef0123456789", text)
        self.assertIn("[redacted]", text)

    def test_the_span_records_no_prompt_and_no_answer(self) -> None:
        """The counts are the fact. The words are the customer's data."""
        with _provider("the secret answer"):
            self._call(RealModelClient())
        spans = tracing.spans_for_task(COMPANY_ID, TASK_ID)
        self.assertNotIn("the secret answer", json.dumps(spans[0]))
        self.assertNotIn("write the brief", json.dumps(spans[0]))


class TestTheAnswerArrivesTheSameWayStreamed(_TraceTestCase):
    """Streaming must not change the answer."""

    def test_the_streamed_text_is_the_ordinary_text(self) -> None:
        client = RealModelClient()
        with _provider("the answer", pieces=["the ", "answer"]):
            ordinary = self._call(client)
            chunks = asyncio.run(_collect(client.stream(
                "MiniMax-M3", [{"role": "user", "content": "write the brief"}],
                role="Copywriter", task_id=TASK_ID, company_id=COMPANY_ID)))
        streamed = "".join(chunk.text for chunk in chunks)
        self.assertEqual(streamed, ordinary.text,
                         "the streamed answer is not the ordinary answer")
        self.assertEqual(streamed, "the answer")

    def test_the_text_arrives_in_pieces(self) -> None:
        client = RealModelClient()
        with _provider("the answer", pieces=["the ", "ans", "wer"]):
            chunks = asyncio.run(_collect(client.stream(
                "MiniMax-M3", [{"role": "user", "content": "write the brief"}],
                role="Copywriter", task_id=TASK_ID, company_id=COMPANY_ID)))
        texts = [chunk.text for chunk in chunks if chunk.text]
        self.assertGreater(len(texts), 1,
                           "the answer did not arrive as it was written")
        self.assertEqual("".join(texts), "the answer")
        self.assertTrue(chunks[-1].done,
                        "the stream never said it was finished")

    def test_the_stream_carries_the_token_counts(self) -> None:
        client = RealModelClient()
        with _provider("the answer", prompt_tokens=21, completion_tokens=9):
            chunks = asyncio.run(_collect(client.stream(
                "MiniMax-M3", [{"role": "user", "content": "write the brief"}],
                role="Copywriter", task_id=TASK_ID, company_id=COMPANY_ID)))
        self.assertEqual(chunks[-1].input_tokens, 21)
        self.assertEqual(chunks[-1].output_tokens, 9)

    def test_a_provider_that_cannot_stream_still_yields_the_text(self) -> None:
        """A provider with no streaming path is NOT an error."""
        client = RealModelClient()

        async def answer(model, messages, tools, temperature, max_tokens):
            return ModelResponse(text="the answer", model=model,
                                 finish_reason="stop")

        with mock.patch.object(client, "_call_google", answer):
            chunks = asyncio.run(_collect(client.stream(
                "gemini-2.5-pro", [{"role": "user", "content": "write"}],
                role="Copywriter", task_id=TASK_ID, company_id=COMPANY_ID)))
        self.assertEqual(len(chunks), 1,
                         "a provider that cannot stream must answer with ONE "
                         "final chunk")
        self.assertEqual(chunks[0].text, "the answer")
        self.assertTrue(chunks[0].done)

    def test_the_answer_assembled_from_the_stream_is_the_ordinary_answer(self) -> None:
        """The agent can take the streamed answer as its answer."""
        client = RealModelClient()
        with _provider("the answer", pieces=["the ", "answer"]):
            ordinary = self._call(client)
            streamed = asyncio.run(client.call_streaming(
                "MiniMax-M3", [{"role": "user", "content": "write the brief"}],
                role="Copywriter", task_id=TASK_ID, company_id=COMPANY_ID))
        self.assertEqual(streamed.text, ordinary.text)
        self.assertEqual(streamed.usage.input_tokens, 13)
        self.assertEqual(streamed.usage.output_tokens, 5)


class TestTheStreamReachesTheLiveChannel(_TraceTestCase):
    """The text a model writes travels to the dashboard's live view."""

    def test_the_streamed_text_is_on_the_live_channel(self) -> None:
        client = RealModelClient()
        with _provider("the answer", pieces=["the ", "answer"]):
            asyncio.run(_collect(client.stream(
                "MiniMax-M3", [{"role": "user", "content": "write the brief"}],
                role="Copywriter", task_id=TASK_ID, company_id=COMPANY_ID)))
        stream = tracing.read_stream(COMPANY_ID, TASK_ID)
        self.assertIsNotNone(stream,
                             "the streamed text did not reach the channel")
        self.assertEqual(stream["text"], "the answer")
        self.assertEqual(stream["role"], "Copywriter")
        self.assertFalse(stream["partial"])

    def test_another_jobs_channel_is_not_read(self) -> None:
        client = RealModelClient()
        with _provider("the answer"):
            asyncio.run(_collect(client.stream(
                "MiniMax-M3", [{"role": "user", "content": "write the brief"}],
                role="Copywriter", task_id=TASK_ID, company_id=COMPANY_ID)))
        self.assertIsNone(tracing.read_stream(COMPANY_ID, "another-job"))


if __name__ == "__main__":
    unittest.main()
