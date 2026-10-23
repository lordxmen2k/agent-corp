"""A re-asked revision gets a FRESH assignment (v2.2.106) -- through the
BUS's own re-dispatch path.

Live symptom: the Tico Coffee job (``fd52ea79``). The revision piece
``0c62cfaa`` was created before v2.2.105, so its assignment said:

    1. WRITE TO THIS ONE PATH -- the SAME path the current version is on:
       jobs/fd52ea79-.../index.html
       ...
       The deliverable is a SET of files. Write EVERY one of them

while the customer had asked for a change in ``styles.css``. The stall
watchdog re-asked the piece with that SAME stored spec, so the worker
was told the wrong thing again on every re-ask.

These tests call the bus exactly as the watchdog does, so the old code
fails on the BEHAVIOUR -- the stale brief it republished -- and not on a
missing name.
"""
from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel.bus import MessageBus  # noqa: E402
from agentkernel.changes import job_folder, version_dir  # noqa: E402
from agentkernel.task import Subtask, SubtaskState, Task, TaskState  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402

CHANGE = (
    "In styles.css the .hero-media rule has no width rule, so the photo "
    "does not fill its column. Add the single declaration 'width: 100%' "
    "to that one rule and change nothing else: every other rule, every "
    "line of index.html and every line of app.js must stay exactly as "
    "they are."
)

CONTRACT = {
    "required_files": ["index.html", "styles.css", "app.js"],
    "entry": "index.html",
}


class TestTheBusReRendersTheAssignment(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.cid = "c1"
        self._old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)

        company = self.root / "companies" / self.cid
        company.mkdir(parents=True, exist_ok=True)
        self.store = TaskStore(company / "tasks.json")
        self.bus = MessageBus(company / "messages.jsonl")
        self.addCleanup(self.bus.close)
        self.bus._company_id = self.cid
        self.bus.set_task_store(self.store)
        self.bus.set_task_lookup(self.store.get)

        self.task = Task.new("job", spec={}, created_by="test")
        self.task.state = TaskState.IN_PROGRESS
        self.store.save(self.task)
        self.tid = self.task.id

        folder = job_folder(self.cid, self.tid)
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "index.html").write_text("<html>v1</html>", encoding="utf-8")

        # The DELIVERED version 1, as the customer received it.
        snap = version_dir(self.cid, self.tid, 1)
        snap.mkdir(parents=True, exist_ok=True)
        (snap / "index.html").write_text("<html>the delivered page</html>",
                                         encoding="utf-8")
        (snap / "styles.css").write_text(".hero-media { display: block; }",
                                         encoding="utf-8")

        self.base = Subtask.new(self.tid, "Programmer", "the page", {},
                                final=True)
        self.base.state = SubtaskState.PASSED
        self.base.spec = {
            "output_path": f"jobs/{self.tid}/index.html",
            "brief": ("Build a landing page. Write index.html, styles.css "
                      "and app.js."),
            "deliverable_spec": dict(CONTRACT),
        }
        self.store.save_subtask(self.base)

        self.rev = Subtask.new(self.tid, "Programmer", "the page (change)", {},
                               final=True)
        self.rev.state = SubtaskState.RUNNING
        self.rev.deliverable_path = f"jobs/{self.tid}/index.html"
        self.stale_brief = (
            "1. WRITE TO THIS ONE PATH -- the SAME path the current "
            "version is on:\n\n"
            f"   jobs/{self.tid}/index.html\n\n"
            "   The deliverable is a SET of files. Write EVERY one of "
            "them, each at its own path, into that same folder:\n"
            "     - jobs/%s/index.html\n"
            "     - jobs/%s/styles.css\n"
            "     - jobs/%s/app.js\n"
            % (self.tid, self.tid, self.tid)
        )
        self.rev.spec = {
            "output_path": f"jobs/{self.tid}/index.html",
            "revision_of": self.base.id,
            "change_request": "cr-1",
            "qc_feedback": CHANGE,
            "base_version": 1,
            "deliverable_spec": dict(CONTRACT),
            "brief": self.stale_brief,
        }
        self.store.save_subtask(self.rev)

        self.inbox = self.bus.subscribe("Programmer")

    def tearDown(self) -> None:
        if self._old is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old

    def _reask(self) -> dict:
        """Ask the worker to pick the piece up again, as the watchdog does."""
        published = asyncio.run(self.bus._publish_stall_recovery(
            self.tid, "Programmer", reason="the file the customer asked "
                                            "about was not changed",
            redispatch=True, with_file=True))
        self.assertTrue(published, "the re-ask published nothing")
        self.assertFalse(self.inbox.empty(), "the worker was not told")
        msg = self.inbox.get_nowait()
        return dict(msg.body or {})

    def test_the_re_ask_carries_a_fresh_assignment(self):
        """THE DEFECT: the stale brief was republished unchanged."""
        body = self._reask()
        spec = body.get("spec") or {}
        brief = str(spec.get("brief") or "")
        self.assertNotEqual(
            self.stale_brief, brief,
            "the stale assignment was republished unchanged: the worker "
            "was told the wrong thing again")
        self.assertNotIn("Write EVERY one of them", brief)

    def test_the_re_ask_points_at_the_file_the_customer_named(self):
        body = self._reask()
        brief = str((body.get("spec") or {}).get("brief") or "")
        self.assertIn("styles.css", brief)
        self.assertIn("THE FILE TO WRITE", brief)

    def test_the_re_ask_keeps_the_contract(self):
        body = self._reask()
        spec = body.get("spec") or {}
        self.assertEqual(
            list((spec.get("deliverable_spec") or {}).get("required_files")
                 or []),
            ["index.html", "styles.css", "app.js"])
        self.assertEqual(spec.get("qc_feedback"), CHANGE)
        self.assertEqual(spec.get("base_version"), 1)

    def test_the_piece_records_the_fresh_assignment(self):
        """The state file must say what the worker was told."""
        self._reask()
        stored = self.store.get_subtask(self.rev.id)
        brief = str((stored.spec or {}).get("brief") or "")
        self.assertNotEqual(self.stale_brief, brief)
        self.assertIn("styles.css", brief)

    def test_the_re_ask_restores_the_delivered_version(self):
        """THE DEFECT: the folder held a failed attempt's rewrite.

        A revision changes the DELIVERED version, and the assignment
        says the other files "are already on disk -- do NOT rewrite
        them". If a failed attempt left a rewrite in the folder, the
        revision would leave it exactly as it is -- and ship it.
        """
        folder = job_folder(self.cid, self.tid)
        (folder / "index.html").write_text(
            "<html>the broken rewrite</html>", encoding="utf-8")
        self._reask()
        self.assertEqual(
            (folder / "index.html").read_text(encoding="utf-8"),
            "<html>the delivered page</html>",
            "the delivered page must be back before the revision is "
            "worked on")

    def test_the_re_ask_asks_for_the_change_not_for_the_entry_file(self):
        """THE DEFECT: the re-ask asked for the wrong file.

        The piece records the path of the ENTRY file, so the hand-off
        test said "the file at that path is the version the QC
        REJECTED -- redo it". The customer asked about styles.css, so
        the worker was told to redo index.html -- the wrong file, for
        the fourth time on the live job.
        """
        body = self._reask()
        note = str(body.get("note") or "")
        self.assertNotIn(
            "the version the QC REJECTED", note,
            "the re-ask must not talk about the ENTRY file: the customer "
            f"asked about another one. note: {note}")
        self.assertIn("the file the customer asked about", note.lower())


if __name__ == "__main__":
    unittest.main()
