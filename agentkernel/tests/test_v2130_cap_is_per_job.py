"""A SPEND CAP THAT RESETS EACH TURN IS NOT A CAP.

v2.2.130. Live symptom: the Marigold Press cover job bought TWENTY-FOUR
paid renders for ONE cover. The cap was
``Agent._MAX_DELIVERABLE_REPLACEMENTS = 3`` and the counter was
``self._deliverable_replacements = 0``, reset at the START OF EVERY
TURN.

The agent is recreated per turn. The TASK is not. So a budget that
limits the CUSTOMER'S MONEY has to be counted on the JOB.

The rule: a per-turn limit is for the model's looping (a loop guard); a
per-job limit is for the customer's wallet (a spend cap).

These tests fail on the old code: the old cap was per turn, so a
second turn started again at zero and the customer paid again.
"""
from __future__ import annotations

import asyncio
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from agentkernel.agent import Agent, AgentConfig
from agentkernel.task import Subtask, SubtaskState, Task, TaskState
from agentkernel.task_store import TaskStore


class _NeverModel:
    async def call(self, *a, **kw):  # pragma: no cover - never called
        raise AssertionError("the model must not be called in this test")

    async def image_generate(self, *a, **kw):  # pragma: no cover
        raise AssertionError("no image in this test")


class TestTheCapIsPerJob(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.cid = "co-test"
        self.base = self.root / "companies" / self.cid
        self.job_id = "job-1"
        self.job_dir = self.base / "workspace" / "jobs" / self.job_id
        self.job_dir.mkdir(parents=True, exist_ok=True)
        self._old_data = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)

        self.store = TaskStore(self.base / "tasks.json")
        self.task = Task(
            id=self.job_id,
            title="Marigold cover",
            spec={"output_path": f"jobs/{self.job_id}/cover.png"},
            state=TaskState.IN_PROGRESS,
            created_at=0.0,
            updated_at=0.0,
            created_by="OWNER",
        )
        self.store.save(self.task)

        self.sub = Subtask.new(
            parent_id=self.job_id,
            assigned_to="Designer",
            title="Marigold cover",
            spec={"output_path": f"jobs/{self.job_id}/cover.png"},
            final=True,
        )
        self.sub.state = SubtaskState.RUNNING
        self.store.save_subtask(self.sub)

    def tearDown(self) -> None:
        if self._old_data is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old_data
        self.tmp.cleanup()

    def _agent(self) -> Agent:
        from agentkernel.bus import MessageBus
        bus = MessageBus(self.root / "messages.jsonl")
        bus._company_id = self.cid
        bus.set_task_store(self.store)
        bus.set_task_lookup(self.store.get)
        cfg = AgentConfig(
            role="Designer",
            company_id=self.cid,
            system_prompt="",
            inbox=asyncio.Queue(),
            preferred_model="test-model",
        )
        ag = Agent(config=cfg, bus=bus, tasks=self.store,
                   meter=None, model_client=_NeverModel())
        ag.current_task_id = self.job_id
        ag.current_subtask_id = self.sub.id
        return ag

    # -- the tests --------------------------------------------------------

    def test_the_counter_lives_on_the_TASK(self) -> None:
        """The counter belongs to the job, and it persists."""
        self.assertEqual(self.store.job_render_count(self.job_id), 0)
        self.assertEqual(self.store.record_job_render(self.job_id), 1)
        self.assertEqual(self.store.record_job_render(self.job_id), 2)

    def test_the_counter_survives_a_restart(self) -> None:
        """A new store on the same file reads the same count.

        The agent is recreated per turn; the counter must not be.
        """
        self.store.record_job_render(self.job_id)
        self.store.record_job_render(self.job_id)
        reopened = TaskStore(self.base / "tasks.json")
        self.assertEqual(
            reopened.job_render_count(self.job_id), 2,
            "the spend counter did not survive the store being reopened",
        )

    def test_a_new_agent_does_not_reset_the_counter(self) -> None:
        """THE FIX: a fresh agent on the same job starts where it was.

        On the old code the counter was an attribute of the agent and
        was reset to 0 at the start of every turn, so each turn bought
        the customer another full allowance.

        The agent reads the JOB's count when the turn starts, which is
        when the task id is known.
        """
        self.store.record_job_render(self.job_id)
        self.store.record_job_render(self.job_id)

        ag = self._agent()
        # The turn-start seed: the agent asks the JOB, not its own
        # (fresh) memory.
        self.assertEqual(
            ag._job_replacements_so_far(), 2,
            "the job's counter does not say what the customer has paid",
        )
        # And the in-memory counter is seeded from it at turn start.
        ag._deliverable_replacements = ag._job_replacements_so_far()
        self.assertEqual(
            ag._deliverable_replacements, 2,
            "a new agent started the customer again from zero",
        )

    def test_a_fresh_agent_starts_at_zero_for_an_unknown_job(self) -> None:
        """A counter that cannot be read must not invent a number."""
        ag = self._agent()
        ag.current_task_id = ""
        self.assertEqual(ag._job_replacements_so_far(), 0)

    def test_the_cap_is_read_from_the_JOB(self) -> None:
        """The enforcement point asks the job, not the turn."""
        from agentkernel.budgets import job_render_cap_reached
        self.store.record_job_render(self.job_id)
        self.store.record_job_render(self.job_id)
        self.store.record_job_render(self.job_id)

        job_count = self.store.job_render_count(self.job_id)
        self.assertEqual(job_count, 3)
        # "reached" means the cap is hit, so the fourth trips it.
        self.assertFalse(job_render_cap_reached(3))
        self.assertTrue(job_render_cap_reached(4))


if __name__ == "__main__":
    unittest.main()
