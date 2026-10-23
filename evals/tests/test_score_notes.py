"""A criterion the brief said NOTHING about must SAY SO.

The rubric's rule for a criterion the brief does not state is "the brief
asked for nothing", which it scored as a perfect 1.0. So a product job
-- whose brief is PROSE, and whose rubric brief therefore declares a
file name, maybe a file set, maybe a couple of strings -- came back
with six perfect criteria, five of which had nothing behind them at
all. The number was real and it was misleading: the customer could not
tell a perfect measurement from five empty ones, because the rubric
returned no explanation for a criterion it did not measure.

So the rubric now returns a NOTE per dimension: the wording is the one
the codebase already uses for this idea ("the brief asked for nothing",
the words in ``_thread_brief``'s docstring in
``control-plane/app/v2_api.py``), and it is "" for a dimension the brief
DID state something for.

The rules these tests pin down:

  1. a brief that states a criterion gets "" for it;
  2. a brief that states nothing gets the note for every dimension it
     did not state;
  3. a FULLY specified brief -- one of the real eval briefs -- has no
     notes at all, so the eval numbers do not move;
  4. the notes are ADDITIVE: the scores, the total, the gates and the
     verdict are exactly what they were. The numbers pinned below were
     captured from the rubric BEFORE the notes existed.

These tests fail on the old code: there is no ``notes`` key at all.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for _p in (str(ROOT), str(ROOT / "evals")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import rubric  # noqa: E402

# The wording the codebase already uses for a criterion the brief says
# nothing about.
NOTHING = "the brief asked for nothing"

# A product job's rubric brief: the brief is prose, so all that is
# declared is the file the job was told to write.
PRODUCT_BRIEF = {
    "id": "thread:t1",
    "title": "build me a landing page",
    "output_path": "index.html",
    "rubric": {"required_files": ["index.html"]},
}
PRODUCT_CONTENT = "<html><body>hello</body></html>"
PRODUCT_FILES = {"index.html": PRODUCT_CONTENT}

# A brief that states exactly one criterion beyond the file: a minimum
# word count. Everything else is unstated.
ONE_BRIEF = {
    "id": "thread:t2",
    "title": "write the memo",
    "output_path": "memo.md",
    "rubric": {"min_words": 20},
}
ONE_CONTENT = "short memo"

# A REAL eval brief that states all six dimensions: the file it names
# (output_path), its required sections, its minimum word count, its
# banned phrases, its required fields and its constraints.
FULL_ID = "kestrel-scope-proposal"


def _full_brief() -> dict:
    return rubric.brief_by_id(FULL_ID)


def _full_result() -> dict:
    brief = _full_brief()
    path = rubric.expected_path(brief)
    content = path.read_text(encoding="utf-8")
    return rubric.score(brief, content, path=str(path))


class TestTheBriefThatStatesNothing(unittest.TestCase):
    """A product job's brief states a file and almost nothing else."""

    def setUp(self) -> None:
        self.result = rubric.score(PRODUCT_BRIEF, PRODUCT_CONTENT,
                                   path="index.html", files=PRODUCT_FILES)
        self.notes = self.result["notes"]

    def test_every_dimension_the_brief_did_not_state_is_named(self) -> None:
        """The contract is stated (the file is named). The other five
        are not, and each of them says so."""
        self.assertEqual("", self.notes["contract"])
        for dimension in ("structure", "substance", "fidelity",
                          "completeness", "constraints"):
            self.assertEqual(NOTHING, self.notes[dimension],
                             f"{dimension} must say the brief asked for "
                             f"nothing")

    def test_the_notes_cover_the_six_dimensions(self) -> None:
        """One note per dimension: the panel reads them by name."""
        self.assertEqual(list(rubric.DIMENSIONS), list(self.notes))

    def test_a_note_is_empty_for_a_criterion_the_brief_stated(self) -> None:
        """The brief that DOES state a criterion gets "" for it."""
        result = rubric.score(ONE_BRIEF, ONE_CONTENT, path="memo.md")
        notes = result["notes"]
        self.assertEqual("", notes["contract"], "the file is named")
        self.assertEqual("", notes["substance"], "the word count is stated")
        for dimension in ("structure", "fidelity", "completeness",
                          "constraints"):
            self.assertEqual(NOTHING, notes[dimension],
                             f"{dimension} must say the brief asked for "
                             f"nothing")

    def test_a_brief_that_states_nothing_at_all_is_named_everywhere(self) -> None:
        """Not one dimension of a brief with no output path and no
        rubric keys has anything behind it."""
        result = rubric.score({"id": "thread:t3", "title": "do a thing"},
                               "some words", path="thing.md")
        for dimension in rubric.DIMENSIONS:
            self.assertEqual(NOTHING, result["notes"][dimension],
                             f"{dimension} must say the brief asked for "
                             f"nothing")


class TestTheFullySpecifiedBrief(unittest.TestCase):
    """A brief that says everything has no notes at all."""

    def setUp(self) -> None:
        self.brief = _full_brief()
        self.result = _full_result()

    def test_a_fully_specified_brief_has_no_notes(self) -> None:
        """The eval briefs say everything, so nothing is said about
        them: their numbers do not move and their reports do not
        change."""
        self.assertEqual({"contract", "structure", "substance", "fidelity",
                          "completeness", "constraints"},
                         set(self.result["notes"]))
        for dimension, note in self.result["notes"].items():
            self.assertEqual("", note, f"{dimension} must have no note")

    def test_a_brief_that_leaves_a_dimension_out_says_so(self) -> None:
        """Not every eval brief states all six dimensions -- most of
        them never mention ``required_fields`` -- so most of them carry
        a note for the dimension they left out.

        That is the point of the whole change: the number never moved,
        but an empty criterion is no longer invisible.
        """
        brief = rubric.brief_by_id("flowsync-landing-page")
        path = rubric.expected_path(brief)
        content = path.read_text(encoding="utf-8")
        result = rubric.score(brief, content, path=str(path))
        for dimension in ("contract", "structure", "substance", "fidelity"):
            self.assertEqual("", result["notes"][dimension],
                             f"{dimension} is stated by this brief")
        for dimension in ("completeness", "constraints"):
            self.assertEqual(NOTHING, result["notes"][dimension],
                             f"{dimension} is stated by nothing in this "
                             f"brief")

    def test_the_fully_specified_eval_briefs_have_no_notes(self) -> None:
        """The two briefs of the eval set that state all six dimensions
        say nothing about any of them."""
        for brief_id in ("kestrel-scope-proposal", "cobalt-launch-plan"):
            brief = rubric.brief_by_id(brief_id)
            path = rubric.expected_path(brief)
            content = path.read_text(encoding="utf-8")
            result = rubric.score(brief, content, path=str(path))
            for dimension, note in result["notes"].items():
                self.assertEqual("", note,
                                 f"{brief_id} / {dimension} must have no note")


class TestTheNotesChangeNothingThatIsScored(unittest.TestCase):
    """The notes are ADDITIVE. The scores, the total, the gates and the
    verdict are exactly what they were.

    The expected numbers below were captured from the rubric BEFORE the
    notes existed, so they are the old behaviour and they still hold.
    """

    def test_the_product_job_numbers_are_unchanged(self) -> None:
        """Six perfect criteria, five of them empty: the numbers are
        what they were, and now they are explained."""
        result = rubric.score(PRODUCT_BRIEF, PRODUCT_CONTENT,
                              path="index.html", files=PRODUCT_FILES)
        self.assertIn("notes", result)
        self.assertEqual({"contract": 1.0, "structure": 1.0,
                          "substance": 1.0, "fidelity": 1.0,
                          "completeness": 1.0, "constraints": 1.0},
                         result["scores"])
        self.assertEqual({"contract": True, "structure": True,
                          "substance": True, "fidelity": True},
                         result["gates"])
        self.assertEqual([], result["failed_gates"])
        self.assertEqual(1.0, result["total"])
        self.assertEqual(0.8, result["threshold"])
        self.assertTrue(result["passed"])
        self.assertEqual([], result["issues"])

    def test_a_failing_brief_still_fails_the_same_way(self) -> None:
        """The numbers of a brief that does NOT pass are unchanged too:
        the substance gate still fails, and the total is still 0.775."""
        result = rubric.score(ONE_BRIEF, ONE_CONTENT, path="memo.md")
        self.assertIn("notes", result)
        self.assertEqual({"contract": 1.0, "structure": 1.0,
                          "substance": 0.1, "fidelity": 1.0,
                          "completeness": 1.0, "constraints": 1.0},
                         result["scores"])
        self.assertEqual({"contract": True, "structure": True,
                          "substance": False, "fidelity": True},
                         result["gates"])
        self.assertEqual(["substance"], result["failed_gates"])
        self.assertEqual(0.775, result["total"])
        self.assertFalse(result["passed"])
        self.assertEqual(["2 words, the brief asked for at least 20"],
                         result["issues"])

    def test_the_fully_specified_brief_still_scores_what_it_scored(self) -> None:
        """The reference deliverable of a real eval brief: every gate
        passes and the total is still 1.0."""
        result = _full_result()
        self.assertIn("notes", result)
        self.assertEqual({d: 1.0 for d in rubric.DIMENSIONS},
                         result["scores"])
        self.assertEqual([], result["failed_gates"])
        self.assertEqual(1.0, result["total"])
        self.assertTrue(result["passed"])
        self.assertEqual([], result["issues"])

    def test_the_notes_depend_on_the_brief_and_not_on_the_deliverable(self) -> None:
        """Two deliverables, one brief, the same notes -- so the notes
        cannot have moved a number."""
        good = rubric.score(ONE_BRIEF, "word " * 30, path="memo.md")
        bad = rubric.score(ONE_BRIEF, ONE_CONTENT, path="memo.md")
        self.assertEqual(good["notes"], bad["notes"])
        self.assertNotEqual(good["scores"], bad["scores"],
                            "the scores must still react to the deliverable")
        self.assertEqual(1.0, good["scores"]["substance"])
        self.assertEqual(0.1, bad["scores"]["substance"])

    def test_the_result_is_the_old_result_plus_the_notes(self) -> None:
        """``notes`` is a NEW key and nothing else changed shape."""
        result = rubric.score(PRODUCT_BRIEF, PRODUCT_CONTENT,
                              path="index.html", files=PRODUCT_FILES)
        self.assertEqual({"id", "title", "role", "scores", "gates",
                          "failed_gates", "total", "threshold", "passed",
                          "issues", "words", "notes"},
                         set(result))
        without_notes = {k: v for k, v in result.items() if k != "notes"}
        self.assertNotIn("notes", without_notes)
        # Everything the score is made of is still there, unchanged.
        for key in ("scores", "gates", "failed_gates", "total", "threshold",
                    "passed", "issues", "words"):
            self.assertIn(key, without_notes)


class TestEveryCallerGetsTheSameNote(unittest.TestCase):
    """ONE rule: the eval harness, the baseline harness and the product
    all use the same rubric, so they all get the same note."""

    def test_the_harnesses_use_the_same_rubric_module(self) -> None:
        """Not a copy of the rubric: the MODULE. A second copy would be
        a second opinion about what "good" means."""
        import baseline
        import run_eval

        self.assertIs(rubric, baseline.rubric)
        self.assertIs(rubric, run_eval.rubric)
        # And the note comes out of the shared instrument, not out of a
        # copy of it.
        self.assertEqual(NOTHING, rubric.score(
            ONE_BRIEF, ONE_CONTENT, path="memo.md")["notes"]["structure"])

    def test_the_live_harness_gets_the_same_note(self) -> None:
        """The live harness, with the product's API faked out."""
        import run_eval

        old_post, old_get, old_fetch = (run_eval._post, run_eval._get,
                                        run_eval._fetch_deliverable)
        try:
            run_eval._post = lambda url, payload, *a, **kw: {"id": "t1"}
            run_eval._get = lambda url, *a, **kw: {
                "state": "delivered", "legacy_company_id": "c1",
                "legacy_task_id": "t1"}
            run_eval._fetch_deliverable = (
                lambda base, company_id, task_id, filename, want_files=None:
                (ONE_CONTENT, "jobs/t1/memo.md", {}))
            result = run_eval.run_live(ONE_BRIEF, base_url="http://x",
                                       timeout_s=0.05, poll_s=0.01)
        finally:
            run_eval._post = old_post
            run_eval._get = old_get
            run_eval._fetch_deliverable = old_fetch

        expected = rubric.score(ONE_BRIEF, ONE_CONTENT, path="memo.md")
        self.assertEqual(expected["notes"], result["notes"])
        self.assertEqual(expected["total"], result["total"])
        self.assertEqual(expected["passed"], result["passed"])
        self.assertEqual(NOTHING, result["notes"]["structure"])
        self.assertEqual("", result["notes"]["substance"])


if __name__ == "__main__":
    unittest.main()
