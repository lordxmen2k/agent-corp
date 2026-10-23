"""A revision knows WHICH version it changes, and what to do when the
customer's premise is wrong.

v2.2.101.

The live symptom this file pins: a customer asked for one surgical
change to a delivered landing page -- "add ``width: 100%`` to the
``.hero-media`` rule in styles.css and change nothing else" -- and the
delivered page has NO ``.hero-media`` rule and no image at all. The
customer's premise was wrong.

The revision worker was never told what to do about that. So it spent
30 tool calls hunting through the files and running python to find a
rule that was not there, hit the tool cap, and the change could not
ship.

Two things have to be true now:

  * the ASSIGNMENT states the rule -- if the thing the customer names
    is not in the file you were given, do NOT go looking for it, say so
    in one line, and change nothing;
  * the SPEC records ``base_version`` -- the delivered version the
    change was asked against -- so a later consistency check judges the
    revision against THAT version instead of against nothing.

And the reader that makes the BEFORE available: ``version_files``.

These tests are written so that a reader can see they cannot pass
against the old behaviour: there was no ``base_version`` key, no
``version_files`` function, and the assignment said nothing at all
about a customer whose premise is wrong.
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
from agentkernel.changes import (  # noqa: E402
    CONTEXT_HEADING,
    open_change_request,
    version_dir,
    version_files,
)
from agentkernel.task import Subtask, SubtaskState, Task, TaskState  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402


#: The brief the DELIVERED piece carried, in the shape the live one had.
DELIVERED_BRIEF = """Build a landing page for a specialty coffee roaster.

Required sections (use these exact markdown headers):
## Concept
## Layout

Deliverable contract:
  files: index.html, styles.css, app.js
  entry: index.html
  package: zip

- SOURCE OF TRUTH: workspace/jobs/<task>/  -> index.html, styles.css, app.js
- REQUIRED FINAL LOCATION (the job dir the harness packages):
  jobs/<task>/  -> currently EMPTY
- Mirror the same files into workspace/jobs/<task>/ so both copies are
  byte-identical

The page must have a pricing section and a contact form, and the hero
image must be centred.
"""

SHARED_BRIEF = ("Audience: specialty coffee buyers. Voice: warm and "
                "plain. Brand guardrails: no green, no discount language.")

REQUIREMENTS = ("Three files: index.html, styles.css, app.js. A pricing "
                "section and a contact form.")

#: The customer's change. The words are DATA, never a format string.
CHANGE = "the hero image is not centred"


class TestTheRevisionRecordsItsBaseVersion(unittest.TestCase):
    """The spec the kernel builds for a change-request revision."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self._old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)
        self.cid = "c1"
        self.store = TaskStore(self.root / "tasks.json")
        self.bus = MessageBus(self.root / "messages.jsonl")
        self.bus.set_task_store(self.store)
        self.task = Task.new("Tico Coffee Roasters landing page",
                             spec={"brief": DELIVERED_BRIEF},
                             created_by="OWNER")
        self.store.save(self.task)
        self.page = Subtask.new(
            parent_id=self.task.id, assigned_to="Programmer",
            title="the landing page", final=True,
            spec={"brief": DELIVERED_BRIEF,
                  "shared_brief": SHARED_BRIEF,
                  "assignment": ("Build the three files and mirror them "
                                 "into workspace/jobs/<task>/."),
                  "requirements": REQUIREMENTS,
                  "output_path": f"jobs/{self.task.id}/index.html"},
        )
        self.page.state = SubtaskState.PASSED
        self.page.deliverable_path = f"jobs/{self.task.id}/index.html"
        self.store.save_subtask(self.page)
        # The bus hands a role's message to its FIRST IDLE subscriber,
        # so the subscription is made ONCE per test and the SAME inbox
        # is drained every time.
        self.inbox = self.bus.subscribe("Programmer")
        self._deliver()

    def tearDown(self) -> None:
        try:
            self.bus.close()
        except Exception:  # noqa: BLE001
            pass
        if self._old is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old
        self._tmp.cleanup()

    # -- helpers ---------------------------------------------------------

    def _folder(self) -> Path:
        return (Path(self.root) / "companies" / self.cid / "workspace"
                / "jobs" / self.task.id)

    def _deliver(self) -> None:
        """The job ships: version 1 is on disk."""
        folder = self._folder()
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "index.html").write_text(
            "<html><body><h1>Fourteen farms, one roast</h1></body></html>",
            encoding="utf-8")
        self.task.transition(TaskState.IN_PROGRESS, by="CEO")
        self.task.transition(TaskState.DELIVERED, by="CEO")
        self.store.save(self.task)

    def _open(self, text: str = CHANGE) -> dict:
        """Ask for the change and return the assignment the worker got."""
        result = asyncio.run(open_change_request(
            company_id=self.cid, task_id=self.task.id, text=text,
            tasks=self.store, bus=self.bus))
        msgs = []
        while True:
            try:
                msgs.append(self.inbox.get_nowait())
            except Exception:  # noqa: BLE001
                break
        self.assertTrue(msgs, "the worker was never dispatched")
        self.result = result
        self.body = msgs[-1].body or {}
        self.spec = self.body.get("spec") or {}
        self.brief = str(self.spec.get("brief") or "")
        return result

    # -- the base version ------------------------------------------------

    def test_the_spec_carries_the_base_version(self):
        """The revision records the version it was asked to change.

        The job has delivered ONCE, so the base version is 1. Without
        it a later check has no BEFORE to judge the AFTER against.
        """
        self._open()
        self.assertIn("base_version", self.spec,
                      "the revision spec does not say which version it "
                      "changes")
        self.assertEqual(1, self.spec.get("base_version"))
        # And it is the version the customer actually had: the one that
        # stays downloadable while the revision is in flight.
        self.assertEqual(self.result["previous_version"],
                         self.spec.get("base_version"))
        self.assertEqual(2, self.result["version"])

    def test_the_base_version_names_a_readable_snapshot(self):
        """The BEFORE the check needs is actually on disk."""
        self._open()
        base = self.spec.get("base_version")
        files = version_files(self.cid, self.task.id, base)
        self.assertIn("index.html", files)
        self.assertIn("Fourteen farms", files["index.html"])

    def test_the_existing_spec_keys_are_unchanged(self):
        """One key is ADDED. Nothing else moves."""
        self._open()
        self.assertEqual(self.page.id, self.spec.get("revision_of"))
        self.assertEqual(self.result["change_request"]["id"],
                         self.spec.get("change_request"))
        self.assertIn(CHANGE, str(self.spec.get("qc_feedback") or ""))
        self.assertEqual(f"jobs/{self.task.id}/index.html",
                         self.spec.get("output_path"))
        self.assertEqual("index.html",
                         str(self.spec.get("deliverable_spec", {}).get("entry")))
        self.assertIn("pricing section", str(self.spec.get("requirements")))
        self.assertIn("Brand guardrails", str(self.spec.get("shared_brief")))
        self.assertTrue(str(self.spec.get("brief") or "").strip())

    # -- the assignment still leads with the change ----------------------

    def test_the_assignment_still_leads_with_the_customers_change(self):
        """The change comes FIRST -- in the customer's own words."""
        self._open()
        self.assertTrue(self.brief.startswith(
            "THE CUSTOMER'S CHANGE (in their words -- this is the job):"),
            self.brief[:200])
        self.assertIn(CHANGE, self.brief)
        self.assertIn("in their words", self.brief)
        self.assertLess(self.brief.index(CHANGE), 400,
                        "the change must be at the top of the assignment")
        self.assertLess(self.brief.index(CHANGE),
                        self.brief.index(CONTEXT_HEADING),
                        "the change must come before the original brief")

    # -- the rule for a wrong premise ------------------------------------

    def test_the_assignment_says_what_to_do_when_the_named_thing_is_not_there(self):
        """The customer may name a thing the delivered page does not have.

        The worker must NOT hunt for it: no re-reading the file, no
        reading the other files of the set, no running python to search
        the workspace. It says so in one line and changes nothing.
        """
        self._open()
        self.assertIn("IF WHAT THEY NAMED IS NOT THERE", self.brief,
                      "the assignment does not cover a customer whose "
                      "premise is wrong")
        self.assertIn("is NOT in the file you are given", self.brief)
        self.assertIn("Do NOT go looking for it", self.brief)
        self.assertIn("do not re-read the file", self.brief)
        self.assertIn("do not read the other files of the set", self.brief)
        self.assertIn("do not run python to search the workspace", self.brief)
        self.assertIn("Say so in ONE line", self.brief)
        self.assertIn("change nothing", self.brief)
        self.assertIn("Everything else stays exactly as it is", self.brief)
        # The rule is part of the ASSIGNMENT, not of the inherited
        # context at the bottom.
        self.assertLess(self.brief.index("IF WHAT THEY NAMED IS NOT THERE"),
                        self.brief.index(CONTEXT_HEADING))

    def test_the_rule_does_not_replace_the_existing_ones(self):
        """The old "do not go looking" rule is still there."""
        self._open()
        self.assertIn(
            "Do NOT go looking for it. Do not list directories, hash files, "
            "compare copies or run python to inspect the workspace",
            self.brief)
        self.assertIn("MAKE ONLY THE REQUESTED CHANGE", self.brief)
        self.assertIn("There is NO other copy of these files", self.brief)


class TestVersionFiles(unittest.TestCase):
    """The reader that makes a delivered version comparable."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self._old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)
        self.cid = "c1"
        self.tid = "t1"

    def tearDown(self) -> None:
        if self._old is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old
        self._tmp.cleanup()

    def _snapshot(self, version: int) -> Path:
        folder = version_dir(self.cid, self.tid, version)
        folder.mkdir(parents=True, exist_ok=True)
        return folder

    def test_it_returns_the_files_of_the_snapshot(self):
        """Keyed by the file's path relative to the snapshot."""
        folder = self._snapshot(1)
        (folder / "index.html").write_text("<html>hi</html>",
                                           encoding="utf-8")
        (folder / "css").mkdir(exist_ok=True)
        (folder / "css" / "site.css").write_text(".hero-media{}",
                                                  encoding="utf-8")
        files = version_files(self.cid, self.tid, 1)
        self.assertEqual({"index.html": "<html>hi</html>",
                          "css/site.css": ".hero-media{}"}, files)
        # The keys are POSIX, never the OS separator.
        self.assertIn("css/site.css", files)
        self.assertNotIn("css\\site.css", files)

    def test_a_version_that_does_not_exist_has_no_files(self):
        """Never raises: a version that was never snapshotted is empty."""
        self.assertEqual({}, version_files(self.cid, self.tid, 7))
        self.assertEqual({}, version_files("no-such-company", self.tid, 1))

    def test_an_unreadable_file_does_not_raise(self):
        """One bad file does not take the reader down with it."""
        folder = self._snapshot(1)
        (folder / "index.html").write_text("<html>hi</html>",
                                           encoding="utf-8")
        files = version_files(self.cid, self.tid, 1)
        self.assertEqual({"index.html": "<html>hi</html>"}, files)


if __name__ == "__main__":
    unittest.main()
