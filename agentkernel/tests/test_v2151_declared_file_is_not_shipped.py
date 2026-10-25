"""v2.2.151: A DECLARED FILE THAT WAS NEVER WRITTEN IS NOT SHIPPED.

THE LIVE DEFECT
---------------
The Salt Creek teaser package on the deployed v2.2.148 build (task
``f0da31e1``). The deliverable is TWO files -- a cut sheet and an .srt
-- and the job was split into three pieces:

| piece | role | owns | state |
|---|---|---|---|
| `d14825c6` | Copywriter | `saltcreek-teaser.srt` | PASSED |
| `4dcb150d` | Writer | `saltcreek-teaser-cut-sheet.md` | running |
| `f4b73930` | Integrator | the set | blocked |

The Copywriter wrote the .srt and the QC passed it. The Writer was told
to write the cut sheet, wrote it -- and the kernel REFUSED the write:

    jobs/f0da31e1-.../saltcreek-teaser-cut-sheet.md has already shipped:
    the QC passed that deliverable. A delivered file is final and must
    not be overwritten. Write a NEW file, or do not write at all.

**The cut sheet had never been written.** It was not on disk and no
piece had produced it. What had shipped was the OTHER file of the set.

So the piece that owed the cut sheet was forbidden to write it. The
COO tried to recover with a replacement piece and the kernel refused
that as a duplicate ("already_exists"), and the job sat in `qc_review`
for ever: the customer got ONE file of two.

THE CAUSE
---------
v2.2.71 made the settled-file guard cover the whole declared SET, not
just the entry -- because after a landing page shipped, ``styles.css``
and ``app.js`` could still be overwritten while ``index.html`` was
protected.

But the SET is what the brief DECLARES, and a brief declares files
that nobody has written yet. So the moment any piece passed, every
file the brief named became un-writable.

THE RULE
--------
**A passed piece protects the files IT OWNS** -- v2.2.148's rule, "a
piece is responsible for the files it produces". A file another piece
still owes is still owed.

These tests fail on the pre-fix tree (v2.2.150).
"""
from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "agentkernel"))

from agentkernel.bus import MessageBus  # noqa: E402
from agentkernel.task import Subtask, SubtaskState, Task  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402
from agentkernel.tools import ToolContext, _write_file  # noqa: E402

CUT_SHEET = "saltcreek-teaser-cut-sheet.md"
SRT = "saltcreek-teaser.srt"


class _StubState:
    def get(self, *_a: Any, **_k: Any) -> Any:
        return None

    def set(self, *_a: Any, **_k: Any) -> None:
        return None


class _Harness:
    """A two-file media package, split across three pieces."""

    def __init__(self, tmp: str):
        self.root = Path(tmp)
        self._old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)
        self.cid = "c1"
        self.store = TaskStore(self.root / "tasks.json")
        self.bus = MessageBus(self.root / "messages.jsonl")
        self.bus.set_task_store(self.store)
        self.bus.set_task_lookup(self.store.get)
        self.bus._company_id = self.cid
        self.task = Task.new(
            "Salt Creek teaser package",
            spec={"brief": "The package is exactly two files.",
                  "deliverable_spec": {
                      "required_files": [CUT_SHEET, SRT],
                      "entry": SRT,
                  }},
            created_by="OWNER")
        self.store.save(self.task)
        self.folder = (self.root / "companies" / self.cid / "workspace"
                       / "jobs" / self.task.id)
        self.folder.mkdir(parents=True, exist_ok=True)

        self.writer = self._piece("Writer", "Cut sheet", CUT_SHEET)
        self.writer.transition(SubtaskState.RUNNING, by="harness")
        self.copy = self._piece("Copywriter", "SRT", SRT)
        self.integrator = self._piece("Integrator", "Package the set", SRT)
        self.integrator.final = True
        self.integrator.transition(SubtaskState.BLOCKED, by="kernel")
        self.store.save_subtask(self.writer)
        self.store.save_subtask(self.copy)
        self.store.save_subtask(self.integrator)
        self.written: set = set()

    def _piece(self, role: str, title: str, filename: str) -> Subtask:
        return Subtask.new(
            parent_id=self.task.id, assigned_to=role, title=title, final=False,
            spec={"brief": "The package is exactly two files.",
                  "output_path": f"jobs/{self.task.id}/{filename}",
                  "package_format": "zip"})

    def close(self) -> None:
        try:
            self.bus.close()
        except Exception:  # noqa: BLE001
            pass
        if self._old is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old

    def ctx(self, sub: Subtask, role: str = "Writer") -> ToolContext:
        return ToolContext(
            role=role, company_id=self.cid, bus=self.bus, tasks=self.store,
            state=_StubState(), meter=None, current_task_id=self.task.id,
            current_subtask_id=sub.id, turn_written_paths=self.written)

    def write(self, sub: Subtask, filename: str, content: str,
              role: str = "Writer") -> dict[str, Any]:
        loop = asyncio.new_event_loop()
        try:
            return loop.run_until_complete(_write_file.fn(
                {"path": f"jobs/{self.task.id}/{filename}", "content": content},
                self.ctx(sub, role)))
        finally:
            loop.close()

    def pass_the_copywriter(self) -> None:
        """The .srt is written and the QC passed it."""
        (self.folder / SRT).write_text(
            "1\n00:00:00,000 --> 00:00:01,500\nThe river at dawn.\n",
            encoding="utf-8")
        self.copy.deliverable_path = f"jobs/{self.task.id}/{SRT}"
        self.copy.transition(SubtaskState.RUNNING, by="harness")
        self.copy.transition(SubtaskState.IN_QC, by="Copywriter")
        self.copy.transition(SubtaskState.PASSED, by="QC")
        self.store.save_subtask(self.copy)


class TestADeclaredFileIsNotShippedUntilItIs(unittest.TestCase):
    """A file the brief NAMES is not a file the kernel has SHIPPED."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self._tmp.cleanup)
        self.h = _Harness(self._tmp.name)
        self.addCleanup(self.h.close)

    def test_the_file_that_was_never_written_can_still_be_written(self) -> None:
        """THE defect: the write of the cut sheet was refused."""
        self.h.pass_the_copywriter()
        self.assertFalse((self.h.folder / CUT_SHEET).exists(),
                         "the cut sheet must not exist yet: it is the case")
        out = self.h.write(self.h.writer, CUT_SHEET, "# Salt Creek cut sheet\n")
        self.assertNotIn("refused", out,
                         f"the kernel refused the write of a file that was "
                         f"never written: {out}")
        self.assertTrue((self.h.folder / CUT_SHEET).is_file(),
                        "the cut sheet was not written to disk")

    def test_the_file_that_did_ship_is_still_final(self) -> None:
        """The old rule, unchanged: the .srt the QC passed is final."""
        self.h.pass_the_copywriter()
        out = self.h.write(self.h.copy, SRT, "1\nnew content\n", role="Copywriter")
        self.assertIn("refused", out,
                      f"a file the QC passed must not be overwritten: {out}")
        self.assertIn("The river at dawn",
                      (self.h.folder / SRT).read_text(encoding="utf-8"),
                      "the shipped file was overwritten")

    def test_a_pieces_own_file_is_final_once_it_passes(self) -> None:
        """The old rule, unchanged: a passed piece's own file is final."""
        self.h.pass_the_copywriter()
        self.h.write(self.h.writer, CUT_SHEET, "# Salt Creek cut sheet\n")
        self.h.writer.deliverable_path = f"jobs/{self.h.task.id}/{CUT_SHEET}"
        self.h.writer.transition(SubtaskState.IN_QC, by="Writer")
        self.h.writer.transition(SubtaskState.PASSED, by="QC")
        self.h.store.save_subtask(self.h.writer)
        out = self.h.write(self.h.writer, CUT_SHEET, "# rewritten\n")
        self.assertIn("refused", out,
                      f"a file a piece shipped must not be overwritten: {out}")
        self.assertEqual("# Salt Creek cut sheet\n",
                         (self.h.folder / CUT_SHEET).read_text(encoding="utf-8"),
                         "the shipped file was overwritten")

    def test_the_guard_still_protects_a_whole_shipped_set(self) -> None:
        """The v2.2.71 rule: one piece shipped the set, so the set is final.

        This is the case the set-wide guard was built for, and it must
        survive the narrowing: a landing page whose Programmer shipped
        index.html + styles.css + app.js must not have the other two
        rewritten afterwards.
        """
        folder = self.h.folder
        for name in ("index.html", "styles.css", "app.js"):
            (folder / name).write_text(f"/* {name} */", encoding="utf-8")
        self.h.task.spec["deliverable_spec"] = {
            "required_files": ["index.html", "styles.css", "app.js"],
            "entry": "index.html",
        }
        self.h.store.save(self.h.task)
        # One piece, the one that ships the set, and it has passed.
        self.h.writer.spec["output_path"] = f"jobs/{self.h.task.id}/index.html"
        self.h.writer.final = True
        self.h.writer.deliverable_path = f"jobs/{self.h.task.id}/index.html"
        self.h.writer.transition(SubtaskState.IN_QC, by="Programmer")
        self.h.writer.transition(SubtaskState.PASSED, by="QC")
        self.h.store.save_subtask(self.h.writer)
        out = self.h.write(self.h.writer, "styles.css", "body{color:red}")
        self.assertIn("refused", out,
                      f"a shipped set must not be rewritten: {out}")
        self.assertEqual("/* styles.css */",
                         (folder / "styles.css").read_text(encoding="utf-8"),
                         "a shipped file was overwritten")


if __name__ == "__main__":
    unittest.main()
