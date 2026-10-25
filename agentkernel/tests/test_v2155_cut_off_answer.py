"""v2.2.155: a cut-off answer is not an answer.

Found LIVE on the deployed v2.2.154 build, by the measurement that
v2.2.154 made possible.

With the chat path on the stream (v2.2.154), the reasoning models
finally ANSWER the planner instead of dying at the gateway's sixty
second limit. And what they answered was this: the COO's planning turn
spent ~15,800 tokens THINKING -- 43,599 characters of reasoning -- to
produce a 152-character answer, ran into the 16,000-token output cap,
and the ``submit_plan`` arguments arrived as ``{}``.

The chain accepted that as the answer. The plan never landed. The turn
then went looking for files that do not exist (``./README.md``,
``./brief.md``, ``./status.md``, ``./task.md``), four errors in a row,
and the stuck-on-errors guard ended the turn. The job sat in
``coo_assigned`` with no plan and nobody working.

The rule: **a response the provider cut off, carrying no usable action,
is a FAILED attempt on that link -- the chain moves on.** The chain is
a list of things to try in order; a link that cannot finish the job is
not the link that gets to answer.

The fault is injected at the TRANSPORT, like ``test_provider_faults``:
the real SDK, the real model client, the real HTTP stack.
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

_FAULT_ENV = (
    "MINIMAX_API_KEY",
    "MINIMAX_BASE_URL",
    "AGENT_DEAD_KEY_COOLDOWN",
    "AGENT_DEAD_MODEL_COOLDOWN",
)


def _chunk(delta: dict[str, Any], finish_reason: Any = None,
           usage: dict[str, Any] | None = None,
           model: str = "MiniMax-M3.1-Flash") -> dict[str, Any]:
    out: dict[str, Any] = {
        "id": "chatcmpl-v2155",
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
    lines = [f"data: {json.dumps(c)}" for c in chunks]
    lines.append("data: [DONE]")
    return ("\n\n".join(lines) + "\n\n").encode("utf-8")


@contextlib.contextmanager
def _provider(handler):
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


class _V2155TestBase(unittest.TestCase):
    def setUp(self) -> None:
        self._saved = {k: os.environ.get(k) for k in _FAULT_ENV}
        os.environ["MINIMAX_API_KEY"] = "sk-test-v2155"
        os.environ["MINIMAX_BASE_URL"] = "https://provider.invalid/v1"
        try:
            from agentkernel.model_client import DEAD_MODELS, DEAD_PROVIDERS
        except ImportError:  # pragma: no cover - the pre-v2.2.155 tree
            pass
        else:
            DEAD_PROVIDERS.clear()
            DEAD_MODELS.clear()

    def tearDown(self) -> None:
        for k, v in self._saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    async def _call(self, model: str = "MiniMax-M3.1-Flash",
                    chain: list[dict[str, Any]] | None = None):
        try:
            return await RealModelClient().call(
                model,
                [{"role": "user", "content": "plan the job"}],
                model_chain=chain,
            ), ""
        except Exception as e:  # noqa: BLE001
            return None, f"{type(e).__name__}: {e}"


class TestACutOffAnswerIsNotAnAnswer(_V2155TestBase):
    """The chain must move on from a link that could not finish."""

    @staticmethod
    def _truncated_then_complete(asked: list[str]):
        """The first link is cut off; the second answers properly.

        The cut-off answer carries a tool call whose arguments never
        arrived -- exactly what the live COO turn produced.
        """

        def handler(body, request, mod):
            model = str(body.get("model") or "")
            asked.append(model)
            if model == "MiniMax-M3.1-Flash":
                return mod.Response(
                    200,
                    content=_sse([
                        _chunk({"content": "I will plan this into seven "
                                           "subtasks with a shared contract"}),
                        _chunk({"tool_calls": [{
                            "index": 0, "id": "call_1", "type": "function",
                            "function": {"name": "submit_plan",
                                         "arguments": ""},
                        }]}),
                        _chunk({}, finish_reason="length",
                               usage={"prompt_tokens": 13965,
                                      "completion_tokens": 16000}),
                    ]),
                    headers={"content-type": "text/event-stream"},
                    request=request,
                )
            return mod.Response(
                200,
                content=_sse([
                    _chunk({"content": "the plan is submitted"},
                           finish_reason="stop",
                           model="MiniMax-M2.7"),
                ]),
                headers={"content-type": "text/event-stream"},
                request=request,
            )
        return handler

    def test_the_chain_moves_on_from_a_cut_off_answer(self) -> None:
        """THE live defect.

        The cut-off answer is not an answer: the plan inside it never
        reached the kernel. The chain must try the next model.
        """
        asked: list[str] = []
        chain = [
            {"model_id": "MiniMax-M3-priority", "prefer": "auto"},
            {"model_id": "MiniMax-M2.7", "prefer": "auto"},
        ]
        with _provider(self._truncated_then_complete(asked)), _no_sdk_retries():
            resp, error = asyncio.run(self._call("MiniMax-M3.1-Flash",
                                                 chain=chain))

        self.assertIsNotNone(resp, f"the call failed: {error}")
        self.assertEqual(
            resp.text, "the plan is submitted",
            "the chain answered with the cut-off answer instead of moving on",
        )

    def test_the_chain_moves_on_when_the_call_was_lost(self) -> None:
        """The other live shape: the call was made and lost.

        The model reached the tool call and was cut off while writing
        its arguments, so the call arrived empty. That is the same
        failure with a different face: nothing happened on this link.
        """
        asked: list[str] = []

        def handler(body, request, mod):
            model = str(body.get("model") or "")
            asked.append(model)
            if model == "MiniMax-M3.1-Flash":
                return mod.Response(
                    200,
                    content=_sse([
                        _chunk({"tool_calls": [{
                            "index": 0, "id": "call_1", "type": "function",
                            "function": {"name": "submit_plan",
                                         "arguments": "{}"},
                        }]}),
                        _chunk({}, finish_reason="length",
                               usage={"prompt_tokens": 13965,
                                      "completion_tokens": 16000}),
                    ]),
                    headers={"content-type": "text/event-stream"},
                    request=request,
                )
            return mod.Response(
                200,
                content=_sse([
                    _chunk({"content": "the plan is submitted"},
                           finish_reason="stop", model="MiniMax-M2.7"),
                ]),
                headers={"content-type": "text/event-stream"},
                request=request,
            )

        chain = [{"model_id": "MiniMax-M2.7", "prefer": "auto"}]
        with _provider(handler), _no_sdk_retries():
            resp, error = asyncio.run(self._call("MiniMax-M3.1-Flash",
                                                 chain=chain))

        self.assertIsNotNone(resp, f"the call failed: {error}")
        self.assertEqual(
            resp.text, "the plan is submitted",
            "the chain answered with the empty call instead of moving on",
        )

    def test_a_cut_off_answer_is_never_turned_into_a_fake_answer(self) -> None:
        """When EVERY link is cut off, the cut-off comes back as it was.

        The agent has to be able to recognise it (v2.2.52 continues the
        turn and tells the worker it was cut off), so the chain must
        not dress it up as a finished answer.
        """
        asked: list[str] = []

        def handler(body, request, mod):
            asked.append(str(body.get("model") or ""))
            return mod.Response(
                200,
                content=_sse([
                    _chunk({"content": "I will plan this"}),
                    _chunk({}, finish_reason="length",
                           usage={"prompt_tokens": 13965,
                                  "completion_tokens": 16000}),
                ]),
                headers={"content-type": "text/event-stream"},
                request=request,
            )

        chain = [{"model_id": "MiniMax-M2.7", "prefer": "auto"}]
        with _provider(handler), _no_sdk_retries():
            resp, error = asyncio.run(self._call("MiniMax-M3.1-Flash",
                                                 chain=chain))

        self.assertIsNotNone(resp, f"the call failed: {error}")
        self.assertEqual(
            resp.finish_reason, "length",
            "the cut-off answer was dressed up as a finished answer",
        )

    def test_a_cut_off_answer_with_a_usable_action_is_kept(self) -> None:
        """The old case must keep working.

        A worker whose file WAS written and whose trailing text was cut
        off did the work. The chain must not throw that answer away and
        make the worker do it again on another model.
        """
        asked: list[str] = []

        def handler(body, request, mod):
            asked.append(str(body.get("model") or ""))
            return mod.Response(
                200,
                content=_sse([
                    _chunk({"tool_calls": [{
                        "index": 0, "id": "call_1", "type": "function",
                        "function": {"name": "write_file",
                                     "arguments": "{\"path\":\"app.js\"}"},
                    }]}),
                    _chunk({"content": "and that is the whole app"},
                           finish_reason="length"),
                ]),
                headers={"content-type": "text/event-stream"},
                request=request,
            )

        chain = [{"model_id": "MiniMax-M2.7", "prefer": "auto"}]
        with _provider(handler), _no_sdk_retries():
            resp, error = asyncio.run(self._call("MiniMax-M3.1-Flash",
                                                 chain=chain))

        self.assertIsNotNone(resp, f"the call failed: {error}")
        self.assertEqual(len(resp.tool_calls), 1)
        self.assertEqual(resp.tool_calls[0].name, "write_file")
        self.assertEqual(len(asked), 1,
                         "the chain moved on even though the work was done")


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
