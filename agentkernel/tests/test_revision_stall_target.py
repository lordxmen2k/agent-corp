"""A customer change is judged on the file the customer ASKED ABOUT
(v2.2.105).

Live symptom: the Tico Coffee job (``fd52ea79``). The customer asked
for a change in ``styles.css``:

    In styles.css the .hero-media rule has no width rule ... Add the
    single declaration 'width: 100%' to that one rule and change nothing
    else.

The revision worker rewrote ``index.html`` four times and never touched
``styles.css``. The stall watchdog looked at the piece's
``deliverable_path`` -- the ENTRY file, because that is the file the
piece produces -- saw that it had changed, and said "it is working".
So the piece was never re-asked, the job sat in ``in_progress`` for
hours, and the customer could not ask for anything else: the Changes
panel refuses a change while the job is running.

A revision that changed the WRONG file is exactly as unfinished as a
revision that changed nothing. The watchdog has to look at the file the
change was asked about, against the base version the customer had.

These tests fail on the old code.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import time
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


class TestACustomerChangeOnTheWrongFile(unittest.TestCase):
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

        # The job folder is named after the TASK ID -- that is how the
        # kernel reads it (paths.job_dir).
        self.tid = self.task.id
        self.folder = job_folder(self.cid, self.tid)
        self.folder.mkdir(parents=True, exist_ok=True)

        # The delivered version 1, and the snapshot the customer had.
        self.index = self.folder / "index.html"
        self.css = self.folder / "styles.css"
        self.index.write_text("<html><body>v1</body></html>",
                               encoding="utf-8")
        self.css.write_text(".hero-cta { margin: 0; }", encoding="utf-8")
        snap = version_dir(self.cid, self.tid, 1)
        snap.mkdir(parents=True, exist_ok=True)
        (snap / "index.html").write_text("<html><body>v1</body></html>",
                                          encoding="utf-8")
        (snap / "styles.css").write_text(".hero-cta { margin: 0; }",
                                          encoding="utf-8")

        old = Subtask.new(self.task.id, "Programmer", "the page", {},
                          final=True)
        old.state = SubtaskState.PASSED
        old.deliverable_path = f"jobs/{self.tid}/index.html"
        self.store.save_subtask(old)

        # The revision piece: RUNNING, with the path of the ENTRY file.
        self.rev = Subtask.new(
            self.task.id, "Programmer", "the page (customer change)", {},
            final=True)
        self.rev.state = SubtaskState.RUNNING
        self.rev.deliverable_path = f"jobs/{self.tid}/index.html"
        self.rev.spec = {
            "output_path": f"jobs/{self.tid}/index.html",
            "revision_of": old.id,
            "change_request": "cr-1",
            "qc_feedback": CHANGE,
            "base_version": 1,
            "deliverable_spec": {
                "required_files": ["index.html", "styles.css", "app.js"],
                "entry": "index.html",
            },
        }
        self.rev.updated_at = time.time() - 5000
        self.store.save_subtask(self.rev)

    def tearDown(self) -> None:
        if self._old is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old

    def _items(self) -> list:
        tasks = json.loads(
            (self.root / "companies" / self.cid / "tasks.json")
            .read_text(encoding="utf-8")).get("tasks", [])
        subs = json.loads(
            (self.root / "companies" / self.cid / "subtasks.json")
            .read_text(encoding="utf-8")).get("subtasks", [])
        return self.bus._unchanged_revision_items(
            tasks, subs, time.time(), 420.0)

    def test_a_change_on_the_wrong_file_is_a_stall(self):
        """THE DEFECT: the worker changed index.html and nothing else."""
        # The worker rewrote the ENTRY file -- the wrong one.
        self.index.write_text("<html><body>rewritten</body></html>",
                              encoding="utf-8")
        items = self._items()
        self.assertTrue(
            items,
            "the file the customer asked about (styles.css) was NOT "
            "changed: the watchdog must see that the change was not made")
        self.assertIn("the file the customer asked about",
                      items[0].get("reason", ""))

    def test_the_file_the_customer_asked_about_is_the_one_that_counts(self):
        """When styles.css IS changed, the work IS done."""
        self.css.write_text(
            ".hero-cta { margin: 0; width: 100%; }", encoding="utf-8")
        self.assertEqual(
            [], self._items(),
            "the change was made to the file the customer named: this is "
            "not a stall")

    def test_an_explicit_target_file_wins(self):
        """A piece that knows its target is judged on that target."""
        self.rev.spec["target_file"] = "styles.css"
        self.store.save_subtask(self.rev)
        self.index.write_text("<html><body>rewritten</body></html>",
                              encoding="utf-8")
        self.assertTrue(self._items())

    def test_a_piece_with_no_base_version_is_not_judged(self):
        """Without the base version there is nothing to compare against."""
        self.rev.spec.pop("base_version", None)
        self.store.save_subtask(self.rev)
        self.index.write_text("<html><body>rewritten</body></html>",
                              encoding="utf-8")
        self.assertEqual([], self._items())


if __name__ == "__main__":
    unittest.main()
