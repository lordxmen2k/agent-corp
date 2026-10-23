"""The CHANGES contract must carry the path the deliverable endpoint serves (v2.2.88).

The dashboard used to build the download path itself, from the on-disk
layout: ``jobs/<task>/.versions/v<n>/<file>``. That is a LAYOUT, not a
CONTRACT -- and a layout is a private detail of the kernel's storage
that changes when the storage changes.

So the contract now carries ``workspace_path``: the path the deliverable
endpoint serves, for every file of every version. The dashboard asks
for that path and never has to know where anything is kept.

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

from agentkernel import changes as changes_contract  # noqa: E402
from agentkernel.task import Subtask, SubtaskState, Task, TaskState  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402


class TestTheVersionContract(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.cid = "c1"
        self._old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)

        company = self.root / "companies" / self.cid
        company.mkdir(parents=True, exist_ok=True)
        folder = changes_contract.job_folder(self.cid, "job-1")
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "index.html").write_text("<html>v1</html>", encoding="utf-8")
        (folder / "styles.css").write_text("body{}", encoding="utf-8")

        store = TaskStore(company / "tasks.json")
        self.task = Task.new("job-1", spec={}, created_by="test")
        self.task.state = TaskState.DELIVERED
        store.save(self.task)
        sub = Subtask.new(self.task.id, "Programmer", "the page", {}, final=True)
        sub.state = SubtaskState.PASSED
        sub.deliverable_path = "jobs/job-1/index.html"
        store.save_subtask(sub)

    def tearDown(self) -> None:
        if self._old is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old

    def test_the_live_version_carries_the_served_path(self) -> None:
        """THE DEFECT: the dashboard had to guess where the file was."""
        versions = changes_contract.list_versions(self.cid, "job-1")
        live = [v for v in versions if v["live"]]
        self.assertEqual(1, len(live))
        files = {f["path"]: f for f in live[0]["files"]}
        self.assertIn("index.html", files)
        self.assertEqual(
            "jobs/job-1/index.html", files["index.html"]["workspace_path"],
            "the contract does not carry the path the deliverable endpoint "
            "serves, so the dashboard has to know the on-disk layout")

    def test_a_snapshot_carries_the_served_path(self) -> None:
        """An old version stays downloadable -- through the same path."""
        changes_contract.snapshot_version(self.cid, "job-1", 1)
        versions = changes_contract.list_versions(self.cid, "job-1")
        snaps = [v for v in versions if not v["live"]]
        self.assertTrue(snaps, "the snapshot is missing")
        files = {f["path"]: f for f in snaps[0]["files"]}
        self.assertIn("index.html", files)
        self.assertEqual(
            "jobs/job-1/.versions/v1/index.html",
            files["index.html"]["workspace_path"],
            "a superseded version's served path is not in the contract")

    def test_the_json_the_api_returns_carries_it(self) -> None:
        """The API sends what the kernel decided -- verbatim."""
        payload = {"versions": changes_contract.list_versions(self.cid,
                                                              "job-1")}
        text = json.dumps(payload)
        self.assertIn("workspace_path", text,
                      "the versions payload lost the served path on the way "
                      "out")


if __name__ == "__main__":
    unittest.main()
