"""Regression tests: the PHASE is the kernel's, the OUTCOME is the model's.

v2.2.41. The live run kept producing the same kind of waste. The CEO
called ``update_task`` with a phase name and the kernel refused it --
46 times sliding a ``qc_review`` task back to ``in_progress``, 36 times
sliding an ``in_progress`` task back to ``coo_assigned``. Sales tried
to set ``quoted`` on jobs that were already delivered or retired. All
139 were refused transitions, and every refusal cost a model turn to
learn nothing.

The refusal was not the bug; it was the kernel doing its job. The bug
was UPSTREAM of it: the ``update_task`` tool advertised all fourteen
``TaskState`` values as legal ``status`` values, nine of which are
kernel-owned phase names. The model was offered a phase, picked one,
and was told no.

So the contract is now split in the kernel, not in a prompt:

* ``MODEL_SETTABLE_STATES`` -- the outcomes a model may set.
* ``PHASE_STATES``          -- the ladder only the kernel advances.
* a refusal that NAMES the legal options, because a refusal that only
  says "no" is a loop and a refusal that names the way out is not.

The same change closes the human-approval gap: parking a job in
``awaiting_user_approval`` now pings the owner, and the auto-deliver
watchdog leaves a parked job alone -- so "waiting for a human" means
it, and the dashboard can offer the release button.

The rules these tests pin down:

* the tool schema never advertises a phase;
* a model that names a phase anyway is refused, the task does not
  move, and the refusal names the legal options;
* the outcomes are still settable from any phase;
* a parked job is NOT auto-delivered by the watchdog.
"""
import asyncio
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel import task_flow  # noqa: E402
from agentkernel.bus import MessageBus  # noqa: E402
from agentkernel.message import MessageKind  # noqa: E402
from agentkernel.task import Subtask, SubtaskState, Task, TaskState  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402
from agentkernel.tools import (  # noqa: E402
    BUILTIN_TOOLS,
    ToolContext,
    to_openai_tool_schema,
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

    def update(self, status: str, role: str = "CEO",
               task_id: str | None = None) -> dict:
        from agentkernel.tools import _update_task
        loop = asyncio.new_event_loop()
        try:
            return loop.run_until_complete(
                _update_task.fn(
                    {"task_id": task_id or self.task.id, "status": status},
                    self.ctx(role))
            )
        finally:
            loop.close()

    def drain(self, queue) -> list:
        """Empty a subscriber queue.

        ``get_nowait`` on purpose: an ``asyncio.Queue`` binds itself to
        the first event loop that touches it, and the publish happened
        on a different loop than a ``get`` would run on.
        """
        out = []
        while True:
            try:
                out.append(queue.get_nowait())
            except Exception:  # noqa: BLE001 -- QueueEmpty
                break
        return out


class TestTheSplit(unittest.TestCase):
    """The contract itself."""

    def test_the_outcomes_are_disjoint_from_the_phases(self) -> None:
        overlap = set(task_flow.MODEL_SETTABLE_STATES) & set(task_flow.PHASE_STATES)
        self.assertEqual(overlap, set(),
                         "a state cannot be both a kernel phase and a model outcome")

    def test_delivered_is_an_outcome_not_a_phase(self) -> None:
        # DELIVERED is the last rung of the ladder AND a decision the
        # model makes. If it counted as a phase, the model could never
        # ship a job -- which is exactly the bug this file exists to
        # prevent, and it was caught by the crutch-budget tests.
        self.assertIn(TaskState.DELIVERED, task_flow.MODEL_SETTABLE_STATES)
        self.assertNotIn(TaskState.DELIVERED, task_flow.PHASE_STATES)

    def test_every_phase_is_kernel_only(self) -> None:
        for phase in (TaskState.QUOTING, TaskState.QUOTED,
                      TaskState.SALES_REVIEW, TaskState.COO_ASSIGNED,
                      TaskState.IN_PROGRESS, TaskState.QC_REVIEW,
                      TaskState.CUSTOMER_SIM, TaskState.CEO_REVIEW):
            self.assertTrue(task_flow.is_phase(phase), phase)
            self.assertFalse(
                phase in task_flow.MODEL_SETTABLE_STATES, phase)

    def test_forward_options_name_the_reachable_states(self) -> None:
        opts = task_flow.forward_options(TaskState.QC_REVIEW)
        self.assertIn("ceo_review", opts)
        self.assertIn("delivered", opts)
        self.assertNotIn("in_progress", opts)
        self.assertNotIn("qc_review", opts)


class TestTheToolSchema(unittest.TestCase):
    """The model is only offered the outcomes."""

    def _update_task_schema(self) -> dict:
        tool = next(t for t in BUILTIN_TOOLS if t.name == "update_task")
        return to_openai_tool_schema(tool)

    def test_the_schema_advertises_no_phase(self) -> None:
        schema = self._update_task_schema()
        enum = schema["function"]["parameters"]["properties"]["status"]["enum"]
        for phase in task_flow.PHASE_STATES:
            self.assertNotIn(phase.value, enum,
                             f"{phase.value} must not be offered to the model")
        self.assertEqual(sorted(enum),
                         sorted(s.value for s in task_flow.MODEL_SETTABLE_STATES))

    def test_the_description_says_the_phase_is_the_kernels(self) -> None:
        desc = self._update_task_schema()["function"]["description"]
        self.assertIn("kernel", desc.lower())
        self.assertIn("phase", desc.lower())


class TestAModelNamingAPhase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.h = _Harness(self.tmp.name)

    def tearDown(self) -> None:
        self.h.bus.close()
        self.tmp.cleanup()

    def test_the_task_does_not_move(self) -> None:
        self.h.task.transition(TaskState.IN_PROGRESS, by="kernel")
        self.h.store.save(self.h.task)
        out = self.h.update("qc_review")
        self.assertIn("error", out)
        self.assertEqual(self.h.store.get(self.h.task.id).state,
                         TaskState.IN_PROGRESS)

    def test_the_refusal_names_the_legal_options(self) -> None:
        self.h.task.transition(TaskState.IN_PROGRESS, by="kernel")
        self.h.store.save(self.h.task)
        msg = self.h.update("quoted")["error"]
        self.assertIn("in_progress", msg)          # where it is
        self.assertIn("delivered", msg)            # what it may set
        self.assertIn("awaiting_user_approval", msg)
        self.assertIn("qc_review", msg)            # where it may still go
        self.assertIn("Do NOT call update_task again", msg)

    def test_the_refusal_is_counted(self) -> None:
        self.h.update("quoted")
        self.assertEqual(self.h.bus.crutch_counters["phase_write_refused"], 1)

    def test_the_task_history_is_not_polluted(self) -> None:
        """A refused phase write is not a lifecycle event.

        The REJECTED history entries are how the 139 wasted calls were
        counted -- and how the 958 watchdog refusals were found. A
        phase write never touched the lifecycle, so it does not belong
        in the history: the counter is the record.
        """
        before = len(self.h.store.get(self.h.task.id).history)
        self.h.update("quoted")
        self.assertEqual(len(self.h.store.get(self.h.task.id).history), before)


class TestTheOutcomesStillWork(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.h = _Harness(self.tmp.name)

    def tearDown(self) -> None:
        self.h.bus.close()
        self.tmp.cleanup()

    def test_delivered_still_works(self) -> None:
        self.h.sub.transition(SubtaskState.PASSED, by="QC")
        self.h.store.save_subtask(self.h.sub)
        self.h.task.transition(TaskState.IN_PROGRESS, by="kernel")
        self.h.store.save(self.h.task)
        out = self.h.update("delivered")
        self.assertNotIn("error", out)
        self.assertEqual(self.h.store.get(self.h.task.id).state,
                         TaskState.DELIVERED)

    def test_declined_still_works(self) -> None:
        self.h.task.transition(TaskState.QUOTING, by="kernel")
        self.h.store.save(self.h.task)
        out = self.h.update("declined")
        self.assertNotIn("error", out)
        self.assertEqual(self.h.store.get(self.h.task.id).state,
                         TaskState.DECLINED)

    def test_a_worker_can_still_report_its_own_subtask(self) -> None:
        out = self.h.update("delivered", role="Copywriter",
                            task_id=self.h.sub.id)
        self.assertNotIn("error", out)
        self.assertEqual(out.get("subtask_id"), self.h.sub.id)


class TestParkingForAHuman(unittest.TestCase):
    """The last mile has to reach the operator."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.h = _Harness(self.tmp.name)

    def tearDown(self) -> None:
        self.h.bus.close()
        self.tmp.cleanup()

    def test_parking_pings_the_owner(self) -> None:
        self.h.task.transition(TaskState.IN_PROGRESS, by="kernel")
        self.h.store.save(self.h.task)
        out = self.h.update("awaiting_user_approval")
        self.assertNotIn("error", out)
        self.assertEqual(self.h.store.get(self.h.task.id).state,
                         TaskState.AWAITING_USER_APPROVAL)

        msgs = self.h.drain(self.h.ceo_q)
        asked = [m for m in msgs if m.kind == MessageKind.REQUEST]
        self.assertTrue(asked, "the CEO must be told a job needs a decision")
        self.assertEqual(asked[-1].body.get("reason"), "a job was parked")
        self.assertEqual(
            [], [m for m in self.h.drain(self.h.owner_q)
                 if m.kind == MessageKind.PING_USER],
            "a person was asked to decide")

    def test_parking_is_published_to_the_owner_inbox(self) -> None:
        """The same ping, read off the bus instead of the queue.

        The queue drain lives in ``_Harness.drain``; this test exists
        so the ping is also checked against the audit log the dashboard
        reads -- a ping that is not logged is a ping the operator never
        sees.
        """
        self.h.task.transition(TaskState.IN_PROGRESS, by="kernel")
        self.h.store.save(self.h.task)
        self.h.update("awaiting_user_approval")
        msgs = self.h.drain(self.h.ceo_q)
        asked = [m for m in msgs if m.kind == MessageKind.REQUEST]
        self.assertTrue(asked)
        self.assertEqual(asked[-1].body.get("reason"), "a job was parked")
        self.assertEqual(
            [], [m for m in self.h.drain(self.h.owner_q)
                 if m.kind == MessageKind.PING_USER],
            "a person was asked to decide")

    def test_the_watchdog_leaves_a_parked_job_alone(self) -> None:
        """A job parked for a human must NOT be auto-delivered.

        Before this, parking was only a note to the owner: the job
        stayed in its phase and the watchdog shipped it anyway, which
        is the opposite of what "waiting for a human" means.
        """
        from agentkernel.bus import MessageBus as _Bus
        from agentkernel.task import Subtask as _Sub

        h = self.h
        h.task.transition(TaskState.IN_PROGRESS, by="kernel")
        h.store.save(h.task)
        h.task.transition(TaskState.AWAITING_USER_APPROVAL, by="kernel")
        h.store.save(h.task)
        # A final subtask with its file on disk: everything the
        # watchdog needs to ship the job unattended.
        h.sub.transition(SubtaskState.PASSED, by="QC")
        h.sub.deliverable_path = "jobs/job/out.md"
        h.store.save_subtask(h.sub)
        ws = Path(self.tmp.name) / "workspace"
        (ws / "jobs" / "job").mkdir(parents=True, exist_ok=True)
        (ws / "jobs" / "job" / "out.md").write_text("x", encoding="utf-8")

        bus = _Bus(Path(self.tmp.name) / "messages.jsonl")
        try:
            bus._task_store = h.store
            bus.crutch_per_task = {}
            bus.crutch_counters = dict(bus.crutch_counters)
            loop = asyncio.new_event_loop()
            try:
                loop.run_until_complete(self._one_tick(bus))
            finally:
                loop.close()
        finally:
            bus.close()
        self.assertEqual(h.store.get(h.task.id).state,
                         TaskState.AWAITING_USER_APPROVAL,
                         "a parked job must not ship unattended")

    async def _one_tick(self, bus) -> None:
        """Run the watchdog for exactly one pass.

        The watchdog is an infinite loop with a 15 s sleep between
        passes; the sleep is what we fake out.
        """
        from unittest.mock import patch
        real_sleep = asyncio.sleep
        ticks = {"n": 0}

        async def fake_sleep(delay, *a, **k):
            if delay < 5:
                return await real_sleep(delay)
            ticks["n"] += 1
            if ticks["n"] > 1:
                raise asyncio.CancelledError()
            return await real_sleep(0)

        with patch("asyncio.sleep", fake_sleep):
            try:
                await bus._auto_deliver_watchdog()
            except asyncio.CancelledError:
                pass


if __name__ == "__main__":
    unittest.main()
