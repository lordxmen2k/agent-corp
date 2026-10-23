"""A job that has not been PLANNED cannot be shipped by the watchdog.

v2.2.127. Live proof: the Marigold Press spring cover (task
``aa75cfb3``). The CEO fanned out for a quote and its turn ended before
the plan was submitted. The Sales agent -- asked for a scope verdict,
and holding the company's image capability -- rendered the cover
instead of answering, so the render landed in the job folder.

And then the watchdog shipped it. For a job with NO subtasks it falls
back to "are there files in the job folder?", and the file was there.
No plan, no QC, no reviewer: the customer received a file that nobody
had looked at.

The rule that was already there ("do not ship while QC has not ruled")
only applied to jobs WITH subtasks, so a job that never got a plan
sailed past it.

A file in the job folder is not a deliverable until the job has been
PLANNED -- and the ladder says when the work starts: COO_ASSIGNED,
where the plan is submitted. Before that, what is in the folder is
somebody's work in progress.

These tests fail on the old code: the old watchdog delivered the
quoting job.
"""
from __future__ import annotations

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


class TestTheWatchdogNeedsAPlan(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.cid = "co-test"
        self.base = self.root / "companies" / self.cid
        self.job_dir = self.base / "workspace" / "jobs" / "job-1"
        self.job_dir.mkdir(parents=True, exist_ok=True)
        # The render an advisor dropped in the job folder.
        (self.job_dir / "marigold-hero.png").write_bytes(
            b"\x89PNG\r\n\x1a\n" + b"0" * 4096)
        self._old_data = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)
        self.bus = MessageBus(self.root / "messages.jsonl")
        self.bus._company_id = self.cid
        self.store = TaskStore(self.base / "tasks.json")
        self.bus.set_task_store(self.store)
        self.bus.set_task_lookup(self.store.get)

    def tearDown(self) -> None:
        self.bus.close()
        if self._old_data is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old_data
        self.tmp.cleanup()

    # ---- fixtures ----

    def _write_disk(self, state: str) -> None:
        (self.base / "tasks.json").write_text(json.dumps({"tasks": [{
            "id": "job-1", "title": "a cover", "spec": {},
            "state": state, "created_at": time.time() - 3600,
            "updated_at": time.time(), "created_by": "OWNER",
            "history": [],
        }]}), encoding="utf-8")

    def _no_subtasks(self) -> None:
        (self.base / "subtasks.json").write_text(
            json.dumps({"subtasks": []}), encoding="utf-8")

    def _put_in_store(self, task_state: TaskState) -> None:
        t = Task(id="job-1", title="a cover", spec={}, state=task_state,
                 created_at=time.time() - 3600, updated_at=time.time(),
                 created_by="OWNER")
        self.store.save(t)

    def _one_passed_piece(self) -> None:
        """A piece the QC passed -- the case the watchdog EXISTS for."""
        s = Subtask.new("job-1", "Copywriter", "the copy", {}, final=True)
        s.state = SubtaskState.PASSED
        s.deliverable_path = "jobs/job-1/marigold-hero.png"
        self.store._subtasks[s.id] = s
        self.store._save_subtasks()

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

    def _state(self) -> str:
        task = self.store.get("job-1")
        return task.state.value if task is not None else "gone"

    # ---- the tests ----

    def test_a_quoting_job_with_a_file_in_the_folder_is_not_shipped(self) -> None:
        """The live defect: the plan was never submitted."""
        self._write_disk("quoting")
        self._no_subtasks()
        self._put_in_store(TaskState.QUOTING)
        asyncio.run(self._one_tick())
        self.assertNotEqual("delivered", self._state(),
                            "a job whose plan was never submitted must not "
                            "be shipped: nothing in its folder has been "
                            "reviewed")

    def test_a_submitted_job_is_not_shipped(self) -> None:
        self._write_disk("submitted")
        self._no_subtasks()
        self._put_in_store(TaskState.SUBMITTED)
        asyncio.run(self._one_tick())
        self.assertNotEqual("delivered", self._state())

    def test_a_job_awaiting_the_sales_verdict_is_not_shipped(self) -> None:
        self._write_disk("sales_review")
        self._no_subtasks()
        self._put_in_store(TaskState.SALES_REVIEW)
        asyncio.run(self._one_tick())
        self.assertNotEqual("delivered", self._state())

    def test_a_reviewed_job_is_still_shipped(self) -> None:
        """The fix must not stop the watchdog from doing its job."""
        self._write_disk("in_progress")
        self._put_in_store(TaskState.IN_PROGRESS)
        self._one_passed_piece()
        asyncio.run(self._one_tick())
        self.assertEqual("delivered", self._state())


if __name__ == "__main__":
    unittest.main()
