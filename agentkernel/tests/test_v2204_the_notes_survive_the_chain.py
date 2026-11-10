"""THE NOTES SURVIVE THE CHAIN, AND THEY ARE IN THE MESSAGE
(v2.2.204).

Found LIVE on the deployed build, 2026-10-27: the Neuragreet web-app
job (task ``13f6a6c9``) had six correct files on disk and could not
ship.

WHAT HAPPENED

The reviewer rejected ``index.html`` with three must-fix items. The
piece that carried those notes was superseded by a revision; the
revision carried them in its spec; the piece after THAT carried
nothing -- and neither did the next eleven::

    == c18352de  qc_feedback: (EMPTY)   last_notes: the reviewer rejected...
    == a89c63ee  qc_feedback: the reviewer rejected...
    == 4e81a3b6  qc_feedback: (EMPTY)   last_notes: (EMPTY)
    == 66ee9b42  qc_feedback: (EMPTY)   last_notes: (EMPTY)

So the worker was told, over and over, "address every point in the
QC's feedback" -- and the feedback was not in the message. A worker
asked to fix notes it cannot see goes LOOKING for them: the Programmer
burned 25 ``run_python`` calls grepping the workspace and the 43 MB
transcript, ran out of turn, and wrote nothing. The kernel called that
a failure and replaced the piece -- with the notes already lost.

THE CUSTOMER'S WORDS

    "This system cant be wasting computational resources the whole
    point is to save tokens not waste more"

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

TASK = "task0000000009"
VERDICT = ("FAIL - 3 must-fix items. (1) index.html never links the web "
           "manifest. (2) the button says 'Next thought'. (3) the sign-in "
           "notice contradicts the demo mode.")


class _Store:
    def __init__(self, subs):
        self._subs = list(subs)

    def all_subtasks(self, parent_id=None):
        return list(self._subs)


def _piece(pid: str, notes: str = "", qc_feedback: str = "",
           revision_of: str = "") -> Subtask:
    spec = {"output_path": "jobs/%s/index.html" % TASK}
    if qc_feedback:
        spec["qc_feedback"] = qc_feedback
    if revision_of:
        spec["revision_of"] = revision_of
    now = time.time()
    sub = Subtask(id=pid, parent_id=TASK, title="index.html",
                  assigned_to="Programmer", state=SubtaskState.FAILED,
                  created_at=now, updated_at=now, spec=spec)
    sub.last_notes = notes
    return sub


class TestTheNotesSurviveTheChain(unittest.TestCase):
    """v2.2.204. THE NOTES MUST SURVIVE THE CHAIN."""

    def _chain(self):
        # A: the QC rejected it and the notes are on the piece.
        a = _piece("piece-a", notes=VERDICT)
        # B: the revision carries them in its spec; its own notes are
        # gone (it failed on a refusal, and the refusal overwrote them).
        b = _piece("piece-b", qc_feedback=VERDICT, revision_of="piece-a")
        # C: the next revision. Nothing of its own. THIS is the piece
        # the live worker got.
        c = _piece("piece-c", revision_of="piece-b")
        # D: one more generation, for good measure.
        d = _piece("piece-d", revision_of="piece-c")
        return _Store([a, b, c, d])

    def test_the_notes_are_read_down_the_whole_chain(self):
        store = self._chain()
        notes = paths.piece_redo_notes(store, TASK, "piece-c")
        self.assertIn("3 must-fix items", notes,
                      "the third revision lost the reviewer's notes")
        self.assertIn("never links the web manifest", notes)

    def test_the_notes_survive_a_fourth_generation(self):
        store = self._chain()
        notes = paths.piece_redo_notes(store, TASK, "piece-d")
        self.assertIn("3 must-fix items", notes)

    def test_a_piece_with_no_chain_has_no_notes(self):
        store = self._chain()
        self.assertEqual(paths.piece_redo_notes(store, TASK, "piece-nope"), "")

    def test_the_replacement_reader_carries_the_notes(self):
        store = self._chain()
        replacements = paths.failed_piece_replacements(store, TASK)
        by_id = {r["subtask_id"]: r for r in replacements}
        self.assertIn("piece-c", by_id)
        self.assertIn("3 must-fix items", by_id["piece-c"]["qc_feedback"],
                      "the replacement was planned with no notes to give")


class TestTheMessageCarriesTheNotes(unittest.TestCase):
    """v2.2.204. THE MESSAGE THAT ASKS FOR THE REDO CARRIES THE NOTES."""

    def test_the_notes_are_in_the_message(self):
        note = paths.revision_redo_note(VERDICT)
        self.assertIn("address every point in the QC's feedback", note)
        self.assertIn("3 must-fix items", note,
                      "the worker was told to fix notes the message did not "
                      "carry")

    def test_the_message_does_not_promise_notes_it_does_not_have(self):
        note = paths.revision_redo_note("")
        self.assertIn("no reviewer notes", note.lower())
        self.assertNotIn("THE REVIEWER'S NOTES ON", note)

    def test_the_message_is_the_same_everywhere(self):
        """One builder, so the worker is not told two different things."""
        self.assertEqual(paths.revision_redo_note(VERDICT),
                         paths.revision_redo_note(VERDICT))
        self.assertIn("REVISION", paths.revision_redo_note(""))


class TestTheRescueBriefCarriesTheNotes(unittest.TestCase):
    """v2.2.204. THE REPLACEMENT'S BRIEF CARRIES THE NOTES."""

    def test_the_brief_of_the_replacement_has_the_notes(self):
        from agentkernel import agent as agent_mod
        store = _Store([_piece("piece-a", notes=VERDICT),
                        _piece("piece-b", qc_feedback=VERDICT,
                               revision_of="piece-a")])
        store.get = lambda task_id: type(
            "T", (), {"id": task_id,
                      "spec": {"deliverable_spec": {
                          "required_files": ["index.html"]}}})()
        plan = agent_mod._replacement_rescue_plan(store, TASK)
        self.assertTrue(plan, "no replacement was planned at all")
        for item in plan:
            brief = str((item.get("spec") or {}).get("brief") or "")
            self.assertIn("3 must-fix items", brief,
                          "the replacement's brief promised notes and carried "
                          "none")


if __name__ == "__main__":
    unittest.main()
