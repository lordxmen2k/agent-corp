"""A failure a LATER request has superseded is HISTORY (v2.2.112).

Live symptom: the Tico Coffee job (``fd52ea79``) has five change
requests. The oldest (``2154ab31``) failed; the newest (``d00b5552``)
SHIPPED -- the grounded change, version 2, with the new stylesheet on
disk.

Then the control plane was recreated, the company restarted, and the
boot recovery ran. It walked the change requests from the OLDEST,
found the failed one, judged the job "stranded", and RESTORED VERSION 1
over the shipped version 2:

    a failed revision was rolled back on fd52ea79: the delivered
    version 1 is live again (5 files restored)

So the customer's change was gone, the version-1 snapshot was released
with it, and the folder was back to the version they had already been
superseded on.

The rule: the rollback restores the version the customer was given when
the request opened. If the job has moved on since, that version is not
the customer's any more -- and restoring it throws their delivery away.
So only the job's LATEST change request may be rolled back.

These tests fail on the old code.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel.changes import (  # noqa: E402
    STATUS_FAILED,
    STATUS_WORKING,
    ChangeRequest,
    ChangeRequestStore,
    job_folder,
    recover_stranded_jobs,
    rollback_failed_change,
    store_path,
    version_dir,
)
from agentkernel.task import Subtask, SubtaskState, Task, TaskState  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402

V1 = "<html>VERSION 1</html>"
V2 = "<html>VERSION 2 - the shipped change</html>"


class TestASupersededFailureIsHistory(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self._old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)

        self.cid = "c1"
        self.store = TaskStore(self.root / "tasks.json")
        self.task = Task.new("job", spec={"brief": "Build the page."},
                             created_by="OWNER")
        self.task.state = TaskState.IN_PROGRESS
        self.store.save(self.task)

        self.folder = job_folder(self.cid, self.task.id)
        self.folder.mkdir(parents=True, exist_ok=True)
        v1 = version_dir(self.cid, self.task.id, 1)
        v1.mkdir(parents=True, exist_ok=True)
        (v1 / "index.html").write_text(V1, encoding="utf-8")
        # The live files are the SHIPPED version 2.
        (self.folder / "index.html").write_text(V2, encoding="utf-8")

        # The OLD failed request, with its failed piece.
        self.old_sub = Subtask.new(self.task.id, "Programmer", "old change",
                                   {}, final=True)
        self.old_sub.state = SubtaskState.FAILED
        self.store.save_subtask(self.old_sub)

        # The NEW request, which shipped.
        self.new_sub = Subtask.new(self.task.id, "Programmer", "new change",
                                   {}, final=True)
        self.new_sub.state = SubtaskState.PASSED
        self.store.save_subtask(self.new_sub)

        self.crs = ChangeRequestStore(store_path(self.cid))
        self.crs.add(ChangeRequest(
            id="cr-old", task_id=self.task.id, kind="change",
            text="the first change", requested_by="OWNER", created_at=1.0,
            status=STATUS_FAILED, version=2, subtask_id=self.old_sub.id))
        self.crs.add(ChangeRequest(
            id="cr-new", task_id=self.task.id, kind="change",
            text="the change that shipped", requested_by="OWNER",
            created_at=2.0, status=STATUS_WORKING, version=2,
            subtask_id=self.new_sub.id))

    def tearDown(self) -> None:
        if self._old is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old

    def test_the_shipped_version_is_not_rolled_back(self):
        """THE DEFECT: version 1 was restored over the shipped version 2."""
        out = recover_stranded_jobs(self.cid, self.store)
        self.assertEqual(
            [], out,
            "the job was rolled back: the shipped version was overwritten")
        self.assertEqual(
            (self.folder / "index.html").read_text(encoding="utf-8"), V2,
            "the shipped version must still be on disk")

    def test_the_snapshot_of_the_delivered_version_is_kept(self):
        """The rollback released the snapshot, so the customer lost it."""
        recover_stranded_jobs(self.cid, self.store)
        v1 = version_dir(self.cid, self.task.id, 1)
        self.assertTrue(v1.is_dir(), "version 1 must still be downloadable")
        self.assertEqual((v1 / "index.html").read_text(encoding="utf-8"), V1)

    def test_the_latest_request_is_still_rolled_back(self):
        """THE OLD CASE: the only failed request is rolled back."""
        # Remove the newer request: the failed one is now the latest.
        store_path(self.cid).write_text(
            json.dumps({"change_requests": [
                {"id": "cr-old", "task_id": self.task.id, "kind": "change",
                 "text": "the first change", "requested_by": "OWNER",
                 "created_at": 1.0, "status": STATUS_FAILED, "version": 2,
                 "subtask_id": self.old_sub.id}]}), encoding="utf-8")
        self.crs = ChangeRequestStore(store_path(self.cid))
        out = recover_stranded_jobs(self.cid, self.store)
        self.assertEqual(1, len(out), "the stranded job was not rolled back")
        self.assertEqual(
            (self.folder / "index.html").read_text(encoding="utf-8"), V1,
            "the delivered version must be back")

    def test_the_rollback_refuses_a_superseded_request(self):
        """The one rollback is the guard, so every caller is protected."""
        out = rollback_failed_change(
            self.cid, self.task.id, self.old_sub.id,
            "the revision failed", tasks=self.store)
        self.assertIsNone(
            out, "a superseded failure must not be rolled back")
        self.assertEqual(
            (self.folder / "index.html").read_text(encoding="utf-8"), V2)


if __name__ == "__main__":
    unittest.main()
