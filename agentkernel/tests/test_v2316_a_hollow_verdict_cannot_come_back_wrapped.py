"""A HOLLOW VERDICT CANNOT COME BACK WRAPPED (v2.2.316).

Found LIVE on the customer's own job, measured on the deployed v2.2.315
build, 2026-11-22: the LumiGreet job ``44c4247c-b201-4c5f-aa68-6a773cb85135``
(Software Developer Corp ``b0882d0f5ac3``) had 25 of its 28 files on disk
and could not ship.

WHAT HAPPENED

Seven pieces failed. Three of them were handed feedback that named NO
defect at all::

    placeholder - not a real review
    Not a deliverable review - placeholder pending file write.
    Not yet written - I have not received the brief for job 44c4247c-...

and two more were handed the same thing WRAPPED in the kernel's own
sentence::

    the reviewer rejected this file and the file on disk is still the
    version that was rejected

    The reviewer's notes on the last version:
    placeholder - not a real review

The brief said "the notes below say why. Address EVERY point in the QC
feedback" -- and the notes below were a placeholder. The worker rewrote
the file, the kernel saw the same bytes, refused the hand-off ("the
worker wrote nothing this turn"), and the piece failed. Three failures
for a file that no reviewer had ever ruled on.

WHY THE HOLLOW VERDICT CAME BACK

v2.2.312 refused a hollow FAIL where it was RECORDED. That was the
right place, and it was not the whole truth: the notes a worker is
finally handed are not the notes the reviewer wrote. They are the
kernel's own sentence with the reviewer's notes under it, and the
refusal had already happened -- or the note came in through a path that
does not go through the verdict handler. So the hollow verdict came
BACK, wrapped, and the reader could not see it.

And the unwrapping that should have exposed it (v2.2.258) was DEAD
CODE: the recovered batch ``ed436f0`` re-inserted an older copy of
five module-level readers into ``paths.py``, Python kept the LAST
definition, and the copy that won was the one WITHOUT the unwrapping.

THE RULE

The reader is applied to the note the WORKER gets -- the kernel's
sentence plus the reviewer's notes -- and not only to the raw verdict.
"" is the honest answer, and it is what makes the revision brief say
the file is OWED rather than invent a rejection nobody made.

These tests fail on the old tree on the ASSERTION.
"""

from __future__ import annotations

import ast
import io
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel import paths  # noqa: E402
from agentkernel.task import Subtask, SubtaskState  # noqa: E402

TASK = "task0000000316"
FILE = "index.html"

#: The kernel's own sentence about a file, with a hollow verdict under it.
HOLLOW = (
    "the reviewer rejected this file and the file on disk is still the "
    "version that was rejected\n\n"
    "The reviewer's notes on the last version:\n"
    "placeholder - not a real review")

#: The same thing, in the other hollow review the job produced.
HOLLOW_DELIVERABLE = (
    "the reviewer rejected this file and the file on disk is still the "
    "version that was rejected\n\n"
    "The reviewer's notes on the last version:\n"
    "Not a deliverable review - placeholder pending file write.")

#: A note about the REVIEWER's own trouble. The worker did nothing wrong.
HOLLOW_BRIEF = (
    "the reviewer rejected this file and the file on disk is still the "
    "version that was rejected\n\n"
    "The reviewer's notes on the last version:\n"
    "Not yet written - I have not received the brief for job 44c4247c-...")

#: A REAL defect. It must survive every reader, in every place.
REAL = ("the lockfile is hand-written and not installable: it lists only "
        "the direct deps, with no transitive closure and no integrity "
        "hashes")

try:  # the old tree has no such module, and the tests must fail on the
    from agentkernel import verdicts  # noqa: E402
except Exception:  # pragma: no cover - the old tree
    verdicts = None


def _reader():
    """The reader, or None on the old tree (the tests assert on it)."""
    if verdicts is None:
        return None
    return getattr(verdicts, "actionable_notes", None)


class _Store:
    def __init__(self, subs, required_files=()):
        self._subs = list(subs)
        self._required = list(required_files)

    def all_subtasks(self, parent_id=None):
        return list(self._subs)

    def get(self, task_id):
        return type("T", (), {"id": task_id, "spec": {
            "deliverable_spec": {"required_files": list(self._required)}}})()


def _piece(pid: str, notes: str = "", qc_feedback: str = "",
           revision_of: str = "", verdict: str = "fail",
           file_name: str = FILE) -> Subtask:
    spec = {"output_path": "jobs/%s/%s" % (TASK, file_name)}
    if qc_feedback:
        spec["qc_feedback"] = qc_feedback
    if revision_of:
        spec["revision_of"] = revision_of
    now = time.time()
    sub = Subtask(id=pid, parent_id=TASK, title=file_name,
                  assigned_to="Programmer", state=SubtaskState.FAILED,
                  created_at=now, updated_at=now, spec=spec)
    sub.last_notes = notes
    sub.last_verdict = verdict
    return sub


class TestTheReaderIsOnePlace(unittest.TestCase):
    """v2.2.316. ONE reader of "do these notes name a defect"."""

    def test_the_reader_lives_in_one_module(self):
        self.assertIsNotNone(verdicts,
                             "the reader must live in one module")
        self.assertTrue(hasattr(verdicts, "actionable_notes"),
                        "the reader must be reachable by one name")
        self.assertTrue(hasattr(verdicts, "fail_names_no_defect"),
                        "the reader of a hollow FAIL must be reachable too")

    def test_the_tools_use_the_same_reader(self):
        from agentkernel import tools
        self.assertIsNotNone(verdicts,
                             "the reader must live in one module")
        self.assertIs(tools.fail_names_no_defect,
                      verdicts.fail_names_no_defect,
                      "the tool path and the module path must not be two "
                      "readers that can disagree")

    def test_a_hollow_verdict_names_no_defect(self):
        reader = _reader()
        self.assertIsNotNone(reader, "the reader must exist")
        self.assertEqual(reader(HOLLOW), "",
                         "a wrapped hollow verdict is not feedback")

    def test_a_hollow_deliverable_review_names_no_defect(self):
        reader = _reader()
        self.assertIsNotNone(reader, "the reader must exist")
        self.assertEqual(reader(HOLLOW_DELIVERABLE), "",
                         "a review that is not a deliverable review names "
                         "no defect")

    def test_a_note_about_the_reviewers_own_trouble_names_no_defect(self):
        reader = _reader()
        self.assertIsNotNone(reader, "the reader must exist")
        self.assertEqual(reader(HOLLOW_BRIEF), "",
                         "the worker did nothing wrong and cannot fix this")

    def test_a_real_defect_survives_the_reader(self):
        """The OLD case must still work. A real finding is not refused."""
        reader = _reader()
        self.assertIsNotNone(reader, "the reader must exist")
        self.assertEqual(reader(REAL), REAL,
                         "a real defect must reach the worker intact")


class TestThePlanCarriesNoHollowVerdict(unittest.TestCase):
    """v2.2.316. THE REPLACEMENT PAYLOAD CARRIES NO HOLLOW NOTES."""

    def _replacement(self, notes: str) -> dict:
        store = _Store([_piece("piece-a", notes=notes)])
        out = paths.failed_piece_replacements(store, TASK)
        self.assertTrue(out, "the failed piece owes a replacement")
        return out[0]

    def test_a_hollow_verdict_is_not_handed_to_the_worker(self):
        one = self._replacement(HOLLOW)
        self.assertEqual(one.get("qc_feedback"), "",
                         "the replacement was planned with feedback that "
                         "names no defect")

    def test_a_real_defect_is_handed_to_the_worker(self):
        one = self._replacement(REAL)
        self.assertIn("hand-written and not installable",
                      str(one.get("qc_feedback") or ""),
                      "a real defect must reach the worker")


class TestTheBriefDoesNotAssertARejectionThatDidNotHappen(unittest.TestCase):
    """v2.2.316. THE BRIEF TELLS THE TRUTH."""

    def _brief(self, feedback: str) -> str:
        from agentkernel import agent as agent_mod
        # No declared files: the ONLY item in the plan is the replacement
        # of the failed piece, so the brief under test is that one.
        store = _Store([_piece("piece-a", qc_feedback=feedback)])
        plan = agent_mod._replacement_rescue_plan(store, TASK, "company-1")
        self.assertTrue(plan, "no replacement was planned at all")
        return " ".join(
            str((item.get("spec") or {}).get("brief") or "")
            for item in plan)

    def test_the_brief_does_not_promise_notes_it_does_not_have(self):
        brief = self._brief(HOLLOW)
        self.assertNotIn("the notes below say why", brief,
                         "there were no notes to say why")

    def test_the_brief_says_the_file_is_owed(self):
        brief = self._brief(HOLLOW)
        self.assertIn("OWED", brief,
                      "the honest answer is that the file is owed")

    def test_a_real_defect_is_still_in_the_brief(self):
        brief = self._brief(REAL)
        self.assertIn("hand-written and not installable", brief,
                      "the reviewer's notes must still reach the worker")
        self.assertIn("the notes below say why", brief,
                      "a real defect is feedback, and the brief says so")


class TestTheQcFailPayloadCarriesNoHollowNotes(unittest.TestCase):
    """v2.2.316. THE EVENT THE CEO AND THE COO READ."""

    def _mapper(self):
        from agentkernel import tools
        mapper = getattr(tools, "_qc_feedback_map", None)
        self.assertIsNotNone(mapper,
                             "the notes that go out must be built in one "
                             "place")
        return mapper

    def test_a_hollow_verdict_is_not_in_the_payload(self):
        mapper = self._mapper()
        out = mapper([_piece("piece-a", notes=HOLLOW)])
        self.assertEqual(out.get("piece-a"), "",
                         "the COO was told to copy these notes VERBATIM")

    def test_a_real_defect_is_in_the_payload(self):
        mapper = self._mapper()
        out = mapper([_piece("piece-a", notes=REAL)])
        self.assertIn("hand-written and not installable",
                      str(out.get("piece-a") or ""),
                      "a real defect must reach the COO")


class TestThereIsOnlyOneReader(unittest.TestCase):
    """v2.2.316. ONE READER PER CONCEPT -- AND NO DEAD COPY OF IT.

    The recovered batch ``ed436f0`` re-inserted an older copy of five
    module-level readers into ``paths.py``. Python keeps the LAST
    definition, so the copy that ran was the one WITHOUT the v2.2.258
    unwrapping, and the v2.2.258 fix was dead code.
    """

    #: The readers that must exist exactly once.
    ONE_READER = ("_reviewer_verdict_for_a_file", "_notes_about_the_file_on_disk",
                  "_piece_file_name_of", "_piece_field", "_piece_path_of")

    def _definitions(self) -> dict:
        source = io.open(paths.__file__, encoding="utf-8").read()
        tree = ast.parse(source)
        counts: dict[str, int] = {}
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                counts[node.name] = counts.get(node.name, 0) + 1
        return counts

    def test_each_reader_is_defined_once(self):
        counts = self._definitions()
        for name in self.ONE_READER:
            self.assertEqual(counts.get(name), 1,
                             "%s is defined %s times -- the second one "
                             "silently replaces the first, and one of them "
                             "is dead code" % (name, counts.get(name)))

    def test_the_live_reader_unwraps_the_reviewers_notes(self):
        piece = _piece("piece-a", notes=HOLLOW)
        notes, _judged = paths._reviewer_verdict_for_a_file([piece], FILE)
        self.assertNotIn("The reviewer's notes on the last version:", notes,
                         "the reader must hand back the REVIEWER's notes")
        self.assertIn("placeholder - not a real review", notes,
                      "the reader must hand back the reviewer's own text")


if __name__ == "__main__":
    unittest.main()
