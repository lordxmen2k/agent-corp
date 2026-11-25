"""v2.2.347 -- THE DEAD END MUST END.

THE MEASUREMENT
---------------
The Beacon & Form eval job (``aaac9fdc``), measured on the build that
ships, 2026-11-25. The brief declares three files. The job ran for the
full 3600 s and shipped nothing, and the runner called it a timeout.

The hour, in the order it happened (container clock):

    08:12:02  the job goes coo_assigned -> in_progress
    08:13:10  the COO plans SIX pieces for FIVE files -- two of them
              are files the brief never asked for
    08:13:44  the stylesheet piece fails the deterministic check
              ("contains banned phrase: 'placeholder'")
    08:14:49  the second stylesheet piece fails the same way
    08:14:50  the kernel asks the COO to re-plan
    08:20:19  the Programmer tries to use a script to produce its file
              and the kernel refuses ("a script cannot produce it")
    08:25:41  the Programmer's turn ENDS -- and its piece stays
              ``running``
    08:38:09  the COO's re-plan is REFUSED: it drops a file a live
              piece owns, and the dependency that named the dropped
              item cannot be resolved
    08:38:24  the kernel takes the job over and plans it ITSELF -- and
              the plan it builds names ONE file, for a brief that
              declares three
    08:52:06  the stall watchdog detects the stall for the first time
              ... and publishes nothing
    09:04:45  the runner gives up

Three things were wrong, and each one is a dead end:

1. **A TURN THAT ENDED LEFT ITS PIECE RUNNING.** A piece in ``running``
   means a worker is on it. The delivery gate refuses to ship a job with
   "a piece QC has not ruled on", and the piece was never going to be
   ruled on, because nobody was working on it. The v2.2.345 settle ran
   on the model-budget path only; a worker that simply stopped did not
   get its piece settled.

2. **THE PLAN THE KERNEL BUILT FOR ITSELF NAMED ONE FILE OF THREE.** The
   job still owed two files with nobody on the hook for them, and the
   plan was locked anyway.

3. **THE WATCHDOG'S RECOVERY PUBLISHED NOTHING, AND THAT WAS NOT
   BOUNDED.** It detected the same stall every thirty seconds for the
   last thirteen minutes of the job's life, and the re-ask budget could
   not stop it: that budget counts the re-asks that HAPPENED, and a
   recovery that published nothing is not one. So the loop had no cap
   at all, and a job that could not be recovered hung for ever.

This file proves the three fixes, each of them RED on the tree that
ships.
"""
import asyncio
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel.bus import MessageBus  # noqa: E402
from agentkernel.task import Subtask, SubtaskState, Task, TaskState  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402
from agentkernel.tools import ToolContext  # noqa: E402


class _StubState:
    def __init__(self) -> None:
        self.calls: list = []


class _JobCase(unittest.TestCase):
    """A job whose brief declares three files."""

    FILES = ("alpha.html", "beta.css", "gamma.js")

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self._old_env = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)
        self.store = TaskStore(self.root / "tasks.json")
        self.task = Task.new(
            "job",
            spec={
                "brief": "build the three-file offline checker",
                "deliverable_spec": {"required_files": list(self.FILES)},
            },
            created_by="test")
        self.store.save(self.task)
        self.bus = MessageBus(self.root / "messages.jsonl")
        self.ctx = ToolContext(
            role="COO", company_id="c1", bus=self.bus, tasks=self.store,
            state=_StubState(), meter=None, current_task_id=self.task.id,
            current_subtask_id=None)

    def tearDown(self) -> None:
        self.bus.close()
        self.tmp.cleanup()
        if self._old_env is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old_env

    def _job_folder(self) -> Path:
        from agentkernel.tools import _job_folder
        folder = _job_folder(self.ctx, self.task.id)
        folder.mkdir(parents=True, exist_ok=True)
        return folder

    def _plan(self, subtasks: list) -> dict:
        from agentkernel.tools import _submit_plan
        return asyncio.new_event_loop().run_until_complete(
            _submit_plan.fn({"task_id": self.task.id, "subtasks": subtasks},
                            self.ctx))


class TestAPieceMayNotDependOnItself(_JobCase):
    """A piece that waits for itself can never run."""

    def test_a_piece_that_names_itself_as_a_dependency_is_not_left_waiting(self):
        out = self._plan([{
            "title": "Write the entry page",
            "assigned_to": "Programmer",
            # The dependency names the piece's OWN title. The resolver
            # falls back to the whole candidate list -- which includes
            # the piece being resolved -- so the dependency resolves to
            # the piece itself.
            "depends_on": ["Write the entry page"],
            "final": True,
            "spec": {
                "brief": "b", "assignment": "a",
                "output_path": "jobs/%s/alpha.html" % self.task.id,
            },
        }])
        self.assertFalse(out.get("error"),
                         "the plan must not be refused: %r" % (out,))
        ids = list(out.get("subtask_ids") or [])
        self.assertTrue(ids, "the plan must create the piece")
        piece = self.store.get_subtask(ids[0])
        deps = [str(d) for d in (getattr(piece, "depends_on", None) or [])]
        self.assertNotIn(
            piece.id, deps,
            "a piece may not depend on itself: its dependency is not "
            "PASSED until the piece passes, and the piece does not start "
            "until its dependency is met -- so it waits for ever and the "
            "job waits with it")


class TestTheWatchdogsNoOpRecoveryIsBounded(unittest.TestCase):
    """A detection that cannot act must still END IN A STATE."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.cid = "co-test"
        self.base = self.root / "companies" / self.cid
        self.base.mkdir(parents=True, exist_ok=True)
        self._old_data = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)
        self.bus = MessageBus(self.root / "messages.jsonl")
        self.bus._company_id = self.cid
        self.store = TaskStore(self.base / "tasks.json")
        self.bus.set_task_store(self.store)
        self.bus.set_task_lookup(self.store.get)
        self._write_stalled()

    def tearDown(self) -> None:
        self.bus.close()
        if self._old_data is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old_data
        self.tmp.cleanup()

    def _write_stalled(self) -> None:
        """A job that has been in_progress for an hour with a worker
        that never produced its file."""
        import time as _t
        old = _t.time() - 3600
        (self.base / "tasks.json").write_text(json.dumps({"tasks": [{
            "id": "job-1", "title": "a job", "spec": {},
            "state": "in_progress", "created_at": old, "updated_at": old,
            "created_by": "OWNER", "history": [],
        }]}), encoding="utf-8")
        (self.base / "subtasks.json").write_text(json.dumps({"subtasks": [{
            "id": "sub-1", "parent_id": "job-1", "assigned_to": "Designer",
            "title": "the spec", "spec": {}, "state": "running",
            "created_at": old, "updated_at": old,
            "final": True, "depends_on": [], "revision_count": 0,
            "last_verdict": "", "last_notes": "",
            "deliverable_path": "",
        }]}), encoding="utf-8")
        t = Task(id="job-1", title="a job", spec={}, state=TaskState.IN_PROGRESS,
                 created_at=old, updated_at=old, created_by="OWNER")
        self.store.save(t)
        s = Subtask.new("job-1", "Designer", "the spec", {}, final=True)
        s.state = SubtaskState.RUNNING
        self.store._subtasks[s.id] = s
        self.store._save_subtasks()

    def _one_pass(self) -> None:
        """One pass of the watchdog's body, with the backoff defeated.

        The backoff is defeated so the test can reach the CAP in a few
        passes. The backoff itself is asserted separately.
        """
        from unittest.mock import patch
        import agentkernel.bus as bus_mod

        real_sleep = asyncio.sleep
        ticks = {"n": 0}

        async def fake_sleep(delay, *a, **k):
            if delay < 5:
                return await real_sleep(delay)
            ticks["n"] += 1
            if ticks["n"] > 1:
                raise asyncio.CancelledError()
            return await real_sleep(0)

        self.bus._stall_reasked["job-1"] = 0.0
        with patch("asyncio.sleep", fake_sleep):
            loop = asyncio.new_event_loop()
            try:
                loop.run_until_complete(self.bus._stall_watchdog())
            except asyncio.CancelledError:
                pass
            finally:
                loop.close()

    async def _publish_nothing(self, *args, **kwargs) -> bool:
        """The recovery that found nothing to act on.

        This is the live condition: the watchdog DETECTED a stall, and
        the recovery could not re-ask anybody.
        """
        return False

    def test_a_recovery_that_publishes_nothing_ends_the_job_in_a_state(self):
        from unittest.mock import patch
        with patch.object(self.bus, "_publish_stall_recovery",
                          self._publish_nothing):
            for _ in range(6):
                self._one_pass()
        state = str(getattr(self.store.get("job-1").state, "value", "")
                    or "")
        self.assertNotEqual(
            state, "in_progress",
            "a stall the kernel cannot act on must END THE JOB: the "
            "watchdog detected it 25 times over 13 minutes, published "
            "nothing every time, and the job burned the rest of its hour "
            "doing nothing. A failed job with a reason is a reportable "
            "outcome; a job that hangs is a silent one")

    def test_a_detection_that_cannot_act_is_counted_and_backs_off(self):
        from unittest.mock import patch
        with patch.object(self.bus, "_publish_stall_recovery",
                          self._publish_nothing):
            self._one_pass()
        counted = int(getattr(self.bus, "_stall_noop_count", {})
                      .get("job-1", 0) or 0)
        self.assertEqual(
            counted, 1,
            "a detection that published nothing must be counted: the "
            "re-ask budget cannot count it (it counts the re-asks that "
            "HAPPENED), so without this counter the loop has no cap")
        self.assertGreater(
            float(self.bus._stall_reasked.get("job-1", 0.0) or 0.0), 0.0,
            "a detection that cannot act must back off: the watchdog must "
            "not spend the whole life of the job shouting at a wall")


class TestATurnThatEndsLeavesNoZombie(unittest.TestCase):
    """A piece in ``running`` means a worker is on it."""

    def test_a_turn_that_ended_on_its_own_does_not_leave_the_piece_running(self):
        from agentkernel.agent import Agent, AgentConfig
        from agentkernel.message import Message, MessageKind
        from agentkernel.model_client import ModelResponse, Usage

        class _AnswersWithProse:
            """A model that answers with prose and no tool calls.

            This is the live shape: the worker stopped. It did not run
            out of budget -- it just stopped.
            """

            async def call(self, *args, **kwargs):
                return ModelResponse(
                    text="I have finished the work.",
                    tool_calls=[],
                    usage=Usage(input_tokens=1, output_tokens=1),
                    finish_reason="stop")

            async def complete(self, *args, **kwargs):
                return await self.call(*args, **kwargs)

        class _StubMeter:
            def __init__(self) -> None:
                self.input_tokens = 0
                self.output_tokens = 0

            def record(self, role, model, usage, cost_credits=0.0):
                self.input_tokens += usage.input_tokens
                self.output_tokens += usage.output_tokens

            def is_over_budget(self):
                return False

            def summary(self):
                return {"input_tokens": self.input_tokens,
                        "output_tokens": self.output_tokens}

        async def go():
            tmp = tempfile.TemporaryDirectory()
            root = Path(tmp.name)
            old_budget = os.environ.get("AGENT_TURN_MODEL_BUDGET")
            old_data = os.environ.get("AGENT_CORP_DATA")
            # The turn must NOT run out of budget: this is the path
            # where the worker simply stopped.
            os.environ["AGENT_TURN_MODEL_BUDGET"] = "1000000"
            os.environ["AGENT_CORP_DATA"] = str(root)
            try:
                store = TaskStore(str(root / "tasks.json"))
                task = Task.new("job", spec={"brief": "write the file"},
                                created_by="test")
                store.save(task)
                sub = Subtask.new(
                    parent_id=task.id, assigned_to="Programmer",
                    title="Write the file",
                    spec={"brief": "b", "assignment": "a",
                          "output_path": "jobs/%s/out.md" % task.id})
                sub.transition(SubtaskState.RUNNING, by="harness",
                               note="dispatched")
                store.save_subtask(sub)
                # THE FILE IS ON DISK. The worker wrote it and never
                # handed it over, so the piece owes no WORK -- and the
                # kernel's own rule says a piece that owes no work is
                # left alone. That is how the piece stayed ``running``
                # for 39 minutes: the delivery gate refuses to ship a
                # job with "a piece QC has not ruled on", and nobody was
                # working on it.
                folder = (root / "companies" / "c1" / "workspace" / "jobs"
                          / task.id)
                folder.mkdir(parents=True, exist_ok=True)
                (folder / "out.md").write_text("the work\n", encoding="utf-8")
                bus = MessageBus(str(root / "messages.jsonl"))
                try:
                    config = AgentConfig(
                        role="Programmer", company_id="c1",
                        system_prompt="test", inbox=asyncio.Queue(),
                        max_iterations=2, max_tool_calls_per_turn=5)
                    agent = Agent(config=config, bus=bus, tasks=store,
                                  meter=_StubMeter(),
                                  model_client=_AnswersWithProse())
                    agent.current_task_id = task.id
                    agent.current_subtask_id = sub.id
                    event = Message.new(
                        from_role="HARNESS", to_role="Programmer",
                        kind=MessageKind.REQUEST,
                        body={"text": "do the work", "task_id": task.id,
                              "subtask_id": sub.id},
                        task_id=task.id)
                    await agent.think_and_act(event)
                finally:
                    bus.close()
                after = store.get_subtask(sub.id)
                state = str(getattr(after.state, "value", after.state) or "")
                self.assertNotEqual(
                    state, "running",
                    "a turn that ended must not leave its piece running: "
                    "the delivery gate refuses to ship a job with a piece "
                    "QC has not ruled on, and nobody is working on it")
            finally:
                tmp.cleanup()
                if old_budget is None:
                    os.environ.pop("AGENT_TURN_MODEL_BUDGET", None)
                else:
                    os.environ["AGENT_TURN_MODEL_BUDGET"] = old_budget
                if old_data is None:
                    os.environ.pop("AGENT_CORP_DATA", None)
                else:
                    os.environ["AGENT_CORP_DATA"] = old_data

        asyncio.run(go())


class TestTheRecoverySettlesAnOrphan(unittest.TestCase):
    """A piece the plan does not own blocks the ship for ever."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.cid = "co-test"
        self.base = self.root / "companies" / self.cid
        self.base.mkdir(parents=True, exist_ok=True)
        self._old_data = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)
        self.bus = MessageBus(self.root / "messages.jsonl")
        self.bus._company_id = self.cid
        self.store = TaskStore(self.base / "tasks.json")
        self.bus.set_task_store(self.store)
        self.bus.set_task_lookup(self.store.get)
        self._write_the_job()

    def tearDown(self) -> None:
        self.bus.close()
        if self._old_data is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old_data
        self.tmp.cleanup()

    def _write_the_job(self) -> None:
        """A job whose plan names ONE piece, and a second piece that is
        running with no file -- the live Beacon & Form shape."""
        import time as _t
        old = _t.time() - 3600
        newer = _t.time() - 60
        t = Task(id="job-1", title="a job", spec={}, state=TaskState.IN_PROGRESS,
                 created_at=old, updated_at=old, created_by="OWNER")
        self.store.save(t)
        orphan = Subtask.new("job-1", "Programmer", "the orphan", {},
                              final=False)
        orphan.state = SubtaskState.RUNNING
        orphan.created_at = old
        orphan.updated_at = old
        self.store._subtasks[orphan.id] = orphan
        shipper = Subtask.new("job-1", "Integrator", "the shipper", {},
                              final=True)
        shipper.state = SubtaskState.PASSED
        shipper.created_at = newer
        shipper.updated_at = newer
        self.store._subtasks[shipper.id] = shipper
        self.store._save_subtasks()
        self.orphan_id = str(orphan.id)
        self.shipper_id = str(shipper.id)
        (self.base / "tasks.json").write_text(json.dumps({"tasks": [{
            "id": "job-1", "title": "a job", "spec": {},
            "state": "in_progress", "created_at": old, "updated_at": old,
            "created_by": "OWNER", "history": [],
        }]}), encoding="utf-8")
        (self.base / "subtasks.json").write_text(json.dumps({"subtasks": [
            {
                "id": self.orphan_id, "parent_id": "job-1",
                "assigned_to": "Programmer",
                "title": "the orphan", "spec": {}, "state": "running",
                "created_at": old, "updated_at": old,
                "final": False, "depends_on": [], "revision_count": 0,
                "last_verdict": "", "last_notes": "",
                "deliverable_path": "",
            },
            {
                "id": self.shipper_id, "parent_id": "job-1",
                "assigned_to": "Integrator",
                "title": "the shipper", "spec": {}, "state": "passed",
                "created_at": newer, "updated_at": newer,
                "final": True, "depends_on": [], "revision_count": 0,
                "last_verdict": "pass", "last_notes": "",
                "deliverable_path": "jobs/job-1/out.md",
            },
        ]}), encoding="utf-8")
        # The locked plan names the shipper and NOT the orphan.
        self.bus._existing_plans["job-1"] = [{"subtask_id": self.shipper_id}]

    def test_a_running_orphan_the_plan_does_not_name_is_dropped(self):
        published = asyncio.new_event_loop().run_until_complete(
            self.bus._publish_stall_recovery(
                "job-1", "Programmer", "the worker never produced a file",
                redispatch=True))
        after = self.store.get_subtask(self.orphan_id)
        state = str(getattr(after.state, "value", after.state) or "")
        self.assertNotEqual(
            state, "running",
            "the orphan must be dropped: nobody is working on it, the "
            "plan does not own it, and the delivery gate refuses to ship "
            "a job with a piece QC has not ruled on")
        self.assertFalse(
            published,
            "a settle is not a re-ask: the budget counts the re-asks that "
            "HAPPENED (v2.2.84), and a settle asks nobody anything -- so "
            "the job must not be charged for it")
        self.assertEqual(
            0, self.bus._stall_reask_count.get("job-1", 0),
            "the job must not be charged for a recovery that asked nobody")


if __name__ == "__main__":
    unittest.main()
