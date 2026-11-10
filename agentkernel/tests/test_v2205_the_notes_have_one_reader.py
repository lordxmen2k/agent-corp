"""ONE READER FOR THE REVIEWER'S NOTES (v2.2.205).

The customer asked:

    "do rejections come with explanations so they can be fixed?"

So the notes have to be shown IN THE PRODUCT -- and the product reads
the store's plain dicts, not the kernel's objects. Two readers would be
two answers, and the one that shows the customer must not disagree with
the one that told the worker what to do.

So there is ONE reader (``agentkernel.paths.notes_for_piece``) and it
reads both shapes.

These tests fail on the old tree on the ASSERTION -- the function did
not exist.
"""

from __future__ import annotations

import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel import paths  # noqa: E402
from agentkernel.task import Subtask, SubtaskState  # noqa: E402

TASK = "task0000000011"
VERDICT = ("FAIL - two must-fix items. (1) the page never links the web "
           "manifest. (2) the sign-in notice contradicts the demo mode.")


def _dict_piece(pid: str, notes: str = "", qc_feedback: str = "",
                revision_of: str = "", output: str = "index.html") -> dict:
    """A piece as the legacy store keeps it."""
    spec = {"output_path": "jobs/%s/%s" % (TASK, output)}
    if qc_feedback:
        spec["qc_feedback"] = qc_feedback
    if revision_of:
        spec["revision_of"] = revision_of
    piece = {"id": pid, "parent_id": TASK, "title": output,
             "assigned_to": "Programmer", "state": "failed", "spec": spec}
    if notes:
        piece["last_notes"] = notes
    return piece


def _object_piece(pid: str, notes: str = "", qc_feedback: str = "",
                  revision_of: str = "", output: str = "index.html") -> Subtask:
    """The same piece as the kernel keeps it."""
    spec = {"output_path": "jobs/%s/%s" % (TASK, output)}
    if qc_feedback:
        spec["qc_feedback"] = qc_feedback
    if revision_of:
        spec["revision_of"] = revision_of
    now = time.time()
    sub = Subtask(id=pid, parent_id=TASK, title=output,
                  assigned_to="Programmer", state=SubtaskState.FAILED,
                  created_at=now, updated_at=now, spec=spec)
    sub.last_notes = notes
    return sub


class TestOneReaderBothShapes(unittest.TestCase):
    """v2.2.205. THE SAME ANSWER, WHICHEVER SHAPE IS ASKED IN."""

    def test_the_readers_notes_come_out_of_the_spec(self):
        pieces = [_dict_piece("aaa", qc_feedback=VERDICT)]
        self.assertEqual(paths.notes_for_piece(pieces, "aaa"), VERDICT)

    def test_the_readers_own_notes_come_out_when_the_spec_is_empty(self):
        pieces = [_dict_piece("aaa", notes=VERDICT)]
        self.assertEqual(paths.notes_for_piece(pieces, "aaa"), VERDICT)

    def test_the_notes_are_read_down_the_whole_chain(self):
        # The revision carries no notes of its own; the piece it
        # revises does. This is the live failure from 2026-10-27.
        pieces = [
            _dict_piece("aaa", notes=VERDICT),
            _dict_piece("bbb", revision_of="aaa"),
            _dict_piece("ccc", revision_of="bbb"),
        ]
        self.assertEqual(paths.notes_for_piece(pieces, "ccc"), VERDICT)

    def test_the_two_shapes_give_the_same_answer(self):
        dicts = [
            _dict_piece("aaa", notes=VERDICT),
            _dict_piece("bbb", revision_of="aaa"),
        ]
        objects = [
            _object_piece("aaa", notes=VERDICT),
            _object_piece("bbb", revision_of="aaa"),
        ]
        self.assertEqual(paths.notes_for_piece(dicts, "bbb"),
                         paths.notes_for_piece(objects, "bbb"))
        self.assertEqual(paths.notes_for_piece(dicts, "bbb"), VERDICT)

    def test_a_piece_with_no_notes_anywhere_says_nothing(self):
        pieces = [_dict_piece("aaa")]
        self.assertEqual(paths.notes_for_piece(pieces, "aaa"), "")

    def test_an_unknown_piece_says_nothing(self):
        pieces = [_dict_piece("aaa", notes=VERDICT)]
        self.assertEqual(paths.notes_for_piece(pieces, "zzz"), "")

    def test_a_chain_that_loops_ends(self):
        pieces = [
            _dict_piece("aaa", revision_of="bbb"),
            _dict_piece("bbb", revision_of="aaa"),
        ]
        self.assertEqual(paths.notes_for_piece(pieces, "aaa"), "")

    def test_the_nearest_notes_win(self):
        pieces = [
            _dict_piece("aaa", notes="the first rejection"),
            _dict_piece("bbb", notes="the second rejection",
                        revision_of="aaa"),
        ]
        self.assertEqual(paths.notes_for_piece(pieces, "bbb"),
                         "the second rejection")
