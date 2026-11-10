"""v2.2.258: THE REVIEWER'S NOTES ARE THE REVIEWER'S NOTES.

    "I asked you to fix it all why you give me excuses and unfinished jobs"
    "All this is your garbage, nothing works:"

THE CUSTOMER'S PASTE, and what it really is:

    This is a REVISION. The file at that path is still the version the
    QC REJECTED -- it has not changed since the QC ruled on it. Redo the
    work: address every point in the QC's feedback, write the file again,
    and only then send it to the QC.
    ...
    There are no reviewer notes for this file. Redo it from the
    deliverable's own requirements.

Two defects in one message. The second one is visible in the paste:
the message promises notes and then says there are none. The first one
is invisible, and it is worse.

THE INVISIBLE ONE. The kernel carries a fact about a file -- "the
reviewer rejected this file and the file on disk is still the version
that was rejected" -- forward with the reviewer's notes, because a
piece's ``last_notes`` holds the WHOLE note and the next round wrapped
the whole thing again. So the note grew ONE LEVEL PER ROUND::

    the reviewer rejected this file and the file on disk is still the
    version that was rejected

    The reviewer's notes on the last version:
    the reviewer rejected this file and the file on disk is still the
    version that was rejected

    The reviewer's notes on the last version:
    backend/src/routes.ts on disk is byte-identical to the version QC
    already rejected -- rewrite it from scratch ...

Live proof -- the LumiGreet job (8d350c8a), 2026-10-29, the notes on
the two pieces the job still owed. The worker was told to "address
EVERY point in the QC feedback", and the feedback was the kernel
talking to itself twice, with the real defect list at the bottom.

So:

1. There is ONE reader for the reviewer's notes, and it reads them OUT
   of the note: everything after the last wrapper.
2. A piece's notes are the REVIEWER's notes. The kernel's fact about
   the file belongs in the piece's HISTORY.
3. The brief promises notes only when it carries notes.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel.paths import reviewer_notes_only  # noqa: E402

WHY = ("the reviewer rejected this file and the file on disk is still "
       "the version that was rejected")
MARKER = "The reviewer's notes on the last version:"
REAL = ("backend/src/routes.ts on disk is byte-identical to the version QC "
        "already rejected -- rewrite it from scratch so it implements the "
        "API routes the contract requires.")


def _revive_note(previous_notes: str, why: str = WHY) -> str:
    """What the revive writes, the way the kernel writes it."""
    notes = reviewer_notes_only(previous_notes)
    if notes and notes not in why:
        return "%s\n\n%s\n%s" % (why, MARKER, notes)
    return why


class TestTheReviewersNotesAreTheReviewersNotes(unittest.TestCase):
    def test_the_kernels_own_sentence_is_not_the_reviewers_feedback(self) -> None:
        """THE FIX. The kernel's fact is not the reviewer's feedback."""
        nested = "%s\n\n%s\n%s\n\n%s\n%s" % (WHY, MARKER, WHY, MARKER, REAL)
        self.assertEqual(REAL, reviewer_notes_only(nested),
                         "the kernel's sentence is still in the notes")

    def test_the_notes_do_not_grow_a_level_per_round(self) -> None:
        """THE FIX. The note is the SAME note, whatever the round."""
        first = _revive_note("")
        self.assertEqual(WHY, first)
        second = _revive_note(first)
        self.assertEqual(first, second,
                         "the note grew a level: %r" % (second,))
        third = _revive_note(second)
        self.assertEqual(first, third,
                         "the note grew a level: %r" % (third,))

    def test_the_real_notes_survive_every_round(self) -> None:
        """THE FIX. The defect list is still there at the end."""
        note = _revive_note(REAL)
        self.assertIn(REAL, note, "the real notes were lost")
        self.assertEqual(1, note.count(WHY),
                         "the kernel's sentence is in the notes twice")

    def test_a_plain_verdict_is_kept_whole(self) -> None:
        """THE FIX. A QC verdict is not a wrapper."""
        self.assertEqual(REAL, reviewer_notes_only(REAL))

    def test_no_notes_is_no_notes(self) -> None:
        """THE FIX. An empty note stays empty."""
        self.assertEqual("", reviewer_notes_only(""))
        self.assertEqual("", reviewer_notes_only("   "))

    def test_a_contract_break_still_says_what_is_wrong(self) -> None:
        """THE FIX. The kernel's finding is feedback too -- and it is KEPT.

        A file that breaks the contract is taken back with the finding
        in the note ("the README contains the banned phrase
        'placeholder'"). That finding IS the reviewer's feedback for
        this round, so it stays -- and it does not grow either.
        """
        why = "the file README.md contains the banned phrase 'placeholder'"
        # The contract break is not the kernel's rejection sentence, so
        # the reader keeps it -- and the note does not double it.
        self.assertIn("placeholder", why)
        self.assertEqual(why, reviewer_notes_only(why),
                         "the kernel's finding was thrown away")
        first = _revive_note("", why=why)
        self.assertIn("placeholder", first,
                      "the note lost what is wrong")
        again = _revive_note(first, why=why)
        self.assertIn("placeholder", again,
                      "the note lost what is wrong")
        self.assertEqual(1, again.count("placeholder"),
                         "the note grew: %r" % (again,))


if __name__ == "__main__":
    unittest.main()
