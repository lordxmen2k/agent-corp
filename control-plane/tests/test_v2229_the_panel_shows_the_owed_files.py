"""THE PANEL SHOWS THE FILES THE JOB OWES (v2.2.229).

THE LIVE INCIDENT (LumiGreet job 69d124c5, measured on the v2.2.223
build).

The customer's panel listed the files the LIVE pieces own. A declared
file that NO piece owned -- ``app.js``, whose every piece was
superseded -- was therefore invisible: the customer saw a set with a
hole in it and nothing on the panel said a word about it.

So a declared file that no piece owns is OWED, and the panel says so in
the same words as every other line.

These tests fail on the old tree on the ASSERTION.
"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "agentkernel"))
sys.path.insert(0, str(ROOT / "control-plane"))

from app import reviews  # noqa: E402

TASK = "69d124c5-3dad-42fe-b6af-f4457d34d3fe"
FILES = ["index.html", "app.js", "styles.css"]


def _piece(pid, state="passed", output="index.html"):
    return {
        "id": pid, "parent_id": TASK, "title": output,
        "assigned_to": "Programmer", "state": state, "revision_count": 0,
        "updated_at": 1.0,
        "spec": {"output_path": "jobs/%s/%s" % (TASK, output)},
    }


class TestTheOwedFilesAreOnThePanel(unittest.TestCase):
    """v2.2.229. WHAT THE CUSTOMER IS SHOWN."""

    def _run(self, pieces, files=FILES):
        with tempfile.TemporaryDirectory() as tmp:
            subs = Path(tmp) / "subtasks.json"
            subs.write_text(json.dumps({"subtasks": pieces}), encoding="utf-8")
            tasks = Path(tmp) / "tasks.json"
            tasks.write_text(json.dumps({"tasks": [{
                "id": TASK,
                "spec": {"deliverable_spec": {"required_files": files}},
            }]}), encoding="utf-8")

            def _resolve(_legacy_id: str, name: str) -> str:
                return str(subs if name == "subtasks.json" else tasks)

            with mock.patch("app.thread_activity.resolve_legacy_binding",
                            return_value=("cd08aa95e7e7", TASK)), \
                 mock.patch("app.thread_activity._resolve_legacy_file",
                            side_effect=_resolve):
                return reviews.thread_reviews("thread-1")

    def test_a_file_no_piece_owns_is_owed(self):
        out = self._run([_piece("aaa", output="index.html"),
                         _piece("bbb", output="styles.css")])
        owed = [f for f in out["files"] if f["verdict"] == "owed"]
        self.assertEqual(["app.js"], [f["file"] for f in owed],
                         "app.js is declared and no piece owns it: the "
                         "customer has to be told")
        self.assertIn("no piece of the job owns it", owed[0]["notes"])

    def test_a_file_a_piece_owns_is_not_owed(self):
        out = self._run([_piece("aaa", output="index.html"),
                         _piece("bbb", output="styles.css"),
                         _piece("ccc", output="app.js")])
        owed = [f for f in out["files"] if f["verdict"] == "owed"]
        self.assertEqual([], owed)

    def test_a_superseded_piece_does_not_own_the_file(self):
        """The live case: every piece of app.js was superseded."""
        out = self._run([_piece("aaa", output="index.html"),
                         _piece("bbb", output="styles.css"),
                         _piece("ccc", state="superseded", output="app.js")])
        owed = [f for f in out["files"] if f["verdict"] == "owed"]
        self.assertEqual(["app.js"], [f["file"] for f in owed])

    def test_an_owed_file_is_open_work(self):
        out = self._run([_piece("aaa", output="index.html"),
                         _piece("bbb", output="styles.css")])
        self.assertEqual(1, out["open"],
                         "the owed file is work the customer is waiting for")
        self.assertEqual(1, out["owed"])

    def test_a_job_with_no_declared_files_owes_nothing(self):
        out = self._run([_piece("aaa", output="index.html")], files=[])
        self.assertEqual([], [f for f in out["files"] if f["verdict"] == "owed"])


if __name__ == "__main__":
    unittest.main()
