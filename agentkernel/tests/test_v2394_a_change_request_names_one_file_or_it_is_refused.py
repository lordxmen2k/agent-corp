"""v2.2.394 -- THE KERNEL DOES NOT GUESS WHICH FILE THE CHANGE IS IN.

The defect, measured live on the operator's own Northwind Labs job
(``345e8da2``) on the deployed v2.2.393 build, 2026-12-05:

    A change request named three files of the deliverable -- one the
    customer said was already correct, and two that were actually
    broken. ``_named_target_file`` answers "which file is this about?"
    with the file named EARLIEST, so the kernel picked
    ``frontend/index.html``, built a revision whose brief said "The
    customer asked for a change in index.html. THAT is the file you
    write", forbade the worker from touching the two broken files, spent
    four minutes of model time, and delivered a package with both
    defects still in it. The customer was told the change had been made.

The same job's next three requests each named ONE file through
``target``, and every one of them landed on the right file.

So: when the customer's words leave more than one candidate and no
``target`` was given, there is no honest answer, and the kernel refuses
instead of guessing. A refusal changes nothing and never looks like a
delivery.

What this module must NOT break: the shape the product is built around --
"In styles.css ... change nothing else: every line of index.html and
every line of app.js must stay exactly as they are" names three files and
has exactly one answer, because two of them are PROTECTED. That request
still resolves to ``styles.css``.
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

#: The declared set of the live job the defect was measured on.
FILES = ["data/fetcher.py", "server/main.py", "frontend/index.html",
         "frontend/styles.css", "tests/test_fetcher.py",
         "packaging/build.py"]

#: The request that was misrouted, in the customer's own words.
LIVE_REQUEST = (
    "frontend/index.html is already correct and must not change. "
    "`pytest tests/` fails: the FakeResponse in tests/test_fetcher.py "
    "does not implement __enter__/__exit__. Make it a context manager. "
    "Also packaging/build.py line 212 passes a datetime to ZipInfo; fix "
    "that one call.")

#: The shape the product is built around: three files named, one answer.
CANONICAL = (
    "In styles.css the .hero-media rule has no width rule, so the photo "
    "does not fill its column. Add the single declaration 'width: 100%' "
    "to that one rule and change nothing else: every other rule, every "
    "line of index.html and every line of app.js must stay exactly as "
    "they are.")


class _ShippedJob(unittest.TestCase):
    """A delivered job whose deliverable declares the six files."""

    def setUp(self) -> None:
        from agentkernel import changes  # noqa: F401
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self._old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)
        self.cid = "c1"
        self.store = TaskStore(self.root / "tasks.json")
        self.bus = MessageBus(self.root / "messages.jsonl")
        self.bus.set_task_store(self.store)
        self.task = Task.new("job", spec={"brief": "Build the dashboard."},
                             created_by="OWNER")
        self.store.save(self.task)
        self.piece = Subtask.new(
            parent_id=self.task.id, assigned_to="Programmer",
            title="the data layer", final=True,
            spec={"brief": "Build the data layer.",
                  "output_path": f"jobs/{self.task.id}/data/fetcher.py",
                  "deliverable_spec": {"required_files": FILES}},
        )
        self.piece.state = SubtaskState.PASSED
        self.piece.deliverable_path = f"jobs/{self.task.id}/data/fetcher.py"
        self.store.save_subtask(self.piece)
        folder = (self.root / "companies" / self.cid / "workspace" / "jobs"
                  / self.task.id)
        folder.mkdir(parents=True, exist_ok=True)
        for rel in FILES:
            target = folder / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text("placeholder\n", encoding="utf-8")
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
        self._tmp.cleanup()

    def _open(self, text: str, target: str = "") -> dict:
        from agentkernel.changes import open_change_request
        return asyncio.run(open_change_request(
            company_id=self.cid, task_id=self.task.id, text=text,
            target=target, tasks=self.store, bus=self.bus))


class TestTheReaders(_ShippedJob):
    """The two readers the refusal is built on."""

    def test_the_kernel_lists_every_file_the_customer_names(self) -> None:
        from agentkernel import changes
        fn = getattr(changes, "the_files_the_customer_names", None)
        self.assertIsNotNone(
            fn,
            "the kernel cannot tell how many files a change request names, "
            "so it cannot tell a one-file request from a three-file one")
        self.assertEqual(
            ["index.html", "test_fetcher.py", "build.py"],
            fn(LIVE_REQUEST, FILES),
            "the reader must list every declared file the words name, "
            "earliest mention first")

    def test_a_name_is_not_a_substring_of_another_name(self) -> None:
        """data/fetcher.py is not named by a sentence about the tests."""
        from agentkernel import changes
        fn = getattr(changes, "the_files_the_customer_names", None)
        self.assertIsNotNone(fn)
        self.assertEqual(
            ["test_fetcher.py"],
            fn("make the FakeResponse in tests/test_fetcher.py a context "
               "manager", FILES),
            "a sentence about tests/test_fetcher.py also 'named' "
            "data/fetcher.py: a reader that matches substrings would "
            "refuse a request that names exactly one file")

    def test_a_file_named_inside_a_protection_is_not_a_candidate(self) -> None:
        from agentkernel import changes
        fn = getattr(changes, "the_files_the_customer_protects", None)
        self.assertIsNotNone(
            fn,
            "the kernel cannot tell a file the customer wants changed from "
            "a file the customer says to leave alone")
        self.assertEqual({"index.html"}, fn(LIVE_REQUEST, FILES))
        self.assertEqual({"index.html", "app.js"},
                         fn(CANONICAL, ["index.html", "styles.css", "app.js"]),
                         "the canonical request protects the two files it "
                         "says must stay exactly as they are")


class TestTheRefusal(_ShippedJob):
    """THE DEFECT: a two-file request was applied to a third file."""

    def test_a_request_that_asks_for_two_changes_is_refused(self) -> None:
        result = self._open(LIVE_REQUEST)
        self.assertIn(
            "error", result,
            "the kernel applied a change request naming two broken files to "
            "a third file the customer said was already correct, and "
            "delivered a package with both defects still in it: %r" % result)

    def test_the_refusal_names_the_files_and_says_how_to_proceed(self) -> None:
        result = self._open(LIVE_REQUEST)
        message = str(result.get("error") or "")
        for name in ("index.html", "test_fetcher.py", "build.py"):
            self.assertIn(name, message,
                          "the refusal must name the files the words named")
        self.assertIn("target", message,
                      "the refusal must say how to proceed: one request per "
                      "file, with the file named")

    def test_a_refused_request_dispatches_nothing(self) -> None:
        """A refusal must never look like a delivery."""
        inbox = self.bus.subscribe("Programmer")
        result = self._open(LIVE_REQUEST)
        self.assertIn("error", result)
        self.assertNotIn("subtask_id", result)
        with self.assertRaises(Exception):
            inbox.get_nowait()

    def test_the_version_does_not_move_on_a_refusal(self) -> None:
        from agentkernel.changes import current_version
        before = current_version(self.cid, self.task.id)
        self._open(LIVE_REQUEST)
        self.assertEqual(before, current_version(self.cid, self.task.id),
                         "a refused change request moved the version: the "
                         "customer was told a new version exists")


class TestWhatStillWorks(_ShippedJob):
    """The refusal must not cost the product its own shape."""

    def test_a_request_that_names_one_file_is_not_refused(self) -> None:
        result = self._open(
            "make the FakeResponse in tests/test_fetcher.py a context "
            "manager so that pytest tests/ passes")
        self.assertNotIn("error", result, result)

    def test_a_request_that_protects_the_others_resolves_to_one_file(self) -> None:
        result = self._open(CANONICAL)
        self.assertNotIn("error", result, result)
        from agentkernel import changes
        fn = getattr(changes, "the_files_the_customer_names", None)
        self.assertIsNotNone(fn)
        self.assertEqual(
            ["styles.css", "index.html", "app.js"],
            fn(CANONICAL, ["index.html", "styles.css", "app.js"]))

    def test_an_explicit_target_is_honoured(self) -> None:
        """A request that names several files and says which one is fine."""
        result = self._open(LIVE_REQUEST, target="tests/test_fetcher.py")
        self.assertNotIn("error", result, result)

    def test_the_old_reader_is_unchanged(self) -> None:
        """_named_target_file still answers with the file named earliest."""
        from agentkernel import changes
        self.assertEqual(
            "styles.css",
            changes._named_target_file(
                CANONICAL, ["index.html", "styles.css", "app.js"]))
        self.assertEqual(
            "", changes._named_target_file("make the button rounder",
                                           ["index.html", "styles.css"]))


if __name__ == "__main__":
    unittest.main()
