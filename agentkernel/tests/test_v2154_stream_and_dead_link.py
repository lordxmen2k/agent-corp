"""v2.2.154: the chat path rides the STREAM, and an unserved model is a dead LINK.

Two defects, one version, both found LIVE on the deployed product.

1. THE SIXTY-SECOND GATEWAY. The one-shot chat call waits for the
   WHOLE answer before the provider sends a byte, and this provider's
   gateway drops a request that has not answered within about sixty
   seconds. The kernel's calls are exactly that long: thinking mode, a
   real prompt, 16k tokens of headroom.

   Measured on the deployed product: 72 dropped calls in 90 minutes,
   EVERY one of them at 60.3-60.5 seconds, on models that answer
   perfectly well from the same container. Replayed by hand, the same
   heavy request: the one-shot call FAILS at 60.2s and 60.1s, the
   streamed call returns the whole answer in 172.4s and 175.9s.

   So the chat path now rides the STREAM: the answer arrives as it is
   produced, the connection is never idle, and the gateway never sees
   a socket it wants to drop. The assembly has to rebuild the text,
   the tool calls, the reasoning chain, the usage and the finish
   reason, so that the rest of the kernel cannot tell the difference.

2. THE DEAD LINK. The house chain carried ``MiniMax-M3-priority``,
   which the provider does not serve. Over the company's life it was
   asked 4,303 times and failed 4,303 times -- 100 percent, because
   nothing can make it answer. A link that cannot work must not be
   walked into on every call: the kernel now marks it, skips it for
   the rest of the run, and tells the operator ONCE. The catalog stops
   advertising models the provider does not serve.

   v2.2.346. WHY that link could never answer is now known: priority is
   a SERVICE TIER of ``MiniMax-M3``, not a model, so the provider never
   had one to serve. The kernel now resolves the decoration and asks for
   the model the provider serves -- so a chain entry that says
   ``MiniMax-M3-priority`` is a WORKING link again. The DEAD LINK
   machinery is still what this file is about, and it is still tested --
   with a model id that is genuinely not served.

The fault is injected at the TRANSPORT, exactly like
``test_provider_faults``: the real SDK, the real model client, the
real HTTP stack. Nothing above the socket is faked.

No network, no real key: the base URL points at ``.invalid`` (RFC 2606,
never resolvable) and the patched transport never touches a socket.
"""
import asyncio
import contextlib
import json
import os
import sys
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel.model_client import RealModelClient  # noqa: E402
from test_provider_faults import (  # noqa: E402
    _no_sdk_retries,
    _transport_candidates,
)

# The v2.2.154 names are imported defensively on purpose. A test that
# cannot even be collected proves nothing about the OLD code -- the
# point is to run the SAME test file against both trees and see the
# individual checks fail. So a missing name is a missing name, and the
# tests that need it fail (loudly) instead of the file erroring out.
try:
    from agentkernel.model_client import (  # noqa: E402
        DEAD_MODELS,
        DEAD_PROVIDERS,
    )
except ImportError:  # pragma: no cover - the pre-v2.2.154 tree
    DEAD_MODELS = None  # type: ignore[assignment]
    DEAD_PROVIDERS = None  # type: ignore[assignment]

try:
    from agentkernel.model_client import (  # noqa: E402
        is_unknown_model_error,
    )
except ImportError:  # pragma: no cover - the pre-v2.2.154 tree
    is_unknown_model_error = None  # type: ignore[assignment]


_FAULT_ENV = (
    "MINIMAX_API_KEY",
    "MINIMAX_BASE_URL",
    "AGENT_DEAD_KEY_COOLDOWN",
    "AGENT_DEAD_MODEL_COOLDOWN",
    "AGENT_CALL_RETRIES",
)


# ---------- the scripted provider ----------

def _chunk(delta: dict[str, Any], finish_reason: Any = None,
           usage: dict[str, Any] | None = None,
           model: str = "MiniMax-M3") -> dict[str, Any]:
    """One frame of an OpenAI/MiniMax streamed answer."""
    out: dict[str, Any] = {
        "id": "chatcmpl-v2154",
        "object": "chat.completion.chunk",
        "created": 0,
        "model": model,
        "choices": [{
            "index": 0,
            "delta": delta,
            "finish_reason": finish_reason,
        }],
    }
    if usage is not None:
        out["usage"] = usage
    return out


def _sse(chunks: list[dict[str, Any]]) -> bytes:
    """The bytes of an SSE answer."""
    lines = [f"data: {json.dumps(c)}" for c in chunks]
    lines.append("data: [DONE]")
    return ("\n\n".join(lines) + "\n\n").encode("utf-8")


def _completion(text: str, finish_reason: str = "stop") -> dict[str, Any]:
    """A well-formed one-shot chat completion."""
    return {
        "id": "chatcmpl-v2154",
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


@contextlib.contextmanager
def _provider(handler):
    """Patch the HTTP transport with a scripted provider.

    ``handler(body, request, mod)`` returns the response, or raises.
    The body is the parsed request, so the provider can answer
    differently for a streamed request than for a one-shot one --
    which is exactly the difference this version is about.
    """
    patches = []
    for mod, cls in _transport_candidates():
        async def _handle(self, request, _mod=mod):
            await request.aread()
            try:
                body = json.loads(request.content or b"{}")
            except Exception:  # noqa: BLE001
                body = {}
            return handler(body, request, _mod)
        patches.append(mock.patch.object(cls, "handle_async_request", _handle))
    for p in patches:
        p.start()
    try:
        yield
    finally:
        for p in reversed(patches):
            p.stop()


class _V2154TestBase(unittest.TestCase):
    """The env, and the two process-wide registries, cleaned per test."""

    def setUp(self) -> None:
        self._saved = {k: os.environ.get(k) for k in _FAULT_ENV}
        os.environ["MINIMAX_API_KEY"] = "sk-test-v2154"
        os.environ["MINIMAX_BASE_URL"] = "https://provider.invalid/v1"
        # The registries are PROCESS-WIDE on purpose, so they have to be
        # clean between tests: a link blocked by one test must not be
        # silently skipped by the next.
        if DEAD_PROVIDERS is not None:
            DEAD_PROVIDERS.clear()
        if DEAD_MODELS is not None:
            DEAD_MODELS.clear()

    def tearDown(self) -> None:
        if DEAD_PROVIDERS is not None:
            DEAD_PROVIDERS.clear()
        if DEAD_MODELS is not None:
            DEAD_MODELS.clear()
        for k, v in self._saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    # -- helpers -----------------------------------------------------

    def _client(self) -> RealModelClient:
        return RealModelClient()

    async def _call(self, model: str = "MiniMax-M3",
                    chain: list[dict[str, Any]] | None = None,
                    tools: list[dict[str, Any]] | None = None,
                    on_provider_dead: Any = None):
        """One call, with the failure captured instead of raised.

        The old tree raises here; the test then fails on an ASSERTION
        about the answer, not on an error -- which is what makes the
        difference between the two trees legible.
        """
        try:
            return await self._client().call(
                model,
                [{"role": "user", "content": "write the file"}],
                tools=tools,
                model_chain=chain,
                on_provider_dead=on_provider_dead,
            ), ""
        except Exception as e:  # noqa: BLE001
            return None, f"{type(e).__name__}: {e}"


class TestTheChatPathRidesTheStream(_V2154TestBase):
    """A provider that drops the one-shot call must not stop the turn."""

    def test_the_answer_arrives_when_the_one_shot_call_is_dropped(self) -> None:
        """THE live defect.

        The gateway drops a request that takes too long to answer. The
        old tree sent the whole answer in ONE request and lost it; the
        new tree sends it as a stream and keeps it.
        """
        bodies: list[dict[str, Any]] = []

        def handler(body, request, mod):
            bodies.append(body)
            if body.get("stream"):
                return mod.Response(
                    200,
                    content=_sse([
                        _chunk({"role": "assistant", "content": "the file "}),
                        _chunk({"content": "is written"}),
                        _chunk({}, finish_reason="stop",
                               usage={"prompt_tokens": 11,
                                      "completion_tokens": 7,
                                      "total_tokens": 18}),
                    ]),
                    headers={"content-type": "text/event-stream"},
                    request=request,
                )
            # The gateway drops the one-shot shape.
            raise mod.ReadError("peer closed the connection", request=request)

        with _provider(handler), _no_sdk_retries():
            resp, error = asyncio.run(self._call())

        self.assertIsNotNone(
            resp,
            f"the call failed instead of answering: {error}",
        )
        self.assertEqual(resp.text, "the file is written")
        self.assertTrue(
            any(b.get("stream") for b in bodies),
            "the chat path did not ride the stream",
        )

    def test_the_request_asks_for_the_usage(self) -> None:
        """Without this the provider sends NO usage, and the meter stops
        counting what the company spends."""
        bodies: list[dict[str, Any]] = []

        def handler(body, request, mod):
            bodies.append(body)
            if body.get("stream"):
                return mod.Response(
                    200,
                    content=_sse([_chunk({"content": "ok"},
                                          finish_reason="stop")]),
                    headers={"content-type": "text/event-stream"},
                    request=request,
                )
            raise mod.ReadError("peer closed the connection", request=request)

        with _provider(handler), _no_sdk_retries():
            resp, error = asyncio.run(self._call())

        self.assertIsNotNone(resp, f"the call failed: {error}")
        self.assertTrue(
            any((b.get("stream_options") or {}).get("include_usage")
                for b in bodies),
            "the stream did not ask for the usage",
        )

    def test_the_tool_call_survives_the_stream(self) -> None:
        """The tool call arrives in FRAGMENTS and has to be joined."""
        tool = {
            "type": "function",
            "function": {
                "name": "write_file",
                "description": "write it",
                "parameters": {"type": "object", "properties": {}},
            },
        }

        def handler(body, request, mod):
            if body.get("stream"):
                return mod.Response(
                    200,
                    content=_sse([
                        _chunk({"role": "assistant", "tool_calls": [{
                            "index": 0, "id": "call_1", "type": "function",
                            "function": {"name": "write_file",
                                         "arguments": "{\"path\":"},
                        }]}),
                        _chunk({"tool_calls": [{
                            "index": 0,
                            "function": {"arguments": "\"notes.md\"}"},
                        }]}),
                        _chunk({}, finish_reason="tool_calls"),
                    ]),
                    headers={"content-type": "text/event-stream"},
                    request=request,
                )
            raise mod.ReadError("peer closed the connection", request=request)

        with _provider(handler), _no_sdk_retries():
            resp, error = asyncio.run(self._call(tools=[tool]))

        self.assertIsNotNone(resp, f"the call failed: {error}")
        self.assertEqual(len(resp.tool_calls), 1)
        self.assertEqual(resp.tool_calls[0].name, "write_file")
        self.assertEqual(resp.tool_calls[0].arguments, {"path": "notes.md"})
        self.assertEqual(resp.finish_reason, "tool_calls")

    def test_the_reasoning_chain_survives_the_stream(self) -> None:
        """The agent carries the thinking forward, so the stream has to
        rebuild it exactly as the one-shot path returned it."""
        def handler(body, request, mod):
            if body.get("stream"):
                return mod.Response(
                    200,
                    content=_sse([
                        _chunk({"reasoning_details": [{
                            "type": "reasoning.text", "id": "r1", "index": 0,
                            "text": "We",
                        }]}),
                        _chunk({"reasoning_details": [{
                            "type": "reasoning.text", "id": "r1", "index": 0,
                            "text": " think.",
                        }]}),
                        _chunk({"content": "done"}, finish_reason="stop"),
                    ]),
                    headers={"content-type": "text/event-stream"},
                    request=request,
                )
            raise mod.ReadError("peer closed the connection", request=request)

        with _provider(handler), _no_sdk_retries():
            resp, error = asyncio.run(self._call())

        self.assertIsNotNone(resp, f"the call failed: {error}")
        details = (resp.extra or {}).get("reasoning_details") or []
        self.assertEqual(len(details), 1)
        self.assertEqual(details[0].get("text"), "We think.")

    def test_the_usage_is_read_from_the_last_chunk(self) -> None:
        """The meter has to keep counting what the company spends."""
        def handler(body, request, mod):
            if body.get("stream"):
                return mod.Response(
                    200,
                    content=_sse([
                        _chunk({"content": "ok"}),
                        _chunk({}, finish_reason="stop",
                               usage={"prompt_tokens": 321,
                                      "completion_tokens": 123,
                                      "total_tokens": 444}),
                    ]),
                    headers={"content-type": "text/event-stream"},
                    request=request,
                )
            raise mod.ReadError("peer closed the connection", request=request)

        with _provider(handler), _no_sdk_retries():
            resp, error = asyncio.run(self._call())

        self.assertIsNotNone(resp, f"the call failed: {error}")
        self.assertEqual(resp.usage.input_tokens, 321)
        self.assertEqual(resp.usage.output_tokens, 123)

    def test_a_provider_that_refuses_the_stream_still_works(self) -> None:
        """The OLD case must keep working.

        A provider that says no to ``stream=True`` gets the one-shot
        shape, exactly as before. This check passes on BOTH trees -- it
        is the proof that the change did not narrow the feature.
        """
        bodies: list[dict[str, Any]] = []

        def handler(body, request, mod):
            bodies.append(body)
            if body.get("stream"):
                return mod.Response(
                    400,
                    json={"error": {"message": "streaming is not supported",
                                    "type": "invalid_request_error",
                                    "code": "invalid_request"}},
                    request=request,
                )
            return mod.Response(200, json=_completion("the old shape"),
                                request=request)

        with _provider(handler), _no_sdk_retries():
            resp, error = asyncio.run(self._call())

        self.assertIsNotNone(resp, f"the call failed: {error}")
        self.assertEqual(resp.text, "the old shape")
        self.assertTrue(
            any(not b.get("stream") for b in bodies),
            "the one-shot fallback was never used",
        )


class TestAnUnservedModelIsADeadLink(_V2154TestBase):
    """A link the provider does not serve is skipped, not walked into."""

    #: A model the provider does NOT serve.
    #:
    #: v2.2.346. This fixture used to name ``MiniMax-M3-priority``, which
    #: was true of the provider's ANSWER and false of the reason:
    #: priority is a SERVICE TIER of ``MiniMax-M3``, not a model, so the
    #: kernel no longer puts that id on the wire at all. A fixture that
    #: names a link the kernel will never ask exercises nothing. The DEAD
    #: LINK machinery -- ask it once, then never ask it again, and tell
    #: the operator once -- is still what this class is about.
    UNSERVED_MODEL = "MiniMax-M3-long"

    @staticmethod
    def _unserved() -> dict[str, Any]:
        """The provider's own answer for a model it does not serve."""
        return {
            "error": {
                "message": ("invalid params, unknown model "
                            "'minimax-m3-long' (2013)"),
                "type": "invalid_request_error",
                "code": 2013,
            },
        }

    def _handler(self, asked: list[str], good_text: str = "from the good model"):
        def handler(body, request, mod):
            model = str(body.get("model") or "")
            asked.append(model)
            if model == self.UNSERVED_MODEL:
                # The provider does not serve this model id.
                return mod.Response(400, json=self._unserved(),
                                    request=request)
            if model == "MiniMax-M3":
                # The PRIMARY is having a bad minute -- a transient
                # refusal, which is what sends the chain on to the next
                # link at all.
                return mod.Response(429, json={
                    "error": {"message": "rate limited",
                              "type": "rate_limit_error",
                              "code": "rate_limit"}},
                    request=request)
            if body.get("stream"):
                return mod.Response(
                    200,
                    content=_sse([
                        _chunk({"content": good_text}, finish_reason="stop"),
                    ]),
                    headers={"content-type": "text/event-stream"},
                    request=request,
                )
            return mod.Response(200, json=_completion(good_text),
                                request=request)
        return handler

    def test_the_unserved_model_is_asked_once(self) -> None:
        """THE live defect.

        Over the company's life the unserved model was asked 4,303
        times and failed 4,303 times. One walk of the chain should
        cost ONE question; after that the link is known to be dead and
        no request goes on the wire for it.
        """
        asked: list[str] = []
        chain = [
            {"model_id": self.UNSERVED_MODEL, "prefer": "auto"},
            {"model_id": "MiniMax-M3.1-Flash", "prefer": "auto"},
        ]
        with _provider(self._handler(asked)), _no_sdk_retries():
            asyncio.run(self._call("MiniMax-M3", chain=chain))
            asyncio.run(self._call("MiniMax-M3", chain=chain))

        unserved_asks = [m for m in asked if m == self.UNSERVED_MODEL]
        self.assertEqual(
            len(unserved_asks), 1,
            f"the unserved model was asked {len(unserved_asks)} times",
        )

    def test_the_chain_still_answers_from_the_next_model(self) -> None:
        """The old case: a dead link must not cost the answer."""
        asked: list[str] = []
        chain = [
            {"model_id": self.UNSERVED_MODEL, "prefer": "auto"},
            {"model_id": "MiniMax-M3.1-Flash", "prefer": "auto"},
        ]
        with _provider(self._handler(asked)), _no_sdk_retries():
            resp, error = asyncio.run(self._call("MiniMax-M3", chain=chain))

        self.assertIsNotNone(resp, f"the call failed: {error}")
        self.assertEqual(resp.text, "from the good model")
        self.assertTrue(
            any("M3.1-Flash" in m for m in asked),
            "the chain never reached the model that works",
        )

    def test_the_operator_is_told_once_about_the_dead_link(self) -> None:
        """One page per dead link, not one per call."""
        reported: list[Any] = []

        async def on_dead(dead: Any) -> None:
            reported.append(dead)

        asked: list[str] = []
        chain = [
            {"model_id": self.UNSERVED_MODEL, "prefer": "auto"},
            {"model_id": "MiniMax-M3.1-Flash", "prefer": "auto"},
        ]
        with _provider(self._handler(asked)), _no_sdk_retries():
            asyncio.run(self._call("MiniMax-M3", chain=chain,
                                    on_provider_dead=on_dead))
            asyncio.run(self._call("MiniMax-M3", chain=chain,
                                    on_provider_dead=on_dead))

        self.assertEqual(len(reported), 1,
                         "the operator was told about the dead link "
                         f"{len(reported)} times")
        self.assertEqual(
            str(getattr(reported[0], "verdict", "")),
            "dead_model",
            "a dead link was reported as something else",
        )

    def test_a_dead_link_is_not_a_dead_credential(self) -> None:
        """The verdict must be its own.

        A dead KEY ends the job (v2.2.144). A dead LINK does not: the
        next model in the chain can still answer, so the job lives.
        """
        if is_unknown_model_error is None:
            self.fail("the unknown-model classifier is missing")
        error = Exception(
            "Error code: 400 - invalid params, unknown model "
            "'minimax-m3-priority' (2013)")
        self.assertTrue(is_unknown_model_error(error))

        other = Exception("Error code: 429 - rate limited")
        self.assertFalse(is_unknown_model_error(other))


class TestTheCatalogServesWhatTheProviderServes(unittest.TestCase):
    """The catalog must not advertise a model the API does not serve."""

    def test_the_minimax_catalog_has_no_unserved_model(self) -> None:
        sys.path.insert(0, str(Path(__file__).resolve().parents[2]
                               / "control-plane"))
        try:
            from app.catalog import CATALOG  # type: ignore
        except Exception as e:  # noqa: BLE001
            self.fail(f"the catalog could not be imported: {e}")
            return
        served = {str(m.get("model_id") or "") for m in CATALOG
                  if str(m.get("provider") or "") == "minimax"}
        for unserved in ("MiniMax-M3-priority", "MiniMax-M3-long"):
            self.assertNotIn(
                unserved, served,
                f"the catalog advertises {unserved}, which the provider "
                "does not serve",
            )

    def test_the_seeded_chain_has_no_unserved_model(self) -> None:
        sys.path.insert(0, str(Path(__file__).resolve().parents[2]
                               / "control-plane"))
        try:
            from app.migrate_to_v2 import (  # type: ignore
                _IMAGE_CHAIN,
                _TEXT_CHAIN,
            )
        except Exception as e:  # noqa: BLE001
            self.fail(f"the seeded chains could not be imported: {e}")
            return
        for name, chain in (("text", _TEXT_CHAIN), ("image", _IMAGE_CHAIN)):
            ids = [str(e.get("model_id") or "") for e in chain]
            self.assertNotIn(
                "MiniMax-M3-priority", ids,
                f"the {name} chain carries a model the provider does "
                "not serve",
            )


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
