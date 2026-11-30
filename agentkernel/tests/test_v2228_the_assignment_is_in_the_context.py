"""THE ASSIGNMENT IS IN THE WORKER'S CONTEXT, IN FULL (v2.2.228).

THE LIVE INCIDENT (LumiGreet job 69d124c5, measured on the v2.2.223
build).

The bus replay is capped at 2,000 chars per message -- it is CONTEXT,
not input -- so a piece's own spec, which is 18,000 chars for a real
job, arrives CUT. The worker saw the assignment and lost the fields it
needed, and the kernel used to tell it to "call read_messages ONCE" --
a tool that has not existed since v2.2.4.

The Programmer made 1,718 ``run_python`` calls re-deriving its own spec
out of the job store in slices, and wrote 10 files in the whole job.

So the piece's own assignment is rendered into the worker's context, IN
FULL, from the store -- and only when the event that woke the agent
does not already carry it, so nothing is paid for twice.

These tests fail on the old tree on the ASSERTION.
"""

from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

from agentkernel.agent import Agent, AgentConfig  # noqa: E402
from agentkernel.bus import MessageBus  # noqa: E402
from agentkernel.message import Message, MessageKind  # noqa: E402
from agentkernel.task import Subtask, SubtaskState, Task  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402


class _NeverModel:
    async def complete(self, *a, **kw):  # pragma: no cover - not used
        return {"text": "", "tool_calls": []}


class TestTheAssignment(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.mkdtemp(prefix="v2228-")
        self._old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = self._tmp
        self.addCleanup(self._restore_env)
        self.cid = "co-v2228"
        self.company = Path(self._tmp) / "companies" / "companies" / self.cid
        self.company.mkdir(parents=True, exist_ok=True)
        self.store = TaskStore(self.company / "tasks.json")
        self.bus = MessageBus(Path(self._tmp) / "messages.jsonl")
        self.bus.set_task_store(self.store)
        self.job = Task.new("job", spec={"brief": "do the thing."},
                             created_by="OWNER")
        self.store.save(self.job)
        self.spec = {
            "assignment": "Write app.js -- the server, the client and the "
                          "runtime core of the product.",
            "brief": "The app must start with `node app.js`.",
            "shared_brief": "THE SHARED BRIEF. " + ("padding. " * 900),
            "requirements": ["the app starts", "the app serves /health"],
            "output_path": "jobs/%s/app.js" % self.job.id,
        }
        self.piece = Subtask.new(
            parent_id=self.job.id, assigned_to="Programmer",
            title="the runtime", spec=self.spec)
        self.piece.state = SubtaskState.RUNNING
        self.store.save_subtask(self.piece)

    def _restore_env(self) -> None:
        try:
            self.bus.close()
        except Exception:  # noqa: BLE001
            pass
        if self._old is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old

    def _agent(self) -> Agent:
        cfg = AgentConfig(
            role="Programmer", company_id=self.cid, system_prompt="",
            inbox=asyncio.Queue(), preferred_model="test-model")
        ag = Agent(config=cfg, bus=self.bus, tasks=self.store,
                   meter=None, model_client=_NeverModel())
        ag.current_task_id = self.job.id
        ag.current_subtask_id = self.piece.id
        return ag

    def _context(self, body: dict) -> str:
        ag = self._agent()
        event = Message.new(from_role="COO", to_role="Programmer",
                             kind=MessageKind.REQUEST, body=body,
                             task_id=self.job.id, company_id=self.cid)
        msgs = ag._build_context(event)
        return "\n".join(str(m.get("content") or "") for m in msgs)

    def test_the_assignment_is_in_the_context(self) -> None:
        text = self._context({"text": "redo the work, please"})
        self.assertIn("YOUR ASSIGNMENT", text,
                      "the worker must be able to read its assignment")
        self.assertIn("Write app.js", text)
        self.assertIn("THE SHARED BRIEF", text,
                      "the fields the replay cut off must be here")

    def test_the_assignment_is_not_paid_for_twice(self) -> None:
        text = self._context({"spec": self.spec})
        # v2.2.367. The proxy changed, the rule did not.
        #
        # This used to count the HEADING "YOUR ASSIGNMENT", which is in
        # the SYSTEM PROMPT (a pointer: "it is in the message in front of
        # you") and in the prose assignment block (the work itself) --
        # two different things that share a heading. What the rule is
        # about is the SPEC: the assignment must be in the worker's
        # context once.
        #
        # So the spec's OWN WORDS are counted. On the old tree they are
        # in the event's JSON line; from v2.2.367 they are in the prose
        # block, and the JSON copy is taken out of the event line. Either
        # way the worker reads them ONCE -- and if the spec were sent
        # both ways, this counts two and the rule is broken.
        self.assertEqual(
            1, text.count("the server, the client and the runtime core"),
            "the event already carried the spec: do not pay for it twice. "
            "The assignment must be in the worker's context ONCE -- as the "
            "prose the worker can act on, and not as a JSON line AND prose")

    def test_the_worker_is_told_not_to_go_looking(self) -> None:
        text = self._context({"text": "redo the work, please"})
        self.assertIn("Do NOT go looking for it on disk", text)
        self.assertIn("read_messages", text,
                      "the worker must know the tool it was told to use "
                      "does not exist")

    def test_an_agent_with_no_piece_has_no_assignment(self) -> None:
        ag = self._agent()
        ag.current_subtask_id = ""
        self.assertEqual("", ag._current_assignment_block())


if __name__ == "__main__":
    unittest.main()
