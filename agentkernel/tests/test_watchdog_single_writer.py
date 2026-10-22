"""Regression test: the auto-deliver watchdog reads state from the single writer.

v2.2.40. The watchdog's terminal-state guard read the task state from
the raw JSON snapshot it had just read from disk, while the transition
itself used the TaskStore object -- the authoritative in-memory copy.
Those two can disagree: the store holds the live state, and the disk
snapshot can be stale.

The symptom was large. A task the operator had RETIRED was still
"in_progress" in the snapshot, so the watchdog tried to auto-deliver it
every 15 seconds. Task.transition refused each time, and every refusal
appended a REJECTED history entry and rewrote tasks.json. The live
company had accumulated 958 of them -- 87% of ALL the refused
transitions in the task history -- for jobs that were never going to
ship.

The same class of bug applied to the subtask guards: a subtask the QC
had just passed lives in the store before the disk snapshot catches up,
and a stale "in_qc" makes the watchdog skip a job that is ready to
ship.
"""
import asyncio
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from agentkernel.bus import MessageBus
from agentkernel.task import Subtask, SubtaskState, Task, TaskState
from agentkernel.task_store import TaskStore


class TestTheWatchdogUsesTheSingleWriter(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.cid = "co-test"
        self.base = self.root / "companies" / self.cid
        (self.base / "workspace" / "jobs" / "job-1").mkdir(parents=True,
                                                           exist_ok=True)
        (self.base / "workspace" / "jobs" / "job-1" / "out.md").write_text(
            "# deliverable\n" + "x " * 200, encoding="utf-8")
        self._old_data = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)
        self.bus = MessageBus(self.root / "messages.jsonl")
        self.bus._company_id = self.cid
        self.store = TaskStore(self.base / "tasks.json")
        self.bus.set_task_store(self.store)

    def tearDown(self) -> None:
        self.bus.close()
        if self._old_data is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old_data
        self.tmp.cleanup()

    # ---- fixtures ----

    def _write_disk(self, state: str, sub_state: str) -> None:
        """The on-disk snapshot the watchdog reads."""
        (self.base / "tasks.json").write_text(json.dumps({"tasks": [{
            "id": "job-1", "title": "a job", "spec": {},
            "state": state, "created_at": time.time() - 3600,
            "updated_at": time.time(), "created_by": "OWNER",
            "history": [],
        }]}), encoding="utf-8")
        (self.base / "subtasks.json").write_text(json.dumps({"subtasks": [{
            "id": "sub-1", "parent_id": "job-1", "assigned_to": "Copywriter",
            "title": "the copy", "spec": {}, "state": sub_state,
            "created_at": time.time(), "updated_at": time.time(),
            "final": True, "depends_on": [], "revision_count": 0,
            "last_verdict": "pass", "last_notes": "",
            "deliverable_path": "jobs/job-1/out.md",
        }]}), encoding="utf-8")

    def _put_in_store(self, task_state: TaskState, sub_state: SubtaskState) -> None:
        """The authoritative state the store holds."""
        t = Task(id="job-1", title="a job", spec={}, state=task_state,
                 created_at=time.time() - 3600, updated_at=time.time(),
                 created_by="OWNER")
        self.store.save(t)
        s = Subtask.new("job-1", "Copywriter", "the copy", {}, final=True)
        s.state = sub_state
        s.deliverable_path = "jobs/job-1/out.md"
        self.store._subtasks[s.id] = s
        self.store._save_subtasks()

    def _clobber_disk(self, state: str) -> None:
        """Make the on-disk snapshot stale, the way the old watchdog did.

        The old fallback wrote the WHOLE tick-start snapshot back over
        tasks.json, so a task retired after the snapshot was taken came
        back to life on disk while the store still said "retired". That
        is the state the live company was in.
        """
        data = json.loads((self.base / "tasks.json").read_text(encoding="utf-8"))
        for t in data["tasks"]:
            t["state"] = state
        (self.base / "tasks.json").write_text(json.dumps(data), encoding="utf-8")

    async def _one_tick(self) -> None:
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
                await self.bus._auto_deliver_watchdog()
            except asyncio.CancelledError:
                pass

    def _history(self) -> list:
        data = json.loads((self.base / "tasks.json").read_text(encoding="utf-8"))
        return data["tasks"][0].get("history", [])

    # ---- the tests ----

    def test_a_retired_task_is_not_auto_delivered(self) -> None:
        """The operator retired it; the kernel must not ship it.

        The disk snapshot says "in_progress" (stale) and the store says
        "retired" (the truth). The guard must read the store.
        """
        self._write_disk("in_progress", "passed")
        self._put_in_store(TaskState.RETIRED, SubtaskState.PASSED)
        self._clobber_disk("in_progress")
        asyncio.run(self._one_tick())
        self.assertEqual(self.store.get("job-1").state, TaskState.RETIRED)

    def test_a_retired_task_leaves_no_history_noise(self) -> None:
        """The whole point: no REJECTED entry per tick, forever."""
        self._write_disk("in_progress", "passed")
        self._put_in_store(TaskState.RETIRED, SubtaskState.PASSED)
        self._clobber_disk("in_progress")
        asyncio.run(self._one_tick())
        asyncio.run(self._one_tick())
        rejected = [h for h in self._history() if "REJECTED" in str(h.get("note"))]
        self.assertEqual(rejected, [],
                         "a retired task must not produce a refused transition "
                         "on every watchdog tick")

    def test_a_declined_task_is_not_auto_delivered(self) -> None:
        self._write_disk("in_progress", "passed")
        self._put_in_store(TaskState.DECLINED, SubtaskState.PASSED)
        self._clobber_disk("in_progress")
        asyncio.run(self._one_tick())
        self.assertEqual(self.store.get("job-1").state, TaskState.DECLINED)
        self.assertEqual(
            [h for h in self._history() if "REJECTED" in str(h.get("note"))], [])

    def test_a_stale_snapshot_does_not_hide_a_delivered_task(self) -> None:
        """Same class, other direction: disk says open, the store says done."""
        self._write_disk("in_progress", "passed")
        self._put_in_store(TaskState.DELIVERED, SubtaskState.PASSED)
        self._clobber_disk("in_progress")
        asyncio.run(self._one_tick())
        self.assertEqual(self.store.get("job-1").state, TaskState.DELIVERED)
        self.assertEqual(
            [h for h in self._history() if "REJECTED" in str(h.get("note"))], [])

    def test_a_healthy_job_is_still_auto_delivered(self) -> None:
        """The fix must not stop the watchdog from doing its job."""
        self._write_disk("in_progress", "passed")
        self._put_in_store(TaskState.IN_PROGRESS, SubtaskState.PASSED)
        asyncio.run(self._one_tick())
        self.assertEqual(self.store.get("job-1").state, TaskState.DELIVERED)

    def test_a_stale_in_qc_does_not_block_a_ready_job(self) -> None:
        """The subtask guards must read the store too.

        The QC passed the subtask in memory; the disk snapshot still
        says "in_qc". Reading the disk would skip a job that is ready
        to ship.
        """
        self._write_disk("in_progress", "in_qc")
        self._put_in_store(TaskState.IN_PROGRESS, SubtaskState.PASSED)
        asyncio.run(self._one_tick())
        self.assertEqual(self.store.get("job-1").state, TaskState.DELIVERED)

    def test_the_fallback_write_does_not_clobber_other_tasks(self) -> None:
        """A retired task must not come back to life on disk.

        The old fallback wrote the whole tick-start snapshot back over
        tasks.json. Any state change that landed after the snapshot was
        taken was reverted -- which is exactly how a RETIRED task came
        back as "in_progress" and the watchdog spent an hour trying to
        ship it.
        """
        # Two tasks: one healthy (the watchdog will ship it), one
        # retired by the operator after the snapshot was taken.
        (self.base / "tasks.json").write_text(json.dumps({"tasks": [
            {"id": "job-1", "title": "healthy", "spec": {},
             "state": "in_progress", "created_at": time.time() - 3600,
             "updated_at": time.time(), "created_by": "OWNER", "history": []},
            {"id": "job-2", "title": "retired", "spec": {},
             "state": "in_progress", "created_at": time.time() - 3600,
             "updated_at": time.time(), "created_by": "OWNER", "history": []},
        ]}), encoding="utf-8")
        (self.base / "subtasks.json").write_text(json.dumps({"subtasks": [
            {"id": "sub-1", "parent_id": "job-1", "assigned_to": "Copywriter",
             "title": "the copy", "spec": {}, "state": "passed",
             "created_at": time.time(), "updated_at": time.time(),
             "final": True, "depends_on": [], "revision_count": 0,
             "last_verdict": "pass", "last_notes": "",
             "deliverable_path": "jobs/job-1/out.md"},
        ]}), encoding="utf-8")
        # The operator retires job-2 AFTER the snapshot was taken.
        t2 = Task(id="job-2", title="retired", spec={}, state=TaskState.RETIRED,
                  created_at=time.time() - 3600, updated_at=time.time(),
                  created_by="OWNER")
        self.store.save(t2)

        asyncio.run(self._one_tick())

        data = json.loads((self.base / "tasks.json").read_text(encoding="utf-8"))
        states = {t["id"]: t.get("state") for t in data["tasks"]}
        self.assertEqual(states.get("job-2"), "retired",
                         "the retired task must not be resurrected on disk")


if __name__ == "__main__":
    unittest.main()
