"""For a customer change, the draft is the file the change is ABOUT
(v2.2.110).

Live symptom: the Tico Coffee job (``fd52ea79``). The customer asked
for a change in ``styles.css``. The assignment said:

    1. WRITE TO THIS ONE PATH -- the file the customer's change is
       about ... jobs/<task>/styles.css
    ...
    2. THE CURRENT CONTENT IS ALREADY IN THIS MESSAGE:
       - the delivered text is in this message as `previous_draft`;
       - it is already on disk at the path above.
       Do NOT go looking for it. ... do not run python to inspect the
       workspace: there is nothing to find ...

and ``previous_draft`` held the content of **index.html**. The
stylesheet the worker had to change was NOT in the message, and the
brief told the worker not to go looking for it. So it went looking:
thirty ``run_python`` calls, reading the same stylesheet, and nothing
written.

The kernel promises content in the message, so it has to be the
content of the file the message names.

These tests drive the real dispatch, so they fail on the old code.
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
from agentkernel.task import Subtask, SubtaskState, Task, TaskState  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402
from agentkernel.tools import _dispatch  # noqa: E402

CID = "c1"

INDEX = "<!doctype html>\n<html><body>the delivered page</body></html>"
CSS = ".hero-cta {\n  margin: 0;\n}\n"

CHANGE = ("In styles.css the .hero-cta rule has only a margin. Add the "
          "single declaration 'width: 100%' to that one rule and change "
          "nothing else.")


class _Ctx:
    def __init__(self, company_id, tasks, bus):
        self.company_id = company_id
        self.tasks = tasks
        self.bus = bus


class TestTheDraftIsTheFileTheChangeIsAbout(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self._old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)

        company = self.root / "companies" / CID
        company.mkdir(parents=True, exist_ok=True)
        self.store = TaskStore(company / "tasks.json")
        self.bus = MessageBus(company / "messages.jsonl")
        self.addCleanup(self.bus.close)
        self.bus._company_id = CID
        self.bus.set_task_store(self.store)
        self.bus.set_task_lookup(self.store.get)
        self.inbox = self.bus.subscribe("Programmer")

        self.task = Task.new("job", spec={}, created_by="test")
        self.task.state = TaskState.IN_PROGRESS
        self.store.save(self.task)
        # The job folder is named after the TASK ID -- that is how the
        # kernel reads it.
        self.folder_rel = "jobs/%s" % self.task.id
        folder = self.root / "companies" / CID / "workspace" / self.folder_rel
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "index.html").write_text(INDEX, encoding="utf-8")
        (folder / "styles.css").write_text(CSS, encoding="utf-8")

        # The piece that produced the delivered version: its
        # deliverable_path is the ENTRY file.
        self.base = Subtask.new(self.task.id, "Programmer", "the page", {},
                                final=True)
        self.base.state = SubtaskState.PASSED
        self.base.deliverable_path = "%s/index.html" % self.folder_rel
        self.store.save_subtask(self.base)

    def tearDown(self) -> None:
        if self._old is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old

    def _revision(self, **over) -> Subtask:
        spec = {
            "output_path": "%s/index.html" % self.folder_rel,
            "revision_of": self.base.id,
            "change_request": "cr-1",
            "qc_feedback": CHANGE,
            "base_version": 1,
            "target_file": "styles.css",
            "deliverable_spec": {
                "required_files": ["index.html", "styles.css", "app.js"],
                "entry": "index.html",
            },
        }
        spec.update(over)
        rev = Subtask.new(self.task.id, "Programmer", "the page (change)", {},
                          final=True)
        rev.state = SubtaskState.READY
        rev.deliverable_path = "%s/index.html" % self.folder_rel
        rev.spec = spec
        self.store.save_subtask(rev)
        return rev

    def _dispatch_and_read(self, rev) -> dict:
        ctx = _Ctx(CID, self.store, self.bus)
        asyncio.run(_dispatch(rev, ctx))
        self.assertFalse(self.inbox.empty(), "the worker was not dispatched")
        return dict(self.inbox.get_nowait().body or {})

    def test_the_draft_is_the_file_the_customer_named(self):
        """THE DEFECT: the draft was the ENTRY file."""
        rev = self._revision()
        body = self._dispatch_and_read(rev)
        draft = str(body.get("previous_draft") or "")
        self.assertTrue(draft, "the assignment carried no draft at all")
        self.assertIn(
            ".hero-cta", draft,
            "the draft must be the file the change is ABOUT (styles.css); "
            "the entry file was carried instead")
        self.assertNotIn("<!doctype html>", draft)

    def test_the_draft_path_is_the_target(self):
        rev = self._revision()
        body = self._dispatch_and_read(rev)
        self.assertEqual(body.get("previous_draft_path"),
                         "%s/styles.css" % self.folder_rel)

    def test_a_qc_revision_keeps_the_entry_file_as_its_draft(self):
        """THE OLD CASE: a QC revision is about the file it rejected."""
        rev = self._revision(change_request="", target_file="",
                             qc_feedback="the CSS does not match the markup")
        body = self._dispatch_and_read(rev)
        draft = str(body.get("previous_draft") or "")
        self.assertIn("<!doctype html>", draft)
        self.assertEqual(body.get("previous_draft_path"),
                         "%s/index.html" % self.folder_rel)


if __name__ == "__main__":
    unittest.main()
