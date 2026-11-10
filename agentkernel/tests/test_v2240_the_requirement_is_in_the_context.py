"""THE REQUIREMENT IS IN THE WORKER'S CONTEXT (v2.2.240).

THE LIVE INCIDENT (Neuragreet web-app job 13f6a6c9, measured on the
v2.2.239 build).

A piece's assignment very often says "build it to the job's own
requirements -- the brief, the acceptance rules and the other files of
the set". That is a POINTER to something the worker does not have, so
the worker goes to look for it: the job store, the conversation log,
another job's files. And the worker has no ``read_messages`` tool to ask
with, so it greps.

The Programmer spent whole turns grepping a forty-three megabyte
conversation log for a spec that was never going to be there, and hit the
fifty-call tool cap. The Engineer was handed a piece whose whole brief
was "Redo it from the deliverable's own requirements" -- which the
deliverable never states -- and wrote nothing either.

So the requirement goes IN the context, read through the ONE reader the
reviewer and the ship gate use (``brief.brief_text`` and
``brief.contract_for``).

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

JOB_BRIEF = (
    "## WHAT TO BUILD\n\n"
    "Neuragreet is a private, server-hosted social web app for small "
    "trusted circles. It is an installable PWA, never a native app.\n\n"
    "## THE REQUIREMENTS\n\n"
    "- **M1--runtime:** Ship a React/Vite PWA, a separate Fastify API, "
    "PostgreSQL, a worker, a scheduler, a Docker image and CI.\n"
)


class _NeverModel:
    async def complete(self, *a, **kw):  # pragma: no cover - not used
        return {"text": "", "tool_calls": []}


class TestTheRequirementIsInTheContext(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.mkdtemp(prefix="v2240-")
        self._old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = self._tmp
        self.addCleanup(self._restore_env)
        self.cid = "co-v2240"
        self.company = Path(self._tmp) / "companies" / "companies" / self.cid
        self.company.mkdir(parents=True, exist_ok=True)
        self.store = TaskStore(self.company / "tasks.json")
        self.bus = MessageBus(Path(self._tmp) / "messages.jsonl")
        self.bus.set_task_store(self.store)
        self.job = Task.new(
            "job",
            spec={
                "brief": JOB_BRIEF,
                "deliverable_spec": {
                    "required_files": ["index.html", "styles.css", "app.js"],
                    "entry": "index.html",
                    "package_format": "zip",
                },
            },
            created_by="OWNER")
        self.store.save(self.job)
        self.spec = {
            "assignment": "Write app.js -- the client runtime.",
            "brief": "Build it to the job's own requirements -- the brief, "
                      "the acceptance rules and the other files of the set.",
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

    def _agent(self, role: str = "Programmer") -> Agent:
        cfg = AgentConfig(
            role=role, company_id=self.cid, system_prompt="",
            inbox=asyncio.Queue(), preferred_model="test-model")
        ag = Agent(config=cfg, bus=self.bus, tasks=self.store,
                   meter=None, model_client=_NeverModel())
        ag.current_task_id = self.job.id
        ag.current_subtask_id = self.piece.id
        return ag

    def _context(self, body: dict, role: str = "Programmer") -> str:
        ag = self._agent(role)
        event = Message.new(from_role="COO", to_role=role,
                            kind=MessageKind.REQUEST, body=body,
                            task_id=self.job.id, company_id=self.cid)
        msgs = ag._build_context(event)
        return "\n".join(str(m.get("content") or "") for m in msgs)

    def test_the_brief_is_in_the_context(self) -> None:
        text = self._context({"text": "redo the work, please"})
        self.assertIn("WHAT THIS JOB ASKED FOR", text,
                      "the worker must be able to read the job's brief")
        self.assertIn("Neuragreet is a private, server-hosted social web app",
                      text,
                      "the requirement must be the job's own words")

    def test_the_file_contract_is_in_the_context(self) -> None:
        text = self._context({"text": "redo the work, please"})
        self.assertIn("index.html, styles.css, app.js", text,
                      "the worker must know which files the set has")
        self.assertIn("The entry point is index.html", text)

    def test_the_requirement_is_in_the_context_even_when_the_event_carries_the_spec(self) -> None:
        text = self._context({"spec": self.spec})
        self.assertIn("WHAT THIS JOB ASKED FOR", text,
                      "the assignment points at the job's requirements, so "
                      "the requirements have to be here")

    def test_a_role_that_owns_no_file_is_not_paid_for_it(self) -> None:
        text = self._context({"text": "redo the work, please"}, role="CEO")
        self.assertNotIn("WHAT THIS JOB ASKED FOR", text,
                         "the CEO does not write files")

    def test_the_block_is_empty_without_a_job(self) -> None:
        ag = self._agent()
        ag.current_task_id = ""
        block = getattr(ag, "_job_requirement_block", None)
        self.assertIsNotNone(block, "the reader must be there")
        self.assertEqual("", block())


if __name__ == "__main__":
    unittest.main()
