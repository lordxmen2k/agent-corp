"""v2.2.18: a task must never be stranded, and a QC verdict is final.

Two live defects on the six-job verification run:

1. Task ``cb1b3337`` (PawPal email sequence) sat in ``coo_assigned``
   with ZERO subtasks for more than ten minutes. The COO's model call
   hit the 240 s per-call timeout, the turn gave up, the event was
   gone, and nobody asked the COO again. The job could never finish
   and could never fail.

2. Task ``5f811c3b`` (MiraTent translation) was ruled on NINE times by
   the QC on a file nobody had changed -- fail, passed, fail, fail ...
   The auto-deliver watchdog shipped the job in the window where the
   verdict happened to read ``pass``, so the task ended up DELIVERED
   with a subtask whose final verdict was ``fail``: a false delivery.
"""
import asyncio
import os
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel.bus import MessageBus  # noqa: E402
from agentkernel.message import Message, MessageKind  # noqa: E402
from agentkernel.stall import PHASE_OWNER, phase_changed_at, stalled_tasks  # noqa: E402
from agentkernel.task import Subtask, SubtaskState, Task, TaskState  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402
from agentkernel.tools import ToolContext  # noqa: E402


def _task(state: str, task_id: str = "t1", at: float = 1000.0) -> dict[str, Any]:
    return {
        "id": task_id,
        "title": "Write something",
        "state": state,
        "spec": {},
        "created_at": at,
        "updated_at": at,
        "history": [{"at": at, "from": "submitted", "to": state, "by": "kernel"}],
    }


class _StubState:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []


class TestStallDetection(unittest.TestCase):
    """The pure decision logic: which tasks are waiting for a dead role."""

    def test_a_task_in_coo_assigned_with_no_subtasks_is_stalled(self) -> None:
        tasks = [_task("coo_assigned", at=1000.0)]
        out = stalled_tasks(tasks, [], now=1000.0 + 500, stall_seconds=420)
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["role"], "COO")
        self.assertEqual(out[0]["phase"], "coo_assigned")

    def test_a_task_that_moved_recently_is_not_stalled(self) -> None:
        tasks = [_task("coo_assigned", at=1000.0)]
        out = stalled_tasks(tasks, [], now=1000.0 + 100, stall_seconds=420)
        self.assertEqual(out, [])

    def test_a_coo_assigned_task_with_a_plan_is_not_stalled(self) -> None:
        tasks = [_task("coo_assigned", at=1000.0)]
        subs = [{
            "id": "s1", "parent_id": "t1", "state": "running",
            "deliverable_path": "jobs/t1/x.md", "final": True,
        }]
        out = stalled_tasks(tasks, subs, now=1000.0 + 900, stall_seconds=420)
        self.assertEqual(out, [], "the COO already planned -- not a stall")

    def test_a_terminal_task_is_never_stalled(self) -> None:
        for state in ("delivered", "declined", "retired", "failed"):
            tasks = [_task(state, at=1000.0)]
            out = stalled_tasks(tasks, [], now=1000.0 + 900, stall_seconds=420)
            self.assertEqual(out, [], state)

    def test_in_progress_is_not_a_waiting_phase(self) -> None:
        tasks = [_task("in_progress", at=1000.0)]
        out = stalled_tasks(tasks, [], now=1000.0 + 900, stall_seconds=420)
        self.assertEqual(out, [], "a worker owns an in_progress task")

    def test_qc_review_is_only_stalled_when_a_deliverable_is_waiting(self) -> None:
        tasks = [_task("qc_review", at=1000.0)]
        running = [{"id": "s1", "parent_id": "t1", "state": "running",
                    "deliverable_path": "", "final": True}]
        out = stalled_tasks(tasks, running, now=1000.0 + 900, stall_seconds=420)
        self.assertEqual(out, [], "the worker has not handed the file over yet")

        in_qc = [{"id": "s1", "parent_id": "t1", "state": "in_qc",
                  "deliverable_path": "jobs/t1/x.md", "final": True}]
        out = stalled_tasks(tasks, in_qc, now=1000.0 + 900, stall_seconds=420)
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["role"], "QC")

    def test_every_waiting_phase_has_an_owner(self) -> None:
        self.assertEqual(PHASE_OWNER["coo_assigned"], "COO")
        self.assertEqual(PHASE_OWNER["qc_review"], "QC")
        self.assertEqual(PHASE_OWNER["ceo_review"], "CEO")

    def test_phase_changed_at_uses_the_last_transition(self) -> None:
        t = _task("qc_review", at=500.0)
        t["history"].append({"at": 900.0, "from": "in_progress",
                             "to": "qc_review", "by": "kernel"})
        self.assertEqual(phase_changed_at(t), 900.0)

    def test_a_refused_transition_does_not_date_the_phase_change(self) -> None:
        """A REJECTED backward move is appended to the history too.

        The CEO tried to move the task backwards, the kernel refused
        ("REJECTED: in_progress is behind qc_review") and the state
        stayed qc_review. Dating the phase change to that refusal
        would tell the watchdog the task had just changed phase.
        """
        t = _task("qc_review", at=500.0)
        t["history"].append({"at": 900.0, "from": "in_progress",
                             "to": "qc_review", "by": "kernel"})
        t["history"].append({"at": 950.0, "from": "qc_review",
                             "to": "in_progress", "by": "CEO",
                             "note": "REJECTED: in_progress is behind qc_review"})
        self.assertEqual(phase_changed_at(t), 900.0)

    def test_a_task_with_no_history_uses_updated_at(self) -> None:
        t = _task("qc_review", at=500.0)
        t["history"] = []
        self.assertEqual(phase_changed_at(t), 500.0)


class TestVerdictIsFinal(unittest.TestCase):
    """A QC verdict stands until the deliverable changes."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        # The kernel resolves workspace files under
        # AGENT_CORP_DATA/companies/<cid>/workspace.
        self._old_env = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)
        self.store = TaskStore(self.root / "tasks.json")
        self.task = Task.new("job", spec={}, created_by="test")
        self.store.save(self.task)
        self.sub = Subtask.new(
            parent_id=self.task.id, assigned_to="Copywriter",
            title="Write the copy", spec={}, final=True,
        )
        self.sub.transition(SubtaskState.RUNNING, by="harness")
        self.store.save_subtask(self.sub)
        # A real file for the kernel to hash.
        ws = (self.root / "companies" / "c1" / "workspace"
              / "jobs" / self.task.id)
        ws.mkdir(parents=True, exist_ok=True)
        self.file = ws / "deliverable.md"
        self.file.write_text("the deliverable body\n", encoding="utf-8")
        self.sub.deliverable_path = f"jobs/{self.task.id}/deliverable.md"
        self.store.save_subtask(self.sub)

        self.bus = MessageBus(self.root / "messages.jsonl")
        self.ctx = ToolContext(
            role="QC", company_id="c1", bus=self.bus, tasks=self.store,
            state=_StubState(), meter=None, current_task_id=self.task.id,
            current_subtask_id=self.sub.id,
        )

    def tearDown(self) -> None:
        self.bus.close()
        self.tmp.cleanup()
        if self._old_env is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old_env

    def _verdict(self, verdict: str, notes: str = "the copy meets the brief") -> dict[str, Any]:
        from agentkernel.tools import _qc_verdict
        return asyncio.new_event_loop().run_until_complete(
            _qc_verdict.fn({"verdict": verdict, "notes": notes,
                             "subtask_id": self.sub.id}, self.ctx)
        )

    def test_the_first_verdict_is_recorded(self) -> None:
        out = self._verdict("pass")
        self.assertNotIn("error", out)
        self.assertTrue(out.get("verdict"))
        self.assertFalse(out.get("already_ruled"))
        sub = self.store.get_subtask(self.sub.id)
        self.assertEqual(sub.state, SubtaskState.PASSED)
        self.assertEqual(sub.last_verdict, "pass")

    def test_a_second_verdict_on_an_unchanged_file_is_refused(self) -> None:
        self._verdict("fail")
        sub = self.store.get_subtask(self.sub.id)
        self.assertEqual(sub.state, SubtaskState.FAILED)

        out = self._verdict("pass", "on second thought it is fine")
        self.assertTrue(out.get("already_ruled"),
                        "the second opinion must be refused")
        self.assertEqual(out.get("verdict"), "fail")
        sub = self.store.get_subtask(self.sub.id)
        self.assertEqual(sub.state, SubtaskState.FAILED,
                         "the verdict must not flip on an unchanged file")
        self.assertEqual(sub.last_verdict, "fail")

    def test_a_pass_cannot_be_flipped_to_a_fail_after_delivery(self) -> None:
        """The false-delivery bug: pass -> shipped -> fail."""
        self._verdict("pass")
        sub = self.store.get_subtask(self.sub.id)
        self.assertEqual(sub.state, SubtaskState.PASSED)
        # The watchdog ships it.
        self.task.transition(TaskState.CEO_REVIEW, by="kernel")
        self.task.transition(TaskState.DELIVERED, by="kernel")
        self.store.save(self.task)

        out = self._verdict("fail", "actually no it is wrong")
        self.assertTrue(out.get("already_ruled"))
        sub = self.store.get_subtask(self.sub.id)
        self.assertEqual(sub.state, SubtaskState.PASSED)
        self.assertEqual(self.store.get(self.task.id).state, TaskState.DELIVERED)

    def test_a_changed_file_may_be_ruled_on_again(self) -> None:
        """A genuine revision writes a new file -- that may be re-ruled."""
        self._verdict("fail")
        sub = self.store.get_subtask(self.sub.id)
        self.assertEqual(sub.state, SubtaskState.FAILED)

        # The worker revised the deliverable.
        self.file.write_text("the revised deliverable body\n", encoding="utf-8")

        out = self._verdict("pass", "the revision fixes it")
        self.assertFalse(out.get("already_ruled"))
        sub = self.store.get_subtask(self.sub.id)
        self.assertEqual(sub.state, SubtaskState.PASSED)

    def test_the_blocked_duplicate_is_counted(self) -> None:
        self._verdict("fail")
        before = self.bus.crutch_counters.get("duplicate_qc_verdict_blocked", 0)
        self._verdict("pass")
        after = self.bus.crutch_counters.get("duplicate_qc_verdict_blocked", 0)
        self.assertEqual(after, before + 1)


class TestQCFailEvent(unittest.TestCase):
    """v2.2.20: a fail verdict owes a revision, and the kernel says so.

    The CEO's prompt says it acts on ``event="qc_fail"``: for every
    failed subtask it sends the COO ONE request with
    ``failed_subtask_ids`` and ``qc_feedback``. The kernel never
    emitted that event, so the CEO had to notice a generic reply. Live
    symptom: task ``87ac5397`` sat in ``qc_review`` with a failed
    subtask and no revision was ever planned.
    """

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self._old_env = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)
        self.store = TaskStore(self.root / "tasks.json")
        self.task = Task.new("job", spec={"brief": "write the docs"},
                             created_by="test")
        self.store.save(self.task)
        self.sub = Subtask.new(
            parent_id=self.task.id, assigned_to="Copywriter",
            title="Write the docs", spec={}, final=True,
        )
        self.sub.transition(SubtaskState.RUNNING, by="harness")
        self.store.save_subtask(self.sub)
        ws = (self.root / "companies" / "c1" / "workspace"
              / "jobs" / self.task.id)
        ws.mkdir(parents=True, exist_ok=True)
        (ws / "d.md").write_text("body\n", encoding="utf-8")
        self.sub.deliverable_path = f"jobs/{self.task.id}/d.md"
        self.store.save_subtask(self.sub)
        self.bus = MessageBus(self.root / "messages.jsonl")
        self.ctx = ToolContext(
            role="QC", company_id="c1", bus=self.bus, tasks=self.store,
            state=_StubState(), meter=None, current_task_id=self.task.id,
            current_subtask_id=self.sub.id,
        )

    def tearDown(self) -> None:
        self.bus.close()
        self.tmp.cleanup()
        if self._old_env is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old_env

    def _fail(self) -> None:
        from agentkernel.tools import _qc_verdict
        asyncio.new_event_loop().run_until_complete(
            _qc_verdict.fn({"verdict": "fail", "notes": "the API is wrong",
                             "subtask_id": self.sub.id}, self.ctx)
        )

    def test_a_fail_verdict_emits_the_qc_fail_event_to_the_ceo(self) -> None:
        self._fail()
        q = self.bus.get_wakeup_queue("CEO")
        events = []
        while not q.empty():
            events.append(q.get_nowait())
        kinds = [str(e.get("event")) for e in events if isinstance(e, dict)]
        self.assertIn("qc_fail", kinds,
                      "the CEO must receive the event its prompt describes")
        ev = [e for e in events if isinstance(e, dict)
              and e.get("event") == "qc_fail"][0]
        self.assertIn(self.sub.id, ev["failed_subtask_ids"])
        self.assertIn("the API is wrong", ev["qc_feedback"][self.sub.id])

    def test_a_fail_verdict_puts_a_revision_request_in_front_of_the_coo(self) -> None:
        # The bus fans a published message out to the role's SUBSCRIBED
        # inboxes, so the COO has to be subscribed for the request to
        # arrive.
        coo_inbox = self.bus.subscribe("COO")
        self._fail()
        got = []
        while not coo_inbox.empty():
            got.append(coo_inbox.get_nowait())
        bodies = [m.body for m in got if isinstance(m.body, dict)]
        rev = [b for b in bodies if b.get("is_revision")]
        self.assertTrue(rev, "the COO must get the revision request")
        self.assertIn(self.sub.id, rev[0]["failed_subtask_ids"])
        self.assertIn("the API is wrong", rev[0]["qc_feedback"][self.sub.id])

    def test_a_pass_verdict_emits_no_qc_fail_event(self) -> None:
        from agentkernel.tools import _qc_verdict
        asyncio.new_event_loop().run_until_complete(
            _qc_verdict.fn({"verdict": "pass",
                            "notes": "the copy meets the brief",
                            "subtask_id": self.sub.id}, self.ctx)
        )
        q = self.bus.get_wakeup_queue("CEO")
        while not q.empty():
            e = q.get_nowait()
            if isinstance(e, dict):
                self.assertNotEqual(e.get("event"), "qc_fail")


class TestStallRoutesRevisionsToTheCoo(unittest.TestCase):
    """A failed subtask is owed a revision, not another QC review."""

    def test_a_failed_subtask_routes_to_the_coo(self) -> None:
        tasks = [_task("qc_review", at=1000.0)]
        subs = [{"id": "s1", "parent_id": "t1", "state": "failed",
                  "last_verdict": "fail", "deliverable_path": "jobs/t1/x.md",
                  "final": True}]
        out = stalled_tasks(tasks, subs, now=1000.0 + 900, stall_seconds=420)
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["role"], "COO")
        self.assertEqual(out[0]["reason"], "revision needed")

    def test_an_in_qc_subtask_still_routes_to_the_qc(self) -> None:
        tasks = [_task("qc_review", at=1000.0)]
        subs = [{"id": "s1", "parent_id": "t1", "state": "in_qc",
                  "last_verdict": "", "deliverable_path": "jobs/t1/x.md",
                  "final": True}]
        out = stalled_tasks(tasks, subs, now=1000.0 + 900, stall_seconds=420)
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["role"], "QC")


class TestWorkerThatNeverProducedAFile(unittest.TestCase):
    """v2.2.28: a subtask whose worker dropped the assignment."""

    def test_a_running_subtask_with_no_file_is_stalled(self) -> None:
        tasks = [_task("in_progress", at=1000.0)]
        subs = [{"id": "s1", "parent_id": "t1", "state": "running",
                 "deliverable_path": "", "assigned_to": "Designer",
                 "final": True}]
        out = stalled_tasks(tasks, subs, now=1000.0 + 3000,
                            running_stall_seconds=2400)
        self.assertEqual(len(out), 1)
        self.assertTrue(out[0]["redispatch_subtask"])
        self.assertEqual(out[0]["role"], "Designer")

    def test_a_healthy_long_worker_is_not_disturbed(self) -> None:
        """A real worker can legitimately spend half an hour."""
        tasks = [_task("in_progress", at=1000.0)]
        subs = [{"id": "s1", "parent_id": "t1", "state": "running",
                 "deliverable_path": "", "assigned_to": "Designer",
                 "final": True}]
        out = stalled_tasks(tasks, subs, now=1000.0 + 1200,
                            running_stall_seconds=2400)
        self.assertEqual(out, [])

    def test_a_running_subtask_that_has_a_file_is_not_stalled(self) -> None:
        tasks = [_task("in_progress", at=1000.0)]
        subs = [{"id": "s1", "parent_id": "t1", "state": "running",
                 "deliverable_path": "jobs/t1/x.md", "assigned_to": "Designer",
                 "final": True}]
        out = stalled_tasks(tasks, subs, now=1000.0 + 3000,
                            running_stall_seconds=2400)
        self.assertEqual(out, [])


class TestABlockedSiblingMustNotHideAStuckWorker(unittest.TestCase):
    """v2.2.47: the stall test is on the RUNNING subtasks, not on all.

    Live symptom: the CodeForge job (``23b7654c``) had a Programmer
    whose turn was killed by the 30-tool-call cap -- it never wrote a
    file -- and a Copywriter waiting on it. The detection used to be
    "every live subtask is running", so the blocked Copywriter made it
    false and the Programmer was never re-asked. The job could neither
    finish nor fail, and the eval runner gave up on it.

    A subtask that is BLOCKED is waiting for a dependency. That is not
    a stall, and it must not hide the one that is.
    """

    def _subs(self, other_state: str) -> list[dict[str, Any]]:
        return [
            {"id": "s1", "parent_id": "t1", "state": "running",
             "deliverable_path": "", "assigned_to": "Programmer", "final": False},
            {"id": "s2", "parent_id": "t1", "state": other_state,
             "deliverable_path": "", "assigned_to": "Copywriter", "final": True},
        ]

    def test_a_blocked_sibling_does_not_hide_a_stuck_worker(self) -> None:
        tasks = [_task("in_progress", at=1000.0)]
        out = stalled_tasks(tasks, self._subs("blocked"), now=1000.0 + 3000,
                            running_stall_seconds=2400)
        self.assertEqual(len(out), 1, f"the stuck worker was not re-asked: {out}")
        self.assertTrue(out[0]["redispatch_subtask"])

    def test_the_role_is_the_stuck_worker(self) -> None:
        tasks = [_task("in_progress", at=1000.0)]
        out = stalled_tasks(tasks, self._subs("blocked"), now=1000.0 + 3000,
                            running_stall_seconds=2400)
        self.assertEqual(out[0]["role"], "Programmer")

    def test_a_ready_sibling_does_not_hide_a_stuck_worker(self) -> None:
        tasks = [_task("in_progress", at=1000.0)]
        out = stalled_tasks(tasks, self._subs("ready"), now=1000.0 + 3000,
                            running_stall_seconds=2400)
        self.assertEqual(len(out), 1, f"the stuck worker was not re-asked: {out}")

    def test_a_passed_sibling_does_not_hide_a_stuck_worker(self) -> None:
        tasks = [_task("in_progress", at=1000.0)]
        out = stalled_tasks(tasks, self._subs("passed"), now=1000.0 + 3000,
                            running_stall_seconds=2400)
        self.assertEqual(len(out), 1, f"the stuck worker was not re-asked: {out}")

    def test_a_healthy_long_worker_with_a_blocked_sibling_is_not_disturbed(
            self) -> None:
        """The 40-minute threshold still holds. A blocked sibling must
        not make the kernel impatient."""
        tasks = [_task("in_progress", at=1000.0)]
        out = stalled_tasks(tasks, self._subs("blocked"), now=1000.0 + 1200,
                            running_stall_seconds=2400)
        self.assertEqual(out, [])

    def test_a_stuck_worker_next_to_a_worker_that_has_a_file_is_stalled(
            self) -> None:
        """One piece finished; the other never produced a file. The
        stuck one is still stuck."""
        tasks = [_task("in_progress", at=1000.0)]
        subs = [
            {"id": "s1", "parent_id": "t1", "state": "running",
             "deliverable_path": "", "assigned_to": "Programmer", "final": False},
            {"id": "s2", "parent_id": "t1", "state": "passed",
             "deliverable_path": "jobs/t1/x.md", "assigned_to": "Copywriter",
             "final": True},
        ]
        out = stalled_tasks(tasks, subs, now=1000.0 + 3000,
                            running_stall_seconds=2400)
        self.assertEqual(len(out), 1, f"the stuck worker was not re-asked: {out}")
        self.assertEqual(out[0]["role"], "Programmer")

    def test_a_job_whose_workers_all_finished_is_not_stalled(self) -> None:
        tasks = [_task("in_progress", at=1000.0)]
        subs = [
            {"id": "s1", "parent_id": "t1", "state": "passed",
             "deliverable_path": "jobs/t1/x.md", "assigned_to": "Copywriter",
             "final": True},
            {"id": "s2", "parent_id": "t1", "state": "in_qc",
             "deliverable_path": "jobs/t1/y.md", "assigned_to": "Designer",
             "final": False},
        ]
        out = stalled_tasks(tasks, subs, now=1000.0 + 3000,
                            running_stall_seconds=2400)
        self.assertEqual(out, [])


class TestAHandOffThatNeverHappened(unittest.TestCase):
    """v2.2.48: a file the QC was never told about.

    The QC cannot review what it was never told about. A subtask that
    is still RUNNING means the worker wrote the file and never handed
    it over -- and the task sits in ``qc_review`` until something else
    gives up on it.

    Live symptom: the BlueWave job sat in ``qc_review`` for an hour
    with a 23 KB revision on disk that no reviewer ever saw. The
    branch used to ``continue`` for every task that had subtasks, so
    the case was invisible.
    """

    def _subs(self) -> list[dict[str, Any]]:
        return [
            {"id": "s1", "parent_id": "t1", "state": "running",
             "deliverable_path": "jobs/t1/x.md", "assigned_to": "Report Writer",
             "final": True},
        ]

    def test_the_stalled_worker_is_re_asked(self) -> None:
        tasks = [_task("qc_review", at=1000.0)]
        out = stalled_tasks(tasks, self._subs(), now=1000.0 + 3000,
                            stall_seconds=420)
        self.assertEqual(len(out), 1, f"the hand-off gap was invisible: {out}")
        self.assertTrue(out[0]["redispatch_subtask"])

    def test_the_re_ask_carries_the_file(self) -> None:
        """The file is already written. The only thing left to do is
        the hand-off, so the re-ask must say where the file is."""
        tasks = [_task("qc_review", at=1000.0)]
        out = stalled_tasks(tasks, self._subs(), now=1000.0 + 3000,
                            stall_seconds=420)
        self.assertTrue(out[0].get("redispatch_with_file"))

    def test_the_role_is_the_worker_that_owes_the_hand_off(self) -> None:
        tasks = [_task("qc_review", at=1000.0)]
        out = stalled_tasks(tasks, self._subs(), now=1000.0 + 3000,
                            stall_seconds=420)
        self.assertEqual(out[0]["role"], "Report Writer")

    def test_a_fresh_task_is_left_alone(self) -> None:
        tasks = [_task("qc_review", at=1000.0)]
        out = stalled_tasks(tasks, self._subs(), now=1000.0 + 100,
                            stall_seconds=420)
        self.assertEqual(out, [])

    def test_a_subtask_with_the_qc_is_the_qcs_to_judge(self) -> None:
        """The normal case: the file IS with the QC."""
        tasks = [_task("qc_review", at=1000.0)]
        subs = [{"id": "s1", "parent_id": "t1", "state": "in_qc",
                 "deliverable_path": "jobs/t1/x.md", "assigned_to": "Writer",
                 "final": True}]
        out = stalled_tasks(tasks, subs, now=1000.0 + 3000, stall_seconds=420)
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["role"], "QC")
        self.assertFalse(out[0].get("redispatch_subtask"))

    def test_a_running_subtask_with_no_file_is_left_alone(self) -> None:
        """A worker that has not written anything yet may still be
        working. The in_progress rule covers a worker that dropped
        it; this rule must not disturb one that is busy."""
        tasks = [_task("qc_review", at=1000.0)]
        subs = [{"id": "s1", "parent_id": "t1", "state": "running",
                 "deliverable_path": "", "assigned_to": "Writer", "final": True}]
        out = stalled_tasks(tasks, subs, now=1000.0 + 3000, stall_seconds=420)
        self.assertEqual(out, [])

    def test_a_failed_subtask_is_the_coos_to_revise(self) -> None:
        tasks = [_task("qc_review", at=1000.0)]
        subs = [{"id": "s1", "parent_id": "t1", "state": "failed",
                 "last_verdict": "fail", "deliverable_path": "jobs/t1/x.md",
                 "assigned_to": "Writer", "final": True}]
        out = stalled_tasks(tasks, subs, now=1000.0 + 3000, stall_seconds=420)
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["role"], "COO")


class TestARejectedPieceWithNobodyWorkingOnIt(unittest.TestCase):
    """v2.2.48: a task still in in_progress whose piece was rejected.

    The qc_review branch already knows that a failed subtask means the
    COO owes a revision. But a task whose phase never reached
    qc_review never met that rule, and with nothing running the
    watchdog had no case at all.

    Live symptom: the Lumen job (8a846b78) had a Designer whose
    deliverable failed a deterministic check ("missing required
    section: 'dimensions'"). The subtask was failed, nothing was
    running, and the job could neither finish nor fail.
    """

    def _subs(self) -> list[dict[str, Any]]:
        return [{"id": "s1", "parent_id": "t1", "state": "failed",
                 "last_verdict": "fail",
                 "deliverable_path": "jobs/t1/x.md", "assigned_to": "Designer",
                 "final": True}]

    def test_the_coo_is_re_asked_for_a_revision(self) -> None:
        tasks = [_task("in_progress", at=1000.0)]
        out = stalled_tasks(tasks, self._subs(), now=1000.0 + 3000,
                            stall_seconds=420)
        self.assertEqual(len(out), 1, f"the revision was never asked for: {out}")
        self.assertEqual(out[0]["role"], "COO")
        self.assertEqual(out[0]["reason"], "revision needed")

    def test_a_fresh_task_is_left_alone(self) -> None:
        tasks = [_task("in_progress", at=1000.0)]
        out = stalled_tasks(tasks, self._subs(), now=1000.0 + 100,
                            stall_seconds=420)
        self.assertEqual(out, [])

    def test_a_task_with_a_worker_on_it_is_left_alone(self) -> None:
        """The COO already re-planned, so the revision is in flight."""
        tasks = [_task("in_progress", at=1000.0)]
        subs = self._subs() + [
            {"id": "s2", "parent_id": "t1", "state": "running",
             "deliverable_path": "", "assigned_to": "Designer", "final": True},
        ]
        # Well inside the 40-minute "the worker never produced a file"
        # threshold, so only the revision rule could fire.
        out = stalled_tasks(tasks, subs, now=1000.0 + 1000,
                            running_stall_seconds=2400)
        self.assertEqual(out, [])

    def test_a_rejected_piece_with_a_file_being_written_is_left_alone(self) -> None:
        tasks = [_task("in_progress", at=1000.0)]
        subs = self._subs() + [
            {"id": "s2", "parent_id": "t1", "state": "running",
             "deliverable_path": "jobs/t1/y.md", "assigned_to": "Designer",
             "final": True},
        ]
        out = stalled_tasks(tasks, subs, now=1000.0 + 3000,
                            running_stall_seconds=2400)
        self.assertEqual(out, [])


class TestStallWatchdogIsWired(unittest.TestCase):
    """The watchdog must actually run, and the boot must re-delegate."""

    def test_the_bus_starts_the_stall_watchdog(self) -> None:
        import inspect

        from agentkernel.bus import MessageBus
        src = inspect.getsource(MessageBus.start_watchdog)
        self.assertIn("_stall_watchdog", src)

    def test_the_stall_watchdog_publishes_a_recovery_message(self) -> None:
        import inspect

        from agentkernel.bus import MessageBus
        src = inspect.getsource(MessageBus._stall_watchdog)
        self.assertIn("_publish_stall_recovery", src)
        self.assertIn("stalled_tasks", src)

    def test_the_company_image_re_delegates_unplanned_tasks(self) -> None:
        src = (Path(__file__).resolve().parents[2]
               / "company-image" / "app" / "main.py").read_text(encoding="utf-8")
        self.assertIn("re-delegated unplanned task", src)
        self.assertIn("COO_ASSIGNED", src)
        self.assertIn("_build_coo_delegation_body", src)

    def test_the_stall_module_ships_with_the_package(self) -> None:
        import agentkernel
        pkg = Path(agentkernel.__file__).parent
        self.assertTrue((pkg / "stall.py").exists(),
                        "stall.py must be installed with the kernel")


if __name__ == "__main__":
    unittest.main()
