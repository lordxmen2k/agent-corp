"""THE MODEL MUST SEE THE RESULT OF THE TOOL IT JUST CALLED.

v2.2.131. This is the defect that made every other number on the
scoreboard look the way it did.

The agent keeps two lists: ``history`` (its memory across turns) and
``ctx`` (the message list the model is actually called with). They
were kept in step for the FIRST message of a turn and then diverged:
the assistant message and every tool result were appended to
``history`` only. So the SECOND model call in the same turn was made
with the EXACT SAME messages as the first.

The model was therefore blind inside its own turn. It could not see
that its script had run, that its file had been written, that a
message had been refused. It kept re-sampling.

Measured on the live company, before this fix:

* 691 ``run_python`` calls in ONE job, 687 of them DISTINCT scripts --
  blind re-sampling, not a loop the guard could see;
* 442 "already written" refusals -- the model wrote the same file
  again and again because it never saw the write succeed;
* 274 refused re-sends to Sales and CFO -- the model re-asked because
  it never saw the refusal;
* 187.5 MILLION input tokens against 17.5 MILLION output. The history
  grew with results the model never read, and every later turn
  re-sent all of it. The wall clock followed the tokens: the median
  gap between two tool calls was 8 s, the 99th percentile was 550 s.

These tests fail on the old code: the second model call carried the
same messages as the first.
"""
from __future__ import annotations

import asyncio
import json
import os
import tempfile
import unittest
from pathlib import Path

from agentkernel.agent import Agent, AgentConfig
from agentkernel.model_client import ModelResponse, ToolCall
from agentkernel.task import Subtask, SubtaskState, Task, TaskState
from agentkernel.task_store import TaskStore


class _Usage:
    input_tokens = 1
    output_tokens = 1
    total_tokens = 2


class _Meter:
    def record(self, *a, **kw):
        pass

    def snapshot(self):
        return ""


class _RecordingModel:
    """Records the messages the model is asked with, on every call."""

    def __init__(self, first_tool: str = "read_file"):
        self.calls: list[list[dict]] = []
        self.first_tool = first_tool

    async def call(self, model=None, messages=None, tools=None, **kw):
        self.calls.append([dict(m) for m in (messages or [])])
        if len(self.calls) == 1:
            if self.first_tool == "read_file":
                args = {"path": "jobs/job-1/probe.txt"}
            else:
                args = {"path": "jobs/job-1/out.md", "content": "hello"}
            return ModelResponse(
                text="",
                tool_calls=[ToolCall(name=self.first_tool, arguments=args)],
                model="m", usage=_Usage(),
            )
        return ModelResponse(
            text='{"action": "respond", "message": "done"}',
            model="m", usage=_Usage(),
        )


class TestTheModelSeesItsToolResult(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.cid = "co-test"
        self.base = self.root / "companies" / self.cid
        self.job_dir = self.base / "workspace" / "jobs" / "job-1"
        self.job_dir.mkdir(parents=True, exist_ok=True)
        self._old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)

        self.store = TaskStore(self.base / "tasks.json")
        self.task = Task(
            id="job-1", title="t", spec={"output_path": "jobs/job-1/out.md"},
            state=TaskState.IN_PROGRESS, created_at=0.0, updated_at=0.0,
            created_by="OWNER")
        self.store.save(self.task)
        self.sub = Subtask.new(
            parent_id="job-1", assigned_to="Copywriter", title="t",
            spec={"output_path": "jobs/job-1/out.md"}, final=True)
        self.sub.state = SubtaskState.RUNNING
        self.store.save_subtask(self.sub)

    def tearDown(self) -> None:
        if self._old is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old
        self.tmp.cleanup()

    def _drive(self, model: _RecordingModel) -> Agent:
        from agentkernel.bus import MessageBus
        from agentkernel.message import Message, MessageKind

        bus = MessageBus(self.root / "messages.jsonl")
        bus._company_id = self.cid
        bus.set_task_store(self.store)
        bus.set_task_lookup(self.store.get)
        cfg = AgentConfig(
            role="Copywriter", company_id=self.cid, system_prompt="",
            inbox=asyncio.Queue(), preferred_model="m")
        ag = Agent(config=cfg, bus=bus, tasks=self.store,
                   meter=_Meter(), model_client=model)
        event = Message.new(
            from_role="HARNESS", to_role="Copywriter", kind=MessageKind.REQUEST,
            body={"text": "do the work", "task_id": "job-1",
                  "subtask_id": self.sub.id},
            task_id="job-1", company_id=self.cid)
        asyncio.run(ag.think_and_act(event))
        return ag

    def test_the_second_model_call_carries_the_tool_result(self) -> None:
        """THE FIX. The second call must not be a blind repeat."""
        model = _RecordingModel()
        self._drive(model)
        self.assertGreaterEqual(len(model.calls), 2,
                                "the test did not drive a second iteration")
        second = model.calls[1]
        tool_msgs = [m for m in second if m.get("role") == "tool"]
        self.assertTrue(
            tool_msgs,
            "THE SECOND MODEL CALL CARRIES NO TOOL RESULT: the model is "
            "asked again with the same context it already had, so it "
            "never learns what its tool returned.")
        blob = json.dumps(tool_msgs)
        # v2.2.142: this used to assert that the tool result mentions
        # "read_file" -- which was true only while the Copywriter was
        # NOT allowed to read, because the result was then the
        # allowlist's refusal. The Copywriter can read now, so the
        # result is the honest answer ("file not found: ... you have
        # not written it yet").
        #
        # The POINT of the test is not which words the result contains:
        # it is that the model is given the RESULT at all. So the
        # assertion is the result itself -- the file the model asked
        # about, and what happened to it.
        self.assertIn(
            "probe.txt", blob,
            "the tool result does not carry the RESULT of the read: the "
            "model is asked again without learning what happened to the "
            "file it asked for",
        )

    def test_the_second_call_is_longer_than_the_first(self) -> None:
        """The model was asked AGAIN with more information, not the same."""
        model = _RecordingModel()
        self._drive(model)
        self.assertGreater(
            len(model.calls[1]), len(model.calls[0]),
            "the second model call carried NO MORE than the first: the "
            "model was asked again with exactly what it already had",
        )

    def test_the_assistant_message_is_carried_too(self) -> None:
        """The tool result needs the assistant message that asked for it.

        A tool result without its assistant message is a protocol
        error, and the provider rejects it.
        """
        model = _RecordingModel()
        self._drive(model)
        second = model.calls[1]
        roles = [m.get("role") for m in second]
        self.assertIn("assistant", roles)
        self.assertIn("tool", roles)
        self.assertLess(
            roles.index("assistant"), roles.index("tool"),
            "the tool result came before the assistant message that "
            "asked for it",
        )

    def test_the_history_and_the_context_stay_in_step(self) -> None:
        """ONE writer: the two lists cannot drift apart again."""
        model = _RecordingModel()
        ag = self._drive(model)
        self.assertTrue(ag.history, "the history is empty")
        # Every history entry that is a tool result must also have been
        # given to the model.
        tool_entries = [h for h in ag.history if h.get("role") == "tool"]
        self.assertTrue(tool_entries, "the history holds no tool result")
        last_call = model.calls[-1]
        call_tools = [m for m in last_call if m.get("role") == "tool"]
        self.assertGreaterEqual(
            len(call_tools), len(tool_entries) - 1,
            "the context is missing tool results the history holds",
        )

    def test_the_context_is_compacted_not_unbounded(self) -> None:
        """A long turn must not re-send everything, forever.

        The design said the history is "compacted at ~50-60% context
        fill" -- and the compaction was never implemented.
        """
        from agentkernel.agent import _compact_history, max_history_chars

        history = []
        for i in range(400):
            history.append({"role": "user", "content": "x" * 900})
        compacted = _compact_history(history, max_chars=20000)
        self.assertLess(
            len(compacted), len(history),
            "the compaction dropped nothing",
        )
        self.assertLessEqual(
            sum(len(json.dumps(h)) for h in compacted), 20000 * 2,
            "the compaction did not bring the history under the ceiling",
        )


if __name__ == "__main__":
    unittest.main()
