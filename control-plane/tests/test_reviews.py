"""THE REJECTION COMES WITH THE EXPLANATION (v2.2.205).

The customer asked:

    "do rejections come with explanations so they can be fixed?"

So the product has to answer that ON THE JOB: which file was rejected,
what the reviewer said, and that the work is still open.

These tests fail on the old tree on the ASSERTION -- the module did not
exist.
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

TASK = "13f6a6c9-28f1-4211-82da-9377e943441a"
VERDICT = ("FAIL - the README says 'placeholder' in the install section. "
           "Remove the word; the rubric bans it.")


def _piece(pid, state="failed", output="README.md", notes="",
           qc_feedback="", revision_of=""):
    spec = {"output_path": "jobs/%s/%s" % (TASK, output)}
    if qc_feedback:
        spec["qc_feedback"] = qc_feedback
    if revision_of:
        spec["revision_of"] = revision_of
    piece = {"id": pid, "parent_id": TASK, "title": output,
             "assigned_to": "Report Writer", "state": state,
             "revision_count": 0, "updated_at": 1.0, "spec": spec}
    if notes:
        piece["last_notes"] = notes
    return piece


class TestTheRejectionComesWithTheExplanation(unittest.TestCase):
    """v2.2.205. WHAT THE CUSTOMER IS SHOWN."""

    def _run(self, pieces):
        with tempfile.TemporaryDirectory() as tmp:
            store = Path(tmp) / "subtasks.json"
            store.write_text(json.dumps({"subtasks": pieces}),
                             encoding="utf-8")
            with mock.patch("app.thread_activity.resolve_legacy_binding",
                            return_value=("cd08aa95e7e7", TASK)), \
                 mock.patch("app.thread_activity._resolve_legacy_file",
                            return_value=str(store)):
                return reviews.thread_reviews("thread-1")

    def test_a_rejected_file_carries_the_reviewers_notes(self):
        out = self._run([_piece("aaa", notes=VERDICT)])
        self.assertEqual(len(out["files"]), 1)
        entry = out["files"][0]
        self.assertEqual(entry["file"], "README.md")
        self.assertEqual(entry["verdict"], "rejected")
        self.assertEqual(entry["notes"], VERDICT)
        self.assertTrue(entry["has_notes"])
        self.assertEqual(out["rejected"], 1)

    def test_the_notes_are_read_down_the_revision_chain(self):
        out = self._run([
            _piece("aaa", notes=VERDICT),
            _piece("bbb", revision_of="aaa"),
        ])
        # The revision owns the file now, and the notes still travel.
        self.assertEqual(len(out["files"]), 1)
        self.assertEqual(out["files"][0]["notes"], VERDICT)

    def test_a_superseded_piece_is_not_the_one_that_owns_the_file(self):
        out = self._run([
            _piece("aaa", state="superseded", notes=VERDICT),
            _piece("bbb", revision_of="aaa"),
        ])
        self.assertEqual(len(out["files"]), 1)
        self.assertEqual(out["files"][0]["notes"], VERDICT)

    def test_a_rejection_without_notes_says_so(self):
        out = self._run([_piece("aaa")])
        entry = out["files"][0]
        self.assertEqual(entry["verdict"], "rejected")
        self.assertEqual(entry["notes"], "")
        self.assertFalse(entry["has_notes"])

    def test_an_accepted_file_is_accepted(self):
        out = self._run([_piece("aaa", state="passed", output="styles.css")])
        self.assertEqual(out["files"][0]["verdict"], "passed")
        self.assertEqual(out["passed"], 1)
        self.assertEqual(out["rejected"], 0)

    def test_each_file_is_listed_once(self):
        out = self._run([
            _piece("aaa", output="index.html", state="passed"),
            _piece("bbb", output="README.md", notes=VERDICT),
            _piece("ccc", output="app.js", state="passed"),
        ])
        names = sorted(f["file"] for f in out["files"])
        self.assertEqual(names, ["README.md", "app.js", "index.html"])

    def test_a_job_with_no_pieces_says_so(self):
        out = self._run([])
        self.assertEqual(out["files"], [])
        self.assertTrue(out["note"])

    def test_the_rejected_files_come_first(self):
        out = self._run([
            _piece("aaa", output="index.html", state="passed"),
            _piece("bbb", output="README.md", notes=VERDICT),
        ])
        self.assertEqual(out["files"][0]["verdict"], "rejected")

    def test_an_accepted_file_carries_no_notes(self):
        """v2.2.205. THE NOTES BELONG TO A REJECTION.

        A piece carries the notes of the LAST time it was rejected. Put
        under a file marked "passed" they read as a verdict on the file
        the customer is holding -- and they are not, they are history.
        """
        out = self._run([
            _piece("aaa", output="styles.css", state="passed",
                   notes="FAIL - styles.css does not match index.html"),
        ])
        entry = out["files"][0]
        self.assertEqual(entry["verdict"], "passed")
        self.assertEqual(entry["notes"], "",
                         "an accepted file is showing a stale rejection")
        self.assertFalse(entry["has_notes"])

    def test_a_file_that_is_still_open_keeps_its_notes(self):
        out = self._run([
            _piece("aaa", output="index.html", state="running", notes=VERDICT),
        ])
        self.assertEqual(out["files"][0]["notes"], VERDICT)
        self.assertEqual(out["open"], 1)


if __name__ == "__main__":
    unittest.main()
