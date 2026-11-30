"""v2.2.358. ONE PIECE OWNS ONE FILE, AND THE PLAN SAYS WHICH FILE.

The live failure this file exists for: Northwind Labs was asked to build a
stock dashboard, and the job did not die -- it produced something. It
produced a page that cannot render, and four of its five pieces never
finished.

THE PLAN NAMED FOLDERS

The COO's plan gave four of its five pieces a FOLDER-shaped path::

    jobs/04c16867-.../server
    jobs/04c16867-.../frontend
    jobs/04c16867-.../tests
    jobs/04c16867-.../packaging

The kernel is built around one file per piece -- the worker is told ONE
path, the QC rules on ONE file, the hand-over gates ONE file -- so the
worker was told the truth in the worst possible way::

    Your piece is ONE FILE and it is NOT on disk yet:
    jobs/04c16867-.../packaging. Nothing you have run so far produced it.

The one worker that got through wrote the page's HTML into a FILE named
``frontend``. That page loads ``styles.css``, ``app.js`` and
``vendor/plotly.min.js``: three files that no piece owned and no worker
would ever write. The job produced a deliverable that cannot render, and
the QC sat waiting for four pieces that could never finish.

So the plan is checked AT PLAN TIME, before a single piece is created:
a piece's output_path that names a FOLDER is refused, whole, and the
refusal names the way out -- one piece per file, or the files as a LIST
in one piece (the kernel splits that into one piece per file).

THE RULES THESE TESTS PIN DOWN

* the reader that answers "does this path name a folder" EXISTS, and it
  is a NEW reader -- ``piece_owns_a_folder`` keeps answering "is this a
  folder ON DISK", which is a different question;
* a file with no extension (``Dockerfile``, ``Makefile``, ``LICENSE``)
  is a FILE, not a folder shape (v2.2.350 learned that the hard way);
* the job folder -- said out loud with a separator, or not -- is the
  packaging piece's, and it is not refused;
* a plan that names a folder is REFUSED, names EVERY offending piece,
  names the way out, and starts NOTHING;
* a plan of real files is accepted, and a plan that names a LIST of files
  still becomes one piece per file;
* the COO's prompt says the rule, so the refusal is the backstop and
  not the only teacher.

These tests fail on the OLD tree on ASSERTIONS. Nothing here imports a
module that the old tree does not have at import time: a reader the old
tree cannot find is a FAILURE in this file, not an error in it.
"""
from __future__ import annotations

import asyncio
import shutil
import sys
import unittest
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from agentkernel import paths  # noqa: E402
from agentkernel import prompts  # noqa: E402
from agentkernel.bus import MessageBus  # noqa: E402
from agentkernel.task import SubtaskState, Task  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402
from agentkernel.tools import ToolContext, _submit_plan  # noqa: E402

JOB = "task-1"


def _ctx(bus: MessageBus, tasks: TaskStore) -> ToolContext:
    return ToolContext(role="COO", company_id="c1", bus=bus, tasks=tasks,
                       state={}, meter=None)


def _names_a_folder(spec: Any, deliverable_path: str = "",
                    task_id: str = JOB) -> bool:
    """The new reader, or a loud failure if the old tree does not have it.

    The old tree has no such reader, so this helper must not raise
    AttributeError: a test that ERRORS is not a test that fails. The
    reader's absence is reported as False here, and the first test in
    this file asserts that the reader IS there.
    """
    reader = getattr(paths, "piece_output_path_names_a_folder", None)
    if reader is None:
        return False
    return bool(reader(spec, deliverable_path, task_id))


class TestTheFolderShapeReader(unittest.TestCase):
    """The reader: does this path name a FOLDER rather than a FILE?"""

    def test_the_reader_exists(self) -> None:
        self.assertTrue(
            hasattr(paths, "piece_output_path_names_a_folder"),
            "v2.2.358: the kernel must have a reader that answers 'does "
            "this path name a folder' -- the old tree does not have one, "
            "so a plan can hand a worker a directory.")

    def test_a_folder_shaped_path_names_a_folder(self) -> None:
        for name in ("frontend", "server", "tests", "packaging"):
            spec = {"output_path": "jobs/%s/%s" % (JOB, name)}
            self.assertTrue(
                _names_a_folder(spec),
                "%s is the live folder shape and must be caught" % name)

    def test_a_file_names_a_file(self) -> None:
        for name in ("frontend/index.html", "frontend/styles.css",
                     "frontend/app.js", "server/app.py", "README.md",
                     "tests/test_app.py"):
            spec = {"output_path": "jobs/%s/%s" % (JOB, name)}
            self.assertFalse(
                _names_a_folder(spec),
                "%s is a FILE and must not be caught" % name)

    def test_a_file_with_no_extension_is_not_a_folder(self) -> None:
        """v2.2.350: the rule that caught Dockerfile dropped the pieces
        that would have fixed it. The names that carry no extension are
        named once, and the reader asks that list."""
        for name in ("Dockerfile", "Makefile", "LICENSE", "NOTICE",
                     "Procfile", "Caddyfile", "Gemfile", ".gitignore",
                     ".env.example"):
            spec = {"output_path": "jobs/%s/%s" % (JOB, name)}
            self.assertFalse(
                _names_a_folder(spec),
                "%s is a real file and must not be caught" % name)

    def test_the_job_folder_is_not_a_folder_shape(self) -> None:
        """The packaging piece owns the job folder, and the kernel builds
        the package itself."""
        for path in ("jobs/%s/" % JOB, "jobs/%s" % JOB):
            self.assertFalse(
                _names_a_folder({"output_path": path}),
                "the job folder (%s) is the packaging piece's" % path)

    def test_a_dotfolder_is_a_folder(self) -> None:
        self.assertTrue(
            _names_a_folder({"output_path": "jobs/%s/.github" % JOB}),
            ".github is a directory, not a file with no extension")

    def test_it_is_a_new_reader_and_not_the_on_disk_one(self) -> None:
        """TWO QUESTIONS, TWO READERS.

        ``piece_owns_a_folder`` answers "is this a folder ON DISK". The
        new reader answers "does this path LOOK like a folder", which is
        the question the PLAN can be asked before anything is written.
        """
        spec = {"output_path": "jobs/%s/frontend" % JOB}
        self.assertFalse(
            paths.piece_owns_a_folder(spec, "", "c1", JOB),
            "nothing is on disk yet, so the on-disk reader says False")
        self.assertTrue(
            _names_a_folder(spec),
            "the SHAPE is a folder, and that is what the plan is refused "
            "for")


class TestThePlanThatNamesAFolder(unittest.TestCase):
    """The refusal: at plan time, before a piece exists."""

    _counter = 0

    def setUp(self) -> None:
        TestThePlanThatNamesAFolder._counter += 1
        td = Path("/tmp/agent-corp-test-v2358-%d"
                  % TestThePlanThatNamesAFolder._counter)
        if td.exists():
            shutil.rmtree(td)
        td.mkdir(parents=True)
        self.td = td
        self.bus = MessageBus(td / "messages.jsonl")
        self.tasks = TaskStore(td / "tasks.json")
        self.task = Task.new(title="Create a stock dashboard",
                             spec={"brief": "Create a stock dashboard using "
                                            "yahoo finance data"},
                             created_by="OWNER")
        self.task.id = JOB
        self.tasks.save(self.task)
        self.ctx = _ctx(self.bus, self.tasks)

    def tearDown(self) -> None:
        try:
            self.bus.close()
        except Exception:  # noqa: BLE001
            pass
        shutil.rmtree(self.td, ignore_errors=True)

    def _plan(self, items: list[dict[str, Any]]) -> dict[str, Any]:
        loop = asyncio.new_event_loop()
        try:
            return loop.run_until_complete(_submit_plan.fn(
                {"task_id": JOB, "subtasks": items}, self.ctx))
        finally:
            loop.close()

    def _item(self, title: str, output: str,
              role: str = "Programmer") -> dict[str, Any]:
        return {
            "title": title,
            "assigned_to": role,
            "final": False,
            "output_path": output,
            "spec": {"output_path": output,
                     "assignment": "write %s" % output,
                     "requirements": ["the file is complete"]},
        }

    def _live_pieces(self) -> list[Any]:
        return [s for s in self.tasks.all_subtasks(parent_id=JOB)
                if s.state != SubtaskState.SUPERSEDED]

    # ---------------------------------------------------------------- the
    def test_a_plan_that_names_a_folder_is_refused(self) -> None:
        out = self._plan([self._item(
            "Frontend: single-page dashboard",
            "jobs/%s/frontend" % JOB)])
        self.assertEqual(
            "folder_shaped_piece_path", out.get("refused"),
            "a plan that hands a worker a FOLDER must be refused: %s" % out)

    def test_the_refusal_starts_nothing(self) -> None:
        self._plan([self._item(
            "Frontend: single-page dashboard",
            "jobs/%s/frontend" % JOB)])
        self.assertEqual(
            [], self._live_pieces(),
            "a refused plan must not leave a piece behind")

    def test_the_refusal_names_every_offending_piece(self) -> None:
        out = self._plan([
            self._item("Backend", "jobs/%s/server" % JOB),
            self._item("Frontend", "jobs/%s/frontend" % JOB),
            self._item("Frontend page", "jobs/%s/frontend/index.html" % JOB),
        ])
        text = str(out.get("error") or "")
        self.assertIn("jobs/%s/server" % JOB, text,
                      "the refusal must name the first offender: %s" % text)
        self.assertIn("jobs/%s/frontend" % JOB, text,
                      "the refusal must name the second offender: %s" % text)
        self.assertNotIn("jobs/%s/frontend/index.html" % JOB, text,
                         "the refusal must not blame a piece that named a "
                         "FILE: %s" % text)

    def test_the_refusal_names_the_way_out(self) -> None:
        out = self._plan([self._item(
            "Frontend", "jobs/%s/frontend" % JOB)])
        text = str(out.get("error") or "")
        self.assertIn("ONE PIECE PER FILE", text,
                      "the refusal must say how to plan it instead: %s" % text)
        self.assertIn("jobs/<task_id>/frontend/index.html", text,
                      "the refusal must give an example FILE: %s" % text)
        self.assertTrue(out.get("correctable"),
                        "a refusal is a correction, not an error")

    def test_the_refusal_is_counted(self) -> None:
        before = int(self.bus.crutch_counters.get(
            "folder_shaped_piece_refused", 0) or 0)
        self._plan([self._item("Frontend", "jobs/%s/frontend" % JOB)])
        after = int(self.bus.crutch_counters.get(
            "folder_shaped_piece_refused", 0) or 0)
        self.assertEqual(before + 1, after,
                         "the refusal must be counted")

    # ------------------------------------------------------------ the way in
    def test_a_plan_of_real_files_is_accepted(self) -> None:
        out = self._plan([
            self._item("Backend", "jobs/%s/server/app.py" % JOB),
            self._item("Frontend", "jobs/%s/frontend/index.html" % JOB),
            self._item("Docs", "jobs/%s/README.md" % JOB),
        ])
        self.assertNotEqual(
            "folder_shaped_piece_path", out.get("refused"),
            "a plan of real FILES must be accepted: %s" % out)
        live = self._live_pieces()
        self.assertEqual(3, len(live),
                         "each file gets its own piece: %s"
                         % [s.title for s in live])

    def test_a_plan_that_names_a_list_becomes_one_piece_per_file(self) -> None:
        """The compact way out, and the one the kernel already had."""
        out = self._plan([{
            "title": "The app",
            "assigned_to": "Programmer",
            "final": True,
            "output_path": ["jobs/%s/server/app.py" % JOB,
                            "jobs/%s/frontend/index.html" % JOB],
            "spec": {"output_path": ["jobs/%s/server/app.py" % JOB,
                                     "jobs/%s/frontend/index.html" % JOB],
                     "assignment": "build the app"},
        }])
        self.assertNotEqual(
            "folder_shaped_piece_path", out.get("refused"),
            "a LIST of files is not a folder: %s" % out)
        live = self._live_pieces()
        self.assertEqual(2, len(live),
                         "the list is split into one piece per file: %s"
                         % [s.title for s in live])

    def test_a_document_job_is_not_refused(self) -> None:
        """The rule is about the SHAPE, not about the kind of job."""
        out = self._plan([self._item(
            "The copy", "jobs/%s/deliverable.md" % JOB, role="Copywriter")])
        self.assertNotEqual(
            "folder_shaped_piece_path", out.get("refused"),
            "a document job names a file: %s" % out)


class TestTheCooIsToldTheRule(unittest.TestCase):
    """The prompt: the refusal is the backstop, not the only teacher."""

    def test_the_coo_prompt_says_one_piece_owns_one_file(self) -> None:
        text = prompts.ROLE_PROMPTS.get("COO") or ""
        self.assertIn("A PIECE OWNS ONE FILE", text,
                      "the COO must be told the rule before it plans")
        self.assertIn("ONE PIECE PER FILE", text,
                      "the COO must be told the way out")

    def test_the_coo_prompt_shows_a_file_and_not_only_a_markdown_name(self) -> None:
        text = prompts.ROLE_PROMPTS.get("COO") or ""
        self.assertNotIn('"output_path": "jobs/<task_id>/<unique-name>.md"',
                         text,
                         "the example must not teach one document-shaped name")
        self.assertIn("frontend/index.html", text,
                      "the example must show a software-shaped FILE")

    def test_the_coo_prompt_teaches_the_list_form(self) -> None:
        text = prompts.ROLE_PROMPTS.get("COO") or ""
        self.assertIn("LIST", text,
                      "the COO must know it may name the files as a list")


if __name__ == "__main__":
    unittest.main()
