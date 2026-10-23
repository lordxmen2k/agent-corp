"""A re-asked revision gets a FRESH assignment (v2.2.106).

Live symptom: the Tico Coffee job (``fd52ea79``). The revision piece
``0c62cfaa`` was created before v2.2.105, so its assignment said:

    1. WRITE TO THIS ONE PATH -- the SAME path the current version is on:
       jobs/fd52ea79-.../index.html
       ...
       The deliverable is a SET of files. Write EVERY one of them

while the customer had asked for a change in ``styles.css``. The stall
watchdog re-asked the piece with that SAME stored spec, so the worker
was told the wrong thing again on every re-ask: the job could neither
ship nor fail.

The assignment a revision worker reads is DERIVED -- the customer's
words, the declared file set, the base version, rendered into one
piece of text. The CONTRACT does not change; the RENDERING does. So a
re-dispatch must re-render it.

These tests fail on the old code.
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel.changes import _named_target_file  # noqa: E402
from agentkernel.task import Subtask, SubtaskState, Task, TaskState  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402

try:
    from agentkernel.changes import refresh_revision_spec
except ImportError:  # pragma: no cover - the old code has no such function
    refresh_revision_spec = None  # type: ignore[assignment]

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


class _Store:
    """The ONE thing the refresher asks the store for."""

    def __init__(self, subtask: Subtask | None) -> None:
        self._subtask = subtask

    def get_subtask(self, _sub_id: str = "") -> Subtask | None:
        return self._subtask


class TestAFreshAssignmentOnAReAsk(unittest.TestCase):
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

        self.task = Task.new("job", spec={}, created_by="test")
        self.task.state = TaskState.DELIVERED
        self.store.save(self.task)
        self.tid = self.task.id

        # The piece that produced the delivered version.
        self.base = Subtask.new(self.tid, "Programmer", "the page", {},
                                final=True)
        self.base.state = SubtaskState.PASSED
        self.base.spec = {
            "output_path": f"jobs/{self.tid}/index.html",
            "brief": ("Build a landing page for Tico Coffee Roasters. "
                      "Write index.html, styles.css and app.js."),
            "deliverable_spec": dict(CONTRACT),
        }
        self.store.save_subtask(self.base)

        # The revision piece, created UNDER THE OLD RULES: its brief is
        # the stale one, pointing at the entry file.
        self.rev = Subtask.new(self.tid, "Programmer", "the page (change)", {},
                               final=True)
        self.rev.state = SubtaskState.RUNNING
        self.rev.spec = {
            "output_path": f"jobs/{self.tid}/index.html",
            "revision_of": self.base.id,
            "change_request": "cr-1",
            "qc_feedback": CHANGE,
            "base_version": 1,
            "deliverable_spec": dict(CONTRACT),
            "brief": (
                "1. WRITE TO THIS ONE PATH -- the SAME path the current "
                "version is on:\n\n"
                f"   jobs/{self.tid}/index.html\n\n"
                "   The deliverable is a SET of files. Write EVERY one of "
                "them, each at its own path, into that same folder:\n"
                "     - jobs/%s/index.html\n"
                "     - jobs/%s/styles.css\n"
                "     - jobs/%s/app.js\n"
                % (self.tid, self.tid, self.tid)
            ),
        }
        self.store.save_subtask(self.rev)

    def tearDown(self) -> None:
        if self._old is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old

    def _fresh(self) -> dict:
        self.assertIsNotNone(
            refresh_revision_spec,
            "the kernel cannot re-render a revision's assignment: a "
            "revision keeps the wording it was created with for ever")
        return refresh_revision_spec(
            self.rev.spec, company_id=self.cid, task_id=self.tid,
            store=self.store)

    def test_the_assignment_is_re_rendered(self):
        """THE DEFECT: the stale brief was republished unchanged."""
        fresh = self._fresh()
        brief = str(fresh.get("brief") or "")
        self.assertNotEqual(
            self.rev.spec["brief"], brief,
            "the stale assignment was republished unchanged: the re-ask "
            "told the worker the wrong thing again")
        self.assertNotIn("Write EVERY one of them", brief)

    def test_the_fresh_assignment_points_at_the_named_file(self):
        fresh = self._fresh()
        brief = str(fresh.get("brief") or "")
        self.assertIn("styles.css", brief)
        self.assertIn("THE FILE TO WRITE", brief)
        self.assertNotIn("jobs/%s/index.html\n" % self.tid,
                         brief.split("THE CURRENT CONTENT")[0])

    def test_the_contract_is_not_re_derived_away(self):
        """A re-render must not drop the file set the QC checks."""
        fresh = self._fresh()
        self.assertEqual(
            list(fresh["deliverable_spec"]["required_files"]),
            ["index.html", "styles.css", "app.js"])
        self.assertEqual(fresh["deliverable_spec"]["entry"], "index.html")

    def test_the_customers_words_are_untouched(self):
        """The contract is the customer's words: they never change."""
        fresh = self._fresh()
        self.assertEqual(fresh["qc_feedback"], CHANGE)
        self.assertEqual(fresh["revision_of"], self.base.id)
        self.assertEqual(fresh["change_request"], "cr-1")
        self.assertEqual(fresh["base_version"], 1)

    def test_a_piece_that_is_not_a_revision_is_untouched(self):
        """The rule is about revisions. Nothing else is re-rendered."""
        self.assertIsNotNone(
            refresh_revision_spec,
            "the kernel cannot re-render a revision's assignment")
        spec = {"output_path": f"jobs/{self.tid}/index.html",
                "brief": "Build the page."}
        self.assertEqual(
            refresh_revision_spec(spec, company_id=self.cid,
                                  task_id=self.tid, store=self.store),
            spec)

    def test_the_target_is_recorded(self):
        """The fresh assignment records WHICH file the change is about."""
        fresh = self._fresh()
        self.assertEqual(fresh.get("target_file"), "styles.css")
        self.assertEqual(
            _named_target_file(CHANGE, CONTRACT["required_files"]),
            "styles.css")


if __name__ == "__main__":
    unittest.main()
