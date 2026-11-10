"""THE NOTES MUST DESCRIBE THE FILE ON DISK (v2.2.237).

Found LIVE on the deployed build, 2026-10-28: the Neuragreet web-app job
(13f6a6c9) had six files on disk and could not ship.

WHAT HAPPENED

A piece's ``spec.qc_feedback`` is INHERITED: it is the reviewer's verdict
on the version that piece REVISES. So a chain of revisions carries one
verdict down every generation -- and it describes a version of the file
that stopped existing generations ago.

The Programmer was asked to redo ``app.js`` with the reviewer's notes::

    1) app.js IS MISSING FROM THE JOB FOLDER. The kernel manifest lists
       exactly three files: conversation.jsonl, index.html, styles.css.

while app.js sat on disk with seventeen thousand bytes, and the notes
came from a review of a set that had no app.js in it at all. The worker
could not reconcile the notes with the disk, so it spent a whole turn
LOOKING for the truth -- fourteen reads: the verdict file, the brief
extract, the package manifest, the stylesheet twice, the script in three
slices, the conversation log -- and wrote nothing. The job could neither
ship nor fail.

The reviewer's OWN last verdict on the file was four small, correct
defects ("#pause-btn aria-pressed is never updated; el.authStatus and
el.authDetail are the same element; reduceMotion is computed and never
used"). The worker was never told those.

So the notes for a file are the reviewer's own last verdict on that file
-- and when the file on disk has been rewritten since, the notes say so,
because a worker told to "fix the notes" against a file that has already
moved on will go looking for the truth instead of writing.

These tests fail on the old tree on the ASSERTION.
"""

from __future__ import annotations

import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel import paths  # noqa: E402
from agentkernel.task import Subtask, SubtaskState  # noqa: E402

TASK = "task0000000237"
OLD_VERDICT = ("FAIL - the page never links the web manifest and the "
                "sign-in notice contradicts the demo mode.")
NEW_VERDICT = ("The redo is close: four defects remain. (1) "
                "#pause-btn aria-pressed is never updated. (2) "
                "el.authStatus and el.authDetail are the same element.")
INHERITED = ("FAIL - app.js IS MISSING FROM THE JOB FOLDER. The kernel "
             "manifest lists exactly three files.")


class _Store:
    def __init__(self, subs):
        self._subs = list(subs)

    def all_subtasks(self, parent_id=None):
        return list(self._subs)


def _piece(pid: str, notes: str = "", qc_feedback: str = "",
           revision_of: str = "", verdict: str = "",
           file_name: str = "index.html", created_at: float = 0.0,
           judged: str = "") -> Subtask:
    spec = {"output_path": "jobs/%s/%s" % (TASK, file_name)}
    if qc_feedback:
        spec["qc_feedback"] = qc_feedback
    if revision_of:
        spec["revision_of"] = revision_of
    now = created_at or time.time()
    sub = Subtask(id=pid, parent_id=TASK, title=file_name,
                  assigned_to="Programmer", state=SubtaskState.FAILED,
                  created_at=now, updated_at=now, spec=spec)
    sub.last_notes = notes
    sub.last_verdict = verdict
    sub.qc_file_hash = judged
    return sub


class TestTheNotesDescribeTheFileOnDisk(unittest.TestCase):
    """v2.2.237. THE NOTES MUST DESCRIBE THE FILE ON DISK."""

    def _chain(self):
        # The reviewer rejected the file. These are ITS notes.
        old = _piece("piece-old", notes=OLD_VERDICT, verdict="fail",
                     created_at=1000.0, judged="hash-old")
        # The reviewer looked again and said something else. That is the
        # reviewer's LAST verdict on this file.
        new = _piece("piece-new", notes=NEW_VERDICT, verdict="fail",
                     created_at=2000.0, judged="hash-new")
        # The revision. It carries the verdict INHERITED from a review of
        # a version that stopped existing, and it has no verdict of its
        # own. This is the piece the live worker got.
        rev = _piece("piece-rev", qc_feedback=INHERITED,
                     revision_of="piece-old", created_at=3000.0)
        return _Store([old, new, rev]), old, new, rev

    def test_the_notes_are_the_reviewers_own_last_verdict(self):
        store, _old, _new, rev = self._chain()
        notes = paths.piece_redo_notes(store, TASK, "piece-rev")
        self.assertIn("aria-pressed", notes,
                      "the worker must be told the reviewer's own last "
                      "verdict on the file")
        self.assertNotIn("IS MISSING FROM THE JOB FOLDER", notes,
                         "an inherited verdict about a version that stopped "
                         "existing must not be handed to the worker")

    def test_the_pure_reader_agrees(self):
        store, _old, _new, rev = self._chain()
        notes = paths.notes_for_piece(
            [p for p in store.all_subtasks()], "piece-rev")
        self.assertIn("aria-pressed", notes)

    def test_a_file_that_has_not_changed_gets_no_warning(self):
        store, _old, _new, rev = self._chain()
        notes = paths.piece_redo_notes(store, TASK, "piece-rev",
                                       current_hash="hash-new")
        self.assertNotIn("NOT THE VERSION THESE NOTES WERE WRITTEN ABOUT",
                         notes,
                         "the file on disk IS the version the reviewer "
                         "judged -- there is nothing to warn about")

    def test_a_file_that_has_changed_says_so(self):
        store, _old, _new, rev = self._chain()
        notes = paths.piece_redo_notes(store, TASK, "piece-rev",
                                       current_hash="hash-something-else")
        self.assertIn("NOT THE VERSION THESE NOTES WERE WRITTEN ABOUT",
                      notes,
                      "the worker must be told the file has moved on, or it "
                      "will go looking for the truth instead of writing")
        self.assertIn("aria-pressed", notes,
                      "the warning does not replace the notes")

    def test_the_replacement_plan_carries_the_same_notes(self):
        store, _old, _new, rev = self._chain()
        replacements = paths.failed_piece_replacements(store, TASK)
        by_id = {r["subtask_id"]: r for r in replacements}
        self.assertIn("piece-rev", by_id)
        self.assertIn("aria-pressed", by_id["piece-rev"]["qc_feedback"],
                      "the replacement must be planned with the notes that "
                      "describe the file")

    def test_the_replacement_plan_says_when_the_file_moved_on(self):
        store, _old, _new, rev = self._chain()

        def _reader(rel_path: str) -> str:
            return "hash-something-else"

        replacements = paths.failed_piece_replacements(store, TASK,
                                                        hash_reader=_reader)
        by_id = {r["subtask_id"]: r for r in replacements}
        self.assertIn("NOT THE VERSION THESE NOTES WERE WRITTEN ABOUT",
                      by_id["piece-rev"]["qc_feedback"])

    def test_a_file_with_no_verdict_falls_back_to_the_chain(self):
        # The v2.2.204 shape: nobody ruled on the file, and the notes
        # survive down the chain of revisions.
        a = _piece("chain-a", notes=OLD_VERDICT, created_at=1000.0)
        b = _piece("chain-b", qc_feedback=OLD_VERDICT, revision_of="chain-a",
                   created_at=2000.0)
        c = _piece("chain-c", revision_of="chain-b", created_at=3000.0)
        store = _Store([a, b, c])
        notes = paths.piece_redo_notes(store, TASK, "chain-c")
        self.assertIn("never links the web manifest", notes,
                      "the chain is still the fallback")


if __name__ == "__main__":
    unittest.main()
