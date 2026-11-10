"""v2.2.252: THE TIME THE PROVIDER SPENDS BLOCKED IS NOT THE JOB'S TIME.

The company runtime parks a job when the provider's plan limit is
exhausted, and its parked-resume loop ends the job when the job's
DEADLINE passes while it is parked.

Live proof -- the LumiGreet job (8d350c8a), 2026-10-28, twice:

    20:35:34  qc_review -> parked   the minimax account is out of quota
    20:36:34  parked   -> failed    the minimax account stayed out of
                                     quota until the job's deadline passed

The job had 27 of its 28 files on disk. The provider's plan window
closed, the job waited for it -- and the wait was charged against the
CUSTOMER'S deadline, so the job died of a clock it never ran on.

    "jobs need to finnish there is no getting stuck unless its something
    like the API key stops working bots dont get to decide the completion
    of the job."
"""
from __future__ import annotations

import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel.agent import Agent, AgentConfig  # noqa: E402
from agentkernel.bus import MessageBus  # noqa: E402
from agentkernel.task import Task, TaskState  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402


class _NeverModel:
    async def complete(self, *a, **k):  # noqa: ANN001, ANN201
        raise AssertionError("the model must not be called")


class _OutOfQuota(Exception):
    """The provider's answer when the plan limit is reached."""

    provider = "minimax"


class TestTheProvidersWaitIsNotTheJobsTime(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self._old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = self._tmp.name
        self.addCleanup(self._restore_env)
        self.cid = "c-v2252"
        root = Path(self._tmp.name) / "companies" / "companies" / self.cid
        root.mkdir(parents=True, exist_ok=True)
        self.store = TaskStore(root / "tasks.json")
        self.task = Task.new("LumiGreet", spec={"brief": "build it"},
                             created_by="OWNER")
        # The deadline has already passed -- the job was submitted eleven
        # hours ago and the provider's window has just closed.
        self.task.deadline_at = time.time() - 3600.0
        self.store.save(self.task)
        self.bus = MessageBus(Path(self._tmp.name) / "messages.jsonl")
        cfg = AgentConfig(role="Programmer", company_id=self.cid,
                          system_prompt="", inbox=self.bus.subscribe("Programmer"),
                          preferred_model="mock", max_iterations=2)
        self.agent = Agent(config=cfg, bus=self.bus, tasks=self.store,
                           meter=None, model_client=_NeverModel())
        self.agent.current_task_id = self.task.id

    def tearDown(self) -> None:
        try:
            self.bus.close()
        except Exception:  # noqa: BLE001
            pass

    def _restore_env(self) -> None:
        if self._old is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old

    def test_the_job_is_parked_and_not_ended(self) -> None:
        """THE FIX. A provider window parks the job; it does not kill it."""
        self.agent._park_task_for_periodic_limit(_OutOfQuota())
        task = self.store.get(self.task.id)
        self.assertEqual(task.state, TaskState.PARKED)
        self.assertNotIn(task.state, TaskState.terminal())

    def test_the_deadline_moves_out_for_the_wait(self) -> None:
        """THE FIX. The wait is not charged against the customer's clock."""
        before = self.store.get(self.task.id).deadline_at
        self.agent._park_task_for_periodic_limit(_OutOfQuota())
        after = self.store.get(self.task.id).deadline_at
        self.assertGreater(after, before,
                           "the deadline did not move out: %r" % (after,))
        self.assertGreater(after, time.time(),
                           "the deadline is still in the past: %r" % (after,))

    def test_a_deadline_in_the_future_is_left_alone(self) -> None:
        """THE FIX. The grace never SHORTENS a deadline."""
        future = time.time() + 86400.0
        task = self.store.get(self.task.id)
        task.deadline_at = future
        self.store.save(task)
        self.agent._park_task_for_periodic_limit(_OutOfQuota())
        after = self.store.get(self.task.id).deadline_at
        self.assertGreaterEqual(after, future,
                                "the deadline was shortened: %r" % (after,))


if __name__ == "__main__":
    unittest.main()
