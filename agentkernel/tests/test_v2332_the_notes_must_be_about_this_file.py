"""THE NOTES MUST BE ABOUT THIS PIECE'S OWN FILE (v2.2.332).

Found LIVE in the customer's own job (company ``b0882d0f5ac3``, job
``44c4247c-b201-4c5f-aa68-6a773cb85135``), measured on the deployed
v2.2.331 build on 2026-11-22.

WHAT HAPPENED
-------------

The job re-planned, and the plan produced TWENTY-THREE pieces -- every one
of them a Programmer, every one of them re-working
``tests/e2e/flows.spec.ts``, the one file the customer was waiting for.
The file did not move: it stayed at 35,672 bytes with 8 unclosed brackets,
and it stayed there for twenty-three consecutive pieces.

The piece was handed this brief:

    Redo tests/e2e/flows.spec.ts at jobs/.../tests/e2e/flows.spec.ts.
    The reviewer rejected the last version of this file and the notes
    below say why. Address EVERY point in the QC feedback ...

    THE REVIEWER'S NOTES:
    FAIL -- 2 must-fix defects in the delivered file set for job
    44c4247c. (1) frontend/vite.config.ts DOES NOT EXIST on disk ...

THE NOTES ARE ABOUT SOMETHING ELSE
-----------------------------------

Two things are wrong with that brief.

**The notes are about ANOTHER FILE.** ``frontend/vite.config.ts`` DOES
exist -- 7,610 bytes, verified on the same build -- and the worker owns
``tests/e2e/flows.spec.ts``. A piece owns ONE file, so a verdict that
names other files is not this piece's verdict.

**The worker cannot act on a note about another file.** It went to read
the file the note named, the kernel refused the read ("a read cannot
produce your file"), it found nothing it could write, and the piece died
with the file unchanged. Then the hand-over was refused for an UNCHANGED
content hash, the refusal cap was spent, and the job never came back to
the one file the customer was waiting for.

THE RULE
--------

The notes belong to this file if they NAME it. Notes that name other
files are not this piece's notes, and the brief must say what is TRUE --
"there are no reviewer notes for this file; redo it from the
deliverable's own requirements" -- which is a thing the worker CAN act
on.

These tests fail on the old tree on the ASSERTION: the old tree has no
such reader at all, and a test that failed on an import would prove
nothing about the rule.
"""
from __future__ import annotations

import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel import paths as job_paths  # noqa: E402
from agentkernel.task import Subtask, SubtaskState  # noqa: E402

TASK = "task0000000332"

#: The file the piece OWNS.
FILE = "tests/e2e/flows.spec.ts"

#: THE LIVE NOTES. A verdict about `frontend/vite.config.ts` and the PWA
#: icons -- files this piece cannot write.
NOTES_ABOUT_ANOTHER_FILE = (
    "FAIL -- 2 must-fix defects in the delivered file set for job "
    "44c4247c. (1) frontend/vite.config.ts DOES NOT EXIST on disk -- the "
    "manifest names it but no file is there, so the dev server never "
    "starts. (2) frontend/public/icons/icon-512.png is 0 bytes, so the "
    "PWA has no install icon.")

#: Notes about THIS file. They must reach the worker.
NOTES_ABOUT_THIS_FILE = (
    "DEFECT: the spec file ends with 8 unclosed brackets -- the describe "
    "block is never closed, so the runner cannot parse the file and every "
    "test in it is skipped.")

#: Notes that name NO file. They are about this one in general.
NOTES_ABOUT_NO_FILE = (
    "The last version of this file was a stub: it has no test cases in it "
    "at all, so the suite it belongs to passes without running anything.")


class _Store:
    """The store the rescue plan reads: a job and its failed pieces."""

    def __init__(self, subs, required_files=()):
        self._subs = list(subs)
        self._required = list(required_files)

    def all_subtasks(self, parent_id=None):
        return list(self._subs)

    def get(self, task_id):
        return type("T", (), {"id": task_id, "spec": {
            "deliverable_spec": {"required_files": list(self._required)}}})()


def _piece(pid: str = "piece-a", qc_feedback: str = "",
           file_name: str = FILE) -> Subtask:
    spec = {"output_path": "jobs/%s/%s" % (TASK, file_name),
            "qc_feedback": qc_feedback}
    now = time.time()
    sub = Subtask(id=pid, parent_id=TASK, title=file_name,
                  assigned_to="Programmer", state=SubtaskState.FAILED,
                  created_at=now, updated_at=now, spec=spec)
    sub.last_verdict = "fail"
    return sub


class TestTheReaderExists(unittest.TestCase):
    """v2.2.332. ONE reader of 'are these notes about this file'."""

    def test_the_reader_lives_in_one_module(self):
        reader = getattr(job_paths, "notes_are_about_this_file", None)
        self.assertIsNotNone(
            reader,
            "there is no reader of 'are these notes about this file': the "
            "brief and the redo note both have to ask it, and two answers "
            "is how they end up disagreeing")

    def test_the_reader_is_defined_once(self):
        """ONE list per concept. A second definition replaces the first."""
        import ast
        import io
        source = io.open(job_paths.__file__, encoding="utf-8").read()
        tree = ast.parse(source)
        counts: dict[str, int] = {}
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                counts[node.name] = counts.get(node.name, 0) + 1
        self.assertEqual(
            counts.get("notes_are_about_this_file"), 1,
            "notes_are_about_this_file is defined %s times -- the second "
            "one silently replaces the first, and one of them is dead "
            "code" % (counts.get("notes_are_about_this_file"),))


class TestTheNotesMustBeAboutThisFile(unittest.TestCase):
    """v2.2.332. THE RULE."""

    def _about(self, notes: str, rel: str = FILE):
        reader = getattr(job_paths, "notes_are_about_this_file", None)
        self.assertIsNotNone(reader, "there is no reader")
        return reader(notes, rel)

    def test_notes_about_another_file_are_not_this_pieces_notes(self) -> None:
        """THE LIVE CASE. The verdict was about vite.config.ts."""
        self.assertFalse(
            self._about(NOTES_ABOUT_ANOTHER_FILE),
            "a verdict that names frontend/vite.config.ts and the PWA icons "
            "is NOT this piece's verdict: the piece owns "
            "tests/e2e/flows.spec.ts, and it cannot write the other files. "
            "The worker read the file the note named, the kernel refused "
            "the read, and the piece died with the file unchanged -- "
            "twenty-three times on the live job.")

    def test_notes_about_this_file_are_this_pieces_notes(self) -> None:
        """THE OLD CASE. A real finding about this file must survive."""
        self.assertTrue(
            self._about(NOTES_ABOUT_THIS_FILE),
            "a verdict about this file must reach the worker: it is the "
            "one thing the worker can act on")

    def test_notes_that_name_no_file_are_about_this_one_in_general(self) -> None:
        """THE OLD CASE. A general finding is not about another file."""
        self.assertTrue(
            self._about(NOTES_ABOUT_NO_FILE),
            "notes that name no file are about the file they were handed "
            "with; dropping them would throw away real feedback")

    def test_the_job_relative_name_is_the_key(self) -> None:
        """The reader is asked with the name INSIDE the job folder."""
        rel = job_paths.job_relative_name(
            "jobs/%s/%s" % (TASK, FILE), TASK)
        self.assertEqual(rel, FILE,
                         "the reader must be asked with the job-relative "
                         "name: %r" % (rel,))
        self.assertFalse(
            self._about(NOTES_ABOUT_ANOTHER_FILE, rel),
            "the verdict about vite.config.ts is not about %r" % (rel,))


class TestTheRedoNoteDropsTheNotes(unittest.TestCase):
    """v2.2.332. THE MESSAGE THAT ASKS FOR THE REDO."""

    def _note(self, notes: str) -> str:
        builder = getattr(job_paths, "revision_redo_note", None)
        self.assertIsNotNone(builder, "there is no builder for the note")
        return builder(notes, path="jobs/%s/%s" % (TASK, FILE))

    def test_the_note_does_not_carry_notes_about_another_file(self) -> None:
        text = self._note(NOTES_ABOUT_ANOTHER_FILE)
        self.assertNotIn(
            "vite.config.ts", text,
            "the redo note told the worker to address a verdict about a "
            "file it cannot write: %r" % (text[:400],))
        self.assertNotIn(
            "icon-512.png", text,
            "the redo note carried notes about the PWA icons: %r"
            % (text[:400],))

    def test_the_note_says_what_is_true(self) -> None:
        text = self._note(NOTES_ABOUT_ANOTHER_FILE)
        self.assertIn(
            "There are no reviewer notes for this file", text,
            "the honest answer is that this file has no reviewer's notes: "
            "%r" % (text[:400],))

    def test_the_note_still_carries_notes_about_this_file(self) -> None:
        """THE OLD CASE. A real finding about this file must survive."""
        text = self._note(NOTES_ABOUT_THIS_FILE)
        self.assertIn(
            "8 unclosed brackets", text,
            "a verdict about this file must reach the worker: %r"
            % (text[:400],))


class TestTheBriefDoesNotPromiseNotesItDoesNotHave(unittest.TestCase):
    """v2.2.332. THE BRIEF IS WHAT THE WORKER READS FIRST."""

    def _brief(self, feedback: str) -> str:
        from agentkernel import agent as agent_mod
        # No declared files: the ONLY item in the plan is the replacement
        # of the failed piece, so the brief under test is that one.
        store = _Store([_piece(qc_feedback=feedback)])
        plan = agent_mod._replacement_rescue_plan(store, TASK, "company-1")
        self.assertTrue(plan, "no replacement was planned at all")
        return " ".join(
            str((item.get("spec") or {}).get("brief") or "")
            for item in plan)

    def test_the_brief_does_not_carry_notes_about_another_file(self) -> None:
        """THE LIVE CASE."""
        brief = self._brief(NOTES_ABOUT_ANOTHER_FILE)
        self.assertNotIn(
            "vite.config.ts", brief,
            "the brief told the worker to address EVERY point in a verdict "
            "about files it cannot write: %r" % (brief[:600],))
        self.assertNotIn(
            "the notes below say why", brief,
            "the brief promised notes it does not have")

    def test_the_brief_says_the_file_is_owed(self) -> None:
        brief = self._brief(NOTES_ABOUT_ANOTHER_FILE)
        self.assertIn(
            "OWED", brief,
            "the honest answer is that the file is owed, and the work is "
            "to write it from the deliverable's own requirements: %r"
            % (brief[:600],))

    def test_a_verdict_about_this_file_is_still_in_the_brief(self) -> None:
        """THE OLD CASE. A real finding must still reach the worker."""
        brief = self._brief(NOTES_ABOUT_THIS_FILE)
        self.assertIn(
            "8 unclosed brackets", brief,
            "a verdict about this file must reach the worker: %r"
            % (brief[:600],))
        self.assertIn(
            "the notes below say why", brief,
            "a real finding is feedback, and the brief says so")


class TestTheRefusalRuleMoves(unittest.TestCase):
    """v2.2.332. THE DEBT THE v2.2.331 RULE PRODUCED IS HISTORY.

    The v2.2.332 rule removes a cause of the refusal: a piece that was
    refused for handing over unchanged bytes after being told to address
    a verdict about another file. That mark was made under v2.2.331, and
    under v2.2.332 the file is owed again.

    The cap is NOT lost: it re-arms under the current rule, so a
    hand-over that is genuinely refused still ends the file's rework in a
    state.
    """

    def test_the_rule_is_not_the_one_that_produced_the_debt(self) -> None:
        rule = getattr(job_paths, "REVISION_REFUSAL_RULE", None)
        self.assertIsNotNone(rule, "there is no rule to read the debt under")
        self.assertNotEqual(
            str(rule), "v2.2.331",
            "the rule that produced the debt is still the CURRENT rule: "
            "the refusals it made were caused by notes about another file "
            "-- fixed by v2.2.332 -- so those files would stay exhausted "
            "and never be worked on again")

    def test_a_mark_under_the_old_rule_is_history(self) -> None:
        reader = getattr(job_paths, "piece_is_exhausted", None)
        self.assertIsNotNone(reader, "there is no reader for the cap")
        self.assertFalse(
            reader({"notes": [{"kind": "revision_exhausted",
                                "rule": "v2.2.331"}]}),
            "the mark was made by a rule whose refusals were caused by a "
            "brief about another file: the file must be worked on again")

    def test_a_mark_under_the_current_rule_is_still_the_cap(self) -> None:
        """THE OLD CASE. The cap still ends the file's rework."""
        rule = getattr(job_paths, "REVISION_REFUSAL_RULE", None)
        self.assertIsNotNone(rule, "there is no rule to read the mark under")
        reader = getattr(job_paths, "piece_is_exhausted", None)
        self.assertIsNotNone(reader, "there is no reader for the cap")
        self.assertTrue(
            reader({"notes": [{"kind": "revision_exhausted",
                                "rule": str(rule)}]}),
            "the cap must still end the file's rework: the job ends with "
            "the file named instead of looping")


if __name__ == "__main__":
    unittest.main()
