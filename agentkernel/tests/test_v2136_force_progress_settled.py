"""A RESCUE THAT REPEATS FOR EVER IS NOT A RESCUE.

v2.2.136. Found live, on the deployed product, by the northgate job
(493db010) during the final spread.

The kernel's force-progress gate steps in when an agent has stopped
making progress on a job: it takes the work over and finishes it. That
is a rescue, and it is worth doing.

But the gate was firing on a worker whose piece had ALREADY BEEN
PASSED. The live log, 1516 times over::

    turn complete: Programmer's subtask 8769ebf8 is passed; ending turn.
    force-progress: Programmer on task 493db010 iterated 1516 times
                    with no real work -- taking over on the agent's behalf

Two gates were fighting each other. The settled check ended the turn
for exactly the right reason -- the piece was ruled on, the work was
DONE. The force-progress gate then ran anyway, saw "no real work" (of
course there was none), and took over on the worker's behalf, re-asking
a worker whose piece had already been judged. The worker woke, ended
its turn for the same reason, and the gate fired again.

The measured cost on ONE job: 1516 iterations and climbing, 1976
re-dispatches, 9564 messages -- and the job never finished.

So the kernel now:

* does NOT fire the force-progress gate when the agent's own piece is
  SETTLED (a worker whose piece has been ruled on is FINISHED, not
  stuck -- there is nothing left to take over on); and
* counts takeovers PER JOB, with a cap, so no job can be taken over
  for ever by any other route.

These tests fail on the old code: the gate fired on the settled piece,
and there was no per-job cap at all.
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

try:
    # The constant is NEW in v2.2.136. It is imported defensively so
    # this test file LOADS on the old code and FAILS on its assertions
    # -- a collection error proves nothing about the defect.
    from agentkernel.budgets import max_job_takeovers
except ImportError:  # pragma: no cover - the old code
    def max_job_takeovers() -> int:
        return 3


class _Usage:
    input_tokens = 1
    output_tokens = 1
    total_tokens = 2


class _Meter:
    def record(self, *a, **kw):
        pass

    def snapshot(self):
        return ""

    def is_over_budget(self):
        return False

    def summary(self):
        return {}


class _ProseModel:
    """A model that answers with prose and never calls a tool.

    The live failure: the worker does no work, so the force-progress
    gate concludes the worker is stuck and takes over.
    """

    def __init__(self) -> None:
        self.calls: list[list[dict]] = []

    async def call(self, model=None, messages=None, tools=None, **kw):
        self.calls.append([dict(m) for m in (messages or [])])
        return ModelResponse(
            text='{"action": "respond", "message": "I looked at it."}',
            model="m", usage=_Usage(),
        )


class _ForceProgressBase(unittest.TestCase):
    """Drives one turn of a Programmer on a job, with a chosen piece state."""

    ROLE = "Programmer"

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.cid = "co-test"
        self.base = self.root / "companies" / self.cid
        self.job_dir = self.base / "workspace" / "jobs" / "job-1"
        self.job_dir.mkdir(parents=True, exist_ok=True)
        self._old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)
        self._old_cap = os.environ.get("AGENT_MAX_JOB_TAKEOVERS")
        os.environ["AGENT_MAX_JOB_TAKEOVERS"] = "3"

        self.store = TaskStore(self.base / "tasks.json")
        self.task = Task(
            id="job-1", title="t",
            spec={"output_path": "jobs/job-1/out.md", "brief": "write the thing"},
            state=TaskState.IN_PROGRESS, created_at=0.0, updated_at=0.0,
            created_by="OWNER")
        self.store.save(self.task)
        self.sub = Subtask.new(
            parent_id="job-1", assigned_to=self.ROLE, title="t",
            spec={"output_path": "jobs/job-1/out.md"}, final=True)
        self.store.save_subtask(self.sub)

    def tearDown(self) -> None:
        if self._old is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old
        if self._old_cap is None:
            os.environ.pop("AGENT_MAX_JOB_TAKEOVERS", None)
        else:
            os.environ["AGENT_MAX_JOB_TAKEOVERS"] = self._old_cap
        self.tmp.cleanup()

    def _settle_the_piece(self) -> None:
        """The piece is PASSED: the QC ruled on it and the work is DONE."""
        self.sub.state = SubtaskState.PASSED
        self.sub.deliverable_path = "jobs/job-1/out.md"
        self.store.save_subtask(self.sub)

    def _drive(self, model=None, iters: int = 6):
        from agentkernel.bus import MessageBus
        from agentkernel.message import Message, MessageKind

        model = model or _ProseModel()
        bus = MessageBus(self.root / "messages.jsonl")
        bus._company_id = self.cid
        bus.set_task_store(self.store)
        bus.set_task_lookup(self.store.get)
        cfg = AgentConfig(
            role=self.ROLE, company_id=self.cid, system_prompt="",
            inbox=asyncio.Queue(), preferred_model="m")
        ag = Agent(config=cfg, bus=bus, tasks=self.store,
                   meter=_Meter(), model_client=model)
        ag.current_task_id = "job-1"
        ag.current_subtask_id = self.sub.id
        # The live job had accumulated well past the gate's threshold
        # (1516 iterations) on the SAME task. The counter is what made
        # the gate fire; reproduce that state exactly.
        ag._model_iters_on_task = iters
        event = Message.new(
            from_role="HARNESS", to_role=self.ROLE, kind=MessageKind.REQUEST,
            body={"text": "do the work", "task_id": "job-1",
                  "subtask_id": self.sub.id},
            task_id="job-1", company_id=self.cid)
        result = asyncio.run(ag.think_and_act(event))
        return ag, result, bus


class TestASettledPieceIsNotTakenOverForever(_ForceProgressBase):
    def test_the_gate_does_not_fire_on_a_settled_piece(self) -> None:
        """THE FIX. A settled piece is FINISHED, not stuck.

        On the old code the gate fired here: it took over on a worker
        whose piece had already been PASSED and re-asked it to write a
        file the QC had already ruled on. That re-ask woke the worker,
        the worker ended its turn again (the piece was settled), and
        the gate fired again -- for ever.
        """
        self._settle_the_piece()
        _ag, result, bus = self._drive()

        self.assertEqual(
            bus.crutch_counters.get("force_progress_takeover", 0), 0,
            "the force-progress gate TOOK OVER a worker whose piece had "
            "already been PASSED: the work is done, there is nothing left "
            "to take over on, and this is the loop that ran 1516 times on "
            "the live northgate job")
        redispatch = [m for m in (result.new_messages or [])
                      if isinstance(getattr(m, "body", None), dict)
                      and m.body.get("redispatch")]
        self.assertFalse(
            redispatch,
            "the kernel re-asked a worker whose piece had already been "
            "ruled on: the worker wakes, ends its turn for the same "
            "reason, and the gate fires again -- an infinite loop")
        self.assertEqual(
            bus.crutch_counters.get("force_progress_cap_reached", 0), 0,
            "the gate never fired, so the job's rescue budget was never "
            "touched")

    def test_the_settled_turn_still_ends(self) -> None:
        """The settled check keeps its job: the turn ends, no work done.

        The fix must not turn the settled piece into a reason to KEEP
        working. The turn still ends, and the worker still writes
        nothing -- there is simply no takeover on top of it.
        """
        self._settle_the_piece()
        _ag, result, _bus = self._drive()
        self.assertFalse(
            result.task_complete,
            "the turn reported completion, but the piece is settled and "
            "the worker did nothing -- the turn must end, not complete")


class TestBTheJobHasABudgetOfRescues(_ForceProgressBase):
    def test_a_job_that_spent_its_budget_is_not_taken_over_again(self) -> None:
        """THE FIX. The rescue budget is counted PER JOB.

        On the old code there was no budget at all: the gate would take
        over the same job for ever, whichever route led there.
        """
        cap = max_job_takeovers()
        self.task.takeover_count = cap
        self.store.save(self.task)

        _ag, _result, bus = self._drive()

        self.assertEqual(
            bus.crutch_counters.get("force_progress_takeover", 0), 0,
            "the kernel took over a job that had already spent its whole "
            "rescue budget (%d)" % cap)
        self.assertEqual(
            bus.crutch_counters.get("force_progress_cap_reached", 0), 1,
            "hitting the budget was not recorded: the job needs a human "
            "and nobody was told")

    def test_the_budget_is_counted_on_the_job_not_the_turn(self) -> None:
        """THE FIX. The counter lives on the JOB.

        The agent is recreated every turn; the task is not. A counter
        on the agent would reset every turn and be no cap at all --
        the same mistake the paid-render cap already made once.
        """
        self.sub.state = SubtaskState.RUNNING
        self.store.save_subtask(self.sub)

        _ag, _result, bus = self._drive()
        self.assertEqual(
            bus.crutch_counters.get("force_progress_takeover", 0), 1,
            "the gate did not fire on a piece that is still RUNNING: the "
            "rescue is the mechanism that unsticks a live job")
        task = self.store.get("job-1")
        self.assertEqual(
            getattr(task, "takeover_count", 0), 1,
            "the takeover was not charged to the JOB: the count lives on "
            "the task, so a new turn and a new process read the same "
            "number")

    def test_the_cap_is_reported_once_per_job_not_once_per_turn(self) -> None:
        """THE FIX. One job out of rescues is ONE fact, not one per turn.

        The gate fires on every turn of a stuck job. A counter that
        moved each time would report dozens of risk events for the one
        thing that matters -- the same inflation v2.2.54 fixed, where
        one job's own gate accounted for 568 of the 660 interventions
        charged to it.
        """
        cap = max_job_takeovers()
        self.task.takeover_count = cap
        self.store.save(self.task)

        reported = 0
        for _ in range(3):
            _ag, _result, bus = self._drive()
            reported += int(bus.crutch_counters.get("force_progress_cap_reached", 0))
            # every turn lands on the same capped job
            self.assertEqual(
                self.store.get("job-1").takeover_count, cap,
                "the job's takeover count moved even though the kernel "
                "refused to take over again")

        self.assertEqual(
            reported, 1,
            "the job out of rescues was reported %d times over three "
            "turns: it is ONE fact about the job, and a counter that "
            "inflates is a counter that parks good work" % reported)


class TestCTheRescueStillWorks(_ForceProgressBase):
    def test_a_live_piece_is_still_taken_over(self) -> None:
        """THE OLD CASE STILL WORKS.

        The gate is the mechanism that unsticks a worker that stopped
        working on a piece that is still open. Narrowing the gate must
        not switch that off: a worker with a RUNNING piece and no work
        done is still taken over, exactly as before.
        """
        self.sub.state = SubtaskState.RUNNING
        self.store.save_subtask(self.sub)

        _ag, result, bus = self._drive()

        self.assertEqual(
            bus.crutch_counters.get("force_progress_takeover", 0), 1,
            "the force-progress gate no longer fires on a RUNNING piece: "
            "the rescue that unsticks a live job has been switched off")
        to_worker = [m for m in (result.new_messages or [])
                     if getattr(m, "to_role", "") == self.ROLE]
        self.assertTrue(
            to_worker,
            "the kernel took over but told nobody: the worker was not "
            "asked to write the deliverable")


if __name__ == "__main__":
    unittest.main()
