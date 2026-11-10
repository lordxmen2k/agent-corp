"""A JOB THE CUSTOMER ASKS TO RESUME IS NOT ABANDONED (v2.2.206).

THE BUG (live, 2026-10-27).

The Neuragreet job ``13f6a6c9`` was abandoned:

    task abandoned: task=13f6a6c9 barrier=4afae0e4 timeouts=3 >= cap;
    stopping auto-delegation. User must re-submit or escalate.

and could not be resumed:

    409 -- the kernel could not plan a replacement for this job

The abandonment flag refuses every tool call on the task, and the plan
the resume submits IS a tool call. So the customer could not pick the
job back up -- after 815 pieces of work -- and was told to re-submit
the brief.

THE FIX.

The customer's resume lifts the abandonment, and the barrier timeout
counter with it (the counter is what abandoned the job; leaving it at
three abandons the job again at the next slow advisor).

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

CID = "cd08aa95e7e7"


class _Task:
    def __init__(self, spec, task_id):
        self.id = task_id
        self.spec = spec


class _Store:
    """A store with only what the resume touches."""

    def __init__(self, subs, spec):
        self._subs = list(subs)
        self._spec = spec

    def all_subtasks(self, parent_id=None):
        return list(self._subs)

    def get(self, task_id):
        return _Task(self._spec, task_id)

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

    def __init__(self, store=None, abandoned=False, timeouts=0):
        self._task_store = store
        self._company_id = CID
        self._task_abandoned = {"t1": True} if abandoned else {}
        self._barrier_timeout_count = {"t1": timeouts} if abandoned else {}
        self.saved = 0

    def _company_id_for(self, task_id):
        return CID

    async def publish(self, message):
        return None

    def lock_plan(self, task_id, plan_record):
        return None

    def _save_state(self):
        self.saved += 1


class TestTheResumeLiftsTheAbandonment(unittest.TestCase):
    """v2.2.206. THE CUSTOMER'S ASK IS THE ANSWER."""

    def setUp(self) -> None:
        self._tmp = tempfile.mkdtemp(prefix="v2206-")
        self._old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = self._tmp
        self.addCleanup(self._restore_env)
        self._job = (Path(self._tmp) / "companies" / CID / "workspace"
                     / "jobs" / "t1")
        self._job.mkdir(parents=True)
        self._spec = {"deliverable_spec": {
            "required_files": ["index.html"],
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

    def _sub(self, sub_id, path, state, notes="", verdict="", qc_hash=""):
        return Subtask(
            id=sub_id, parent_id="t1", assigned_to="Programmer",
            title="a piece", spec={"output_path": path}, state=state,
            created_at=1.0, updated_at=1.0, deliverable_path=path,
            last_notes=notes, last_verdict=verdict, qc_file_hash=qc_hash,
        )

    def _resume(self, b, store):
        class _Plan:
            async def fn(self, args, ctx):
                return {"dispatched": ["new1"], "deferred": [], "refused": []}

        real = tools._submit_plan
        tools._submit_plan = _Plan()
        self.addCleanup(lambda: setattr(tools, "_submit_plan", real))
        loop = asyncio.new_event_loop()
        try:
            return loop.run_until_complete(
                b._resume_the_job_in_place("t1", store))
        finally:
            loop.close()

    def test_the_resume_lifts_the_abandonment(self) -> None:
        """The customer asked for the job to carry on."""
        digest = self._write("index.html", "<html>old</html>")
        sub = self._sub("p1", "jobs/t1/index.html", SubtaskState.SUPERSEDED,
                        notes="FAIL - the manifest is not linked",
                        verdict="fail", qc_hash=digest)
        store = _Store([sub], self._spec)
        b = _Bus(store, abandoned=True, timeouts=3)
        self.assertTrue(b.is_task_abandoned("t1")
                        if hasattr(b, "is_task_abandoned") else True)
        ok = self._resume(b, store)
        self.assertTrue(ok, "the job must resume")
        self.assertNotIn("t1", b._task_abandoned,
                         "the job is still abandoned after the resume")

    def test_the_resume_clears_the_barrier_timeout_counter(self) -> None:
        """The counter is what abandoned the job.

        Leaving it at three would abandon the job again at the next slow
        advisor -- and this time the customer has already paid twice.
        """
        digest = self._write("index.html", "<html>old</html>")
        sub = self._sub("p1", "jobs/t1/index.html", SubtaskState.SUPERSEDED,
                        notes="FAIL - the manifest is not linked",
                        verdict="fail", qc_hash=digest)
        store = _Store([sub], self._spec)
        b = _Bus(store, abandoned=True, timeouts=3)
        self._resume(b, store)
        self.assertEqual(b._barrier_timeout_count.get("t1", 0), 0,
                         "the barrier timeout counter was not cleared")

    def test_a_job_that_was_not_abandoned_is_untouched(self) -> None:
        digest = self._write("index.html", "<html>old</html>")
        sub = self._sub("p1", "jobs/t1/index.html", SubtaskState.SUPERSEDED,
                        notes="FAIL - the manifest is not linked",
                        verdict="fail", qc_hash=digest)
        store = _Store([sub], self._spec)
        b = _Bus(store, abandoned=False, timeouts=0)
        self.assertTrue(self._resume(b, store), "the job must resume")
        self.assertEqual(b._task_abandoned, {})

    def test_the_lift_is_saved(self) -> None:
        """The flag is persisted, so a restart does not bring it back."""
        digest = self._write("index.html", "<html>old</html>")
        sub = self._sub("p1", "jobs/t1/index.html", SubtaskState.SUPERSEDED,
                        notes="FAIL - the manifest is not linked",
                        verdict="fail", qc_hash=digest)
        store = _Store([sub], self._spec)
        b = _Bus(store, abandoned=True, timeouts=3)
        self._resume(b, store)
        self.assertGreater(b.saved, 0,
                           "the lifted abandonment was not saved")


if __name__ == "__main__":
    unittest.main()
