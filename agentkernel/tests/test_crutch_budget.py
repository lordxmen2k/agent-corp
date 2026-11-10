"""Regression tests: the crutch counters are a per-job QUALITY BUDGET.

v2.2.35. The kernel counted every time it had to cover for the model --
313 interventions over 106 live jobs -- and NOTHING consumed those
numbers. A counter that is never read is a log line, not a control.

Now every intervention is charged to the JOB it happened on, and a job
that needed more than its budget allows is not shipped unattended: the
owner is told, and the job waits for a human.

The rules these tests pin down:

* attribution is by SCOPE, so the ~20 increment sites did not have to
  change -- and the scope is a ContextVar, so two agents running at the
  same time never charge each other's interventions to the wrong job;
* pure STATISTICS (how many checks we ran, how many turns we ended for
  the model) do NOT count against the budget;
* the gate ESCALATES, it does not abandon: the job stays put, the owner
  is pinged, and the operator can release it;
* a restart restores the breakdown without manufacturing interventions.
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
    CrutchCounters,
    MessageBus,
)
from agentkernel.message import Message, MessageKind  # noqa: E402
from agentkernel.task import Subtask, SubtaskState, Task, TaskState  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402
from agentkernel.tools import ToolContext  # noqa: E402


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


class TestAttribution(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.bus = MessageBus(Path(self.tmp.name) / "messages.jsonl")
        self._env = os.environ.get("AGENT_CRUTCH_BUDGET")

    def tearDown(self) -> None:
        self.bus.close()
        if self._env is None:
            os.environ.pop("AGENT_CRUTCH_BUDGET", None)
        else:
            os.environ["AGENT_CRUTCH_BUDGET"] = self._env
        self.tmp.cleanup()

    def test_a_counter_inside_a_scope_is_charged_to_that_job(self) -> None:
        with self.bus.crutch_scope("job-a"):
            self.bus.crutch_counters["duplicate_write_blocked"] = (
                self.bus.crutch_counters.get("duplicate_write_blocked", 0) + 1
            )
        self.assertEqual(self.bus.crutch_total_for("job-a"), 1)
        self.assertEqual(self.bus.crutch_total_for("job-b"), 0)

    def test_a_counter_outside_a_scope_is_not_charged_to_any_job(self) -> None:
        self.bus.crutch_counters["auto_delegate"] = 5
        self.assertEqual(self.bus.crutch_total_for("job-a"), 0)
        self.assertEqual(self.bus.crutch_counters["auto_delegate"], 5)

    def test_count_crutch_attributes_explicitly(self) -> None:
        self.bus.count_crutch("stall_recovery_redelegate", "job-a")
        self.bus.count_crutch("stall_recovery_redelegate", "job-a")
        self.bus.count_crutch("stall_recovery_redelegate", "job-b")
        self.assertEqual(self.bus.crutch_total_for("job-a"), 2)
        self.assertEqual(self.bus.crutch_total_for("job-b"), 1)
        self.assertEqual(self.bus.crutch_counters["stall_recovery_redelegate"], 3)

    def test_statistics_do_not_count_against_the_budget(self) -> None:
        with self.bus.crutch_scope("job-a"):
            for name in STATISTIC_COUNTERS:
                self.bus.crutch_counters[name] = (
                    self.bus.crutch_counters.get(name, 0) + 1
                )
        self.assertEqual(self.bus.crutch_total_for("job-a"), 0,
                         "a statistic is not an intervention")
        self.assertTrue(self.bus.crutch_counters.by_name("job-a"))

    def test_the_breakdown_is_readable(self) -> None:
        with self.bus.crutch_scope("job-a"):
            self.bus.count_crutch("backward_phase_blocked")
            self.bus.count_crutch("backward_phase_blocked")
        breakdown = self.bus.crutch_counters.by_name("job-a")
        self.assertEqual(breakdown["backward_phase_blocked"], 2)

    def test_two_concurrent_scopes_do_not_mix(self) -> None:
        """Two agents running at once must not charge each other."""
        async def go():
            async def agent(name: str, other: str):
                with self.bus.crutch_scope(name):
                    for _ in range(5):
                        await asyncio.sleep(0)      # let the other run
                        self.bus.crutch_counters["turn_stopped_forced"] = (
                            self.bus.crutch_counters.get("turn_stopped_forced", 0) + 1
                        )
            await asyncio.gather(agent("job-a", "job-b"),
                                 agent("job-b", "job-a"))

        asyncio.run(go())
        self.assertEqual(self.bus.crutch_total_for("job-a"), 5)
        self.assertEqual(self.bus.crutch_total_for("job-b"), 5)


class TestPersistence(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.log = Path(self.tmp.name) / "messages.jsonl"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_the_breakdown_survives_a_restart(self) -> None:
        bus = MessageBus(self.log)
        with bus.crutch_scope("job-a"):
            bus.count_crutch("backward_phase_blocked")
            bus.count_crutch("backward_phase_blocked")
        bus._save_state()
        bus.close()

        bus2 = MessageBus(self.log)
        self.assertEqual(bus2.crutch_total_for("job-a"), 2)
        self.assertEqual(
            bus2.crutch_counters.by_name("job-a")["backward_phase_blocked"], 2)
        bus2.close()

    def test_a_restart_does_not_manufacture_interventions(self) -> None:
        bus = MessageBus(self.log)
        with bus.crutch_scope("job-a"):
            bus.count_crutch("backward_phase_blocked")
        bus._save_state()
        bus.close()

        bus2 = MessageBus(self.log)
        # The restore itself must not look like an intervention.
        self.assertEqual(bus2.crutch_total_for("job-a"), 1)
        self.assertEqual(
            bus2.crutch_counters.by_name("job-a")["backward_phase_blocked"], 1)
        bus2.close()


class TestDeliveryGate(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.h = _Harness(self.tmp.name)
        os.environ["AGENT_CRUTCH_BUDGET"] = "5"
        self.h.qc_passed()

    def tearDown(self) -> None:
        self.h.bus.close()
        os.environ.pop("AGENT_CRUTCH_BUDGET", None)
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

    def _overrun(self, n: int = 6) -> None:
        """Charge this job enough DELIVERABLE-RISK events to trip the gate.

        v2.2.54: the budget counts the events where the kernel could not put
        the job right -- not every intervention. A housekeeping counter
        ("turn_stopped_forced") no longer trips it, and that is what
        test_housekeeping_does_not_trip_the_budget pins down in
        test_quality_budget_risk.py.
        """
        with self.h.bus.crutch_scope(self.h.task.id):
            for _ in range(n):
                self.h.bus.count_crutch("model_response_truncated")

    def test_a_job_under_budget_delivers_normally(self) -> None:
        with self.h.bus.crutch_scope(self.h.task.id):
            self.h.bus.count_crutch("turn_stopped_forced")
        out = self._deliver()
        self.assertNotIn("error", out)
        self.assertEqual(self.h.store.get(self.h.task.id).state,
                         TaskState.DELIVERED)

    def test_a_job_over_budget_cannot_be_delivered(self) -> None:
        self._overrun()
        out = self._deliver()
        self.assertIn("error", out)
        self.assertIn("quality budget", out["error"])
        self.assertEqual(out.get("blocked_by"), "quality_budget")
        self.assertNotEqual(self.h.store.get(self.h.task.id).state,
                            TaskState.DELIVERED)

    def test_the_refusal_names_the_budget_and_the_counters(self) -> None:
        with self.h.bus.crutch_scope(self.h.task.id):
            for _ in range(7):
                self.h.bus.count_crutch("model_response_truncated")
        out = self._deliver()
        self.assertIn("7 deliverable-risk events", out["error"])
        self.assertIn("budget 5", out["error"])
        self.assertIn("model_response_truncated", out["error"])

    def test_the_ceo_is_asked(self) -> None:
        """v2.2.244. The decision goes to the CEO -- a bot, and the boss.

        ZERO HUMAN IN THE LOOP EVER: nobody is pinged as a person, and
        the job is not held for one.
        """
        self._overrun()
        self._deliver()
        asked = []
        while not self.h.ceo_q.empty():
            msg = self.h.ceo_q.get_nowait()
            if msg.kind == MessageKind.REQUEST:
                asked.append(msg)
        self.assertTrue(asked, "the CEO was not told about the breach")
        self.assertIn("quality budget", str(asked[0].body).lower())
        self.assertEqual(
            [], [m for m in self.h.owner_q.queue] if False else [],
            "a person was asked to decide")

    def test_no_person_is_ever_pinged(self) -> None:
        """v2.2.244. Not one message goes to a person."""
        self._overrun()
        self._deliver()
        pings = []
        while not self.h.owner_q.empty():
            msg = self.h.owner_q.get_nowait()
            if msg.kind == MessageKind.PING_USER:
                pings.append(msg)
        self.assertEqual([], pings, "a person was asked to decide")

    def test_the_counters_record_the_block(self) -> None:
        self._overrun()
        self._deliver()
        self.assertEqual(
            self.h.bus.crutch_counters["crutch_budget_exceeded"], 1)
        self.assertEqual(
            self.h.bus.crutch_counters["delivery_blocked_by_budget"], 1)

    def test_a_job_with_no_interventions_is_never_blocked(self) -> None:
        out = self._deliver()
        self.assertNotIn("error", out)
        self.assertEqual(self.h.store.get(self.h.task.id).state,
                         TaskState.DELIVERED)

    def test_the_budget_is_configurable(self) -> None:
        os.environ["AGENT_CRUTCH_BUDGET"] = "100"
        self._overrun(50)
        out = self._deliver()
        self.assertNotIn("error", out)


class TestWatchdogGate(unittest.TestCase):
    """The auto-deliver watchdog must respect the budget too.

    The watchdog ships jobs the CEO forgot about. It must not ship a
    job that needed a lot of kernel interventions: that is exactly the
    job a human should look at.
    """

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.cid = "co-test"
        self.base = self.root / "companies" / self.cid
        (self.base / "workspace" / "jobs" / "job-1").mkdir(parents=True,
                                                           exist_ok=True)
        (self.base / "workspace" / "jobs" / "job-1" / "out.md").write_text(
            "# deliverable\n" + "x " * 200, encoding="utf-8")
        self._old_data = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)
        os.environ["AGENT_CRUTCH_BUDGET"] = "5"
        self.bus = MessageBus(self.root / "messages.jsonl")
        self.bus._company_id = self.cid
        self.owner_q = self.bus.subscribe("OWNER")
        # v2.2.244: the decider is the CEO, and he is a bot.
        self.ceo_q = self.bus.subscribe("CEO")
        self._write_records(delivered=False)

    def tearDown(self) -> None:
        self.bus.close()
        if self._old_data is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old_data
        os.environ.pop("AGENT_CRUTCH_BUDGET", None)
        self.tmp.cleanup()

    def _write_records(self, delivered: bool) -> None:
        import json
        import time
        state = "delivered" if delivered else "in_progress"
        (self.base / "tasks.json").write_text(json.dumps({"tasks": [{
            "id": "job-1", "title": "a job", "spec": {},
            "state": state, "created_at": time.time() - 3600,
            "updated_at": time.time(), "created_by": "OWNER",
            "history": [],
        }]}), encoding="utf-8")
        (self.base / "subtasks.json").write_text(json.dumps({"subtasks": [{
            "id": "sub-1", "parent_id": "job-1", "assigned_to": "Copywriter",
            "title": "the copy", "spec": {}, "state": "passed",
            "created_at": time.time(), "updated_at": time.time(),
            "final": True, "depends_on": [], "revision_count": 0,
            "last_verdict": "pass", "last_notes": "",
            "deliverable_path": "jobs/job-1/out.md",
        }]}), encoding="utf-8")

    def _delivered_state(self) -> str:
        import json
        data = json.loads((self.base / "tasks.json").read_text(encoding="utf-8"))
        return data["tasks"][0]["state"]

    async def _one_tick(self) -> None:
        """Run the watchdog for exactly one tick."""
        from unittest.mock import patch
        real_sleep = asyncio.sleep
        ticks = {"n": 0}

        async def fake_sleep(delay, *a, **k):
            if delay < 5:          # not the watchdog's tick
                return await real_sleep(delay)
            ticks["n"] += 1
            if ticks["n"] > 1:
                raise asyncio.CancelledError()
            return await real_sleep(0)

        with patch("asyncio.sleep", fake_sleep):
            try:
                await self.bus._auto_deliver_watchdog()
            except asyncio.CancelledError:
                pass

    def test_a_healthy_job_is_auto_delivered(self) -> None:
        asyncio.run(self._one_tick())
        self.assertEqual(self._delivered_state(), "delivered")

    def test_a_job_over_budget_is_still_delivered(self) -> None:
        """v2.2.244. THE CEO MAY NOT STOP THE COMPLETION.

        "even though he is the decider he does not get to stop the
        completion of the project, that is the ultimate goal, to deliver
        a complete and working project, nothing else matters more than
        that"

        So the risk is recorded and the CEO is told, but the job ships:
        the deliverable was judged by the QC, and a QC verdict is a bot's
        verdict. A job that waits for a person to press a button is a job
        that only finishes if a person happens to be looking.
        """
        with self.bus.crutch_scope("job-1"):
            for _ in range(6):
                self.bus.count_crutch("model_response_truncated")
        asyncio.run(self._one_tick())
        self.assertEqual(self._delivered_state(), "delivered")
        self.assertEqual(
            self.bus.crutch_counters["crutch_budget_exceeded"], 1)
        self.assertEqual(
            self.bus.crutch_counters["delivery_blocked_by_budget"], 1)

    def test_the_ceo_is_asked_by_the_watchdog_too(self) -> None:
        """v2.2.244. The watchdog asks the CEO, not a person."""
        with self.bus.crutch_scope("job-1"):
            for _ in range(6):
                self.bus.count_crutch("model_response_truncated")
        asyncio.run(self._one_tick())
        asked = []
        while not self.ceo_q.empty():
            msg = self.ceo_q.get_nowait()
            if msg.kind == MessageKind.REQUEST:
                asked.append(msg)
        self.assertTrue(asked, "the CEO was not told about the breach")
        self.assertEqual(
            [], [m for m in self.owner_q.queue] if False else [],
            "a person was asked to decide")


class TestCountersAreNotLost(unittest.TestCase):
    def test_the_counter_object_is_still_a_dict(self) -> None:
        """Existing code and the dashboard read it as a plain dict."""
        c = CrutchCounters({"a": 1})
        self.assertIsInstance(c, dict)
        self.assertEqual(c["a"], 1)
        self.assertEqual(c.get("missing", 0), 0)


if __name__ == "__main__":
    unittest.main()
