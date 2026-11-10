"""EVERY TOOL CALL THE MODEL DECLARED GETS AN ANSWER (v2.2.236).

THE LIVE INCIDENT (the customer's Neuragreet job 13f6a6c9).

The provider's contract is "a tool result follows the tool call". The
kernel has several ways to end a turn, and most of them end it BETWEEN
the assistant message that declared the call and the tool result that
answers it: the stuck guard, the repeat guard, the truncation cap, the
mid-loop hand-off, the tool cap, and a model call that raises.

The Programmer's history was compacted down to a marker and ONE
unanswered assistant message. From then on every model call was dead
on arrival:

    invalid params, tool call result does not follow tool call (2013)

Sixty-eight refused requests, the same error every time, and the job sat
in ``qc_review`` for fifteen hours with nothing written.

These tests fail on the old tree on the ASSERTION.
"""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

from agentkernel import agent as _agent  # noqa: E402

try:  # the old tree has no repair, and the tests must fail on the ASSERTION
    _repair_tool_calls = _agent._repair_tool_calls
except AttributeError:  # pragma: no cover - the old tree
    _repair_tool_calls = None

_compact_history = _agent._compact_history


def _unanswered(messages: list[dict]) -> list[str]:
    """The ids of the tool calls that no tool message answers."""
    answered = {str(m.get("tool_call_id") or "")
                for m in messages if m.get("role") == "tool"}
    out: list[str] = []
    for m in messages:
        if m.get("role") != "assistant":
            continue
        for c in (m.get("tool_calls") or []):
            tid = str((c or {}).get("id") or "")
            if tid and tid not in answered:
                out.append(tid)
    return out


def _assistant(cid: str, name: str = "run_python") -> dict:
    return {
        "role": "assistant",
        "content": "",
        "tool_calls": [{
            "id": cid,
            "type": "function",
            "function": {"name": name, "arguments": "{}"},
        }],
    }


class TestTheToolCallIsAnswered(unittest.TestCase):
    def setUp(self) -> None:
        self.assertIsNotNone(
            _repair_tool_calls,
            "the kernel must be able to answer a tool call it did not run")

    def test_a_dangling_call_is_answered(self) -> None:
        history = [_assistant("call_3_0")]
        fixed = _repair_tool_calls(history)
        self.assertEqual([], _unanswered(fixed),
                         "a declared tool call must have an answer")
        self.assertEqual("call_3_0", fixed[1]["tool_call_id"])
        self.assertEqual("tool", fixed[1]["role"])

    def test_the_answer_says_the_truth(self) -> None:
        fixed = _repair_tool_calls([_assistant("call_3_0")])
        body = json.loads(fixed[1]["content"])
        self.assertTrue(body.get("not_executed"),
                        "the model must be told the call did not run")
        self.assertIn("error", body)

    def test_the_answer_comes_immediately_after_the_call(self) -> None:
        history = [
            _assistant("call_3_0"),
            {"role": "user", "content": "carry on"},
        ]
        fixed = _repair_tool_calls(history)
        self.assertEqual("tool", fixed[1]["role"],
                         "the answer must follow the call, not come after "
                         "the continuation")
        self.assertEqual("call_3_0", fixed[1]["tool_call_id"])
        self.assertEqual("user", fixed[2]["role"])

    def test_an_answer_that_exists_is_kept(self) -> None:
        answer = {"role": "tool", "tool_call_id": "call_0_0",
                  "content": json.dumps({"returncode": 0})}
        history = [_assistant("call_0_0"), answer]
        fixed = _repair_tool_calls(history)
        self.assertEqual(2, len(fixed))
        self.assertIs(answer, fixed[1],
                      "the real result must not be replaced")
        self.assertEqual([], _unanswered(fixed))

    def test_every_declared_call_gets_its_own_answer(self) -> None:
        assistant = _assistant("call_0_0")
        assistant["tool_calls"].append({
            "id": "call_0_1", "type": "function",
            "function": {"name": "read_file", "arguments": "{}"},
        })
        fixed = _repair_tool_calls([assistant])
        self.assertEqual(3, len(fixed))
        self.assertEqual(["call_0_0", "call_0_1"],
                         [m["tool_call_id"] for m in fixed[1:]])

    def test_an_orphan_result_is_dropped(self) -> None:
        history = [
            _assistant("call_0_0"),
            {"role": "tool", "tool_call_id": "call_9_9", "content": "{}"},
        ]
        fixed = _repair_tool_calls(history)
        self.assertEqual([], [m for m in fixed
                              if m.get("tool_call_id") == "call_9_9"],
                         "a result that answers no call is refused by the "
                         "provider and must not be sent")
        self.assertEqual([], _unanswered(fixed),
                         "the real call still has to be answered")

    def test_the_compaction_keeps_the_pair_together(self) -> None:
        history = [
            {"role": "user", "content": "x" * 400},
            _assistant("call_1_0"),
            {"role": "tool", "tool_call_id": "call_1_0", "content": "{}"},
        ]
        compacted = _compact_history(history, max_chars=500)
        self.assertEqual([], _unanswered(compacted),
                         "the compaction must not leave a call unanswered")
        idx = [i for i, m in enumerate(compacted)
               if m.get("role") == "assistant"
               and (m.get("tool_calls") or [])]
        self.assertTrue(idx, "the pair must survive the compaction")
        self.assertEqual("tool", compacted[idx[-1] + 1]["role"],
                         "the answer must follow the call it answers")

    def test_the_live_shape_is_repaired(self) -> None:
        """The exact shape the refused request had.

        A compacted history that ends with an unanswered assistant
        message, the bus replay, and the wake-up event -- and the whole
        thing is what the provider refused.
        """
        history = [
            {"role": "user", "content": "[context compacted: 3 earlier "
                                        "message(s) of this task were "
                                        "removed to keep the context "
                                        "affordable.]"},
            _assistant("call_3_0"),
            {"role": "assistant",
             "content": "[Programmer -> DASHBOARD] tool_call: {}"},
            {"role": "user", "content": "[Writer -> Programmer] request: {}"},
        ]
        fixed = _repair_tool_calls(history)
        self.assertEqual([], _unanswered(fixed))
        self.assertEqual([], _unanswered(_compact_history(history)),
                         "the turn-boundary compaction must not leave a call "
                         "unanswered either")

    def test_the_repair_does_not_touch_a_clean_history(self) -> None:
        history = [
            {"role": "user", "content": "do the thing"},
            _assistant("call_0_0"),
            {"role": "tool", "tool_call_id": "call_0_0", "content": "{}"},
            {"role": "assistant", "content": "done"},
        ]
        fixed = _repair_tool_calls(history)
        self.assertEqual(len(history), len(fixed))
        self.assertEqual(history[1], fixed[1])
        self.assertEqual(history[2], fixed[2])


if __name__ == "__main__":
    unittest.main()
