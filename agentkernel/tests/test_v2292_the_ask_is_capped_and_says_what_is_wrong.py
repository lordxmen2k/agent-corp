"""v2.2.292 and v2.2.293 -- THE ASK IS CAPPED, AND IT SAYS WHAT IS WRONG.

THE LIVE DEFECT
---------------
The customer's LumiGreet job (8d350c8a) has THREE asks in the kernel
that tell a worker something is wrong with its deliverable:

* "which file is owed" (the set is unfinished) -- CAPPED, three asks per
  file, and the cap ends in a STATE: the piece fails.
* "write it again" (the redo) -- CAPPED, three asks per file.
* "your deliverable does not hang together" -- UNCAPPED, and it ended in
  NOTHING.

So the third ask told the worker the same sentence about the same set
every two seconds for nine hours. The company log holds 416,606 lines
and 171 of them are that ask.

And the sentence was wrong: it ended with "Every class the page uses
must have a rule in the stylesheet, every selector the script queries
must exist in the page, and the page must load only files that are part
of the deliverable." The customer's deliverable is a TypeScript API and
a PostgreSQL schema. It has no page and no stylesheet, so the advice
was about a product that does not exist.

WHAT THIS TEST PROVES
---------------------
* The ask is capped at three, and the cap ends in a STATE: the piece
  FAILS, so the COO re-plans it.
* The count is on the JOB, so it survives the agent being recreated.
* The ask says WHAT IS WRONG and nothing else: no advice about a page,
  a stylesheet or a selector.
"""
from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel import tools  # noqa: E402
from agentkernel.agent import Agent, AgentConfig  # noqa: E402
from agentkernel.bus import MessageBus  # noqa: E402
from agentkernel.task import Subtask, SubtaskState, Task, TaskState  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402

PROBLEM = ("the brief asks for a server component, and "
           "backend/src/server.ts has no proof of it")


class _NeverModel:
    async def complete(self, *a, **k):  # noqa: ANN001, ANN201
        raise AssertionError("the model must not be called")


class _Harness(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self._tmp.cleanup)
        self._old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = self._tmp.name
        self.addCleanup(self._restore_env)
        self.cid = "c-v2292"
        root = Path(self._tmp.name) / "companies" / "companies" / self.cid
        root.mkdir(parents=True, exist_ok=True)
        self.store = TaskStore(root / "tasks.json")
        self.task = Task.new("LumiGreet", spec={"brief": "build it"},
                             created_by="OWNER")
        self.task.state = TaskState.IN_PROGRESS
        self.store.save(self.task)
        rel = "backend/src/worker.ts"
        job_dir = root / "workspace" / "jobs" / self.task.id
        (job_dir / "backend" / "src").mkdir(parents=True, exist_ok=True)
        (job_dir / "backend" / "src" / "worker.ts").write_text(
            "export const worker = 1;\n", encoding="utf-8")
        self.sub = Subtask.new(self.task.id, "Programmer", "the worker",
                                spec={"output_path":
                                      "jobs/%s/%s" % (self.task.id, rel),
                                      "brief": "Write the worker."})
        self.sub.deliverable_path = "jobs/%s/%s" % (self.task.id, rel)
        self.sub.state = SubtaskState.RUNNING
        self.store.save_subtask(self.sub)
        self.bus = MessageBus(Path(self._tmp.name) / "messages.jsonl")
        self.addCleanup(self._close_bus)
        cfg = AgentConfig(role="Programmer", company_id=self.cid,
                          system_prompt="",
                          inbox=self.bus.subscribe("Programmer"),
                          preferred_model="mock", max_iterations=2)
        self.agent = Agent(config=cfg, bus=self.bus, tasks=self.store,
                           meter=None, model_client=_NeverModel())
        self.agent.current_task_id = self.task.id
        self.agent.current_subtask_id = self.sub.id
        self.told: list[str] = []
        self.agent._publish_to_self = self._capture
        # The set is COMPLETE (so the missing-files branch is not taken)
        # and the deliverable does not hang together.
        self._old_action = tools.set_completion_action
        tools.set_completion_action = lambda *a, **k: ("ok", [])
        self.addCleanup(self._restore_action)
        self.bus.deliverable_problems = lambda *a, **k: PROBLEM

    async def _capture(self, text: str) -> None:
        self.told.append(text)

    def _close_bus(self) -> None:
        try:
            self.bus.close()
        except Exception:  # noqa: BLE001
            pass

    def _restore_action(self) -> None:
        tools.set_completion_action = self._old_action

    def _restore_env(self) -> None:
        if self._old is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old

    def _hand_off(self) -> bool:
        return asyncio.run(self.agent._hand_off_code_deliverable(None))


class TestTheAskIsCapped(unittest.TestCase):
    """THE FIX. The cap ends in a STATE."""

    def setUp(self) -> None:
        self.h = _Harness()
        self.h.setUp()
        self.addCleanup(self.h.doCleanups)

    def test_the_ask_stops_at_the_cap(self) -> None:
        """THE LIVE DEFECT. The ask repeated for nine hours."""
        for _ in range(6):
            self.h._hand_off()

        self.assertLessEqual(
            len(self.h.told), 3,
            "the ask must stop after three times: it was told %d times"
            % len(self.h.told))

    def test_the_cap_fails_the_piece(self) -> None:
        """A piece the kernel has given up on is a STATE, so the COO
        re-plans it and the job can move on."""
        for _ in range(6):
            self.h._hand_off()

        self.assertEqual(
            SubtaskState.FAILED,
            self.h.store.get_subtask(self.h.sub.id).state,
            "the piece must fail at the cap -- a failure is a plan the COO "
            "can see")

    def test_the_count_is_on_the_job(self) -> None:
        """The agent is recreated every turn; the task is not. A count
        that lives in the agent is not a count."""
        for _ in range(3):
            self.h._hand_off()

        task = self.h.store.get(self.h.task.id)
        kinds = [str(n.get("kind") or "") for n in (task.notes or [])]
        self.assertIn("consistency_nudge", kinds,
                      "the ask must be counted on the job, in its notes: %r"
                      % kinds)


class TestTheAskSaysWhatIsWrong(unittest.TestCase):
    """THE FIX. The advice must be about the deliverable that exists."""

    def setUp(self) -> None:
        self.h = _Harness()
        self.h.setUp()
        self.addCleanup(self.h.doCleanups)

    def test_the_ask_does_not_talk_about_a_web_page(self) -> None:
        """THE LIVE DEFECT. The deliverable is a TypeScript API."""
        self.h._hand_off()

        self.assertEqual(1, len(self.h.told),
                         "the worker must be told: %r" % self.h.told)
        text = self.h.told[0]
        for absent in ("stylesheet", "selector", "the page",
                       "Every class the page uses"):
            self.assertNotIn(absent, text,
                             "the ask must not talk about a product that "
                             "does not exist: %r" % text)

    def test_the_ask_says_what_is_wrong(self) -> None:
        self.h._hand_off()

        text = self.h.told[0]
        self.assertIn(PROBLEM, text,
                      "the ask must carry the problem: %r" % text)
        self.assertIn("does not hang together", text)


if __name__ == "__main__":
    unittest.main()
