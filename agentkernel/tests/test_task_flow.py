"""Regression tests: the task lifecycle actually advances (v2.2.11).

The kernel documented a full lifecycle in ``TaskState``::

    submitted -> quoting -> quoted -> sales_review -> coo_assigned
              -> in_progress -> qc_review -> customer_sim
              -> ceo_review -> delivered

but nothing ever moved a task along it. Every job stayed in
``submitted`` for its whole life. Two real failures followed:

1. The dashboard showed every in-flight job as "submitted" instead of
   the phase it was actually in.

2. ``company-image/app/main.py``'s submitted-wakeup watchdog re-nudged
   the CEO for any task still in ``submitted`` after 90s -- including
   jobs that were already mid-flight. The CEO woke up, found it had
   already asked Sales and CFO, and asked again. The kernel refused
   the duplicate fan-out, so the live log filled with "you already
   sent to Sales in this turn" while the job never advanced.

Live proof: a six-job verification run (c9fa662b, 4139a991, 2792d911,
15678b60, ee8729e2, 6e91f894) sat in ``submitted`` for 50+ minutes and
reached 0/6 delivered.

Fixes: ``agentkernel/task_flow.py`` maps a workflow event to a phase
and the kernel raises those events at the points where the contract is
objectively observable. The bus knows whether a task is already in
flight, so the watchdog can leave it alone.
"""
import asyncio
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel import task_flow  # noqa: E402
from agentkernel.bus import MessageBus  # noqa: E402
from agentkernel.message import Message, MessageKind  # noqa: E402
from agentkernel.task import Subtask, Task, TaskState  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402


class _Store:
    """A tiny in-memory stand-in for TaskStore (get + save)."""

    def __init__(self, task: Task):
        self.task = task
        self.saves = 0

    def get(self, task_id: str):
        return self.task if self.task.id == task_id else None

    def save(self, t: Task) -> None:
        self.saves += 1


class TestAdvanceBasics(unittest.TestCase):
    def setUp(self) -> None:
        self.task = Task.new("job", spec={}, created_by="test")
        self.store = _Store(self.task)

    def test_moves_forward(self) -> None:
        out = task_flow.advance(self.store, self.task.id, TaskState.QUOTING,
                                by="CEO", note="asked")
        self.assertEqual(out, TaskState.QUOTING.value)
        self.assertEqual(self.task.state, TaskState.QUOTING)

    def test_never_moves_backwards(self) -> None:
        task_flow.advance(self.store, self.task.id, TaskState.COO_ASSIGNED, by="kernel")
        out = task_flow.advance(self.store, self.task.id, TaskState.QUOTING, by="kernel")
        self.assertIsNone(out)
        self.assertEqual(self.task.state, TaskState.COO_ASSIGNED)

    def test_terminal_task_is_not_reopened(self) -> None:
        self.task.transition(TaskState.DELIVERED, by="CEO")
        out = task_flow.advance(self.store, self.task.id, TaskState.QUOTING, by="CEO")
        self.assertIsNone(out)
        self.assertEqual(self.task.state, TaskState.DELIVERED)

    def test_declined_task_stays_declined(self) -> None:
        self.task.transition(TaskState.DECLINED, by="CEO")
        out = task_flow.advance(self.store, self.task.id, TaskState.IN_PROGRESS, by="kernel")
        self.assertIsNone(out)
        self.assertEqual(self.task.state, TaskState.DECLINED)

    def test_unknown_task_is_a_no_op(self) -> None:
        out = task_flow.advance(self.store, "nope", TaskState.QUOTING, by="CEO")
        self.assertIsNone(out)

    def test_missing_store_is_a_no_op(self) -> None:
        out = task_flow.advance(None, self.task.id, TaskState.QUOTING, by="CEO")
        self.assertIsNone(out)

    def test_save_is_called(self) -> None:
        task_flow.advance(self.store, self.task.id, TaskState.QUOTING, by="CEO")
        self.assertEqual(self.store.saves, 1)

    def test_same_state_does_not_resave(self) -> None:
        task_flow.advance(self.store, self.task.id, TaskState.QUOTING, by="CEO")
        task_flow.advance(self.store, self.task.id, TaskState.QUOTING, by="CEO")
        self.assertEqual(self.store.saves, 1)

    def test_phase_is_persisted_to_disk(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = TaskStore(Path(tmp) / "tasks.json")
            t = Task.new("job", spec={}, created_by="test")
            store.save(t)
            task_flow.advance(store, t.id, TaskState.IN_PROGRESS, by="kernel")
            # Re-read from disk: the phase must be there.
            reread = TaskStore(Path(tmp) / "tasks.json").get(t.id)
            self.assertEqual(reread.state, TaskState.IN_PROGRESS)

    def test_history_records_the_move(self) -> None:
        task_flow.advance(self.store, self.task.id, TaskState.QUOTING,
                          by="CEO", note="asked the advisors")
        last = self.task.history[-1]
        self.assertEqual(last["from"], TaskState.SUBMITTED.value)
        self.assertEqual(last["to"], TaskState.QUOTING.value)
        self.assertEqual(last["by"], "CEO")


class TestEventMapping(unittest.TestCase):
    def setUp(self) -> None:
        self.task = Task.new("job", spec={}, created_by="test")
        self.store = _Store(self.task)

    def test_advisory_request_is_quoting(self) -> None:
        task_flow.on_advisory_request(self.store, self.task.id)
        self.assertEqual(self.task.state, TaskState.QUOTING)

    def test_one_advisor_is_not_quoted_yet(self) -> None:
        task_flow.on_advisors_replied(self.store, self.task.id, quote_complete=False)
        self.assertEqual(self.task.state, TaskState.SUBMITTED)

    def test_both_advisors_is_quoted(self) -> None:
        task_flow.on_advisory_request(self.store, self.task.id)
        task_flow.on_advisors_replied(self.store, self.task.id, quote_complete=True)
        self.assertEqual(self.task.state, TaskState.QUOTED)

    def test_sales_verdict_is_sales_review(self) -> None:
        task_flow.on_advisory_request(self.store, self.task.id)
        task_flow.on_advisors_replied(self.store, self.task.id,
                                      quote_complete=True, has_verdict=True)
        self.assertEqual(self.task.state, TaskState.SALES_REVIEW)

    def test_coo_delegation(self) -> None:
        task_flow.on_coo_delegation(self.store, self.task.id)
        self.assertEqual(self.task.state, TaskState.COO_ASSIGNED)

    def test_worker_dispatch(self) -> None:
        task_flow.on_worker_dispatch(self.store, self.task.id)
        self.assertEqual(self.task.state, TaskState.IN_PROGRESS)

    def test_qc_request(self) -> None:
        task_flow.on_qc_request(self.store, self.task.id)
        self.assertEqual(self.task.state, TaskState.QC_REVIEW)

    def test_all_finals_passed(self) -> None:
        task_flow.on_all_finals_passed(self.store, self.task.id)
        self.assertEqual(self.task.state, TaskState.CEO_REVIEW)

    def test_shipped(self) -> None:
        task_flow.on_shipped(self.store, self.task.id)
        self.assertEqual(self.task.state, TaskState.DELIVERED)

    def test_skip_is_tolerated(self) -> None:
        """The kernel may never see the "both advisors replied" event.

        The task jumps quoting -> coo_assigned. That is the phase that
        is actually true; the paperwork is not the point.
        """
        task_flow.on_advisory_request(self.store, self.task.id)
        task_flow.on_coo_delegation(self.store, self.task.id)
        self.assertEqual(self.task.state, TaskState.COO_ASSIGNED)


class TestBusDrivesPhases(unittest.TestCase):
    """The bus sees the advisor replies; it must move the task."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.store = TaskStore(Path(self.tmp.name) / "tasks.json")
        self.task = Task.new("job", spec={}, created_by="test")
        self.store.save(self.task)
        self.bus = MessageBus(Path(self.tmp.name) / "messages.jsonl")
        self.bus.set_task_store(self.store)

    def tearDown(self) -> None:
        self.bus.close()
        self.tmp.cleanup()

    def _reply(self, role: str, body: dict) -> None:
        self.bus._record_barrier_reply(Message.new(
            from_role=role,
            to_role="CEO",
            kind=MessageKind.RESPONSE,
            body=body,
            task_id=self.task.id,
        ))

    def test_sales_reply_alone_moves_to_quoting(self) -> None:
        self._reply("Sales", {"verdict": "green", "text": "go"})
        self.assertEqual(self.store.get(self.task.id).state, TaskState.QUOTING)

    def test_both_replies_move_to_sales_review(self) -> None:
        self._reply("Sales", {"verdict": "green", "text": "go"})
        self._reply("CFO", {"text": "quote: 1200"})
        self.assertEqual(self.store.get(self.task.id).state, TaskState.SALES_REVIEW)

    def test_verdict_is_recorded(self) -> None:
        self._reply("Sales", {"verdict": "yellow", "text": "risky"})
        self.assertEqual(self.bus.get_task_verdict(self.task.id), "yellow")

    def test_first_verdict_wins(self) -> None:
        self._reply("Sales", {"verdict": "green", "text": "first"})
        self._reply("Sales", {"verdict": "red", "text": "second"})
        self.assertEqual(self.bus.get_task_verdict(self.task.id), "green")

    def test_bus_without_store_does_not_touch_tasks(self) -> None:
        bus = MessageBus(Path(self.tmp.name) / "messages2.jsonl")
        try:
            bus._record_barrier_reply(Message.new(
                from_role="Sales", to_role="CEO", kind=MessageKind.RESPONSE,
                body={"verdict": "green", "text": "go"}, task_id=self.task.id))
            self.assertEqual(self.store.get(self.task.id).state, TaskState.SUBMITTED)
        finally:
            bus.close()


class TestInFlightDetection(unittest.TestCase):
    """The wakeup watchdog must not re-nudge a task that is running."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.bus = MessageBus(Path(self.tmp.name) / "messages.jsonl")

    def tearDown(self) -> None:
        self.bus.close()
        self.tmp.cleanup()

    def test_fresh_task_is_not_in_flight(self) -> None:
        self.assertFalse(self.bus.is_task_in_flight("t1"))

    def test_open_barrier_means_in_flight(self) -> None:
        self.bus.open_barrier("t1", {"Sales", "CFO"}, timeout_s=180.0)
        self.assertTrue(self.bus.is_task_in_flight("t1"))

    def test_planning_active_means_in_flight(self) -> None:
        self.bus.mark_planning_active("t1")
        self.assertTrue(self.bus.is_task_in_flight("t1"))

    def test_plan_locked_means_in_flight(self) -> None:
        self.bus._plan_locked["t1"] = True
        self.assertTrue(self.bus.is_task_in_flight("t1"))

    def test_recorded_reply_means_in_flight(self) -> None:
        self.bus._task_responders["t1"] = {"Sales": "green"}
        self.assertTrue(self.bus.is_task_in_flight("t1"))

    def test_closed_barrier_is_not_in_flight(self) -> None:
        bid = self.bus.open_barrier("t1", {"Sales"}, timeout_s=180.0)
        self.bus._barriers[bid].completed = True
        self.assertFalse(self.bus.is_task_in_flight("t1"))


class TestToolsDrivePhases(unittest.TestCase):
    """The tool layer must raise the phase events at the right places."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.store = TaskStore(Path(self.tmp.name) / "tasks.json")
        self.task = Task.new("job", spec={}, created_by="test")
        self.store.save(self.task)
        self.bus = MessageBus(Path(self.tmp.name) / "messages.jsonl")
        self.bus.set_task_store(self.store)

    def tearDown(self) -> None:
        self.bus.close()
        self.tmp.cleanup()

    def _ctx(self, role: str):
        from agentkernel.tools import ToolContext
        return ToolContext(
            role=role,
            company_id="c1",
            bus=self.bus,
            tasks=self.store,
            state=type("S", (), {"calls": []})(),
            meter=None,
            current_task_id=self.task.id,
        )

    def _send(self, role: str, to: str, kind: str, body: dict) -> dict:
        from agentkernel.tools import _send_message
        loop = asyncio.new_event_loop()
        try:
            return loop.run_until_complete(
                _send_message.fn({"to": to, "kind": kind, "body": body}, self._ctx(role))
            )
        finally:
            loop.close()

    def test_ceo_fanout_moves_to_quoting(self) -> None:
        out = self._send("CEO", "Sales", "request", {"text": "price this brief"})
        self.assertNotIn("error", out)
        self.assertEqual(self.store.get(self.task.id).state, TaskState.QUOTING)

    def test_ceo_second_advisor_stays_quoting(self) -> None:
        self._send("CEO", "Sales", "request", {"text": "price this brief"})
        self._send("CEO", "CFO", "request", {"text": "price this brief"})
        self.assertEqual(self.store.get(self.task.id).state, TaskState.QUOTING)

    def test_ceo_delegation_to_coo(self) -> None:
        self._send("CEO", "COO", "request", {"text": "plan this"})
        self.assertEqual(self.store.get(self.task.id).state, TaskState.COO_ASSIGNED)

    def test_worker_to_qc_moves_to_qc_review(self) -> None:
        import os
        from unittest import mock

        sub = Subtask.new(parent_id=self.task.id, assigned_to="Copywriter",
                          title="Write copy", spec={}, final=True)
        self.store.save_subtask(sub)
        # The deterministic QC check runs before the LLM QC and
        # auto-fails a missing deliverable. Give it a real file so the
        # message actually reaches QC.
        workspace = Path(self.tmp.name) / "companies" / "c1" / "workspace"
        target = workspace / "jobs" / self.task.id / "f.md"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            "# Landing page copy\n\n"
            "FlowSync turns scattered customer feedback into one clear "
            "roadmap, so every team knows which problems to solve first "
            "and why that order matters more than anything else.\n",
            encoding="utf-8",
        )
        with mock.patch.dict(os.environ, {"AGENT_CORP_DATA": self.tmp.name}):
            self._send("Copywriter", "QC", "request",
                       {"deliverable_path": "jobs/x/f.md", "subtask_id": sub.id})
        self.assertEqual(self.store.get(self.task.id).state, TaskState.QC_REVIEW)


class TestWatchdogGuard(unittest.TestCase):
    """The company image's submitted-wakeup loop must skip in-flight work."""

    def _company_main_source(self) -> str:
        src = Path(__file__).resolve().parents[2] / "company-image" / "app" / "main.py"
        self.assertTrue(src.exists(), f"missing {src}")
        return src.read_text(encoding="utf-8")

    def test_wakeup_loop_consults_the_in_flight_check(self) -> None:
        src = self._company_main_source()
        self.assertIn("_task_is_in_flight(s, t.id)", src)
        self.assertIn("def _task_is_in_flight", src)

    def test_in_flight_check_is_asked_before_the_nudge(self) -> None:
        src = self._company_main_source()
        guard = src.index("_task_is_in_flight(s, t.id)")
        nudge = src.index("submitted-wakeup: nudged CEO")
        self.assertLess(guard, nudge,
                        "the in-flight guard must run before the nudge is published")

    def test_company_image_attaches_the_task_store_to_the_bus(self) -> None:
        src = self._company_main_source()
        self.assertIn("s.bus.set_task_store(s.tasks)", src)


if __name__ == "__main__":
    unittest.main()
