"""Regression tests: the quality budget must measure the DELIVERABLE.

v2.2.54. The per-job quality budget counted every kernel counter that was
not a statistic, so it counted the kernel's HOUSEKEEPING: a CEO that
re-delegated 31 times, a worker that re-wrote a file it had already
written, a model that tried to drag a task backwards.

The measurement said that number does not predict the deliverable. Over the
20-brief live eval the Pearson correlation between a job's intervention
count and its rubric score was **+0.06**. The six jobs OVER the budget
averaged **1.000**. The ONE job that failed (0.800) was UNDER it. So the
budget was parking good work and missing the bad one -- backwards, and it
re-opened the manual last mile the product was supposed to close.

Two defects, one root cause (the gate measuring the wrong thing):

1. The gate counted the wrong events. It now counts the
   ``DELIVERABLE_RISK_COUNTERS`` -- the events where the kernel could NOT
   put the job right on its own.

2. The gate counted ITSELF. ``crutch_budget_exceeded`` and
   ``delivery_blocked_by_budget`` were charged to the same per-job bucket
   the gate reads, once per delivery attempt. The CEO retries, so one
   parked job produced 284 counts -- 568 of the 660 interventions the live
   system recorded against it -- and 284 owner pings. The instrument was
   measuring its own reaction.

These tests fail on the old code.
"""
import asyncio
import os
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel.bus import (  # noqa: E402
    STATISTIC_COUNTERS,
    MessageBus,
)

try:
    from agentkernel.bus import DELIVERABLE_RISK_COUNTERS
except ImportError:  # the OLD code: the set does not exist yet
    # The import is allowed to fail so that the BEHAVIOURAL tests below
    # still run and still fail on the old code. A collection error would
    # hide which behaviour regressed.
    DELIVERABLE_RISK_COUNTERS = frozenset()
from agentkernel.message import MessageKind  # noqa: E402
from agentkernel.task import Subtask, SubtaskState, Task, TaskState  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402
from agentkernel.tools import ToolContext  # noqa: E402

# Counters that are the kernel's housekeeping, not the deliverable's risk.
HOUSEKEEPING = (
    "planning_dedupe_block",
    "duplicate_write_blocked",
    "backward_phase_blocked",
    "settled_write_refused",
    "terminal_subtask_pin_refused",
    "turn_stopped_forced",
    "max_tool_calls_cap",
    "stall_recovery_redelegate",
)


class _StubState:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []


class _Harness:
    def __init__(self, tmp: str):
        self.store = TaskStore(Path(tmp) / "tasks.json")
        self.task = Task.new("job", spec={}, created_by="test")
        self.store.save(self.task)
        self.sub = Subtask.new(
            parent_id=self.task.id, assigned_to="Copywriter",
            title="Write the copy", spec={}, final=True,
        )
        self.store.save_subtask(self.sub)
        self.bus = MessageBus(Path(tmp) / "messages.jsonl")
        self.owner_q = self.bus.subscribe("OWNER")
        # v2.2.244: the decider is the CEO, and he is a bot.
        self.ceo_q = self.bus.subscribe("CEO")

    def ctx(self, role: str = "CEO") -> ToolContext:
        return ToolContext(
            role=role, company_id="c1", bus=self.bus, tasks=self.store,
            state=_StubState(), meter=None, current_task_id=self.task.id,
            current_subtask_id=self.sub.id, turn_written_paths=set(),
        )

    def qc_passed(self) -> None:
        self.sub.transition(SubtaskState.PASSED, by="QC")
        self.store.save_subtask(self.sub)


class _BudgetBase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.h = _Harness(self.tmp.name)
        self.h.qc_passed()
        self._env = os.environ.get("AGENT_CRUTCH_BUDGET")

    def tearDown(self) -> None:
        self.h.bus.close()
        if self._env is None:
            os.environ.pop("AGENT_CRUTCH_BUDGET", None)
        else:
            os.environ["AGENT_CRUTCH_BUDGET"] = self._env
        self.tmp.cleanup()

    def _deliver(self, role: str = "CEO") -> dict:
        from agentkernel.tools import _update_task
        ctx = self.h.ctx(role)
        loop = asyncio.new_event_loop()
        try:
            return loop.run_until_complete(
                _update_task.fn({"task_id": self.h.task.id,
                                 "status": "delivered"}, ctx))
        finally:
            loop.close()

    def _charge(self, counter: str, n: int) -> None:
        with self.h.bus.crutch_scope(self.h.task.id):
            for _ in range(n):
                self.h.bus.count_crutch(counter)

    def _pings(self) -> list:
        """v2.2.244. The decider is the CEO, so the CEO is asked."""
        pings = []
        while not self.h.ceo_q.empty():
            msg = self.h.ceo_q.get_nowait()
            if msg.kind == MessageKind.REQUEST:
                pings.append(msg)
        return pings

    def _person_pings(self) -> list:
        pings = []
        while not self.h.owner_q.empty():
            msg = self.h.owner_q.get_nowait()
            if msg.kind == MessageKind.PING_USER:
                pings.append(msg)
        return pings


class TestTheBudgetMeasuresTheDeliverable(_BudgetBase):
    """The gate must trip on artifact risk, not on housekeeping."""

    def test_the_kernel_declares_which_counters_are_deliverable_risk(self):
        """Without the declaration the budget has nothing to measure."""
        self.assertTrue(
            DELIVERABLE_RISK_COUNTERS,
            "the kernel does not declare which counters mean the DELIVERABLE "
            "is at risk, so the budget can only count housekeeping")

    def test_housekeeping_does_not_trip_the_budget(self) -> None:
        """A job the kernel had to shepherd a lot still ships on its own.

        This is the defect. The live system parked six jobs that scored
        1.000 because the CEO re-delegated, and missed the one job that
        scored 0.800.
        """
        for counter in HOUSEKEEPING:
            self._charge(counter, 20)
        out = self._deliver()
        self.assertNotIn("error", out,
                         "housekeeping must not park a deliverable")
        self.assertEqual(self.h.store.get(self.h.task.id).state,
                         TaskState.DELIVERED)

    def test_a_deliverable_risk_event_trips_the_budget(self) -> None:
        """The events that mean the artifact is in trouble still gate."""
        os.environ["AGENT_CRUTCH_BUDGET"] = "4"
        self._charge("model_response_truncated", 5)
        out = self._deliver()
        self.assertIn("error", out)
        self.assertEqual(out.get("blocked_by"), "quality_budget")

    def test_every_risk_counter_is_registered(self) -> None:
        """A risk counter that is not registered is lost on every restart.

        The loader only restores known counter names. An unregistered risk
        counter would reset the count of a job whose document had been cut
        off -- and the gate would let it ship.
        """
        for name in DELIVERABLE_RISK_COUNTERS:
            self.assertIn(name, self.h.bus.crutch_counters,
                          f"{name} is used by the gate but is not registered")

    def test_no_risk_counter_is_also_a_statistic(self) -> None:
        """A counter cannot be both 'pure statistics' and a risk event."""
        overlap = DELIVERABLE_RISK_COUNTERS & STATISTIC_COUNTERS
        self.assertEqual(overlap, set(),
                         f"a counter cannot be in both sets: {overlap}")

    def test_the_gate_does_not_count_itself(self) -> None:
        """The breach must not be charged to the budget it is measured by."""
        os.environ["AGENT_CRUTCH_BUDGET"] = "2"
        self._charge("model_response_truncated", 3)
        before = self.h.bus.crutch_risk_total_for(self.h.task.id)
        self._deliver()
        self._deliver()
        self._deliver()
        after = self.h.bus.crutch_risk_total_for(self.h.task.id)
        self.assertEqual(before, after,
                         "the gate inflated the number the gate reads")
        self.assertEqual(self.h.bus.crutch_counters["crutch_budget_exceeded"], 1)
        self.assertEqual(
            self.h.bus.crutch_counters["delivery_blocked_by_budget"], 1)

    def test_the_ceo_is_asked_once(self) -> None:
        """v2.2.244. The CEO is asked once, not once per retry."""
        os.environ["AGENT_CRUTCH_BUDGET"] = "2"
        self._charge("model_response_truncated", 3)
        self._deliver()
        self._deliver()
        self._deliver()
        pings = self._pings()
        self.assertEqual(len(pings), 1,
                         f"the CEO was asked {len(pings)} times")
        self.assertEqual([], self._person_pings(),
                         "a person was asked to decide")

    def test_the_escalation_survives_a_restart(self) -> None:
        """A restart must not re-ping a job that was already escalated."""
        os.environ["AGENT_CRUTCH_BUDGET"] = "2"
        self._charge("model_response_truncated", 3)
        self._deliver()
        self.assertEqual(len(self._pings()), 1)
        self.assertEqual([], self._person_pings(),
                         "a person was asked to decide")
        self.h.bus._save_state()
        log = Path(self.tmp.name) / "messages.jsonl"
        self.h.bus.close()

        # A fresh bus restores the persisted state, including the set of
        # jobs whose breach was already escalated.
        bus2 = MessageBus(log)
        try:
            self.assertIn(self.h.task.id, bus2._quality_budget_escalated)
            self.assertFalse(bus2.escalate_quality_budget(self.h.task.id),
                             "a restarted bus re-escalated a known job")
        finally:
            bus2.close()


class TestTheCalibration(_BudgetBase):
    """The threshold comes from the live measurement, not from a guess."""

    def test_the_default_budget_is_four(self) -> None:
        """Calibrated on the 20 live eval jobs.

        19 of the 20 scored 1.000 and had at most 2 deliverable-risk
        events. The one job that genuinely needed a human had 8. Four is
        the threshold that leaves the good work alone and still catches the
        pathological tail.
        """
        os.environ.pop("AGENT_CRUTCH_BUDGET", None)
        self.assertEqual(self.h.bus.crutch_budget(), 4)

    def test_a_good_job_ships_unattended(self) -> None:
        """A job with a couple of risk events ships on its own.

        Nineteen of the twenty live eval jobs scored 1.000 and had at most
        two deliverable-risk events. They must not need a human.
        """
        os.environ.pop("AGENT_CRUTCH_BUDGET", None)
        self._charge("model_time_budget_exhausted", 2)
        out = self._deliver()
        self.assertNotIn("error", out,
                         "a job the system shipped well must not be parked")
        self.assertEqual(self.h.store.get(self.h.task.id).state,
                         TaskState.DELIVERED)

    def test_the_job_that_needed_a_human_still_trips(self) -> None:
        """The press kit: 8 risk events, and it WAS parked by hand.

        This is the one job in the live eval that genuinely needed an
        operator, so the gate must still catch it -- the fix is not "stop
        the gate", it is "stop the gate from parking the jobs that did not
        need it".
        """
        os.environ.pop("AGENT_CRUTCH_BUDGET", None)
        self._charge("model_time_budget_exhausted", 6)
        self._charge("deliverable_path_corrected", 2)
        out = self._deliver()
        self.assertIn("error", out)
        self.assertEqual(out.get("blocked_by"), "quality_budget")

    def test_the_pathological_tail_is_caught(self) -> None:
        """Nine risk events: the kernel really could not put this right."""
        os.environ.pop("AGENT_CRUTCH_BUDGET", None)
        self._charge("model_response_truncated", 9)
        out = self._deliver()
        self.assertIn("error", out)
        self.assertEqual(out.get("blocked_by"), "quality_budget")

    def test_the_budget_is_configurable(self) -> None:
        os.environ["AGENT_CRUTCH_BUDGET"] = "100"
        self._charge("model_response_truncated", 20)
        out = self._deliver()
        self.assertNotIn("error", out)


if __name__ == "__main__":
    unittest.main()
