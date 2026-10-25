"""v2.2.157: an empty answer is not an answer.

Found LIVE on the deployed v2.2.156 build, by the measurement that
v2.2.156 made possible.

Task 62bd8d9c -- the Drip Dash game. The COO's planning turn came back
with NOTHING: no text, no tool call, no usage, after 84 seconds.

    COO   MiniMax-M3.1-Flash   dur=84338.228  in=0  out=0  failed=False

It was not marked ``length``, so the v2.2.155 rule (a cut-off answer
that carries no usable action is a failed attempt on that link) did not
fire, and the chain accepted it as the answer. The agent read it as a
"respond" action, the turn ended with no plan, and the job sat in
``coo_assigned`` for **18 minutes** until the stall watchdog re-asked
the COO.

The rule: **an answer that carries neither text nor a call is not an
answer -- the chain moves on.** It is the sibling of the cut-off rule
(v2.2.155) and it says the same thing: the link did not answer, so the
chain tries the next one.

And the old case must keep working: a TEXT-ONLY answer IS an answer.
The CFO's budget assessment is prose and no call, and it is the whole
job for that role. So the rule is about NOTHING, not about tool calls.

The rule lives in the CHAIN, and only there. It is the chain's
question -- "did this link answer?" -- and it is asked once. The agent
does not ask it again: an agent whose only link answers with nothing
still ends its turn after one call, exactly as it always did.

The fault is injected at the TRANSPORT, like ``test_provider_faults``:
the real SDK, the real model client, the real HTTP stack.
"""
import asyncio
import json
import os
import sys
import unittest
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from agentkernel.model_client import RealModelClient  # noqa: E402
from test_provider_faults import (  # noqa: E402
    _provider_faults,
)

_FAULT_ENV = (
    "MINIMAX_API_KEY",
    "MINIMAX_BASE_URL",
    "AGENT_DEAD_KEY_COOLDOWN",
    "AGENT_DEAD_MODEL_COOLDOWN",
)


def _completion(text: str = "", finish_reason: str = "stop",
                tool_calls: list[dict[str, Any]] | None = None,
                model: str = "MiniMax-M3") -> dict[str, Any]:
    """A well-formed OpenAI/MiniMax chat completion."""
    message: dict[str, Any] = {"role": "assistant", "content": text}
    if tool_calls:
        message["tool_calls"] = tool_calls
    return {
        "id": "chatcmpl-v2157",
        "object": "chat.completion",
        "created": 0,
        "model": model,
        "choices": [{
            "index": 0,
            "message": message,
            "finish_reason": finish_reason,
        }],
        "usage": {"prompt_tokens": 11, "completion_tokens": 0,
                  "total_tokens": 11},
    }


def _tool_call(name: str, arguments: dict[str, Any],
               call_id: str = "call_1") -> dict[str, Any]:
    """One tool call, in the provider's wire shape."""
    return {
        "id": call_id,
        "type": "function",
        "function": {"name": name, "arguments": json.dumps(arguments)},
    }


class _V2157TestBase(unittest.TestCase):
    def setUp(self) -> None:
        self._saved = {k: os.environ.get(k) for k in _FAULT_ENV}
        os.environ["MINIMAX_API_KEY"] = "sk-test-v2157"
        # .invalid never resolves (RFC 2606): if the transport patch ever
        # failed, the request would fail fast instead of reaching a real
        # provider.
        os.environ["MINIMAX_BASE_URL"] = "https://provider.invalid/v1"
        try:
            from agentkernel.model_client import DEAD_MODELS, DEAD_PROVIDERS
        except ImportError:  # pragma: no cover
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

    async def _call(self, chain: list[dict[str, Any]] | None = None):
        try:
            return await RealModelClient().call(
                "MiniMax-M3.1-Flash",
                [{"role": "user", "content": "plan the job"}],
                model_chain=chain,
            ), ""
        except Exception as e:  # noqa: BLE001
            return None, f"{type(e).__name__}: {e}"

    @staticmethod
    def _chain() -> list[dict[str, Any]]:
        return [
            {"model_id": "MiniMax-M3-priority", "prefer": "auto"},
            {"model_id": "MiniMax-M2.7", "prefer": "auto"},
        ]


class TestTheChainMovesOnFromAnEmptyAnswer(_V2157TestBase):
    """THE live defect: a link that answered with nothing is not an answer."""

    def test_the_chain_moves_on_from_an_empty_answer(self) -> None:
        """The empty answer is not the answer -- the next link answers."""
        faults = [
            ("status", 200, _completion("")),          # link 1: nothing
            ("status", 200, _completion("the plan is submitted",
                                        model="MiniMax-M2.7")),  # link 2
        ]
        with _provider_faults(faults):
            resp, error = asyncio.run(self._call(chain=self._chain()))

        self.assertIsNotNone(resp, f"the call failed: {error}")
        self.assertEqual(
            resp.text, "the plan is submitted",
            "the chain answered with the EMPTY answer instead of moving on",
        )

    def test_the_chain_moves_on_when_every_link_answers_with_nothing(self) -> None:
        """When no link can answer, the empty answer comes back marked.

        The chain never turns an incomplete answer into a fake one -- the
        same promise v2.2.155 made about a cut-off answer.
        """
        faults = [
            ("status", 200, _completion("")),
        ]
        with _provider_faults(faults):
            resp, error = asyncio.run(self._call(chain=self._chain()))

        self.assertIsNotNone(resp, f"the call failed: {error}")
        self.assertEqual(
            (resp.text or "").strip(), "",
            "the chain invented an answer when no link could answer",
        )


class TestATextOnlyAnswerIsStillAnAnswer(_V2157TestBase):
    """The old case must keep working."""

    def test_prose_with_no_call_is_a_real_answer(self) -> None:
        """The CFO's budget assessment is prose and no tool call."""
        faults = [
            ("status", 200, _completion(
                "REAL COST BASIS: 16 h at a blended $150/h, so $2,400.")),
        ]
        with _provider_faults(faults):
            resp, error = asyncio.run(self._call(chain=self._chain()))

        self.assertIsNotNone(resp, f"the call failed: {error}")
        self.assertIn("REAL COST BASIS", resp.text or "",
                      "the chain threw away a text-only answer")

    def test_a_response_that_made_a_call_is_never_empty(self) -> None:
        """A call with no arguments is still a call."""
        faults = [
            ("status", 200, _completion("", tool_calls=[
                _tool_call("read_messages", {})])),
        ]
        with _provider_faults(faults):
            resp, error = asyncio.run(self._call(chain=self._chain()))

        self.assertIsNotNone(resp, f"the call failed: {error}")
        self.assertEqual(
            len(resp.tool_calls), 1,
            "the chain threw away a response that MADE a call",
        )


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
