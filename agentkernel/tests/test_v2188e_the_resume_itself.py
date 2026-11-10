"""THE RESUME ITSELF (v2.2.188e, v2.2.187).

Found LIVE on the deployed build, 2026-10-27: the Neuragreet web-app job
(task ``13f6a6c9``) had six correct files on disk and could not ship.

WHAT HAPPENED

``_resume_the_job_in_place`` had no test at all -- no test file in the
suite called it -- so two defects reached the deployed build:

* v2.2.188e. The revive block sat ABOVE the context build, so the
  resume died with ``UnboundLocalError: cannot access local variable
  'ctx'``. The endpoint answered 409 "the kernel could not plan a
  replacement for this job" and the job could not be resumed at all.
* v2.2.187. A plan that dispatched NOTHING was still reported as a
  successful resume, so the job sat in ``in_progress`` with nothing to
  do and nothing to fail it either.

These tests fail on the old tree on the ASSERTION.
"""

from __future__ import annotations

import asyncio
import hashlib
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel import bus, tools  # noqa: E402
from agentkernel.task import Subtask, SubtaskState  # noqa: E402


CID = "cid000000002"


class _Task:
    def __init__(self, spec, task_id="t1"):
        self.spec = spec
        self.id = task_id


class _Store:
    def __init__(self, subs, parent_spec):
        self._subs = list(subs)
        self._parent_spec = parent_spec

    def all_subtasks(self, parent_id=None):
        return list(self._subs)

    def get(self, task_id):
        return _Task(self._parent_spec, task_id)

    def get_subtask(self, sub_id):
        for s in self._subs:
            if s.id == sub_id:
                return s
        return None

    def save_subtask(self, sub):
        self._subs = [s for s in self._subs if s.id != sub.id] + [sub]


class _Bus:
    """The bus, with only what the resume touches."""

    _resume_the_job_in_place = bus.MessageBus._resume_the_job_in_place
    _revive_the_pieces_the_job_still_owes = (
        bus.MessageBus._revive_the_pieces_the_job_still_owes)
    _contract_breaks_on_disk = bus.MessageBus._contract_breaks_on_disk

    def __init__(self, store=None):
        self._task_store = store
        self._company_id = CID

    def _company_id_for(self, task_id):
        return CID

    async def publish(self, message):
        return None

    def lock_plan(self, task_id, plan_record):
        return None


class TestTheResumeItself(unittest.TestCase):
    """The resume plans the work the job still owes."""

    def setUp(self) -> None:
        self._tmp = tempfile.mkdtemp(prefix="v2188e-")
        self._old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = self._tmp
        self.addCleanup(self._restore_env)
        self._job = (Path(self._tmp) / "companies" / CID / "workspace"
                     / "jobs" / "t1")
        self._job.mkdir(parents=True)
        self._parent_spec = {"deliverable_spec": {
            "required_files": ["index.html", "README.md"],
            "no_banned_phrases": ["placeholder"],
        }}

    def _restore_env(self) -> None:
        if self._old is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old

    def _write(self, name, text):
        path = self._job / name
        path.write_text(text, encoding="utf-8")
        return hashlib.sha256(path.read_bytes()).hexdigest()

    def _sub(self, sub_id, path, state, notes="", verdict="", qc_hash="",
             title="a piece", spec=None, created=1.0):
        return Subtask(
            id=sub_id,
            parent_id="t1",
            assigned_to="Programmer",
            title=title,
            spec=spec if spec is not None else {"output_path": path},
            state=state,
            created_at=created,
            updated_at=created,
            deliverable_path=path,
            last_notes=notes,
            last_verdict=verdict,
            qc_file_hash=qc_hash,
        )

    def _resume(self, subs, dispatch=True):
        """Run the resume with a plan that is recorded, not submitted."""
        store = _Store(subs, self._parent_spec)
        seen = {}

        class _Plan:
            async def fn(self, args, ctx):
                seen["plan"] = args.get("subtasks") or []
                if dispatch:
                    return {"dispatched": ["new1"], "deferred": [],
                            "refused": []}
                return {"dispatched": [], "deferred": [],
                        "refused": [{"subtask_id": "new1"}]}

        real = tools._submit_plan
        tools._submit_plan = _Plan()
        self.addCleanup(lambda: setattr(tools, "_submit_plan", real))
        b = _Bus(store)
        loop = asyncio.new_event_loop()
        try:
            ok = loop.run_until_complete(
                b._resume_the_job_in_place("t1", store))
        finally:
            loop.close()
        return ok, seen.get("plan") or [], store

    def test_the_resume_plans_the_work_the_job_owes(self) -> None:
        """A rejected file that is still on disk is owed a replacement.

        v2.2.225. AND THE FILES NO PIECE OWNS ARE OWED TOO.

        The job declares ``index.html`` and ``README.md``. The rejected
        ``index.html`` gets its replacement. ``README.md`` has NO piece
        at all, so nobody is working on it: it is OWED, and a resume that
        leaves it owed is a resume that leaves the customer waiting.
        """
        digest = self._write("index.html", "<html>old</html>")
        sub = self._sub("p1", "jobs/t1/index.html",
                        SubtaskState.SUPERSEDED,
                        notes="FAIL - the manifest is not linked",
                        verdict="fail", qc_hash=digest)
        ok, plan, store = self._resume([sub])
        self.assertTrue(ok, "the job must resume")
        paths = sorted(p.get("output_path") for p in plan)
        self.assertEqual(
            ["jobs/t1/README.md", "jobs/t1/index.html"], paths,
            "the resume must plan the replacement AND the owed file")
        self.assertEqual(SubtaskState.FAILED, store.get_subtask("p1").state)

    def test_the_resume_plans_the_contract_break_too(self) -> None:
        """v2.2.225. The broken file gets planned, and so does the file
        NO PIECE OWNS -- ``index.html`` here."""
        self._write("README.md", "The sponsor slot is a placeholder.\n")
        sub = self._sub("p2", "jobs/t1/README.md", SubtaskState.PASSED,
                        notes="the README reads well")
        ok, plan, store = self._resume([sub])
        self.assertTrue(ok)
        paths = sorted(p.get("output_path") for p in plan)
        self.assertEqual(
            ["jobs/t1/README.md", "jobs/t1/index.html"], paths,
            "the resume must plan the contract break AND the owed file")

    def test_a_resume_that_dispatches_nothing_is_not_a_resume(self) -> None:
        """v2.2.187: the job must not hang in in_progress for ever."""
        digest = self._write("index.html", "<html>old</html>")
        sub = self._sub("p1", "jobs/t1/index.html",
                        SubtaskState.SUPERSEDED, notes="FAIL - old",
                        verdict="fail", qc_hash=digest)
        ok, _plan, _store = self._resume([sub], dispatch=False)
        self.assertFalse(ok,
                         "a plan that dispatched nothing did not resume the "
                         "job, and the job must be allowed to fail")


if __name__ == "__main__":
    unittest.main()
