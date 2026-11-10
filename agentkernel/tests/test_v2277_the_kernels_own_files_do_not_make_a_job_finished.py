"""THE KERNEL'S OWN FILES DO NOT MAKE A JOB FINISHED.

v2.2.277. Found LIVE, by the FINAL measurement's own first brief, on the
build that ships.

The measurement opened the customer's own brief -- the Neuragreet system
specification -- and the job was DELIVERED at 385 seconds with an EMPTY
package: zero files, and the pieces that were about to write the
deliverable were dropped as events for a "terminal" task.

The log said why:

    auto-deliver: task 7be25224 -- no subtasks but 1 workspace file(s) found
    auto-deliver: task 7be25224 has all 1 deliverable file(s) on disk and
    is 385s old; CEO hasn't called update_task(delivered). Auto-delivering

One file. And it was ``conversation.jsonl`` -- the kernel's own
transcript of its own agents (v2.2.275), which lives in the job folder
next to the deliverable. The plan had not landed yet (the COO submitted
it EIGHT SECONDS later), so the job had no pieces, and the watchdog's
fallback counted the folder.

The package already knows which names are the kernel's own
(``package.EXCLUDED_NAMES``, v2.2.175 -- the same list that keeps the
transcript out of the customer's archive). The watchdog was the second
reader, and the two disagreed.

These tests fail on the old tree, on the ASSERTION and not on an
import: the old watchdog counted every file in the job folder.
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
from agentkernel.task import Task, TaskState
from agentkernel.task_store import TaskStore


class TestTheKernelsOwnFilesDoNotMakeAJobFinished(unittest.TestCase):
    """A job with no pieces ships on the CUSTOMER's files, not on the
    kernel's bookkeeping."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.cid = "co-own-files"
        self.base = self.root / "companies" / self.cid
        self.job_dir = self.base / "workspace" / "jobs" / "job-1"
        self.job_dir.mkdir(parents=True, exist_ok=True)

        self._old_data = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)
        self.bus = MessageBus(self.root / "messages.jsonl")
        self.bus._company_id = self.cid
        self.store = TaskStore(self.base / "tasks.json")
        self.bus.set_task_store(self.store)

        # A job, an hour old, with NO pieces: the plan has not landed yet.
        (self.base / "tasks.json").write_text(json.dumps({"tasks": [{
            "id": "job-1", "title": "a job", "spec": {},
            "state": "in_progress", "created_at": time.time() - 3600,
            "updated_at": time.time(), "created_by": "OWNER", "history": [],
        }]}), encoding="utf-8")
        (self.base / "subtasks.json").write_text(
            json.dumps({"subtasks": []}), encoding="utf-8")
        self.store.save(Task(
            id="job-1", title="a job", spec={}, state=TaskState.IN_PROGRESS,
            created_at=time.time() - 3600, updated_at=time.time(),
            created_by="OWNER"))
        self.store._save_subtasks()

    def tearDown(self) -> None:
        self.bus.close()
        if self._old_data is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old_data
        self.tmp.cleanup()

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

    def _state_after_one_tick(self):
        asyncio.run(self._one_tick())
        task = self.store.get("job-1")
        return task.state if task is not None else None

    # -- the checks ------------------------------------------------------

    def test_the_kernels_own_transcript_does_not_finish_the_job(self):
        """THE FIX: the conversation is the kernel's file, not the work."""
        (self.job_dir / "conversation.jsonl").write_text(
            '{"id": "m1", "body": {"text": "the agents talking"}}\n',
            encoding="utf-8")
        state = self._state_after_one_tick()
        self.assertNotEqual(
            TaskState.DELIVERED, state,
            "the job was DELIVERED because the kernel's own transcript was "
            "in the job folder: it shipped nothing, and the pieces that "
            "were about to write the deliverable were dropped as events "
            "for a terminal task")

    def test_the_kernels_own_manifest_does_not_finish_the_job(self):
        """The same rule for every one of the kernel's own names."""
        (self.job_dir / "MANIFEST.txt").write_text("files: 0\n",
                                                    encoding="utf-8")
        (self.job_dir / "manifest.json").write_text('{"files": []}\n',
                                                     encoding="utf-8")
        state = self._state_after_one_tick()
        self.assertNotEqual(
            TaskState.DELIVERED, state,
            "the job was DELIVERED because the kernel's own manifest was "
            "in the job folder: it shipped nothing")

    def test_the_customers_own_file_still_finishes_the_job(self):
        """The old case must not change: the job's own output ships it."""
        (self.job_dir / "deliverable.md").write_text("the work\n",
                                                      encoding="utf-8")
        state = self._state_after_one_tick()
        self.assertEqual(
            TaskState.DELIVERED, state,
            "a job with no pieces whose own output file is on disk must "
            "still ship -- that is the case the fallback exists for")

    def test_the_customers_file_alongside_the_transcript_still_ships(self):
        """The kernel's file does not stop the customer's file counting."""
        (self.job_dir / "deliverable.md").write_text("the work\n",
                                                      encoding="utf-8")
        (self.job_dir / "conversation.jsonl").write_text(
            '{"id": "m1"}\n', encoding="utf-8")
        state = self._state_after_one_tick()
        self.assertEqual(
            TaskState.DELIVERED, state,
            "the customer's file is on disk and the job must ship: the "
            "kernel's own file does not stop that")


if __name__ == "__main__":
    unittest.main()
