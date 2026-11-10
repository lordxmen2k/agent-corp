"""v2.2.245: THE WORKER IS TOLD WHERE THE FILE IS.

    "a complete and working project, nothing else matters more than
    that"

Three defects, one cause: nothing ever told the worker WHERE the
deliverable lives, and the one tool it uses to build files ran in the
wrong folder.

Live measurement -- the LumiGreet job (8d350c8a), v2.2.244 build, one
window of the job's own traces:

    Programmer   398 model calls, 385 run_python, 46 read_file, 0 write
    Engineer     95 model calls, 111 run_python,   7 read_file, 0 write
    COO          67 model calls,   0 run_python, 141 read_file

So the worker was not ignoring the job -- it was building the deliverable
with a SCRIPT, 385 times, and every script wrote to the company volume
root, which is the folder ABOVE the workspace: not where any deliverable
lives. And the company log carries 684 refused reads, most of them the
worker addressing a file by the SHORT job id ("jobs/8d350c8a/..."),
which the kernel refuses because the job's folder is named with the full
id.

The fix, in three places:

* the owed piece's brief names the exact path, and says the file may not
  exist yet (so it does not read it first);
* the "Redo" brief names the exact path too;
* ``run_python`` runs in the JOB's own folder, so a script that builds
  the deliverable puts the file in the deliverable.

These tests fail on the old tree: the brief said "write it into the job
folder" without saying where that is, and the script ran in the volume
root.
"""
from __future__ import annotations

import asyncio
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel import paths as job_paths  # noqa: E402
from agentkernel.agent import (  # noqa: E402
    _owed_file_plan_items, _replacement_rescue_plan)
from agentkernel.task import Subtask, SubtaskState, Task  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402
from agentkernel.tools import ToolContext, _run_python  # noqa: E402

DECLARED = ["frontend/index.html", "backend/src/config.ts"]


class _StubState:
    def get(self, *a, **k):
        return None

    def set(self, *a, **k):
        return None


class _Harness(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = self._tmp.name
        self.addCleanup(self._restore_env)
        self.cid = "c-v2245"
        root = Path(self._tmp.name) / "companies" / "companies" / self.cid
        (root / "workspace" / "jobs").mkdir(parents=True, exist_ok=True)
        self.store = TaskStore(root / "tasks.json")
        self.task = Task.new(
            "LumiGreet",
            spec={"deliverable_spec": {"required_files": list(DECLARED),
                                       "entry": "frontend/index.html"}},
            created_by="OWNER")
        self.store.save(self.task)

    def _restore_env(self) -> None:
        if self._old is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old

    def _piece(self, name: str, state: SubtaskState) -> Subtask:
        piece = Subtask.new(
            parent_id=self.task.id, assigned_to="Programmer",
            title="write %s" % name,
            spec={"output_path": "jobs/%s/%s" % (self.task.id, name)})
        piece.state = state
        self.store.save_subtask(piece)
        return piece


class TestTheWorkerIsToldWhereTheFileIs(_Harness):
    def test_the_owed_brief_names_the_exact_path(self) -> None:
        """THE FIX. The brief says WHERE the file goes.

        On the old code it said "write it into the job folder" and never
        said where the job folder is, so the worker guessed -- and the
        guesses were refused.
        """
        items = _owed_file_plan_items(self.store, self.task.id)
        briefs = [str((i.get("spec") or {}).get("brief") or "") for i in items]
        self.assertTrue(briefs, "no owed pieces were planned")
        want = "jobs/%s/backend/src/config.ts" % self.task.id
        self.assertTrue(
            any(want in b for b in briefs),
            "no brief names the exact path %r: %r" % (want, briefs))

    def test_the_redo_brief_names_the_exact_path(self) -> None:
        """THE FIX. The rework brief says WHERE the file goes."""
        piece = self._piece("backend/src/config.ts", SubtaskState.FAILED)
        piece.last_verdict = "fail"
        piece.last_notes = "the port is missing"
        self.store.save_subtask(piece)
        plan = _replacement_rescue_plan(self.store, self.task.id)
        briefs = [str((i.get("spec") or {}).get("brief") or "") for i in plan]
        want = "jobs/%s/backend/src/config.ts" % self.task.id
        self.assertTrue(
            any(want in b for b in briefs),
            "no redo brief names the exact path %r: %r" % (want, briefs))

    @unittest.skipUnless(shutil.which("python3"),
                         "the run_python tool runs python3, which is not on "
                         "this machine's PATH")
    def test_a_script_writes_into_the_job_folder(self) -> None:
        """THE FIX. run_python runs in the JOB's folder.

        The CWD was the company volume root -- the folder ABOVE the
        workspace -- so a script that built "backend/src/config.ts"
        wrote it where no deliverable ever lives, and the piece was
        judged on a file that does not exist.
        """
        job = job_paths.job_dir(self.cid, self.task.id)
        job.mkdir(parents=True, exist_ok=True)
        ctx = ToolContext(
            role="Programmer", company_id=self.cid, bus=None,
            tasks=self.store, state=_StubState(), meter=None,
            current_task_id=self.task.id)
        out = asyncio.run(_run_python.fn(
            {"code": "open('built.txt', 'w').write('the deliverable')"}, ctx))
        self.assertNotIn("error", out, "the script did not run: %r" % (out,))
        self.assertTrue(
            (job / "built.txt").is_file(),
            "the script wrote its file OUTSIDE the job folder: %r" % (out,))


if __name__ == "__main__":
    unittest.main()
