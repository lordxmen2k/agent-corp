"""A WORKER READS BACK THE FILE IT WROTE, UNDER THE SAME NAME (v2.2.215).

THE BUG (live, 2026-10-27, the LumiGreet job 69d124c5).

``write_file`` rewrites a bare name to the job folder -- ``write_file("styles.css")``
lands the file at ``workspace/jobs/<task_id>/styles.css`` (v2.2.4) -- but
``read_file`` looked for the requested path in the workspace root and the
company root, and NOWHERE ELSE. So the file the worker WROTE could not be
READ with the name the worker wrote it under.

Live symptom: the Designer's revision turn read "styles.css" and was told

    file not found: styles.css
    looked_in: [<company>/workspace/styles.css, <company>/styles.css]

while the file sat on disk, 26,512 bytes, at
``workspace/jobs/69d124c5-3dad-42fe-b6af-f4457d34d3fe/styles.css``. The
Programmer's app.js turn spent its whole tool budget guessing job folders,
and the QC's instruction to "read the current file and fix it" could not be
acted on -- because the current file could not be read.

These tests fail on the old tree on the ASSERTION.
"""

from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

from agentkernel.bus import MessageBus  # noqa: E402
from agentkernel.task import Subtask, SubtaskState, Task  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402
from agentkernel.tools import ToolContext, _read_file, _write_file  # noqa: E402


class _StubState:
    def __init__(self) -> None:
        self.calls: list[dict] = []


class _Company:
    """One company, with a job folder, in the nested layout."""

    def __init__(self, tmp: str, cid: str = "co-v2215"):
        self.root = Path(tmp)
        self._old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)
        self.cid = cid
        self.company = self.root / "companies" / "companies" / cid
        self.workspace = self.company / "workspace"
        self.workspace.mkdir(parents=True, exist_ok=True)
        self.store = TaskStore(self.company / "tasks.json")
        self.bus = MessageBus(self.root / "messages.jsonl")
        self.bus.set_task_store(self.store)
        self.bus.set_task_lookup(self.store.get)
        self.bus._company_id = cid
        self.task = Task.new("job", spec={"brief": "do the thing."},
                              created_by="OWNER")
        self.store.save(self.task)
        self.sub = Subtask.new(
            parent_id=self.task.id, assigned_to="Designer",
            title="write the stylesheet", final=True,
            spec={"brief": "write the stylesheet."})
        self.sub.transition(SubtaskState.RUNNING, by="harness")
        self.store.save_subtask(self.sub)

    def close(self) -> None:
        try:
            self.bus.close()
        except Exception:  # noqa: BLE001
            pass
        if self._old is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old

    def ctx(self, role: str = "Designer") -> ToolContext:
        return ToolContext(
            role=role, company_id=self.cid, bus=self.bus, tasks=self.store,
            state=_StubState(), meter=None, current_task_id=self.task.id,
            current_subtask_id=self.sub.id, turn_written_paths=set(),
        )

    def read(self, path: str, ctx: ToolContext | None = None) -> dict:
        return asyncio.run(_read_file.fn({"path": path}, ctx or self.ctx()))

    def write(self, path: str, content: str,
              ctx: ToolContext | None = None) -> dict:
        return asyncio.run(_write_file.fn(
            {"path": path, "content": content}, ctx or self.ctx()))


class _CompanyCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.h = _Company(self._tmp.name)

    def tearDown(self) -> None:
        self.h.close()
        self._tmp.cleanup()


class TestTheWorkerReadsBackWhatItWrote(_CompanyCase):
    """v2.2.215. THE WRITER AND THE READER NAME THE SAME FILE."""

    def test_a_bare_name_finds_the_file_the_worker_wrote(self) -> None:
        """THE BUG. The file was written; the same name was not found.

        On the old tree the reader searched the workspace root and the
        company root, so the job folder -- where ``write_file`` puts a
        bare name -- was never searched, and the answer was "file not
        found" for the worker's own file.
        """
        ctx = self.h.ctx()
        wrote = self.h.write("styles.css", "body { color: rebeccapurple; }", ctx)
        self.assertNotIn("error", wrote, wrote)
        landed = self.h.workspace / "jobs" / self.h.task.id / "styles.css"
        self.assertTrue(landed.is_file(),
                        "write_file put the file somewhere else: %s" % landed)
        back = self.h.read("styles.css", ctx)
        self.assertNotIn("error", back, back)
        self.assertIn("rebeccapurple", str(back.get("content") or ""))

    def test_the_read_names_the_file_the_write_named(self) -> None:
        """ONE answer, so the reader finds what the writer wrote."""
        ctx = self.h.ctx()
        wrote = self.h.write("styles.css", "body{}", ctx)
        back = self.h.read("styles.css", ctx)
        self.assertEqual(wrote.get("path"), back.get("path"))

    def test_the_explicit_job_path_still_works(self) -> None:
        """THE OLD WAY MUST KEEP WORKING."""
        ctx = self.h.ctx()
        rel = "jobs/%s/notes.md" % self.h.task.id
        self.h.write(rel, "the note", ctx)
        back = self.h.read(rel, ctx)
        self.assertNotIn("error", back, back)
        self.assertIn("the note", str(back.get("content") or ""))


class TestAnotherJobsFileIsStillNotSubstituted(_CompanyCase):
    """v2.2.77 / v2.2.211. THE FALLBACK IS JOB-SCOPED."""

    def test_a_file_of_another_job_is_not_handed_over(self) -> None:
        other = self.h.workspace / "jobs" / "other-2222"
        other.mkdir(parents=True, exist_ok=True)
        (other / "app.js").write_text("somebody else's code", encoding="utf-8")
        back = self.h.read("app.js")
        self.assertIn("error", back, back)
        self.assertNotIn("somebody else's code", str(back.get("content") or ""))

    def test_a_file_that_exists_nowhere_is_still_a_miss(self) -> None:
        back = self.h.read("nothing-here.txt")
        self.assertIn("error", back, back)
        self.assertIn("file not found", str(back.get("error")))


if __name__ == "__main__":
    unittest.main()
