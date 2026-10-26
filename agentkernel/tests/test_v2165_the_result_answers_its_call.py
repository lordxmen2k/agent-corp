"""v2.2.165: a tool result must answer the call it follows.

Found LIVE, on the deployed v2.2.162 build, on the customer's Neuragreet
job ``7104eb60``. The provider refused the history with::

    invalid params, tool call result does not follow tool call (2013)

That refusal appeared 183 times in one afternoon, the first at 05:04:24
and the last at 09:58:03. It is a DIFFERENT shape from the one v2.2.162
fixed: v2.2.162 stopped the compaction orphaning a tool result ("tool
result's tool id(call_0_0) not found"), and that shape stopped dead at
the deploy -- 09:33:47, one minute before. This one was still live
after it.

THE CAUSE. The assistant message NAMES its tool calls
``call_{iteration}_{index}``, and the tool result has to answer with the
SAME id. The result used to find its id with::

    f"call_{i}_{resp.tool_calls.index(tc)}"

``.index()`` returns the FIRST index of an EQUAL tool call, and
``ToolCall`` is a dataclass -- so two calls with the same name and the
same arguments compare EQUAL. MiniMax does return three IDENTICAL
``read_file`` calls in one response; the kernel's own comment at
``agent.py:1764`` says so. Every one of those results was therefore
labelled ``call_{i}_0``, while the assistant message declared
``call_{i}_0``, ``call_{i}_1`` and ``call_{i}_2``.

The provider read the second result as the answer to the first call and
refused the whole request. The turn died on a history that was correct
in every way except the NAMES.

THE RULE: a name must answer for one thing. The index of a tool call is
its POSITION in the response, so it is COUNTED, never searched for.

The old cases must keep working:

* a single tool call is still ``call_0_0``;
* two DIFFERENT tool calls in one response still get their own ids;
* the ids the provider sees are the ids the assistant declared.
"""
from __future__ import annotations

import asyncio
import copy
import os
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel.agent import Agent, AgentConfig  # noqa: E402
from agentkernel.bus import MessageBus  # noqa: E402
from agentkernel.message import Message, MessageKind  # noqa: E402
from agentkernel.meter import Meter, Usage  # noqa: E402
from agentkernel.model_client import ModelResponse, ToolCall  # noqa: E402
from agentkernel.task import Subtask, SubtaskState, Task, TaskState  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402
from agentkernel.tools import ToolContext  # noqa: E402


class _StubState:
    def __init__(self) -> None:
        self.calls: list = []


class _ScriptedModel:
    """A model that calls exactly the tools the test scripts.

    It also KEEPS every message list it was given, because the thing
    being tested is the history the PROVIDER receives -- not what the
    kernel believes it sent.
    """

    def __init__(self, batches: list[list[ToolCall]]):
        self.batches = list(batches)
        self.calls = 0
        self.seen: list[list[dict[str, Any]]] = []

    async def call(self, *args: Any, **kwargs: Any) -> ModelResponse:
        msgs = kwargs.get("messages") or []
        self.seen.append(copy.deepcopy(list(msgs)))
        batch = self.batches[self.calls] if self.calls < len(self.batches) else []
        self.calls += 1
        return ModelResponse(
            text="",
            tool_calls=list(batch),
            usage=Usage(input_tokens=10, output_tokens=5),
            model="mock",
            finish_reason="stop",
        )


def _declared_ids(messages: list[dict[str, Any]]) -> list[str]:
    """The tool-call ids the assistant message DECLARED, in order."""
    for m in messages:
        if m.get("role") == "assistant" and m.get("tool_calls"):
            return [str(c.get("id")) for c in m["tool_calls"]]
    return []


def _answered_ids(messages: list[dict[str, Any]]) -> list[str]:
    """The ids the tool messages ANSWERED, in order."""
    return [str(m.get("tool_call_id")) for m in messages
            if m.get("role") == "tool"]


class _V2165Base(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self._old_env = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)
        self.cid = "c1"
        self.store = TaskStore(self.root / "tasks.json")
        self.task = Task.new("job", spec={}, created_by="test")
        self.task.transition(TaskState.IN_PROGRESS, by="kernel")
        self.store.save(self.task)
        self.sub = Subtask.new(
            parent_id=self.task.id, assigned_to="Programmer",
            title="Build the page", final=True,
            spec={"brief": "Build the landing page.",
                  "output_path": f"jobs/{self.task.id}/index.html"})
        self.sub.transition(SubtaskState.RUNNING, by="worker")
        self.sub.transition(SubtaskState.IN_QC, by="worker")
        self.sub.deliverable_path = f"jobs/{self.task.id}/index.html"
        self.store.save_subtask(self.sub)
        # the file the model will ask for, twice, in one response
        folder = (self.root / "companies" / self.cid / "workspace" / "jobs"
                  / self.task.id)
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "index.html").write_text(
            "<html><body>ok</body></html>", encoding="utf-8")
        self.bus = MessageBus(self.root / "messages.jsonl")
        self.bus.set_task_store(self.store)
        self.bus.set_task_lookup(self.store.get)
        self.bus._company_id = self.cid
        self.bus.subscribe("OWNER")
        self.bus.subscribe("CEO")
        self.bus.subscribe("Programmer")
        self.programmer_inbox = self.bus.subscribe("Programmer")
        self.ctx = ToolContext(
            role="COO", company_id=self.cid, bus=self.bus, tasks=self.store,
            state=_StubState(), meter=None, current_task_id=self.task.id,
            current_subtask_id=None,
        )

    def tearDown(self) -> None:
        try:
            self.bus.close()
        except Exception:  # noqa: BLE001
            pass
        self.tmp.cleanup()
        if self._old_env is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old_env

    def _turn(self, batch: list[ToolCall]) -> _ScriptedModel:
        """Run one turn whose model response is ``batch``."""
        cfg = AgentConfig(
            role="Programmer", company_id=self.cid, system_prompt="worker",
            inbox=self.programmer_inbox, preferred_model="mock",
            max_iterations=8,
            capabilities={"reasoning": ["mock-reasoning-v1"]},
        )
        model = _ScriptedModel([batch])
        agent = Agent(config=cfg, bus=self.bus, tasks=self.store,
                      meter=Meter(self.root / "meter.json"),
                      model_client=model)
        agent.current_task_id = self.task.id
        agent.current_subtask_id = self.sub.id
        event = Message.new(
            from_role="HARNESS", to_role="Programmer", kind=MessageKind.REQUEST,
            body={"subtask_id": self.sub.id, "task_id": self.task.id,
                  "deliverable_path": self.sub.deliverable_path,
                  "spec": self.sub.spec},
            task_id=self.task.id, company_id=self.cid,
        )
        asyncio.run(agent.think_and_act(event))
        return model

    def _history_after_the_tools(self, model: _ScriptedModel) -> list[dict]:
        """The message list the provider received on the SECOND call.

        The first call carries no tool results yet; the second one
        carries the assistant message and the answers to its calls.
        That is the history the provider refused.
        """
        self.assertGreaterEqual(
            len(model.seen), 2,
            "the turn must reach the second model call, so the history "
            "that carries the tool results is actually sent")
        return model.seen[1]


class TestTheResultAnswersTheCallItFollows(_V2165Base):
    """THE live defect: two IDENTICAL calls in one response."""

    def _identical_reads(self) -> list[ToolCall]:
        path = f"jobs/{self.task.id}/index.html"
        return [
            ToolCall(name="read_file", arguments={"path": path}),
            ToolCall(name="read_file", arguments={"path": path}),
        ]

    def test_two_identical_calls_get_two_different_ids(self) -> None:
        """The two results must not share one id.

        This is the live shape: MiniMax returned several IDENTICAL
        ``read_file`` calls in one response, and every result was
        labelled ``call_0_0``.
        """
        model = self._turn(self._identical_reads())
        answered = _answered_ids(self._history_after_the_tools(model))
        self.assertEqual(
            len(answered), 2,
            "both calls must be answered: %r" % (answered,))
        self.assertEqual(
            len(set(answered)), 2,
            "two calls in one response must get TWO ids, but both were "
            "labelled %r -- the provider reads the second as the answer "
            "to the first and refuses the whole history "
            "('tool call result does not follow tool call')" % (answered,))

    def test_the_ids_answered_are_the_ids_declared(self) -> None:
        """The answer must carry the id the assistant DECLARED."""
        model = self._turn(self._identical_reads())
        messages = self._history_after_the_tools(model)
        declared = _declared_ids(messages)
        answered = _answered_ids(messages)
        self.assertEqual(len(declared), 2,
                         "the assistant must declare both calls: %r"
                         % (declared,))
        self.assertEqual(
            answered, declared,
            "every result must answer the call it follows, in order: "
            "declared %r, answered %r" % (declared, answered))

    def test_the_provider_sees_each_result_under_its_own_call(self) -> None:
        """The provider's view: each tool message follows its own call.

        This is the shape the provider validates, so it is asserted
        directly against the message list the provider received.
        """
        model = self._turn(self._identical_reads())
        messages = self._history_after_the_tools(model)
        pending: list[str] = []
        for m in messages:
            role = m.get("role")
            if role == "assistant" and m.get("tool_calls"):
                pending = [str(c.get("id")) for c in m["tool_calls"]]
            elif role == "tool":
                self.assertTrue(
                    pending,
                    "a tool result must follow a call: %r" % (m,))
                self.assertEqual(
                    str(m.get("tool_call_id")), pending[0],
                    "the result must answer the NEXT declared call, in "
                    "order: declared %r, got %r"
                    % (pending, m.get("tool_call_id")))
                pending = pending[1:]


class TestTheOldCasesStillWork(_V2165Base):
    """The change must not break the shapes that already worked."""

    def test_a_single_call_is_still_call_0_0(self) -> None:
        model = self._turn([
            ToolCall(name="read_file",
                     arguments={"path": f"jobs/{self.task.id}/index.html"}),
        ])
        messages = self._history_after_the_tools(model)
        self.assertEqual(_declared_ids(messages), ["call_0_0"])
        self.assertEqual(_answered_ids(messages), ["call_0_0"])

    def test_two_different_calls_get_their_own_ids(self) -> None:
        model = self._turn([
            ToolCall(name="read_file",
                     arguments={"path": f"jobs/{self.task.id}/index.html"}),
            ToolCall(name="read_file",
                     arguments={"path": f"jobs/{self.task.id}/missing.html"}),
        ])
        messages = self._history_after_the_tools(model)
        self.assertEqual(_declared_ids(messages), ["call_0_0", "call_0_1"])
        self.assertEqual(_answered_ids(messages), ["call_0_0", "call_0_1"])

    def test_three_identical_calls_get_three_ids(self) -> None:
        """The comment at agent.py:1764 says THREE identical calls."""
        path = f"jobs/{self.task.id}/index.html"
        model = self._turn([
            ToolCall(name="read_file", arguments={"path": path}),
            ToolCall(name="read_file", arguments={"path": path}),
            ToolCall(name="read_file", arguments={"path": path}),
        ])
        messages = self._history_after_the_tools(model)
        answered = _answered_ids(messages)
        self.assertEqual(len(answered), 3, "all three must be answered: %r"
                         % (answered,))
        self.assertEqual(
            len(set(answered)), 3,
            "three identical calls must get three ids, got %r" % (answered,))
        self.assertEqual(answered, _declared_ids(messages))


if __name__ == "__main__":
    unittest.main()
