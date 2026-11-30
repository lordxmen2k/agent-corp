"""v2.2.364 -- the gate says WHAT THE JOB OWES.

The v2.2.363 gate is right and it is quiet. When it skips a job it
says:

    auto-deliver: task ba9706e8 (Build a stock dashboard) — no subtasks
    and no workspace files; skipping

That line is TRUE and useless. A job that owes six files and has none
of them looks EXACTLY like a job that owes nothing -- and the
operator's next question is always the same: "what does it owe?".

Measured on the deployed v2.2.363 build, 2026-11-30, the live job
ba9706e8 was skipped every 15 seconds with that line and nothing else.
The gate knew: the contract names six files and five of them are
missing. It did not say so.

THE RULE: the gate that refuses to ship names the files it is waiting
for. A refusal that does not say what it wants is a refusal the
operator cannot act on.

These tests fail on the old tree on the ASSERTION and not on an import.
"""

import asyncio
import json
import logging
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from agentkernel.bus import MessageBus
from agentkernel.task import Task, TaskState
from agentkernel.task_store import TaskStore

#: The customer's brief, verbatim from the live job 5276f8e4.
STOCK_BRIEF = (
    "Build a stock dashboard web app. It must have: a Python data layer "
    "(data/fetcher.py) that pulls quotes from the Yahoo Finance API; a "
    "FastAPI server (server/main.py) that serves them; a browser front end "
    "(frontend/index.html) that draws a price chart; a static stylesheet "
    "(frontend/styles.css); a test suite (tests/test_fetcher.py) that checks "
    "the fetcher against recorded fixtures; and a packaging script "
    "(packaging/build.py) that produces the release archive."
)

THE_SIX = [
    "data/fetcher.py",
    "server/main.py",
    "frontend/index.html",
    "frontend/styles.css",
    "tests/test_fetcher.py",
    "packaging/build.py",
]


class TestTheGateSaysWhatTheJobOwes(unittest.TestCase):
    """A refusal that does not say what it wants is not actionable."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.cid = "co-owes"
        self.base = self.root / "companies" / self.cid
        self.job_dir = self.base / "workspace" / "jobs" / "job-1"
        self.job_dir.mkdir(parents=True, exist_ok=True)

        self._old_data = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)
        self.bus = MessageBus(self.root / "messages.jsonl")
        self.bus._company_id = self.cid
        self.store = TaskStore(self.base / "tasks.json")
        self.bus.set_task_store(self.store)
        (self.base / "subtasks.json").write_text(
            json.dumps({"subtasks": []}), encoding="utf-8")

    def tearDown(self) -> None:
        self.bus.close()
        if self._old_data is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old_data
        self.tmp.cleanup()

    def _job(self, spec):
        (self.base / "tasks.json").write_text(json.dumps({"tasks": [{
            "id": "job-1", "title": "Build a stock dashboard", "spec": spec,
            "state": "in_progress", "created_at": time.time() - 3600,
            "updated_at": time.time(), "created_by": "OWNER", "history": [],
        }]}), encoding="utf-8")
        self.store.save(Task(
            id="job-1", title="Build a stock dashboard", spec=spec,
            state=TaskState.IN_PROGRESS, created_at=time.time() - 3600,
            updated_at=time.time(), created_by="OWNER"))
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

    def _tick_and_read_the_log(self, spec):
        """One tick, and everything the kernel said while it ran."""
        self._job(spec)
        logger = logging.getLogger("agentkernel")
        with self.assertLogs(logger, level="INFO") as captured:
            asyncio.run(self._one_tick())
        task = self.store.get("job-1")
        state = task.state if task is not None else None
        return state, "\n".join(captured.output)

    # -- the checks ------------------------------------------------------

    def test_the_gate_names_the_files_the_job_owes(self):
        """THE FIX: the refusal says what it is waiting for."""
        state, said = self._tick_and_read_the_log(
            {"text": STOCK_BRIEF, "quality_bar": 0.9})
        self.assertNotEqual(
            TaskState.DELIVERED, state,
            "the job was DELIVERED with none of its six files")
        for name in THE_SIX:
            self.assertIn(
                name, said,
                "the gate refused to ship the job but did not say that it "
                "owes %s: the operator cannot act on a refusal that does "
                "not name what it wants" % name)

    def test_the_gate_says_how_many_are_missing(self):
        """The count is in the sentence: "owes 6 and 6 are missing"."""
        state, said = self._tick_and_read_the_log(
            {"text": STOCK_BRIEF, "quality_bar": 0.9})
        self.assertIn("owes 6 file(s)", said,
                      "the gate did not say how many files the job owes: %s"
                      % said[-300:])

    def test_a_job_that_owes_nothing_keeps_the_old_line(self):
        """A brief with no file contract says what it always said."""
        state, said = self._tick_and_read_the_log(
            {"text": "Write the launch note for Northwind Studio."})
        self.assertIn("no subtasks and no workspace files", said,
                      "the old message for a job that owes no file changed: %s"
                      % said[-300:])


if __name__ == "__main__":
    unittest.main()
