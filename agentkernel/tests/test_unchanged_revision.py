"""A revision whose file is still the QC's version is not done (v2.2.86).

Live symptom: the Tico Coffee job (``fd52ea79``). The customer asked
for a change; the kernel created the revision piece; the piece was
re-dispatched at 00:39:37 and the Programmer's turn was interrupted by
a deploy. The piece stayed ``running`` and the job sat there with no
version 2.

Why nothing noticed: a revision piece is created with the path of the
file it REPLACES, so the record says "the worker has a file" and every
pure rule says "a worker with a file is working". The file on disk is
the version the QC already ruled on -- the work has NOT been redone.

The record cannot tell the two versions apart: the piece records the
PATH, not what is at it. So this is the one watchdog rule that has to
look at the file -- and the test is the HASH, for the same reason the
QC's verdict is tied to a hash: a verdict is about a piece of content,
and "did the work change?" is a question about content.

These tests fail on the old code.
"""
from __future__ import annotations

import asyncio
import hashlib
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel.bus import MessageBus  # noqa: E402
from agentkernel.task import Subtask, SubtaskState, Task, TaskState  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402


class TestARevisionThatWasNotRedone(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.cid = "c1"
        self._old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)

        company = self.root / "companies" / self.cid
        company.mkdir(parents=True, exist_ok=True)
        self.folder = company / "workspace" / "jobs" / "job-1"
        self.folder.mkdir(parents=True, exist_ok=True)

        self.store = TaskStore(company / "tasks.json")
        self.bus = MessageBus(company / "messages.jsonl")
        self.addCleanup(self.bus.close)
        self.bus._company_id = self.cid
        self.bus.set_task_store(self.store)
        self.bus.set_task_lookup(self.store.get)

        self.task = Task.new("job-1", spec={}, created_by="test")
        self.task.state = TaskState.IN_PROGRESS
        self.store.save(self.task)

        # The delivered version, and the QC's verdict on it.
        self.index = self.folder / "index.html"
        self.index.write_text("<html><body>v1</body></html>",
                              encoding="utf-8")
        # The fingerprint the kernel itself uses -- the QC's verdict
        # records THIS, and the watchdog compares against it.
        from agentkernel.tools import _content_hash
        self.v1_hash = _content_hash(self.index)
        old = Subtask.new(self.task.id, "Programmer", "the page", {},
                          final=True)
        old.state = SubtaskState.PASSED
        old.deliverable_path = "jobs/job-1/index.html"
        old.qc_content_hash = self.v1_hash
        self.store.save_subtask(old)

        # The revision piece: RUNNING, carrying the path of the file it
        # replaces. The file at that path is still v1.
        self.rev = Subtask.new(
            self.task.id, "Programmer", "the page (customer change)", {},
            final=True)
        self.rev.state = SubtaskState.RUNNING
        self.rev.deliverable_path = "jobs/job-1/index.html"
        self.rev.spec = {"output_path": "jobs/job-1/index.html",
                         "revision_of": old.id}
        self.rev.updated_at = time.time() - 5000
        self.store.save_subtask(self.rev)

    def tearDown(self) -> None:
        if self._old is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old

    def _items(self) -> list:
        import json
        tasks = json.loads(
            (self.root / "companies" / self.cid / "tasks.json")
            .read_text(encoding="utf-8")).get("tasks", [])
        subs = json.loads(
            (self.root / "companies" / self.cid / "subtasks.json")
            .read_text(encoding="utf-8")).get("subtasks", [])
        return self.bus._unchanged_revision_items(
            tasks, subs, time.time(), 420.0)

    def test_an_unchanged_revision_is_a_stall(self):
        """THE DEFECT: nothing noticed the work was not redone."""
        items = self._items()
        self.assertTrue(
            items,
            "the revision is running with the QC's version still at its "
            "path: the work has not been redone, and nobody noticed")
        self.assertEqual("the revision was not redone", items[0]["reason"])
        self.assertTrue(items[0].get("redispatch_with_file"),
                        "the recovery must ask for the REWRITE, not the "
                        "hand-over of the file that is already there")

    def test_a_rewritten_revision_is_not_a_stall(self):
        """The old case must keep working: a redone revision is fine."""
        self.index.write_text("<html><body>v2</body></html>",
                              encoding="utf-8")
        self.assertEqual(
            [], self._items(),
            "a revision the worker has already redone was treated as "
            "stalled")

    def test_a_fresh_revision_is_not_a_stall(self):
        """A worker that is mid-turn is not a stall."""
        self.rev.updated_at = time.time()
        self.store.save_subtask(self.rev)
        self.assertEqual(
            [], self._items(),
            "a revision that has only just started was treated as stalled")

    def test_the_worker_is_told_to_redo_the_work(self):
        """The message must say the file is the one the QC ruled on."""
        inbox = self.bus.subscribe("Programmer")
        loop = asyncio.new_event_loop()
        try:
            loop.run_until_complete(self.bus._publish_stall_recovery(
                self.task.id, "Programmer", "the revision was not redone",
                redispatch=True, with_file=True))
        finally:
            loop.close()
        msgs = []
        while True:
            try:
                msgs.append(inbox.get_nowait())
            except Exception:  # noqa: BLE001
                break
        self.assertTrue(msgs, "the worker was never asked again")
        body = msgs[-1].body or {}
        self.assertTrue(body.get("needs_rewrite"),
                        "the worker was not told the work must be redone")
        note = str(body.get("note") or "")
        self.assertIn("Redo the work", note,
                      "the note does not say the file at that path is the "
                      "version the QC ruled on: %r" % note)


class TestOneFingerprintOnePlace(unittest.TestCase):
    """v2.2.87: the verdict's hash and the watchdog's hash must AGREE.

    The QC's verdict records the hash of the content it judged, and the
    watchdog compares that hash with the file on disk to answer "did the
    work change?". The two sides used DIFFERENT algorithms: the verdict
    stored ``sha256(...)[:32]`` and the watchdog computed the full
    64-character sha256.

    They could never be equal. So every "has this file changed?"
    question answered wrongly: the rule that recognises "this revision
    was never redone" never fired once, and the note that tells the
    worker to REDO the work was never sent.

    Live proof: the Tico Coffee job (fd52ea79) -- the verdict's hash was
    32 characters, the file's was 64, and the watchdog saw a changed
    file where there was an unchanged one.
    """

    def test_the_two_hashes_are_the_same_value(self):
        """The two sides of the comparison must produce one value."""
        from agentkernel.bus import MessageBus
        from agentkernel.task_store import TaskStore

        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        os.environ["AGENT_CORP_DATA"] = str(root)
        company = root / "companies" / "c1"
        company.mkdir(parents=True, exist_ok=True)
        folder = company / "workspace" / "jobs" / "job-1"
        folder.mkdir(parents=True, exist_ok=True)
        page = folder / "index.html"
        page.write_text("<html><body>v1</body></html>", encoding="utf-8")

        store = TaskStore(company / "tasks.json")
        bus = MessageBus(company / "messages.jsonl")
        self.addCleanup(bus.close)
        bus._company_id = "c1"
        bus.set_task_store(store)
        bus.set_task_lookup(store.get)

        task = Task.new("job-1", spec={}, created_by="test")
        task.state = TaskState.IN_PROGRESS
        store.save(task)
        sub = Subtask.new(task.id, "Programmer", "the page", {}, final=True)
        sub.state = SubtaskState.PASSED
        sub.deliverable_path = "jobs/job-1/index.html"
        store.save_subtask(sub)

        # What the QC's verdict records.
        from agentkernel.tools import _content_hash
        verdict_hash = _content_hash(page)

        # What the watchdog computes for the same file.
        watchdog_hash = bus._file_hash(task.id, "jobs/job-1/index.html")

        self.assertTrue(verdict_hash, "the verdict hash is empty")
        self.assertEqual(
            verdict_hash, watchdog_hash,
            "the verdict and the watchdog fingerprint the same file "
            "differently, so every 'has this changed?' question is "
            "answered wrongly")

    def test_an_unchanged_revision_is_recognised_after_a_verdict(self):
        """The whole chain: a QC verdict, then a revision that never
        redid the work, must be recognised."""
        import json

        from agentkernel.bus import MessageBus
        from agentkernel.task_store import TaskStore

        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        os.environ["AGENT_CORP_DATA"] = str(root)
        company = root / "companies" / "c1"
        company.mkdir(parents=True, exist_ok=True)
        folder = company / "workspace" / "jobs" / "job-1"
        folder.mkdir(parents=True, exist_ok=True)
        page = folder / "index.html"
        page.write_text("<html><body>v1</body></html>", encoding="utf-8")

        store = TaskStore(company / "tasks.json")
        bus = MessageBus(company / "messages.jsonl")
        self.addCleanup(bus.close)
        bus._company_id = "c1"
        bus.set_task_store(store)
        bus.set_task_lookup(store.get)

        task = Task.new("job-1", spec={}, created_by="test")
        task.state = TaskState.IN_PROGRESS
        store.save(task)

        # The QC passed v1 and recorded the hash of what it judged.
        from agentkernel.tools import _content_hash
        v1 = Subtask.new(task.id, "Programmer", "the page", {}, final=True)
        v1.state = SubtaskState.PASSED
        v1.deliverable_path = "jobs/job-1/index.html"
        v1.qc_content_hash = _content_hash(page)
        store.save_subtask(v1)

        # The revision piece is running and has not redone the work.
        rev = Subtask.new(task.id, "Programmer", "the page (change)", {},
                          final=True)
        rev.state = SubtaskState.RUNNING
        rev.deliverable_path = "jobs/job-1/index.html"
        rev.spec = {"output_path": "jobs/job-1/index.html",
                    "revision_of": v1.id}
        rev.updated_at = time.time() - 5000
        store.save_subtask(rev)

        tasks = json.loads((company / "tasks.json")
                           .read_text(encoding="utf-8")).get("tasks", [])
        subs = json.loads((company / "subtasks.json")
                          .read_text(encoding="utf-8")).get("subtasks", [])
        items = bus._unchanged_revision_items(tasks, subs, time.time(),
                                              420.0)
        self.assertTrue(
            items,
            "the QC passed this file and the revision has not redone it: "
            "the watchdog must see that the work was not redone")


if __name__ == "__main__":
    unittest.main()
