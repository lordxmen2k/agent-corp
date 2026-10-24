"""A TOOL NAME WITH THE PROVIDER'S PREFIX IS STILL THE TOOL.

v2.2.134. Found on the deployed product, in the live Kestrel job: the
model asked for the right tool, with the right arguments, and the
kernel refused it::

    tool functions.update_task blocked for role Writer: not in
    available set

``functions.update_task`` is the LEGACY OpenAI spelling. Some
providers hand the name over that way, and a model imitating one does
it too. The kernel matched the name against the tool set EXACTLY, so
the decorated name matched NOTHING and the call was refused -- and the
job lost a revision round to a prefix.

The rule: the name is normalized ONCE, wherever a provider hands one
over, and the kernel matches the TOOL, not the spelling.

These tests fail on the old code: the old code matched exactly, so the
decorated name was refused.
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel.agent import Agent, AgentConfig  # noqa: E402
from agentkernel.model_client import ModelResponse, ToolCall  # noqa: E402
from agentkernel.task import Subtask, SubtaskState, Task, TaskState  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402

try:
    from agentkernel.model_client import _tool_name
except Exception:  # pragma: no cover - the old code
    def _tool_name(raw):  # type: ignore[misc]
        return str(raw or "")


class _Usage:
    input_tokens = 1
    output_tokens = 1
    total_tokens = 2


class _Meter:
    def record(self, *a, **kw):
        pass

    def is_over_budget(self):
        return False

    def summary(self):
        return {}


class _DecoratedModel:
    """A model that calls ``functions.write_file`` -- the legacy spelling."""

    def __init__(self) -> None:
        self.calls = 0

    async def call(self, model=None, messages=None, tools=None, **kw):
        self.calls += 1
        if self.calls == 1:
            return ModelResponse(
                text="",
                tool_calls=[ToolCall(
                    name="functions.write_file",
                    arguments={"path": "jobs/job-1/out.md",
                               "content": "# Out\n\n" + "x " * 90})],
                model="m", usage=_Usage(),
            )
        return ModelResponse(text='{"action": "respond", "message": "done"}',
                             model="m", usage=_Usage())


class TestTheToolNamePrefix(unittest.TestCase):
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

    # ---- the rule --------------------------------------------------------

    def test_the_legacy_prefix_is_removed(self) -> None:
        self.assertEqual(_tool_name("functions.update_task"), "update_task")
        self.assertEqual(_tool_name("functions.write_file"), "write_file")
        self.assertEqual(_tool_name("tools.write_file"), "write_file")
        self.assertEqual(_tool_name("write_file"), "write_file")

    def test_an_unknown_namespace_is_left_alone(self) -> None:
        """The rule strips a KNOWN namespace, not any dot."""
        self.assertEqual(_tool_name("my.tool"), "my.tool")
        self.assertEqual(_tool_name(""), "")

    # ---- the proof -------------------------------------------------------

    def test_the_kernel_accepts_a_decorated_tool_call(self) -> None:
        """THE FIX. The decorated call RUNS.

        On the old code this was refused with "tool functions.write_file
        blocked for role Copywriter: not in available set" and the file
        was never written.
        """
        from agentkernel.bus import MessageBus
        from agentkernel.message import Message, MessageKind

        bus = MessageBus(self.root / "messages.jsonl")
        bus._company_id = self.cid
        bus.set_task_store(self.store)
        bus.set_task_lookup(self.store.get)
        cfg = AgentConfig(
            role="Copywriter", company_id=self.cid, system_prompt="",
            inbox=asyncio.Queue(), preferred_model="m")
        model = _DecoratedModel()
        ag = Agent(config=cfg, bus=bus, tasks=self.store,
                   meter=_Meter(), model_client=model)
        ag.current_task_id = "job-1"
        ag.current_subtask_id = self.sub.id
        event = Message.new(
            from_role="HARNESS", to_role="Copywriter", kind=MessageKind.REQUEST,
            body={"text": "do the work", "task_id": "job-1",
                  "subtask_id": self.sub.id},
            task_id="job-1", company_id=self.cid)

        result = asyncio.run(ag.think_and_act(event))

        blocked = [r for r in (result.new_messages or [])
                   if isinstance(r, dict) and "blocked for role" in json.dumps(r)]
        self.assertFalse(
            blocked,
            "the decorated tool call was REFUSED: the model asked for the "
            "right tool and the kernel said no because of a prefix")
        out = self.job_dir / "out.md"
        self.assertTrue(
            out.exists(),
            "the decorated tool call did not run: the file was never "
            "written")


if __name__ == "__main__":
    unittest.main()
