"""A PLAN THAT DID NOT GO THROUGH MUST NOT LEAVE THE JOB ORPHANED.

v2.2.139. Found live, on the deployed product, during the final eval
spread: the Kestrel job (c0646a8d) died with no pieces and no
deliverable, and the auto-deliver watchdog logged

    auto-deliver: task c0646a8d (...) -- no subtasks and no workspace
    files; skipping

every fifteen seconds, for the rest of the job's life, until the eval
killed it.

The cause, from the log:

    stuck detection: COO called the same tool 3x in a row: submit_plan
    tool_call submit_plan -> {"error": "submit_plan requires non-empty
                                'subtasks' list"}

The CEO had delegated "plan and dispatch this job" to the COO. The
COO called ``submit_plan`` three times with no subtasks; every call
errored; the stuck detector ended the turn -- correctly, the model was
looping on a failing tool -- and then NOTHING re-planned the job.

The gate that should have rescued this asks "has this agent been going
round in circles?" -- it counts ITERATIONS. The planner had two. So the
gate never fired, and the job was orphaned by a tool error.

The fix is in the kernel: a ``submit_plan`` that FAILED is remembered,
and the force-progress gate treats it as what it is -- a stuck planner.
The job gets the default plan (one piece, the role the spec names, the
file the brief DECLARED) instead of an orphan. The takeover is charged
to the job, so the job's rescue budget still bounds it.

These tests fail on the old code: the job was left with no subtasks and
the counter never moved.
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
from agentkernel.task import Task, TaskState
from agentkernel.task_store import TaskStore


class _Usage:
    input_tokens = 1
    output_tokens = 1
    total_tokens = 2


class _Meter:
    def record(self, *a, **kw):
        pass

    def snapshot(self):
        return ""


class _FailedPlanModel:
    """A planner whose submit_plan call never carries a subtask.

    This is the live failure: the model calls the tool with no plan in
    it, every call errors, and the turn ends.
    """

    def __init__(self) -> None:
        self.calls: list[list[dict]] = []

    async def call(self, model=None, messages=None, tools=None, **kw):
        self.calls.append([dict(m) for m in (messages or [])])
        return ModelResponse(
            text="",
            tool_calls=[ToolCall(name="submit_plan",
                                 arguments={"task_id": "job-1"})],
            model="m", usage=_Usage(),
        )


class TestAFailedPlanIsNotAnOrphan(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.cid = "co-test"
        self.base = self.root / "companies" / self.cid
        (self.base / "workspace" / "jobs" / "job-1").mkdir(parents=True,
                                                            exist_ok=True)
        self._old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)

        self.store = TaskStore(self.base / "tasks.json")
        self.task = Task(
            id="job-1", title="Write the scope proposal",
            spec={"output_path": "jobs/job-1/proposal.md",
                  "assigned_to": "Writer",
                  "deliverable_filename": "proposal.md",
                  "brief": "Write the scope proposal the customer asked for."},
            state=TaskState.IN_PROGRESS, created_at=0.0, updated_at=0.0,
            created_by="OWNER")
        self.store.save(self.task)

    def tearDown(self) -> None:
        if self._old is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old
        self.tmp.cleanup()

    def _drive(self):
        from agentkernel.bus import MessageBus
        from agentkernel.message import Message, MessageKind

        bus = MessageBus(self.root / "messages.jsonl")
        bus._company_id = self.cid
        bus.set_task_store(self.store)
        bus.set_task_lookup(self.store.get)
        cfg = AgentConfig(
            role="COO", company_id=self.cid, system_prompt="",
            inbox=asyncio.Queue(), preferred_model="m")
        ag = Agent(config=cfg, bus=bus, tasks=self.store,
                   meter=_Meter(), model_client=_FailedPlanModel())
        ag.current_task_id = "job-1"
        event = Message.new(
            from_role="HARNESS", to_role="COO", kind=MessageKind.REQUEST,
            body={"text": "Plan and dispatch this job.",
                  "task_id": "job-1"},
            task_id="job-1", company_id=self.cid)
        result = asyncio.run(ag.think_and_act(event))
        return ag, result, bus

    # ---- the fix -------------------------------------------------------

    def test_the_job_is_not_left_without_a_plan(self) -> None:
        """THE FIX. The job has pieces after a failed submit_plan.

        On the old code the job sat with no subtasks and no deliverable
        for ever: it could neither finish nor fail.
        """
        _ag, _result, _bus = self._drive()
        subs = self.store.all_subtasks("job-1")
        self.assertTrue(
            subs,
            "the job was left with NO plan: the planner's submit_plan "
            "failed and nothing re-planned it, so the job is an orphan")
        self.assertEqual(subs[0].assigned_to, "Writer")
        spec = subs[0].spec if isinstance(subs[0].spec, dict) else {}
        self.assertEqual(spec.get("output_path"), "jobs/job-1/proposal.md",
                         "the default plan must name the DECLARED file")

    def test_the_failed_plan_is_counted(self) -> None:
        _ag, _result, bus = self._drive()
        self.assertGreaterEqual(
            bus.crutch_counters.get("submit_plan_failed", 0), 1,
            "a failed submit_plan must be counted: an unregistered "
            "counter is dropped on every restart")

    def test_the_rescue_is_charged_to_the_job(self) -> None:
        """A rescue is a rescue: the JOB pays for it, so the budget holds."""
        _ag, _result, _bus = self._drive()
        self.assertGreaterEqual(
            self.store.job_takeover_count("job-1"), 1,
            "the rescue was not charged to the job, so the takeover cap "
            "cannot bound it")

    def test_the_job_is_not_rescued_for_ever(self) -> None:
        """The cap still applies: one rescue, not one per turn."""
        _ag, _result, _bus = self._drive()
        self.assertLessEqual(
            self.store.job_takeover_count("job-1"), 3,
            "the rescue budget was exceeded")


if __name__ == "__main__":
    unittest.main()
