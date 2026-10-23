"""A failed revision must not strand the job.

v2.2.94.

THE LIVE DEFECT
---------------
The Tico Coffee job (``fd52ea79``) had two change requests in flight.
Both revisions failed -- and the reviewer was RIGHT: the page had been
rewritten instead of edited, which is not the change the customer asked
for.

The job was then left in ``qc_review`` for ever:

* the customer could not ask for another change -- the API refuses
  while a job is running;
* the job was not delivered either, so nothing shipped;
* and the one thing the customer still had, the version they received,
  was sitting in the job folder OVERWRITTEN by the failed attempt.

There was no way out, and the thing the customer still owned was no
longer on disk.

THE RULE
--------
The customer's DELIVERY stands. A failed revision is rolled back: the
last approved version is restored over the job folder, the request is
recorded as failed so the customer can see what happened, and the job
goes back to delivered so the customer can ask again.
"""
from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel.bus import MessageBus  # noqa: E402
from agentkernel.changes import (  # noqa: E402
    STATUS_FAILED, STATUS_WORKING, ChangeRequest, ChangeRequestStore,
    job_folder, store_path, version_dir,
)
from agentkernel.task import Subtask, SubtaskState, Task, TaskState  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402
from agentkernel.tools import ToolContext  # noqa: E402


class _StubState:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []


class _Harness:
    """A DELIVERED job with a change request in flight."""

    def __init__(self, tmp: str, with_change_request: bool = True):
        self.root = Path(tmp)
        self._old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)
        self.cid = "c1"
        self.store = TaskStore(self.root / "tasks.json")
        self.bus = MessageBus(self.root / "messages.jsonl")
        self.bus.set_task_store(self.store)
        self.bus.set_task_lookup(self.store.get)
        self.bus._company_id = self.cid
        self.task = Task.new("job", spec={"brief": "Build the page."},
                              created_by="OWNER")
        self.task.state = TaskState.DELIVERED
        self.store.save(self.task)
        self.sub = Subtask.new(parent_id=self.task.id,
                               assigned_to="Programmer",
                               title="Build the landing page", final=True,
                               spec={"output_path": f"jobs/{self.task.id}/index.html"})
        self.sub.state = SubtaskState.IN_QC
        self.sub.deliverable_path = f"jobs/{self.task.id}/index.html"
        self.store.save_subtask(self.sub)
        self.folder = job_folder(self.cid, self.task.id)
        self.folder.mkdir(parents=True, exist_ok=True)
        # The DELIVERED version: version 1.
        self.v1 = version_dir(self.cid, self.task.id, 1)
        self.v1.mkdir(parents=True, exist_ok=True)
        (self.v1 / "index.html").write_text("<html>APPROVED PAGE</html>",
                                            encoding="utf-8")
        (self.v1 / "styles.css").write_text(".wrap{color:#111}", encoding="utf-8")
        # The live files are the FAILED attempt: a rewrite plus a stray zip.
        (self.folder / "index.html").write_text("<html>REWRITTEN PAGE</html>",
                                                encoding="utf-8")
        (self.folder / "styles.css").write_text(".other{color:#999}",
                                                 encoding="utf-8")
        (self.folder / "index.zip").write_bytes(b"PK\x03\x04stray")
        # The change request that produced the attempt.
        self.crs = ChangeRequestStore(store_path(self.cid))
        self.cr = ChangeRequest(id="cr1", task_id=self.task.id, kind="change",
                                text="centre the hero image",
                                requested_by="OWNER", created_at=1.0,
                                status=STATUS_WORKING, version=2,
                                subtask_id=self.sub.id)
        if with_change_request:
            self.crs.add(self.cr)

    def close(self) -> None:
        try:
            self.bus.close()
        except Exception:  # noqa: BLE001
            pass
        if self._old is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old

    def ctx(self) -> ToolContext:
        return ToolContext(
            role="QC", company_id=self.cid, bus=self.bus, tasks=self.store,
            state=_StubState(), meter=None, current_task_id=self.task.id,
            current_subtask_id=self.sub.id)

    def rule_fail(self, notes: str) -> dict:
        from agentkernel.tools import _qc_verdict
        loop = asyncio.new_event_loop()
        try:
            return loop.run_until_complete(_qc_verdict.fn({
                "verdict": "fail",
                "notes": notes,
                "deliverable_path": f"jobs/{self.task.id}/index.html",
                "subtask_id": self.sub.id,
            }, self.ctx()))
        finally:
            loop.close()


class TestAFailedRevisionIsRolledBack(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.h = _Harness(self._tmp.name)

    def tearDown(self):
        self.h.close()
        self._tmp.cleanup()

    def test_the_delivered_files_are_live_again(self):
        """The customer downloads what they were given, not the failure."""
        self.h.rule_fail("the requested change is not implemented")
        self.assertEqual(
            "<html>APPROVED PAGE</html>",
            (self.h.folder / "index.html").read_text(encoding="utf-8"))
        self.assertEqual(".wrap{color:#111}",
                         (self.h.folder / "styles.css").read_text(encoding="utf-8"))

    def test_the_failed_attempts_own_files_are_removed(self):
        """A stray archive from the failed attempt is not part of the delivery."""
        self.h.rule_fail("the requested change is not implemented")
        self.assertFalse((self.h.folder / "index.zip").exists(),
                         "a file the failed attempt added must not be delivered")

    def test_the_customer_still_has_the_version_they_received(self):
        """Every version the customer received stays downloadable.

        v2.2.100. The snapshot of a FAILED attempt is released -- it was a
        duplicate of the live folder, never a version of its own, and
        leaving it behind made the version counter count the attempt as
        if it were a delivery.

        The version itself is still the customer's: it is LIVE in the job
        folder, which is where the download endpoint serves it from. So
        nothing the customer received is lost -- it is simply not kept
        twice.
        """
        self.h.rule_fail("the requested change is not implemented")
        self.assertEqual("<html>APPROVED PAGE</html>",
                         (self.h.folder / "index.html").read_text(encoding="utf-8"))
        self.assertEqual(".wrap{color:#111}",
                         (self.h.folder / "styles.css").read_text(encoding="utf-8"))
        # The failed attempt's own snapshot is released.
        self.assertFalse(self.h.v1.exists(),
                         "the snapshot of a failed attempt must be released")

    def test_the_request_is_recorded_as_failed_with_the_reason(self):
        """A request left in 'working' for ever is a lie."""
        self.h.rule_fail("the requested change is not implemented")
        cr = self.h.crs.get("cr1")
        self.assertEqual(STATUS_FAILED, cr.status)
        self.assertIn("not implemented", cr.notes)

    def test_the_job_goes_back_to_delivered(self):
        """So the customer can ask again."""
        self.h.rule_fail("the requested change is not implemented")
        self.assertEqual(TaskState.DELIVERED,
                         self.h.store.get(self.h.task.id).state)

    def test_the_verdict_is_still_recorded(self):
        """The rollback does not swallow the reviewer's ruling."""
        out = self.h.rule_fail("the requested change is not implemented")
        self.assertEqual("fail", out.get("verdict"))
        self.assertEqual(SubtaskState.FAILED,
                         self.h.store.get_subtask(self.h.sub.id).state)


class TestAnOrdinaryFailureIsNotARollback(unittest.TestCase):
    """A failed piece is not a failed CHANGE REQUEST."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        # No change request points at this piece: an ordinary failure.
        self.h = _Harness(self._tmp.name, with_change_request=False)
        # An ordinary failure happens on a job that is IN REVIEW, and
        # the job stays there -- the rollback belongs to change requests
        # only.
        task = self.h.store.get(self.h.task.id)
        task.state = TaskState.QC_REVIEW
        self.h.store.save(task)

    def tearDown(self):
        self.h.close()
        self._tmp.cleanup()

    def test_an_ordinary_failure_leaves_the_files_alone(self):
        out = self.h.rule_fail("the page is broken")
        self.assertFalse(out.get("rolled_back"))
        self.assertEqual("<html>REWRITTEN PAGE</html>",
                         (self.h.folder / "index.html").read_text(encoding="utf-8"))

    def test_an_ordinary_failure_does_not_deliver_the_job(self):
        self.h.rule_fail("the page is broken")
        self.assertEqual(TaskState.QC_REVIEW,
                         self.h.store.get(self.h.task.id).state)


class TestTheBootRecoveryRepairsAStrandedJob(unittest.TestCase):
    """A job stranded BEFORE the rule existed is repaired at boot.

    The live Tico Coffee job (``fd52ea79``) is one of these: two
    revisions failed, the reviewer was right both times, and the job
    was left in ``qc_review`` with the customer's delivery overwritten.
    """

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.h = _Harness(self._tmp.name)
        # The revision failed and nobody rolled the job back.
        self.h.sub.state = SubtaskState.FAILED
        self.h.sub.last_notes = ("FAIL -- the requested change is not "
                                  "implemented and the page was rewritten")
        self.h.store.save_subtask(self.h.sub)
        task = self.h.store.get(self.h.task.id)
        task.state = TaskState.QC_REVIEW
        self.h.store.save(task)

    def tearDown(self):
        self.h.close()
        self._tmp.cleanup()

    def test_the_job_is_rolled_back(self):
        from agentkernel.changes import recover_stranded_jobs
        out = recover_stranded_jobs(self.h.cid, self.h.store)
        self.assertEqual(1, len(out))
        self.assertEqual(self.h.task.id, out[0]["task_id"])

    def test_the_delivered_files_are_live_again(self):
        from agentkernel.changes import recover_stranded_jobs
        recover_stranded_jobs(self.h.cid, self.h.store)
        self.assertEqual(
            "<html>APPROVED PAGE</html>",
            (self.h.folder / "index.html").read_text(encoding="utf-8"))
        self.assertFalse((self.h.folder / "index.zip").exists())

    def test_the_request_is_recorded_as_failed(self):
        from agentkernel.changes import recover_stranded_jobs
        recover_stranded_jobs(self.h.cid, self.h.store)
        cr = self.h.crs.get("cr1")
        self.assertEqual(STATUS_FAILED, cr.status)
        self.assertIn("rewritten", cr.notes)

    def test_the_job_goes_back_to_delivered(self):
        from agentkernel.changes import recover_stranded_jobs
        recover_stranded_jobs(self.h.cid, self.h.store)
        self.assertEqual(TaskState.DELIVERED,
                         self.h.store.get(self.h.task.id).state)

    def test_a_job_with_a_live_revision_is_left_alone(self):
        """A revision that is still running is not stranded."""
        from agentkernel.changes import recover_stranded_jobs
        self.h.sub.state = SubtaskState.IN_QC
        self.h.store.save_subtask(self.h.sub)
        out = recover_stranded_jobs(self.h.cid, self.h.store)
        self.assertEqual([], out)
        self.assertEqual(TaskState.QC_REVIEW,
                         self.h.store.get(self.h.task.id).state)


if __name__ == "__main__":
    unittest.main()
