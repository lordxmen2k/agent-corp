"""A REVISION CARRIES THE PATH OF THE FILE IT IS ABOUT (v2.2.374).

Found LIVE, 2026-11-30, on the operator's own Northwind Labs job
(``48f3ba8f``) -- the job whose package the customer already has.

THE DEFECT
----------

A change request carries the file it is about as a NAME, because the
customer's words name a file by its name. And every reader that needed
the FILE rebuilt the path as ``jobs/<id>/<name>`` -- which is the wrong
path for every file that lives in a SUBFOLDER.

Three readers were wrong at once, and the round-3 job hits all three:
its data layer is ``data/fetcher.py``.

* the dispatch built the draft path as ``jobs/<id>/fetcher.py``, a file
  that does not exist, so the worker was handed NO current content to
  change;
* the QC's "has the change been made?" check looked the BEFORE up by
  name in the version snapshot (which is keyed by the path inside the
  folder) and the AFTER up by name in the job folder. Both came back
  empty -- and a file that is not there reads as "unchanged", so a
  revision that had done the work was judged as work NOT done;
* the revision's own ``output_path`` was the file of whichever PASSED
  piece the fallback picked. The round-3 job's ``data/fetcher.py`` has
  NO passed piece -- the QC never passed it -- so the fallback handed
  over a piece for ``server/main.py``, and the revision was set up to
  write one file and be judged on another. A change that can never
  succeed.

THE RULE
--------

**A revision carries the PATH of the file it is about.** The path is
resolved ONCE, against the DECLARED set -- which carries the paths --
and every reader asks the same reader: ``changes.the_target_path``.

These tests fail on the old tree on the ASSERTION, and the kept
invariants -- a change about a file that HAS a passed piece -- pass on
both trees.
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

#: The customer's brief, verbatim from the live job -- the one whose
#: package the customer has. The files are named in its own words and
#: there is NO structured ``deliverable_spec``: this is the shape the
#: live job has, and the declared set comes from the PROSE reader.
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

#: What each file says. The fetcher's text is what the worker has to be
#: handed when the change is about the fetcher.
THE_FILES = {
    "data/fetcher.py": "def get_quote(symbol):\n    return {'symbol': symbol}\n",
    "server/main.py": "from data.fetcher import get_quote\n\n\ndef main():\n    pass\n",
    "frontend/index.html": "<html><body><h1>Stock</h1></body></html>\n",
    "frontend/styles.css": "body { margin: 0; }\n",
    "tests/test_fetcher.py": "def test_quote():\n    assert True\n",
    "packaging/build.py": "def build():\n    return 'zip'\n",
}

#: The customer's complaint about the fetcher. The words name the file,
#: which is how the kernel knows which file the change is about.
CUSTOMER_TEXT = ("every quote comes back with no price; the data layer "
                 "data/fetcher.py is not returning the price")


class TestTheReader(unittest.TestCase):
    """THE ONE READER OF "WHERE IS THE FILE THE CHANGE IS ABOUT?"."""

    def test_the_reader_exists(self) -> None:
        from agentkernel import changes
        reader = getattr(changes, "the_target_path", None)
        self.assertIsNotNone(
            reader,
            "the kernel needs ONE reader of the PATH of the file a "
            "revision is about: three readers rebuilt it from the name "
            "and all three were wrong for every file in a subfolder")

    def test_the_reader_finds_a_file_in_a_subfolder(self) -> None:
        from agentkernel import changes
        reader = getattr(changes, "the_target_path", None)
        self.assertIsNotNone(reader)
        path = reader(
            {"target_file": "fetcher.py",
             "deliverable_spec": {"required_files": list(THE_SIX)}},
            "job-1")
        self.assertEqual(
            "data/fetcher.py", path,
            "the declared set carries the PATHS, and the reader must give "
            "the path back: a file in a subfolder is not at the root of "
            "the job folder")

    def test_the_reader_finds_a_flat_file(self) -> None:
        """The kept invariant: a file at the root still resolves."""
        from agentkernel import changes
        reader = getattr(changes, "the_target_path", None)
        self.assertIsNotNone(reader)
        path = reader(
            {"target_file": "main.py",
             "deliverable_spec": {"required_files": list(THE_SIX)}},
            "job-1")
        self.assertEqual("server/main.py", path)


class TestTheRevision(unittest.TestCase):
    """THE REVISION IS ABOUT THE FILE THE CUSTOMER NAMED."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self._old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)
        self.addCleanup(self._restore_env)
        self.cid = "co-v2374"
        self.base = self.root / "companies" / self.cid
        self.base.mkdir(parents=True, exist_ok=True)
        self.store = TaskStore(self.base / "tasks.json")
        self.bus = MessageBus(self.root / "messages.jsonl")
        self.bus._company_id = self.cid
        self.bus.set_task_store(self.store)
        self.task = Task.new("Create a stock dashboard using yahoo finance data",
                             spec={"brief": STOCK_BRIEF},
                             created_by="OWNER")
        self.store.save(self.task)
        self.folder = self.base / "workspace" / "jobs" / self.task.id
        for name, text in THE_FILES.items():
            path = self.folder / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        # The live job's shape: the server has a PASSED piece, and the
        # data layer does not -- its pieces were all superseded, so the
        # QC never passed it.
        self._piece("server/main.py", SubtaskState.PASSED)
        self._piece("data/fetcher.py", SubtaskState.FAILED)
        self.task.transition(TaskState.IN_PROGRESS, by="CEO")
        self.task.transition(TaskState.DELIVERED, by="CEO")
        self.store.save(self.task)

    def tearDown(self) -> None:
        try:
            self.bus.close()
        except Exception:  # noqa: BLE001
            pass
        if self._old is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old
        self.tmp.cleanup()

    def _restore_env(self) -> None:
        if self._old is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old

    def _piece(self, name: str, state: SubtaskState) -> Subtask:
        sub = Subtask.new(
            parent_id=self.task.id, assigned_to="Programmer",
            title="write %s" % name,
            spec={"brief": STOCK_BRIEF,
                  "output_path": "jobs/%s/%s" % (self.task.id, name)})
        sub.state = state
        sub.deliverable_path = "jobs/%s/%s" % (self.task.id, name)
        self.store.save_subtask(sub)
        return sub

    def _open(self, target: str = "data/fetcher.py",
              text: str = CUSTOMER_TEXT) -> dict:
        from agentkernel.changes import open_change_request
        inbox = self.bus.subscribe("Programmer")
        result = asyncio.run(open_change_request(
            company_id=self.cid, task_id=self.task.id, text=text,
            target=target, tasks=self.store, bus=self.bus))
        msgs = []
        while True:
            try:
                msgs.append(inbox.get_nowait())
            except Exception:  # noqa: BLE001
                break
        self.assertTrue(msgs, "the worker was never dispatched")
        self.body = msgs[-1].body or {}
        self.spec = self.body.get("spec") or {}
        self.result = result
        return result

    # -- the revision ----------------------------------------------------

    def test_the_revision_is_about_the_file_the_customer_named(self) -> None:
        """THE PATH, not the file of whichever piece happened to pass.

        The live job's data layer has NO passed piece, so the fallback
        hands over the piece for ``server/main.py`` -- and the revision
        is then set up to write one file and be judged on another.
        """
        result = self._open()
        self.assertNotIn("error", result, result)
        rev = self.store.get_subtask(result["subtask_id"])
        self.assertEqual(
            "jobs/%s/data/fetcher.py" % self.task.id,
            str(rev.spec.get("output_path") or ""),
            "the revision is about the file the customer named, so that is "
            "the file it writes and the file the QC judges")
        self.assertEqual(
            "jobs/%s/data/fetcher.py" % self.task.id,
            str(rev.deliverable_path or ""),
            "the revision's deliverable path is the file it is about")

    def test_the_worker_gets_the_current_content_of_that_file(self) -> None:
        """The draft path is the PATH, not the name at the job root.

        The old path was ``jobs/<id>/fetcher.py`` -- a file that does not
        exist -- so the worker was handed nothing to change.
        """
        self._open()
        self.assertEqual(
            "jobs/%s/data/fetcher.py" % self.task.id,
            str(self.body.get("previous_draft_path") or ""),
            "the worker must be handed the current content of the file it "
            "is about")
        self.assertIn(
            "get_quote", str(self.body.get("previous_draft") or ""),
            "the current content of data/fetcher.py has to be in the "
            "message the worker reads")

    def test_the_qc_sees_a_file_that_has_not_changed_yet(self) -> None:
        """THE OTHER HALF, AND IT IS THE ONE THE OLD TREE GOT WRONG.

        The BEFORE is keyed by the path inside the snapshot folder, so a
        file in a subfolder was looked up by NAME and came back empty --
        and the reader, unable to see the before, said "the change has
        been made" about a file nobody had touched.
        """
        self._open()
        snapshot = self.folder / ".versions" / "v1"
        for name, text in THE_FILES.items():
            path = snapshot / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        spec = dict(self.spec)
        spec["base_version"] = 1
        self.assertTrue(
            self.bus._revision_target_unchanged(self.task.id, spec),
            "the file on disk still says what the delivered version said, "
            "so the change has NOT been made yet: the check must be able "
            "to SEE the file it is about")

    def test_the_qc_judges_the_file_the_customer_named(self) -> None:
        """THE "HAS THE CHANGE BEEN MADE?" CHECK LOOKS AT THAT FILE.

        The BEFORE is keyed by the path inside the snapshot folder and
        the AFTER is at the path inside the job folder. Both were looked
        up by NAME, so both came back empty for a file in a subfolder --
        and a file that is not there reads as "unchanged".
        """
        self._open()
        # A delivered version 1, so there is a BEFORE to compare with.
        snapshot = self.folder / ".versions" / "v1"
        for name, text in THE_FILES.items():
            path = snapshot / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        spec = dict(self.spec)
        spec["base_version"] = 1
        # The worker has done the work: the file on disk is new.
        (self.folder / "data" / "fetcher.py").write_text(
            "def get_quote(symbol):\n    return {'symbol': symbol, 'price': 1.0}\n",
            encoding="utf-8")
        self.assertFalse(
            self.bus._revision_target_unchanged(self.task.id, spec),
            "the file the customer asked about HAS changed, so the check "
            "must say so: a revision that did the work is not work not done")

    def test_a_change_about_a_file_with_a_passed_piece_is_unchanged(self):
        """THE KEPT INVARIANT: the ordinary case still works.

        A change about a file that HAS a passed piece must land on that
        file, exactly as it did before.
        """
        result = self._open(target="server/main.py",
                            text="the app does not start; server/main.py "
                                 "raises on import")
        self.assertNotIn("error", result, result)
        rev = self.store.get_subtask(result["subtask_id"])
        self.assertEqual(
            "jobs/%s/server/main.py" % self.task.id,
            str(rev.spec.get("output_path") or ""),
            "the revision is about the file the customer named")
        self.assertIn(
            "jobs/%s/server/main.py" % self.task.id,
            str(self.spec.get("brief") or ""),
            "the assignment names the exact path to write")


if __name__ == "__main__":
    unittest.main()
