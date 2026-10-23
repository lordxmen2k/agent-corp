"""A revision must not inherit the PREVIOUS change's work list (v2.2.89).

Live symptom: the Tico Coffee job (``fd52ea79``). The customer asked
for ONE change -- "the hero image is not centred". The revision piece
was dispatched with the previous revision's requirements:

    1) EDIT, DO NOT REWRITE. The existing index.html, styles.css and
       app.js already pass every QC requirement except the class-name
       mismatches. ...
    2) Canonical vocabulary to apply everywhere:
       - Content column: .container in BOTH index.html and styles.css
         (rename the CSS .wrap selector to .container).
       - Nav: .site-nav on the nav element ...

Those class-name fixes were the PREVIOUS revision's work -- they were
already DONE, and the delivered version already satisfies them. The
worker read the list as a work list, went looking for mismatches that
no longer existed, read the same stylesheet four times, and ran out of
model budget without writing.

And the inherited RISKS said "QC failed ONLY on class/selector
mismatches" and "do not explore the filesystem beyond the two job
directories" -- so the worker also went looking for a second copy of
the job folder and compared inode numbers.

The information is worth keeping -- the QC needs to know what the
delivered version already satisfies, so a change cannot quietly break
it. But it has to be LABELLED: a list of things to preserve and a list
of things to do look identical until you are told which one you are
reading.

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

from agentkernel.bus import MessageBus  # noqa: E402
from agentkernel.changes import open_change_request  # noqa: E402
from agentkernel.task import Subtask, SubtaskState, Task, TaskState  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402

PREVIOUS_REQUIREMENTS = (
    "1) EDIT, DO NOT REWRITE. The existing index.html, styles.css and "
    "app.js already pass every QC requirement except the class-name "
    "mismatches.\n"
    "2) Canonical vocabulary to apply everywhere:\n"
    "   - Content column: .container in BOTH index.html and styles.css "
    "(rename the CSS .wrap selector to .container).\n"
    "   - Nav: .site-nav on the nav element, .site-nav-list for the "
    "list; delete or rename every .primary-nav rule."
)

PREVIOUS_RISKS = (
    "QC failed ONLY on class/selector mismatches; every other "
    "requirement already passed. Principal risk for this revision is "
    "stalling again. Secondary risks: packaging stale files and "
    "regression on the requirements QC already passed. Do not explore "
    "the filesystem beyond the two job directories."
)


class TestARevisionIsNotThePreviousRevisionsWork(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.cid = "c1"
        self._old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)

        company = self.root / "companies" / self.cid
        company.mkdir(parents=True, exist_ok=True)
        folder = company / "workspace" / "jobs" / "job-1"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "index.html").write_text("<html>v1</html>", encoding="utf-8")

        self.store = TaskStore(company / "tasks.json")
        self.bus = MessageBus(company / "messages.jsonl")
        self.addCleanup(self.bus.close)
        self.bus._company_id = self.cid
        self.bus.set_task_store(self.store)
        self.bus.set_task_lookup(self.store.get)

        self.task = Task.new("job-1", spec={}, created_by="test")
        self.task.state = TaskState.DELIVERED
        self.store.save(self.task)

        delivered = Subtask.new(
            self.task.id, "Programmer", "the page",
            {"output_path": "jobs/job-1/index.html",
             "brief": "Build the landing page.",
             "requirements": PREVIOUS_REQUIREMENTS,
             "risks": PREVIOUS_RISKS,
             "deliverable_spec": {"required_files": ["index.html"],
                                  "entry": "index.html"}},
            final=True)
        delivered.state = SubtaskState.PASSED
        delivered.deliverable_path = "jobs/job-1/index.html"
        self.store.save_subtask(delivered)

    def tearDown(self) -> None:
        if self._old is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old

    def _open(self) -> dict:
        return asyncio.run(open_change_request(
            company_id=self.cid, task_id=self.task.id,
            text="the hero image is not centred. Centre it.",
            tasks=self.store, bus=self.bus))

    def _revision_spec(self) -> dict:
        result = self._open()
        rev_id = result["subtask_id"]
        return self.store.get_subtask(rev_id).spec

    def test_the_requirements_are_labelled_as_already_satisfied(self):
        """THE DEFECT: the worker read a work list as a work list."""
        spec = self._revision_spec()
        requirements = str(spec.get("requirements") or "")
        self.assertIn(
            "ALREADY SATISFIES", requirements,
            "the inherited requirements are not labelled: a list of things "
            "to preserve and a list of things to do look identical until "
            "you are told which one you are reading")
        self.assertIn("PRESERVE IT", requirements)
        self.assertIn("DO NOT RE-DO IT", requirements)
        # the information itself is still there -- the QC needs it.
        self.assertIn(".container", requirements,
                      "the requirements the QC needs were thrown away")

    def test_the_stale_risks_are_not_handed_to_the_worker(self):
        """The inherited risks describe the PREVIOUS revision's failure."""
        spec = self._revision_spec()
        risks = str(spec.get("risks") or "")
        self.assertNotIn(
            "class/selector mismatches", risks,
            "the worker is still told the QC failed on class/selector "
            "mismatches -- so it goes looking for mismatches that do not "
            "exist")
        self.assertNotIn(
            "two job directories", risks,
            "the worker is still told there are two job directories -- so it "
            "goes looking for the second one")
        self.assertIn("ONE job folder", risks)
        # the old risks are still available for the QC.
        self.assertIn("class/selector mismatches",
                      str(spec.get("previous_risks") or ""),
                      "the previous risks were thrown away instead of "
                      "being kept under a labelled key")

    def test_the_brief_says_there_is_one_job_folder(self):
        """The brief is the FIRST thing the worker reads."""
        spec = self._revision_spec()
        brief = str(spec.get("brief") or "")
        self.assertIn("ONE job folder", brief)
        self.assertIn("ignore it", brief)

    def test_the_change_is_still_the_first_thing(self):
        """The framing must not bury the work."""
        spec = self._revision_spec()
        brief = str(spec.get("brief") or "")
        self.assertLess(
            brief.index("not centred"), brief.index("ALREADY SATISFIES")
            if "ALREADY SATISFIES" in brief else len(brief),
            "the customer's change is no longer the first thing")


if __name__ == "__main__":
    unittest.main()
