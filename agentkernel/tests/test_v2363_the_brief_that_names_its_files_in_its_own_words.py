"""A BRIEF THAT NAMES ITS FILES IN ITS OWN WORDS OWES THOSE FILES.

v2.2.363. Found LIVE, on the deployed v2.2.362 build, 2026-11-30.

The customer's brief for the stock-dashboard job (5276f8e4) said::

    ... a Python data layer (data/fetcher.py) that pulls quotes from the
    Yahoo Finance API; a FastAPI server (server/main.py) that serves
    them; a browser front end (frontend/index.html) that draws a price
    chart; a static stylesheet (frontend/styles.css); a test suite
    (tests/test_fetcher.py) that checks the fetcher against recorded
    fixtures; and a packaging script (packaging/build.py) that produces
    the release archive.

Six files. The customer named every one of them, in their own words.

THE KERNEL COULD NOT SEE ANY OF THEM. ``brief.declared_files`` reads a
DECLARATION BLOCK -- "Required files: ..." or a "Deliverable contract:"
block -- and this brief has none. So the contract was EMPTY, and an
empty contract makes the delivery gate vacuous: the gate asks "are the
files the customer asked for on disk?", and with no declared files the
answer is "yes, there are none to be missing".

The gate then fell back to its other rule -- "the job has no pieces, so
one file on disk is enough" -- and 0.37 seconds after the Engineer wrote
``index.html``, the watchdog shipped the job:

    auto-delivered by kernel watchdog: deliverable files exist

What shipped was one file, and it was not the job. It was ``index.html``
carrying "VitaChart -- Northwind Labs -- Blood Work Visualizer": a
blood-work visualiser, for a stock dashboard, delivered as "Build a stock
dashboard". The customer was told the job shipped; the job shipped
something else entirely.

THE RULE: a brief that names a file PATH in its own words OWES that
path. The claim is narrow -- a path (not a bare name), with a code
extension (not a domain, an event or a field), and never from a line
carrying a URL -- and the narrow was measured on 401 briefs before it was
written: the 41-brief eval corpus and the 360 jobs of the live
companies. Exactly ONE brief changes, and it gains exactly the six files
the customer named.

These tests fail on the old tree on the ASSERTION and not on an import.
"""

import asyncio
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from agentkernel import brief as kb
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


class TestTheBriefThatNamesItsFilesInItsOwnWords(unittest.TestCase):
    """The contract the customer wrote is the contract the kernel reads."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.cid = "co-prose-files"
        self.base = self.root / "companies" / self.cid
        self.job_dir = self.base / "workspace" / "jobs" / "job-1"
        self.job_dir.mkdir(parents=True, exist_ok=True)

        self._old_data = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)
        self.bus = MessageBus(self.root / "messages.jsonl")
        self.bus._company_id = self.cid
        self.store = TaskStore(self.base / "tasks.json")
        self.bus.set_task_store(self.store)

        self.spec = {"text": STOCK_BRIEF, "quality_bar": 0.9}
        (self.base / "tasks.json").write_text(json.dumps({"tasks": [{
            "id": "job-1", "title": "Build a stock dashboard",
            "spec": self.spec,
            "state": "in_progress", "created_at": time.time() - 3600,
            "updated_at": time.time(), "created_by": "OWNER", "history": [],
        }]}), encoding="utf-8")
        (self.base / "subtasks.json").write_text(
            json.dumps({"subtasks": []}), encoding="utf-8")
        self.store.save(Task(
            id="job-1", title="Build a stock dashboard", spec=self.spec,
            state=TaskState.IN_PROGRESS, created_at=time.time() - 3600,
            updated_at=time.time(), created_by="OWNER"))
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

    def _write(self, relative: str, body: str) -> None:
        path = self.job_dir / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8")

    # -- the reader ------------------------------------------------------

    def test_the_brief_owes_the_six_files_the_customer_named(self):
        """THE FIX: the customer's own words are part of the contract."""
        contract = kb.contract_for(self.spec) or {}
        required = list(contract.get("required_files") or [])
        for name in THE_SIX:
            self.assertIn(
                name, required,
                "the brief names %s in its own words and the contract does "
                "not owe it: the kernel cannot know what the job owes, so "
                "the delivery gate has nothing to check" % name)

    def test_the_reader_is_there(self):
        """The prose reader exists, and it is a reader, not a guess."""
        reader = getattr(kb, "named_paths", None)
        self.assertIsNotNone(
            reader,
            "brief.py has no reader for the files a brief names in its own "
            "words: the contract can only be read out of a declaration "
            "block, so a brief that writes like a person has no contract")
        found = list(reader(STOCK_BRIEF))
        for name in THE_SIX:
            self.assertIn(name, found)

    def test_a_domain_is_not_a_file_the_job_owes(self):
        """A dotted word that is not a code extension is not a file."""
        reader = getattr(kb, "named_paths", None)
        self.assertIsNotNone(reader, "the prose reader is missing")
        for text in (
            "Free shipping at a flat $49, see boltbike.co for the range.",
            "Users load the application directly via browser (neuragreet.com).",
        ):
            self.assertEqual(
                [], list(reader(text)),
                "a DOMAIN was claimed as a file the job owes: a job that "
                "owes a file nobody asked for can never ship")

    def test_an_event_or_a_field_is_not_a_file_the_job_owes(self):
        """Same rule for the dotted words that are not domains."""
        reader = getattr(kb, "named_paths", None)
        self.assertIsNotNone(reader, "the prose reader is missing")
        for text in (
            "the webhook payload for invoice.paid now carries a status",
            "v2 renames two fields: shipment.reference becomes "
            "shipment.tracking_ref",
            "Each email must include a subject line (e.g. a feature roundup).",
        ):
            self.assertEqual(
                [], list(reader(text)),
                "an EVENT NAME, a FIELD NAME or an abbreviation was claimed "
                "as a file the job owes")

    def test_a_source_to_read_is_not_a_file_the_job_owes(self):
        """A file that is ALREADY THERE is not a thing to build."""
        reader = getattr(kb, "named_paths", None)
        self.assertIsNotNone(reader, "the prose reader is missing")
        self.assertEqual(
            [], list(reader(
                "Categorize the transactions in `data/bank_feed.csv` (staged "
                "in the company volume), reconcile against the expected "
                "totals, and write a one-page monthly summary.")),
            "an INPUT was claimed as a file the job owes: the job would owe "
            "a file it was never going to write, and could never ship")

    def test_the_kernels_own_addressing_is_not_the_customers_file(self):
        """The kernel says 'jobs/<id>/<file>'. The customer does not."""
        reader = getattr(kb, "named_paths", None)
        self.assertIsNotNone(reader, "the prose reader is missing")
        self.assertEqual(
            [], list(reader(
                "REQUIRED deliverable files: "
                "jobs/1ae2a1bb-d547-4cb6-a527-d1c72a401955/index.html and "
                "jobs/1ae2a1bb-d547-4cb6-a527-d1c72a401955/app.js (plus a "
                "work report at work/1ae2a1bb/app-build.md).")),
            "the kernel's own addressing was claimed as the customer's "
            "file list: the v2.2.146 rule says prose in a declaration "
            "line is prose")

    def test_the_declaration_block_still_wins_and_the_prose_adds_to_it(self):
        """The union may add; it may never drop (v2.2.317)."""
        spec = {"text": (
            "Deliverable contract:\n"
            "  files: app.js\n"
            "  entry: app.js\n"
            "\n"
            "The server side lives in server/app.js and the stylesheet in "
            "frontend/styles.css."
        )}
        contract = kb.contract_for(spec) or {}
        required = list(contract.get("required_files") or [])
        self.assertIn("app.js", required,
                      "the declaration block's file was DROPPED by the "
                      "prose reader: the union may add, never subtract")
        self.assertIn("server/app.js", required,
                      "the file the customer's sentence names is not owed")
        self.assertIn("frontend/styles.css", required,
                      "the file the customer's sentence names is not owed")

    def test_the_gate_can_see_the_files_that_are_missing(self):
        """The reader the gate uses sees the owed set."""
        from agentkernel import tools as ktools
        missing = ktools.missing_deliverable_files(
            self.cid, "job-1", self.spec)
        self.assertTrue(
            missing,
            "the gate's own reader says nothing is missing: with an empty "
            "contract the gate cannot ask the question")
        self.assertIn("data/fetcher.py", missing)

    # -- the gate --------------------------------------------------------

    def test_one_stray_file_does_not_ship_the_job(self):
        """THE LIVE BUG: a blood-work visualiser shipped as a dashboard."""
        self._write("index.html",
                    "<!DOCTYPE html>\n<title>VitaChart - Blood Work "
                    "Visualizer</title>\n")
        state = self._state_after_one_tick()
        self.assertNotEqual(
            TaskState.DELIVERED, state,
            "the job was DELIVERED on a single stray file: the brief named "
            "six files, one file appeared, and the customer was told the "
            "stock dashboard shipped")

    def test_the_set_the_brief_named_still_ships_the_job(self):
        """The old case must not change: the whole set ships the job."""
        for name in THE_SIX:
            self._write(name, "# %s\n\nthe work\n" % name)
        state = self._state_after_one_tick()
        self.assertEqual(
            TaskState.DELIVERED, state,
            "the job owes six files, all six are on disk at the paths the "
            "customer named, and the job must ship: the reader must not "
            "close the gate on a job that did the work")

    def test_a_brief_that_names_nothing_still_ships_one_file(self):
        """A job with no file contract at all keeps the old behaviour."""
        spec = {"text": "Write the launch note for Northwind Studio."}
        self.store.save(Task(
            id="job-1", title="a job", spec=spec,
            state=TaskState.IN_PROGRESS, created_at=time.time() - 3600,
            updated_at=time.time(), created_by="OWNER"))
        self._write("launch-note.md", "the note\n")
        state = self._state_after_one_tick()
        self.assertEqual(
            TaskState.DELIVERED, state,
            "a job whose brief names no file owes one file, and the file it "
            "owes is on disk: the job must ship")


if __name__ == "__main__":
    unittest.main()
