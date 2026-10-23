"""A job must never hang because nobody was told (v2.2.82, v2.2.83).

The Verdem Coffee job (``83f44f0f``) hung for an hour, and the log said
the opposite:

```
00:02:40  stall watchdog: task 83f44f0f has been in in_progress for 2965s
           with nobody acting -- re-asking COO
00:17:40  stall watchdog: task 83f44f0f has been in in_progress for 3865s
           with nobody acting -- re-asking COO
```

**Nobody was re-asked.** The watchdog DETECTED the stall and the
recovery did nothing at all, and the log said it had.

Three compounding defects, all the same shape -- a rule that fires and
then finds nothing to act on, and says nothing about it:

1. **THE RECOVERY REQUIRED A QC VERDICT.** ``_failed_subtasks`` only
   returned a piece whose ``last_verdict == "fail"``. Only the QC
   writes that field. The Verdem piece was failed by the COO
   ("Programmer auto-failed: model time budget exhausted"), so it had
   no verdict -- and the recovery returned silently. v2.2.80 had already
   removed this filter from the DETECTION path; the RECOVERY path kept
   it. One rule, one place.

2. **THE REASON WAS NOT RECORDED.** A piece failed by any route other
   than the QC or the deterministic check left ``last_notes`` empty, so
   even when the recovery found the piece it had nothing to tell the
   COO about WHY it failed. The note the caller gave IS the reason, so
   it is now recorded in ``last_notes`` -- the one place the reason
   lives.

3. **THE REQUEST MISSTATED WHY.** The message said "QC rejected the
   deliverable" even when the QC had never seen it. The COO is the one
   reading it; a request that misstates why sends it looking for a
   verdict that does not exist.

And a third hang pattern, in a different job (the Verdem ghost,
``da93c06c``): a piece BLOCKED on a dependency that had been
SUPERSEDED. The dependency can never pass, the piece waits for ever,
the auto-deliver watchdog skips the job ("has READY/BLOCKED subtask"),
and the stall watchdog had no case -- nothing was running, nothing was
failed, nothing was READY.

These tests fail on the old code.
"""
from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel.stall import stalled_tasks  # noqa: E402


def _task(task_id: str = "t1", state: str = "in_progress",
          changed_at: float = 1000.0) -> dict:
    return {"id": task_id, "state": state, "title": "a job",
            "created_by": "OWNER", "updated_at": changed_at,
            "history": [{"at": changed_at, "from": "submitted",
                         "to": state, "by": "kernel", "note": "planned"}]}


def _sub(sid: str = "s1", state: str = "failed", assigned: str = "Programmer",
         depends_on: list | None = None, verdict: str = "",
         notes: str = "", deliverable_path: str = "") -> dict:
    return {"id": sid, "parent_id": "t1", "state": state,
            "assigned_to": assigned, "final": True,
            "last_verdict": verdict, "last_notes": notes,
            "depends_on": depends_on or [],
            "deliverable_path": deliverable_path,
            "title": "the page", "spec": {},
            "history": [{"at": 1000.0, "from": "running", "to": state,
                         "by": "COO", "note": "it did not work"}]}


class TestAFailedPieceOwesARevisionWhateverFailedIt(unittest.TestCase):
    """THE RECOVERY MUST FIND THE PIECE THE DETECTION FOUND."""

    def test_the_recovery_finds_a_piece_with_no_qc_verdict(self):
        """THE DEFECT: the recovery required ``last_verdict == 'fail'``.

        The detection (v2.2.80) says a failed piece with nobody working
        on it means nobody is doing the job. The recovery must then be
        able to name that piece -- otherwise it does nothing.
        """
        from agentkernel.bus import MessageBus
        from agentkernel.task import Subtask, SubtaskState, Task
        from agentkernel.task_store import TaskStore

        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        store = TaskStore(root / "tasks.json")
        bus = MessageBus(root / "messages.jsonl")
        self.addCleanup(bus.close)
        bus._company_id = "c1"
        bus.set_task_store(store)
        bus._task_lookup_fn = store.get

        task = Task.new("job", spec={"brief": "b"}, created_by="test")
        store.save(task)
        sub = Subtask.new(task.id, "Programmer", "the page", {}, final=True)
        sub.state = SubtaskState.FAILED
        sub.transition(SubtaskState.FAILED, by="COO",
                       note="Programmer auto-failed: model time budget "
                            "exhausted")
        store.save_subtask(sub)

        ids, feedback = bus._failed_subtasks(task.id)
        self.assertIn(
            sub.id, ids,
            "the recovery found no failed piece: the watchdog DETECTED the "
            "stall and the recovery did nothing, while the log said "
            "'re-asking COO'")
        self.assertIn(
            "model time budget exhausted", feedback.get(sub.id, ""),
            "the recovery found the piece but not WHY it failed: the COO "
            "cannot write a revision it cannot see the reason for")

    def test_the_reason_is_read_from_the_history_when_there_are_no_notes(self):
        """The reason must survive even if ``last_notes`` is empty."""
        from agentkernel.bus import MessageBus
        from agentkernel.task import Subtask, SubtaskState, Task
        from agentkernel.task_store import TaskStore

        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        store = TaskStore(root / "tasks.json")
        bus = MessageBus(root / "messages.jsonl")
        self.addCleanup(bus.close)
        bus._company_id = "c1"
        bus.set_task_store(store)
        bus._task_lookup_fn = store.get

        task = Task.new("job", spec={"brief": "b"}, created_by="test")
        store.save(task)
        sub = Subtask.new(task.id, "Programmer", "the page", {}, final=True)
        sub.state = SubtaskState.FAILED
        sub.transition(SubtaskState.FAILED, by="COO",
                       note="the worker never wrote the file")
        store.save_subtask(sub)

        _ids, feedback = bus._failed_subtasks(task.id)
        self.assertIn("never wrote the file", feedback.get(sub.id, ""))

    def test_a_qc_failure_still_finds_the_qc_notes(self):
        """THE OLD CASE MUST KEEP WORKING."""
        from agentkernel.bus import MessageBus
        from agentkernel.task import Subtask, SubtaskState, Task
        from agentkernel.task_store import TaskStore

        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        store = TaskStore(root / "tasks.json")
        bus = MessageBus(root / "messages.jsonl")
        self.addCleanup(bus.close)
        bus._company_id = "c1"
        bus.set_task_store(store)
        bus._task_lookup_fn = store.get

        task = Task.new("job", spec={"brief": "b"}, created_by="test")
        store.save(task)
        sub = Subtask.new(task.id, "Programmer", "the page", {}, final=True)
        sub.state = SubtaskState.FAILED
        sub.last_verdict = "fail"
        sub.last_notes = "the CSS does not match the markup"
        store.save_subtask(sub)

        ids, feedback = bus._failed_subtasks(task.id)
        self.assertIn(sub.id, ids)
        self.assertEqual("the CSS does not match the markup",
                         feedback.get(sub.id, ""))


class TestTheFailureReasonIsRecorded(unittest.TestCase):
    """The reason a piece failed must live in ONE place."""

    def test_failing_a_piece_records_the_reason(self):
        """A piece failed by the COO must keep WHY it failed.

        ``last_notes`` is where the QC's verdict and the deterministic
        check record the reason. A failure by any other route left it
        empty, so the recovery could not tell the COO what to fix.
        """
        from agentkernel.tools import ToolContext, _update_task
        from agentkernel.task import Subtask, SubtaskState, Task
        from agentkernel.task_store import TaskStore
        from agentkernel.bus import MessageBus

        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        store = TaskStore(root / "tasks.json")
        bus = MessageBus(root / "messages.jsonl")
        self.addCleanup(bus.close)
        bus._company_id = "c1"
        bus.set_task_store(store)

        task = Task.new("job", spec={"brief": "b"}, created_by="test")
        store.save(task)
        sub = Subtask.new(task.id, "Programmer", "the page", {}, final=True)
        sub.state = SubtaskState.RUNNING
        store.save_subtask(sub)

        class _Stub:
            def __init__(self) -> None:
                self.calls = []

        ctx = ToolContext(
            role="COO", company_id="c1", bus=bus, tasks=store,
            state=_Stub(), meter=None, current_task_id=task.id,
            current_subtask_id=sub.id, turn_written_paths=set(),
        )
        asyncio.new_event_loop().run_until_complete(_update_task.fn({
            "task_id": sub.id,
            "status": "failed",
            "note": "Programmer auto-failed: model time budget exhausted",
        }, ctx))

        again = store.get_subtask(sub.id)
        self.assertEqual(SubtaskState.FAILED, again.state)
        self.assertIn("model time budget exhausted",
                      str(again.last_notes or ""),
                      "the reason the piece failed was thrown away: the "
                      "recovery found the piece but not why")


class TestABlockedPlanIsAStall(unittest.TestCase):
    """A piece blocked on a dependency that can never pass."""

    def test_a_blocked_piece_with_a_dead_dependency_is_a_stall(self):
        """THE DEFECT: the ghost job had no case at all.

        The Verdem ghost job (da93c06c): the Programmer piece was
        blocked on a Copywriter piece the reconciler had SUPERSEDED.
        Nothing was running, nothing was failed, nothing was READY.
        """
        subs = [
            _sub(sid="s1", state="blocked", depends_on=["s2"]),
            _sub(sid="s2", state="superseded", assigned="Copywriter"),
        ]
        out = stalled_tasks([_task()], subs,
                            now=1000.0 + 4000.0, stall_seconds=420.0)
        self.assertTrue(
            out, "the plan is blocked on a dependency that can never pass: "
                 "the job can neither finish nor fail")
        self.assertEqual("COO", out[0]["role"])
        self.assertEqual("the plan is blocked", out[0]["reason"])

    def test_a_blocked_piece_waiting_on_live_work_is_not_a_stall(self):
        """A piece waiting for a dependency that can still pass is fine."""
        subs = [
            _sub(sid="s1", state="blocked", depends_on=["s2"]),
            _sub(sid="s2", state="running", assigned="Copywriter",
                 deliverable_path="jobs/t1/deck.md"),
        ]
        out = stalled_tasks([_task()], subs,
                            now=1000.0 + 4000.0, stall_seconds=420.0)
        self.assertEqual(
            [], [o for o in out if o.get("reason") == "the plan is blocked"],
            "a piece waiting on live work was treated as a dead plan")

    def test_a_blocked_piece_waiting_on_a_passed_dependency_is_not_a_stall(self):
        """The dependency passed: the piece should have been released.

        (The kernel releases dependents when a piece passes, so this is
        a table inconsistency rather than a stall -- but it is NOT the
        "dead dependency" case, and the rule must not claim it is.)
        """
        subs = [
            _sub(sid="s1", state="blocked", depends_on=["s2"]),
            _sub(sid="s2", state="passed", assigned="Copywriter"),
        ]
        out = stalled_tasks([_task()], subs,
                            now=1000.0 + 4000.0, stall_seconds=420.0)
        self.assertEqual(
            [], [o for o in out if o.get("reason") == "the plan is blocked"])


if __name__ == "__main__":
    unittest.main()
