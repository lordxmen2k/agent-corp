"""THE RESCUE BUDGET IS PER PIECE (v2.2.227).

THE LIVE INCIDENT (LumiGreet job 69d124c5, measured on the v2.2.223
build).

The job's three rescues were spent. Both customer jobs sat at
``takeover_count = 3`` with a ``force_progress_cap_reached`` note, and a
piece that had NEVER been rescued could not be rescued either, because
the budget that was spent belonged to pieces that no longer existed.

So:

  * the PIECE counts its own rescues (a piece that is stuck is the one
    that stops), and
  * a rescue that picks up work NOBODY was doing -- a declared file that
    no piece owns -- gives the job a FRESH budget, because the budget
    exists to stop the kernel redoing the SAME work for ever, and that
    is not what this rescue is.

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
from agentkernel.task import Subtask, SubtaskState, Task  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402


class _NeverModel:
    async def complete(self, *a, **kw):  # pragma: no cover - not used
        return {"text": "", "tool_calls": []}


class TestTheBudget(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.mkdtemp(prefix="v2227-")
        self._old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = self._tmp
        self.addCleanup(self._restore_env)
        self.cid = "co-v2227"
        self.company = Path(self._tmp) / "companies" / "companies" / self.cid
        self.company.mkdir(parents=True, exist_ok=True)
        self.store = TaskStore(self.company / "tasks.json")
        self.bus = MessageBus(Path(self._tmp) / "messages.jsonl")
        self.bus.set_task_store(self.store)
        self.job = Task.new("job", spec={"brief": "do the thing."},
                             created_by="OWNER")
        self.store.save(self.job)
        self.piece = Subtask.new(
            parent_id=self.job.id, assigned_to="Programmer",
            title="the page", spec={"output_path": "jobs/x/index.html"})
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

    def test_a_piece_counts_its_own_rescues(self) -> None:
        ag = self._agent()
        self.assertEqual(0, ag._piece_takeover_count())
        ag._record_piece_takeover()
        self.assertEqual(1, ag._piece_takeover_count())

    def test_a_piece_that_was_never_rescued_counts_nothing(self) -> None:
        """The live case: the JOB's budget was spent, this piece's was not."""
        self.job.takeover_count = 3
        self.store.save(self.job)
        ag = self._agent()
        self.assertEqual(0, ag._piece_takeover_count(),
                         "the piece's budget is its own")

    def test_the_job_can_be_given_a_fresh_budget(self) -> None:
        self.job.takeover_count = 3
        self.store.save(self.job)
        self.store.reset_job_takeover(self.job.id)
        self.assertEqual(
            0, self.store.job_takeover_count(self.job.id),
            "a rescue that picks up work nobody was doing gives the job a "
            "fresh budget")

    def test_the_fresh_budget_survives_a_new_agent(self) -> None:
        self.job.takeover_count = 3
        self.store.save(self.job)
        self.store.reset_job_takeover(self.job.id)
        ag = self._agent()
        self.assertEqual(0, self.store.job_takeover_count(self.job.id))


if __name__ == "__main__":
    unittest.main()
