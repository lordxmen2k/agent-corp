"""A job that ships ships PROPERLY (v2.2.113, v2.2.114).

Two live defects, one rule: a SHIP rebuilds the package and closes the
change request that asked for it.

v2.2.113 -- a request left open while its job is delivered.

The grounded change (``d00b5552``) was made and the QC passed it, and
then the boot recovery rolled it back (v2.2.112). The request stayed
"working" with its work gone: the customer could not ask for anything
else, and the next change would be told it produced version 3 -- a
version that does not exist.

v2.2.114 -- the operator's release.

The customer approved the change from the dashboard, and the archive
they downloaded still held the version BEFORE their change, because the
release endpoint set the state and stopped. The request stayed
"working" for ever.

These tests fail on the old code.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel.changes import (  # noqa: E402
    STATUS_DONE,
    STATUS_FAILED,
    STATUS_WORKING,
    ChangeRequest,
    ChangeRequestStore,
    job_folder,
    recover_stranded_jobs,
    store_path,
)
from agentkernel.task import Subtask, SubtaskState, Task, TaskState  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402

try:
    from agentkernel.tools import ship_task
except ImportError:  # pragma: no cover - the old code has no such function
    ship_task = None  # type: ignore[assignment]

CSS_V1 = ".hero-cta {\n  margin: 0;\n}\n"
CSS_V2 = ".hero-cta {\n  margin: 0;\n  width: 100%;\n}\n"


class _ShipCase(unittest.TestCase):
    """A job with a change request in flight."""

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
        (self.folder / "index.html").write_text("<html>page</html>",
                                                encoding="utf-8")
        (self.folder / "styles.css").write_text(CSS_V1, encoding="utf-8")
        self.sub = Subtask.new(self.task.id, "Programmer", "the change", {},
                               final=True)
        self.sub.state = SubtaskState.PASSED
        self.sub.deliverable_path = f"jobs/{self.task.id}/index.html"
        self.store.save_subtask(self.sub)
        self.crs = ChangeRequestStore(store_path(self.cid))
        self.crs.add(ChangeRequest(
            id="cr-1", task_id=self.task.id, kind="change",
            text="add width: 100% to .hero-cta", requested_by="OWNER",
            created_at=1.0, status=STATUS_WORKING, version=2,
            subtask_id=self.sub.id))

    def tearDown(self) -> None:
        if self._old is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old

    def _ctx(self) -> SimpleNamespace:
        return SimpleNamespace(company_id=self.cid, tasks=self.store)

    def _request(self, cr_id: str = "cr-1") -> dict:
        raw = json.loads(store_path(self.cid).read_text(encoding="utf-8"))
        items = raw.get("change_requests", raw)
        if isinstance(items, dict):
            items = list(items.values())
        for item in items:
            if str(item.get("id")) == cr_id:
                return item
        return {}


class TestARequestLeftOpenIsClosed(_ShipCase):
    def test_a_request_left_open_on_a_delivered_job_is_closed(self):
        """THE DEFECT: the request stayed "working" for ever."""
        self.task.state = TaskState.DELIVERED
        self.store.save(self.task)
        recover_stranded_jobs(self.cid, self.store)
        cr = self._request()
        self.assertEqual(
            STATUS_FAILED, cr.get("status"),
            "the request must be closed: nobody is working on it, and it "
            "must not consume a version number")
        self.assertIn("rolled back", str(cr.get("notes") or "").lower(),
                      "the note must say what happened")

    def test_a_request_whose_version_shipped_is_closed_as_done(self):
        """THE OLD CASE: the version shipped, so the request is done."""
        self.crs.add(ChangeRequest(
            id="cr-0", task_id=self.task.id, kind="change",
            text="the change that shipped", requested_by="OWNER",
            created_at=0.5, status=STATUS_DONE, version=2,
            subtask_id=self.sub.id))
        self.task.state = TaskState.DELIVERED
        self.store.save(self.task)
        recover_stranded_jobs(self.cid, self.store)
        self.assertEqual(STATUS_DONE, self._request().get("status"))


class TestAShipIsAShip(_ShipCase):
    def test_the_release_rebuilds_the_package(self):
        """THE DEFECT: the archive did not carry the change."""
        self.assertIsNotNone(
            ship_task,
            "the kernel has no ONE way to ship a job: every path does it "
            "differently, and the operator's release did not ship at all")
        (self.folder / "styles.css").write_text(CSS_V2, encoding="utf-8")
        out = ship_task(self._ctx(), self.task.id, TaskState.DELIVERED,
                        note="approved by the customer")
        self.assertNotIn("error", out)
        archive = self.folder / "deliverable.zip"
        self.assertTrue(archive.is_file(),
                        "the release must rebuild the archive the customer "
                        "downloads")
        with zipfile.ZipFile(archive) as zf:
            css = zf.read("styles.css").decode("utf-8")
        self.assertIn("width: 100%", css,
                      "the archive must carry the change the customer "
                      "approved")

    def test_the_release_closes_the_change_request(self):
        """THE DEFECT: the request stayed "working" for ever."""
        self.assertIsNotNone(ship_task, "the kernel has no ONE ship path")
        ship_task(self._ctx(), self.task.id, TaskState.DELIVERED,
                  note="approved by the customer")
        self.assertEqual(
            STATUS_DONE, self._request().get("status"),
            "the request that asked for this version must be closed")


if __name__ == "__main__":
    unittest.main()
