"""v2.2.310: THE PARK REMEMBERS WHERE IT INTERRUPTED THE JOB.

A park is a PAUSE, not a restart. When the provider's window closes, the
kernel parks the job -- and the job has to come back to the state it was
in, with the work that was in flight still in flight.

The kernel half of that is here: the park records the state it
interrupted on the JOB (``Task.parked_from_state``), and the record
survives the store. The company half -- which restores the state and
re-notifies the work -- is in
``company-image/tests/test_v2310_a_resumed_job_is_the_job_that_was_parked.py``.

Live proof -- the customer's own LumiGreet job (44c4247c), measured on
the deployed v2.2.308 build, 2026-11-21:

    2026-11-22 00:21:42 parked-resume: task 44c4247c resumed -- the
                 provider answered again
    2026-11-22 00:23:34 auto-deliver: task 44c4247c is still submitted --
                 the plan has not been submitted, so nothing in the job
                 folder is a deliverable yet; skipping

The job was IN PROGRESS with twenty pieces running when the window
closed. The resume put it back to "submitted" -- the state of a job that
has never started -- so the delivery gate skipped it for the rest of its
life, and the twenty pieces that were running were never re-dispatched.
Every agent sat in "inbox timeout (qsize=0)" while the job held fifteen
of its twenty-eight files.

The park knew where it interrupted the job. It just did not write it
down.
"""
from __future__ import annotations

import asyncio
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel.agent import Agent, AgentConfig  # noqa: E402
from agentkernel.meter import Meter  # noqa: E402
from agentkernel.model_client import RealModelClient  # noqa: E402
from agentkernel.task_store import Task, TaskStore  # noqa: E402
from agentkernel.task import TaskState  # noqa: E402
from test_v2141_dead_key import _DeadKeyTestBase  # noqa: E402


class _OutOfQuota(Exception):
    """The provider's own answer when the plan window is closed."""

    provider = "minimax"


class TestTheParkRemembersWhereItInterruptedTheJob(_DeadKeyTestBase):
    """The kernel half of v2.2.310."""

    def setUp(self) -> None:
        super().setUp()
        self.store = TaskStore(Path(self.tmp.name) / "tasks.json")

    def _job_in(self, state: TaskState) -> Task:
        task = Task.new("the web app", spec={"text": "build it"},
                        created_by="OWNER")
        task.id = "t1"
        task.transition(state, by="kernel", note="working", force=True)
        self.store.save(task)
        return task

    def _agent_with_the_job(self) -> Agent:
        cfg = AgentConfig(
            role="CEO",
            company_id="c1",
            system_prompt="test",
            inbox=asyncio.Queue(),
            model_chain=[],
            thinking_mode_override="off",
            max_tool_calls_per_turn=8,
            max_iterations=8,
            preferred_model="MiniMax-M3",
        )
        agent = Agent(
            config=cfg,
            bus=self.bus,
            tasks=self.store,
            meter=Meter(Path(self.tmp.name) / "meter.json"),
            model_client=RealModelClient(),
        )
        agent.current_task_id = "t1"
        return agent

    def _park(self, state: TaskState) -> Task:
        self._job_in(state)
        agent = self._agent_with_the_job()
        agent._park_task_for_periodic_limit(_OutOfQuota())
        return self.store.get("t1")

    # ---- the fix

    def test_the_park_records_the_state_it_interrupted(self) -> None:
        """The job was IN PROGRESS. The park has to say so.

        Without this the resume has nothing to restore, and it falls
        back to "submitted" -- the state of a job that has never
        started, which the delivery gate skips for ever.
        """
        task = self._park(TaskState.IN_PROGRESS)
        self.assertEqual(
            getattr(task, "parked_from_state", ""), TaskState.IN_PROGRESS.value,
            f"the park did not record where it interrupted the job: "
            f"{getattr(task, 'parked_from_state', '')!r}",
        )

    def test_the_park_records_whichever_state_it_interrupted(self) -> None:
        """It is not a hard-coded state: it is the job's own state.

        A job parked while the QC was reviewing it comes back to the QC,
        not to the state a worker happens to be in.
        """
        task = self._park(TaskState.QC_REVIEW)
        self.assertEqual(
            getattr(task, "parked_from_state", ""), TaskState.QC_REVIEW.value,
            f"the park recorded the wrong state: "
            f"{getattr(task, 'parked_from_state', '')!r}",
        )

    def test_the_recorded_state_survives_the_store(self) -> None:
        """The record is written on EVERY save.

        The company that has to restore the state may be a different
        process from the one that parked the job, and the job may be
        parked in one boot and resumed in the next.
        """
        task = self._park(TaskState.IN_PROGRESS)
        reopened = TaskStore(Path(self.tmp.name) / "tasks.json")
        again = reopened.get("t1")
        self.assertIsNotNone(again, "the job did not survive the store")
        self.assertEqual(
            getattr(again, "parked_from_state", ""),
            TaskState.IN_PROGRESS.value,
            f"the recorded state did not survive the store: "
            f"{getattr(again, 'parked_from_state', '')!r}",
        )
        self.assertEqual(
            task.parked_provider, "minimax",
            "the park marker itself did not survive the store",
        )

    def test_parking_a_parked_job_does_not_lose_the_state(self) -> None:
        """Several agents can lose the same provider in the same outage.

        The second park must not overwrite the recorded state with
        "parked" -- that is not a state a job can come back to.
        """
        task = self._park(TaskState.IN_PROGRESS)
        agent = self._agent_with_the_job()
        agent._park_task_for_periodic_limit(_OutOfQuota())
        task = self.store.get("t1")
        self.assertEqual(
            getattr(task, "parked_from_state", ""), TaskState.IN_PROGRESS.value,
            f"a second park overwrote the recorded state: "
            f"{getattr(task, 'parked_from_state', '')!r}",
        )


if __name__ == "__main__":
    unittest.main()
