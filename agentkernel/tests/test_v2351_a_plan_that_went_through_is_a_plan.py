"""A PLAN THAT WENT THROUGH IS A PLAN, AND A JOB THAT IS BEING WORKED ON IS
NOT PLANNED AGAIN.

v2.2.351. Found live, on the deployed v2.2.349 build, 2026-11-25, while
measuring the Bolt brand-voice eval job (18b30851).

THE DEFECT

The kernel REMEMBERS that a ``submit_plan`` failed, so a planner whose
plan did not go through can be rescued instead of leaving the job an
orphan. That is v2.2.139 and it is right.

But the flag recorded "a submit_plan call in THIS turn FAILED" and the
force-progress gate read it as "the job's plan did not go through". Those
are two different facts, and only the second one is the one the gate
needs. Nothing ever cleared the flag, so a plan that went through LATER
in the same turn left it set -- and the kernel planned the job a SECOND
time, on a job that already had a plan.

The log says both things in the SAME MILLISECOND::

    17:32:51,087 INFO  turn ended after stop reason: submit_plan
                      succeeded (COO)
    17:32:51,087 WARN  force-progress: COO on task 18b30851 -- the PLAN
                      DID NOT GO THROUGH (submit_plan failed), so the
                      kernel is planning the job itself

And the second half of the defect: the rescue exists for the ORPHAN. A
job whose pieces are still working is not an orphan -- it is a job in
progress -- and planning it again gives its files a second owner. The
Bolt job reached EIGHT pieces for ONE file, six of them owning the same
file, and the last QC verdict said the deliverable was "byte-identical to
the version QC already rejected", because the fixes went to the other
files.

THE RULES

1. A plan that goes through IS a plan. The flag tracks the LATEST
   outcome, not the first failure.
2. A job that is already being worked on is NOT planned again.

These tests fail on the old code, on ASSERTIONS: the flag stayed set
after a plan went through, the job was charged for a takeover that did
not happen, the kernel said it had submitted a replacement plan when it
had not, and the reader that answers "is this job still being worked
on?" did not exist.
"""
from __future__ import annotations

import asyncio
import os
import tempfile
import unittest
from pathlib import Path

from agentkernel import paths as kernel_paths
from agentkernel.agent import Agent, AgentConfig
from agentkernel.model_client import ModelResponse, ToolCall
from agentkernel.task import Subtask, SubtaskState, Task, TaskState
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


class _ScriptedModel:
    """A model that plays a script of tool calls, one per model call."""

    def __init__(self, script: list[ToolCall]) -> None:
        self.script = list(script)
        self.calls: list[list[dict]] = []

    async def call(self, model=None, messages=None, tools=None, **kw):
        self.calls.append([dict(m) for m in (messages or [])])
        index = min(len(self.calls) - 1, len(self.script) - 1)
        return ModelResponse(text="", tool_calls=[self.script[index]],
                             model="m", usage=_Usage())


class _Case(unittest.TestCase):
    """A job for ONE file, the way the fixed briefs now declare it."""

    FILE = "bolt-brand-voice.md"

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
            id="job-1", title="Write the brand voice guide",
            spec={"output_path": "jobs/job-1/%s" % self.FILE,
                  "assigned_to": "Writer",
                  "deliverable_filename": self.FILE,
                  "deliverable_spec": {"required_files": [self.FILE]},
                  "brief": "Write the brand voice guide."},
            state=TaskState.IN_PROGRESS, created_at=0.0, updated_at=0.0,
            created_by="OWNER")
        self.store.save(self.task)

    def tearDown(self) -> None:
        if self._old is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old
        self.tmp.cleanup()

    # ---- the pieces of the script --------------------------------------

    def _a_failing_plan(self) -> ToolCall:
        """A submit_plan with no subtasks in it -- the live failure."""
        return ToolCall(name="submit_plan", arguments={"task_id": "job-1"})

    def _a_good_plan(self) -> ToolCall:
        return ToolCall(name="submit_plan", arguments={
            "task_id": "job-1",
            "subtasks": [{
                "title": "Write the brand voice guide",
                "assigned_to": "Writer",
                "spec": {
                    "brief": "write %s" % self.FILE,
                    "assignment": "write %s" % self.FILE,
                    "output_path": "jobs/job-1/%s" % self.FILE,
                },
            }]})

    def _a_working_piece(self, state=SubtaskState.RUNNING) -> Subtask:
        """A piece of this job that is still working on its file."""
        sub = Subtask(
            id="piece-1", parent_id="job-1", assigned_to="Writer",
            title="Write the brand voice guide",
            spec={"brief": "write %s" % self.FILE,
                  "output_path": "jobs/job-1/%s" % self.FILE},
            state=state, created_at=0.0, updated_at=0.0)
        self.store.save_subtask(sub)
        return sub

    def _drive(self, script: list[ToolCall]):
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
                   meter=_Meter(), model_client=_ScriptedModel(script))
        ag.current_task_id = "job-1"
        event = Message.new(
            from_role="HARNESS", to_role="COO", kind=MessageKind.REQUEST,
            body={"text": "Plan and dispatch this job.", "task_id": "job-1"},
            task_id="job-1", company_id=self.cid)
        result = asyncio.run(ag.think_and_act(event))
        return ag, result, bus


class TestAPlanThatWentThroughIsAPlan(_Case):
    """RULE 1. The flag tracks the LATEST outcome."""

    def test_a_plan_that_went_through_is_not_a_failed_plan(self) -> None:
        """THE DEFECT. A submit_plan failed, then one went through.

        The old code kept the flag set, so the force-progress gate read a
        job whose plan HAD gone through as a job whose plan had not.
        """
        ag, _result, _bus = self._drive([self._a_failing_plan(),
                                         self._a_good_plan()])
        self.assertFalse(
            bool(getattr(ag, "_submit_plan_failed", False)),
            "the plan went through, so the kernel must not still be "
            "carrying 'the plan did not go through': it planned the job a "
            "SECOND time on a job that already had a plan")
        self.assertEqual(
            len(list(self.store.all_subtasks(parent_id="job-1"))), 1,
            "the job must have the ONE piece the successful plan created")

    def test_the_job_is_not_charged_for_a_takeover_that_did_not_happen(self):
        """v2.2.176. The rescue budget is charged for a rescue that
        HAPPENED. A takeover that found nothing to do is not a rescue."""
        _ag, _result, _bus = self._drive([self._a_failing_plan(),
                                          self._a_good_plan()])
        self.assertEqual(
            self.store.job_takeover_count("job-1"), 0,
            "the job was charged for a takeover that did not happen, so "
            "the rescue budget is spent on rescues that never rescued "
            "anything")


class TestAJobThatIsBeingWorkedOnIsNotPlannedAgain(_Case):
    """RULE 2. The rescue is for the ORPHAN."""

    def test_the_kernel_does_not_plan_a_job_that_is_being_worked_on(self):
        """THE DEFECT. The job had a piece still working on it."""
        self._a_working_piece()
        ag, _result, _bus = self._drive([self._a_failing_plan()])
        self.assertEqual(
            self.store.job_takeover_count("job-1"), 0,
            "the kernel took the job over -- and planned it again -- while "
            "one of its pieces was still working on the file")
        note = str((getattr(ag, "state", None) or {}).get("last_note") or "")
        self.assertNotIn(
            "submitted the replacement plan", note,
            "the kernel says it submitted a replacement plan for a job it "
            "did not plan again: %r" % note)
        self.assertEqual(
            len(list(self.store.all_subtasks(parent_id="job-1"))), 1,
            "the job must still have the ONE piece that was working on it")


class TestTheReaderThatAnswersIsTheJobStillBeingWorkedOn(_Case):
    """ONE reader, and it is the ONE list."""

    def test_the_reader_exists(self) -> None:
        reader = getattr(kernel_paths, "pieces_still_working", None)
        self.assertTrue(
            callable(reader),
            "the kernel has no reader that answers 'is this job still "
            "being worked on?', so the rescue door cannot ask")

    def test_it_counts_the_pieces_that_are_really_in_flight(self) -> None:
        reader = getattr(kernel_paths, "pieces_still_working", None)
        if not callable(reader):
            self.fail("there is no reader to test")
        self._a_working_piece(SubtaskState.RUNNING)
        self.assertEqual(
            reader(self.store, "job-1", self.cid), 1,
            "a piece that is running IS in flight")
        sub = self.store.get_subtask("piece-1")
        sub.state = SubtaskState.FAILED
        self.store.save_subtask(sub)
        self.assertEqual(
            reader(self.store, "job-1", self.cid), 0,
            "a piece that failed is over, and an over piece does not hold "
            "the job open")


class TestTheKeptInvariants(_Case):
    """What the new rules must NOT break."""

    def test_a_job_with_no_pieces_is_still_rescued(self) -> None:
        """v2.2.139. The orphan rescue is the reason the flag exists."""
        _ag, _result, _bus = self._drive([self._a_failing_plan()])
        subs = list(self.store.all_subtasks(parent_id="job-1"))
        self.assertTrue(
            subs,
            "the job was left with NO plan: the planner's submit_plan "
            "failed and nothing re-planned it, so the job is an orphan")
        spec = subs[0].spec if isinstance(subs[0].spec, dict) else {}
        self.assertEqual(
            spec.get("output_path"), "jobs/job-1/%s" % self.FILE,
            "the rescue must plan the file the brief DECLARED")
        # The job's rescue BUDGET is not asserted here on purpose: v2.2.227
        # refreshes it when the rescue picks up work nobody was doing, and
        # this job owes its declared file, so the refresh is correct. The
        # v2.2.139 test owns that rule.

    def test_a_failed_plan_is_still_a_failed_plan(self) -> None:
        """A plan that really did not go through is still one."""
        ag, _result, _bus = self._drive([self._a_failing_plan()])
        self.assertTrue(
            bool(getattr(ag, "_submit_plan_failed", False)),
            "the submit_plan failed and nothing went through after it, so "
            "the kernel must still know that the plan did not go through")


if __name__ == "__main__":
    unittest.main()
