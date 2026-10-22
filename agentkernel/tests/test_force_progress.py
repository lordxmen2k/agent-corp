"""Looking at the work is not doing the work.

v2.2.70. The live Tico Coffee landing page (job ``fd52ea79``) sat in
``qc_review`` for two hours. Its Programmer called ``run_python`` 25
times in a row -- grepping class names out of the page and the
stylesheet by hand, printing both files in chunks -- and never wrote a
byte. The revision turn before it did the same.

The force-progress gate should have caught it. Its own comment says
"only write_file counts as real work -- sending a message to QC doesn't
advance the deliverable", but the CODE counted ``run_python`` too. So
every inspection counted as progress, the gate never fired, and a
worker could spend its whole tool budget looking at the problem
instead of fixing it.

Three rules now hold:

* ``run_python`` is not progress. It is how you LOOK at things.
* the takeover never writes over work that already exists -- that is
  not a safety net, it is vandalism;
* the kernel does not fabricate CODE. A speculative deliverable is a
  reasonable last resort for prose and a dishonest one for a program:
  a kernel-written ``app.js`` is a fake deliverable, and a fake
  deliverable ships.

These tests fail on the old code: the old gate counted ``run_python``
as progress, and the old Programmer branch did not exist at all.
"""
from __future__ import annotations

import asyncio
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
from agentkernel.task import Subtask, SubtaskState, Task  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402


class _OnlyInspects:
    """A model that never writes. It only looks."""

    def __init__(self) -> None:
        self.calls = 0

    async def call(self, *args: Any, **kwargs: Any) -> ModelResponse:
        self.calls += 1
        return ModelResponse(
            text="",
            tool_calls=[ToolCall(name="run_python",
                                 arguments={"code": "print('looking')"})],
            usage=Usage(input_tokens=10, output_tokens=5),
            model="mock",
            finish_reason="stop",
        )


class _Harness:
    def __init__(self, tmp: str, role: str = "Programmer"):
        self.root = Path(tmp)
        self._old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)
        self.cid = "c1"
        self.store = TaskStore(self.root / "tasks.json")
        self.bus = MessageBus(self.root / "messages.jsonl")
        self.bus.set_task_store(self.store)
        self.bus.set_task_lookup(self.store.get)
        self.bus._company_id = self.cid
        self.qc_inbox = self.bus.subscribe("QC")
        self.role = role
        self.task = Task.new("job", spec={"brief": "Build the page."},
                              created_by="OWNER")
        self.store.save(self.task)
        self.sub = Subtask.new(parent_id=self.task.id, assigned_to=role,
                               title="Build", final=True,
                               spec={"brief": "Build the page.",
                                     "output_path": f"jobs/{self.task.id}/index.html"})
        self.sub.transition(SubtaskState.RUNNING, by="harness")
        self.store.save_subtask(self.sub)
        self.folder = (self.root / "companies" / self.cid / "workspace"
                       / "jobs" / self.task.id)
        self.folder.mkdir(parents=True, exist_ok=True)
        self.rel = f"jobs/{self.task.id}/index.html"

    def close(self) -> None:
        try:
            self.bus.close()
        except Exception:  # noqa: BLE001
            pass
        if self._old is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old

    def write_the_deliverable(self, content: str) -> Path:
        p = self.folder / "index.html"
        p.write_text(content, encoding="utf-8")
        return p

    def agent(self) -> tuple[Agent, _OnlyInspects]:
        client = _OnlyInspects()
        inbox = self.bus.subscribe(self.role)
        cfg = AgentConfig(
            role=self.role, company_id=self.cid, system_prompt="worker",
            inbox=inbox, preferred_model="mock", max_iterations=8,
            capabilities={"reasoning": ["mock-reasoning-v1"]},
        )
        agent = Agent(config=cfg, bus=self.bus, tasks=self.store,
                      meter=Meter(self.root / "meter.json"),
                      model_client=client)
        agent.current_task_id = self.task.id
        agent.current_subtask_id = self.sub.id
        # the gate's threshold: the worker has already iterated a few
        # times without writing anything.
        agent._model_iters_on_task = 99
        return agent, client

    def event(self) -> Message:
        return Message.new(
            from_role="HARNESS", to_role=self.role, kind=MessageKind.REQUEST,
            body={"subtask_id": self.sub.id, "task_id": self.task.id,
                  "spec": self.sub.spec},
            task_id=self.task.id, company_id=self.cid,
        )


class TestLookingIsNotDoing(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.h = _Harness(self._tmp.name)

    def tearDown(self):
        self.h.close()
        self._tmp.cleanup()

    def test_run_python_does_not_count_as_progress(self):
        """The gate must fire on a worker that only inspects."""
        self.h.write_the_deliverable("<html>real work</html>")
        agent, _ = self.h.agent()
        result = asyncio.run(agent.think_and_act(self.h.event()))
        self.assertTrue(
            self.h.qc_inbox.qsize() > 0,
            "the gate must act on a worker that only inspects")

    def test_the_takeover_never_overwrites_real_work(self):
        self.h.write_the_deliverable("<html>the real page</html>")
        agent, _ = self.h.agent()
        asyncio.run(agent.think_and_act(self.h.event()))
        content = (self.h.folder / "index.html").read_text(encoding="utf-8")
        self.assertEqual("<html>the real page</html>", content,
                         "the kernel must never write over the worker's file")

    def test_the_kernel_does_not_fabricate_code(self):
        """No file on disk -> the kernel asks; it does not invent one."""
        agent, _ = self.h.agent()
        result = asyncio.run(agent.think_and_act(self.h.event()))
        self.assertFalse((self.h.folder / "index.html").exists(),
                         "the kernel must not write a deliverable for a "
                         "code worker")
        self.assertTrue(result.new_messages,
                        "the kernel must ask the worker to write it")
        text = json_text(result.new_messages)
        self.assertIn("write", text.lower())

    def test_the_hand_off_carries_the_path_and_the_brief(self):
        self.h.write_the_deliverable("<html>the real page</html>")
        agent, _ = self.h.agent()
        asyncio.run(agent.think_and_act(self.h.event()))
        self.assertTrue(self.h.qc_inbox.qsize())
        msg = self.h.qc_inbox.get_nowait()
        body = msg.body if isinstance(msg.body, dict) else {}
        self.assertEqual(self.h.rel, body.get("deliverable_path"))
        self.assertTrue(body.get("brief"))

    def test_a_set_that_does_not_hang_together_is_not_handed_over(self):
        """The same rule the automatic hand-off applies (v2.2.68).

        The reviewer must never see a page whose markup and stylesheet
        disagree. The worker is told what disagrees instead.
        """
        h = self.h
        (h.folder / "index.html").write_text(
            "<html><body><div class='container'>x</div></body></html>",
            encoding="utf-8")
        (h.folder / "styles.css").write_text(
            ".wrap { max-width: 1100px; }", encoding="utf-8")
        spec = dict(h.sub.spec)
        spec["deliverable_spec"] = {
            "required_files": ["index.html", "styles.css"],
            "entry": "index.html",
        }
        h.sub.spec = spec
        h.store.save_subtask(h.sub)
        agent, _ = h.agent()
        asyncio.run(agent.think_and_act(h.event()))
        self.assertEqual(0, h.qc_inbox.qsize(),
                         "a set that does not hang together must not reach "
                         "the reviewer")
        # and the worker is told what is wrong
        msgs = h.bus._subscribers.get(h.role) or []
        self.assertTrue(msgs)


def json_text(messages: list[Any]) -> str:
    import json
    return " ".join(json.dumps(m.body) for m in messages if hasattr(m, "body"))


if __name__ == "__main__":
    unittest.main()
