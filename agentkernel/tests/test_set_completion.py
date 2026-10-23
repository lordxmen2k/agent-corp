"""A deliverable that is a SET must be FINISHED before it is re-drafted.

v2.2.103.

THE LIVE DEFECT
---------------
The Verdem Coffee Works landing page (task ``dc1c9104``, company
``cd08aa95e7e7``) was a SET of three files: ``index.html``,
``styles.css`` and ``app.js``. The Programmer wrote ``index.html`` and
then wrote it again -- FIVE ``write_file`` calls, four of them re-drafts
of the same file -- and never once wrote ``app.js``. Ninety-five
``run_python`` calls and ten ``read_file`` calls later the turn died on
the tool cap, and the job shipped nothing.

Why the worker re-drafted the file it already had:

* the write result carried TWO notes, and the second one won. The
  "the set is not finished" note named the missing files; the "the
  files do not hang together" note said "write the file again" and
  OVERWROTE it. The worker was told, in the one place it was reading,
  to write the file again -- and "the file" is the pinned entry file.
* the missing files were named by BARE NAME ("styles.css"), which is
  not something a worker can write. The path it has to write is
  "jobs/<task id>/styles.css".
* the "already written" rule is scoped to the TURN
  (``ctx.turn_written_paths``), and the four re-drafts were spread over
  several turns -- so the rule never fired and every re-draft was
  accepted, burning the tool budget on regenerating a file that was
  already fine.

THE RULES
---------
1. The write result carries ONE action. When files are missing, that
   action is "write these files", named by PATH. The note never tells
   the worker to write the file it already wrote.
2. While the declared set is unfinished, a write to a path that is
   already on disk is REFUSED: the file is not overwritten, and the
   worker is told which files it still owes.
3. A revision worker is not blocked by (2): by then the set is
   COMPLETE, and a complete set may still be re-drafted.

These tests fail on the old code.
"""
from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel.bus import MessageBus  # noqa: E402
from agentkernel.task import Subtask, SubtaskState, Task  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402
from agentkernel.tools import ToolContext  # noqa: E402


class _Stub:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []


class _SetHarness:
    """A subtask whose deliverable is a SET of three files."""

    def __init__(self, tmp: str, *, declare: bool = True):
        self.root = Path(tmp)
        self._old_env = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)
        self.store = TaskStore(self.root / "tasks.json")
        self.task = Task.new("job", spec={}, created_by="test")
        self.store.save(self.task)
        spec: dict[str, Any] = {
            "brief": "Build the landing page.",
            "output_path": f"jobs/{self.task.id}/index.html",
        }
        if declare:
            spec["deliverable_spec"] = {
                "required_files": ["index.html", "styles.css", "app.js"],
                "entry": "index.html",
            }
        self.sub = Subtask.new(
            parent_id=self.task.id, assigned_to="Programmer",
            title="Build the page", final=True, spec=spec)
        self.sub.transition(SubtaskState.RUNNING, by="harness")
        self.store.save_subtask(self.sub)
        self.bus = MessageBus(self.root / "messages.jsonl")
        self.bus.set_task_store(self.store)
        self.bus.set_task_lookup(self.store.get)
        self.bus._company_id = "c1"
        self.written: set[str] = set()

    def close(self) -> None:
        try:
            self.bus.close()
        except Exception:  # noqa: BLE001
            pass
        if self._old_env is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old_env

    def ctx(self, new_turn: bool = False) -> ToolContext:
        """The context of a TURN.

        ``new_turn`` gives the turn a fresh set of written paths, which
        is what a new turn gets: the "already written" rule is scoped
        to the turn, and the live re-drafts were spread over several
        turns.
        """
        if new_turn:
            self.written = set()
        return ToolContext(
            role="Programmer", company_id="c1", bus=self.bus, tasks=self.store,
            state=_Stub(), meter=None, current_task_id=self.task.id,
            current_subtask_id=self.sub.id, turn_written_paths=self.written,
        )

    def write(self, name: str, content: str = "x", *,
              new_turn: bool = False) -> dict[str, Any]:
        from agentkernel.tools import _write_file
        loop = asyncio.new_event_loop()
        try:
            return loop.run_until_complete(_write_file.fn(
                {"path": f"jobs/{self.task.id}/{name}", "content": content},
                self.ctx(new_turn=new_turn)))
        finally:
            loop.close()

    def on_disk(self, name: str) -> Path:
        return (self.root / "companies" / "c1" / "workspace" / "jobs"
                / self.task.id / name)

    def path_of(self, name: str) -> str:
        return f"jobs/{self.task.id}/{name}"


class TestTheMissingFilesAreNamedByPath(unittest.TestCase):
    """A worker cannot write "styles.css". It writes a path."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.h = _SetHarness(self.tmp.name)

    def tearDown(self) -> None:
        self.h.close()
        self.tmp.cleanup()

    def test_the_result_names_the_missing_files_by_path(self) -> None:
        out = self.h.write("index.html", "<html><body>hi</body></html>")
        paths = out.get("missing_paths")
        self.assertTrue(paths, "the worker must be told where to write")
        self.assertIn(self.h.path_of("styles.css"), paths)
        self.assertIn(self.h.path_of("app.js"), paths)

    def test_the_note_names_the_missing_files_by_path(self) -> None:
        out = self.h.write("index.html", "<html><body>hi</body></html>")
        note = str(out.get("note", ""))
        self.assertIn(self.h.path_of("styles.css"), note)
        self.assertIn(self.h.path_of("app.js"), note)

    def test_the_bare_names_are_still_there(self) -> None:
        """The old key keeps its shape: the names, not the paths."""
        out = self.h.write("index.html", "<html><body>hi</body></html>")
        missing = out.get("missing_files")
        self.assertIn("styles.css", missing)
        self.assertIn("app.js", missing)

    def test_the_note_does_not_say_write_the_file_again(self) -> None:
        """The one thing the worker must NOT be told.

        The old note told the worker to write the file again -- and
        "the file" is the pinned entry file it had already written.
        """
        out = self.h.write("index.html", "<html><body>hi</body></html>")
        note = str(out.get("note", ""))
        self.assertNotIn("write the file again", note)

    def test_the_note_says_the_set_is_not_finished(self) -> None:
        out = self.h.write("index.html", "<html><body>hi</body></html>")
        note = str(out.get("note", ""))
        self.assertIn("not finished", note.lower())


class TestTheMissingPathsSurviveTheProblems(unittest.TestCase):
    """Missing files AND files that disagree: ONE action, and it names both.

    The old code wrote the note twice -- the "the set is not finished"
    note and then the "the files do not hang together" note -- and the
    second one overwrote the first, so the missing files were dropped
    from the note and the worker was left with "write the file again".

    The hand-off reports the two facts exclusively today (it returns as
    soon as it knows a file is missing), so the note builder is driven
    here with both facts present -- which is the shape the live run
    read.
    """

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.h = _SetHarness(self.tmp.name)

    def tearDown(self) -> None:
        self.h.close()
        self.tmp.cleanup()

    def _write_with_both_facts(self, problems: list[str]) -> dict[str, Any]:
        from agentkernel import tools

        async def _handed(ctx: Any, sub: Any, rel_path: str) -> dict[str, Any]:
            return {"handed": False, "missing": ["styles.css", "app.js"],
                    "inconsistent": list(problems)}

        with mock.patch.object(tools, "_auto_hand_off_to_qc", _handed):
            return self.h.write("index.html", "<html><body>hi</body></html>")

    def test_the_note_still_names_the_missing_paths(self) -> None:
        problems = ["the page uses 'container' but the stylesheet has no "
                    "rule for it"]
        out = self._write_with_both_facts(problems)
        note = str(out.get("note", ""))
        self.assertIn(self.h.path_of("styles.css"), note)
        self.assertIn(self.h.path_of("app.js"), note)

    def test_the_note_still_has_only_one_action(self) -> None:
        problems = ["the page uses 'container' but the stylesheet has no "
                    "rule for it"]
        out = self._write_with_both_facts(problems)
        note = str(out.get("note", ""))
        self.assertNotIn("write the file again", note)

    def test_the_problems_are_still_reported(self) -> None:
        problems = ["the page uses 'container' but the stylesheet has no "
                    "rule for it"]
        out = self._write_with_both_facts(problems)
        self.assertEqual(problems, out.get("problems"))
        self.assertIn("container", str(out.get("note", "")))


class TestARedraftWhileTheSetIsUnfinishedIsRefused(unittest.TestCase):
    """The live defect: the file is on disk, the set is not finished."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.h = _SetHarness(self.tmp.name)

    def tearDown(self) -> None:
        self.h.close()
        self.tmp.cleanup()

    def test_the_re_draft_is_refused(self) -> None:
        self.h.write("index.html", "FIRST DRAFT")
        out = self.h.write("index.html", "SECOND DRAFT, LONGER", new_turn=True)
        self.assertEqual("redraft_while_set_incomplete", out.get("refused"),
                         f"the re-draft was not refused: {out}")

    def test_the_file_on_disk_is_untouched(self) -> None:
        self.h.write("index.html", "FIRST DRAFT")
        before = self.h.on_disk("index.html").read_bytes()
        self.h.write("index.html", "SECOND DRAFT, LONGER", new_turn=True)
        self.assertEqual(before, self.h.on_disk("index.html").read_bytes(),
                         "the file on disk must not change")

    def test_the_refusal_names_the_missing_paths(self) -> None:
        self.h.write("index.html", "FIRST DRAFT")
        out = self.h.write("index.html", "SECOND DRAFT", new_turn=True)
        note = str(out.get("note", ""))
        self.assertIn(self.h.path_of("styles.css"), note)
        self.assertIn(self.h.path_of("app.js"), note)

    def test_the_refusal_says_the_file_was_not_changed(self) -> None:
        self.h.write("index.html", "FIRST DRAFT")
        out = self.h.write("index.html", "SECOND DRAFT", new_turn=True)
        self.assertIn("NOT changed", str(out.get("note", "")))

    def test_the_refusal_is_counted(self) -> None:
        before = self.h.bus.crutch_counters.get(
            "redraft_while_set_incomplete", 0)
        self.h.write("index.html", "FIRST DRAFT")
        self.h.write("index.html", "SECOND DRAFT", new_turn=True)
        after = self.h.bus.crutch_counters.get(
            "redraft_while_set_incomplete", 0)
        self.assertEqual(before + 1, after,
                         "the refusal was not counted, so the behaviour is "
                         "invisible")

    def test_writing_a_file_that_is_still_missing_is_allowed(self) -> None:
        """The refusal must not stop the worker from finishing."""
        self.h.write("index.html", "FIRST DRAFT")
        out = self.h.write("app.js", "console.log(1)", new_turn=True)
        self.assertNotEqual("redraft_while_set_incomplete", out.get("refused"))
        self.assertTrue(self.h.on_disk("app.js").is_file())


class TestACompleteSetMayStillBeReDrafted(unittest.TestCase):
    """A revision worker must still be able to rewrite a delivered file."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.h = _SetHarness(self.tmp.name)

    def tearDown(self) -> None:
        self.h.close()
        self.tmp.cleanup()

    def _write_the_whole_set(self) -> None:
        self.h.write("index.html", "<html><body>Shop the Roast</body></html>")
        self.h.write("styles.css", "body{color:#2b1b12}")
        self.h.write("app.js", "console.log('Tico');")

    def test_the_re_draft_is_allowed(self) -> None:
        self._write_the_whole_set()
        out = self.h.write("index.html",
                           "<html><body>Shop the Roast! v2</body></html>",
                           new_turn=True)
        self.assertNotEqual("redraft_while_set_incomplete", out.get("refused"),
                             f"a revision must not be refused: {out}")

    def test_the_re_draft_lands(self) -> None:
        self._write_the_whole_set()
        self.h.write("index.html",
                     "<html><body>Shop the Roast! v2</body></html>",
                     new_turn=True)
        self.assertIn("v2", self.h.on_disk("index.html").read_text(
            encoding="utf-8"))


class TestASingleFileDeliverableIsNotASet(unittest.TestCase):
    """Nineteen of the briefs declare ONE file. They are not a set."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.h = _SetHarness(self.tmp.name, declare=False)

    def tearDown(self) -> None:
        self.h.close()
        self.tmp.cleanup()

    def test_the_re_draft_is_allowed(self) -> None:
        self.h.write("index.html", "FIRST DRAFT")
        out = self.h.write("index.html", "SECOND DRAFT", new_turn=True)
        self.assertNotEqual("redraft_while_set_incomplete", out.get("refused"),
                             f"a single-file deliverable is not a set: {out}")
        self.assertIn("SECOND DRAFT",
                      self.h.on_disk("index.html").read_text(encoding="utf-8"))


class TestTheSameTurnDuplicateNamesTheMissingPaths(unittest.TestCase):
    """The other place the worker is told what is left."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.h = _SetHarness(self.tmp.name)

    def tearDown(self) -> None:
        self.h.close()
        self.tmp.cleanup()

    def test_the_duplicate_note_names_the_paths(self) -> None:
        self.h.write("index.html", "<html><body>hi</body></html>")
        out = self.h.write("index.html", "<html><body>hi again</body></html>")
        note = str(out.get("note", ""))
        self.assertIn(self.h.path_of("styles.css"), note)
        self.assertIn(self.h.path_of("app.js"), note)

    def test_the_duplicate_note_does_not_say_write_the_file_again(self) -> None:
        self.h.write("index.html", "<html><body>hi</body></html>")
        out = self.h.write("index.html", "<html><body>hi again</body></html>")
        self.assertNotIn("write the file again", str(out.get("note", "")))


if __name__ == "__main__":
    unittest.main()
