"""Every brief in the eval set must be ABLE TO FAIL.

v2.2.132. The 20-brief live run scored 19 of 20 briefs at 1.000, and the
reason is written down in docs/specs/mvp-hardening.md 11.3: the eval set
was a FLOOR CHECK, not a BENCHMARK. A floor check says "this deliverable
is not terrible". It cannot tell a good deliverable from a great one, and
it cannot validate a quality predictor built on it.

A benchmark has to be able to fail. So every brief in the set now carries
a DEFECT -- the realistic mistake a competent-but-imperfect deliverable
makes: a wrong number, a dropped step, a section written as prose, a
column the data dictionary forgets. The defect is data in the brief, not
code in the scorer, because a defect that lived in the scorer would be
the scorer's opinion rather than the brief's contract.

Two properties, one per test class:

  SATISFIABLE  the brief's own reference deliverable is full marks. If it
               is not, the brief asks for something nobody can deliver.
  CAN FAIL     the brief's own defect does not pass. If it does, the brief
               cannot tell a good deliverable from a bad one and it is a
               floor check.

These tests fail if a brief loses its defect model, if a defect stops
applying to the reference, or if the broken deliverable starts passing.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "evals"))

import rubric  # noqa: E402

ALL_BRIEFS = rubric.load_briefs()


def _score(brief: dict, files: dict[str, str]) -> dict:
    entry = Path(str(brief.get("output_path") or "")).name
    return rubric.score(brief, "\n".join(files.values()), path=entry,
                        files=files)


class TestEveryBriefIsSatisfiable(unittest.TestCase):
    """A brief nobody can satisfy is not hard. It is broken."""

    def test_the_set_is_not_empty(self) -> None:
        self.assertGreaterEqual(len(ALL_BRIEFS), 30)

    def test_every_brief_has_a_reference_deliverable(self) -> None:
        for brief in ALL_BRIEFS:
            files = rubric.reference_deliverable(brief)
            self.assertTrue(files, brief["id"])
            for name, body in files.items():
                self.assertTrue(body.strip(), f"{brief['id']}/{name} is empty")

    def test_the_reference_is_full_marks(self) -> None:
        for brief in ALL_BRIEFS:
            result = _score(brief, rubric.reference_deliverable(brief))
            self.assertTrue(result["passed"],
                            f"{brief['id']}: {result['issues']}")
            self.assertEqual(1.0, round(float(result["total"]), 4),
                             f"{brief['id']}: {result['issues']}")


class TestEveryBriefCanFail(unittest.TestCase):
    """A brief that cannot fail is a floor check, and it has to say so."""

    def test_every_brief_carries_a_defect_model(self) -> None:
        for brief in ALL_BRIEFS:
            defect = rubric.defect_for(brief)
            self.assertTrue(defect, f"{brief['id']} has no defect model")
            self.assertTrue(defect.get("summary"),
                            f"{brief['id']} has no defect summary")
            self.assertIn(defect.get("op"), rubric.DEFECT_OPS,
                          f"{brief['id']} has an unknown defect op")

    def test_the_defect_applies_to_the_reference(self) -> None:
        for brief in ALL_BRIEFS:
            files = rubric.reference_deliverable(brief)
            broken, note = rubric.apply_defect(brief, files)
            self.assertNotEqual(files, broken,
                                f"{brief['id']}: {note}")

    def test_the_defect_does_not_pass(self) -> None:
        for brief in ALL_BRIEFS:
            files = rubric.reference_deliverable(brief)
            broken, note = rubric.apply_defect(brief, files)
            result = _score(brief, broken)
            self.assertFalse(result["passed"],
                             f"{brief['id']} still passes its own defect: "
                             f"{note}")
            self.assertLess(float(result["total"]), 1.0,
                            f"{brief['id']} still scores 1.000 on its defect")

    def test_the_defect_breaks_a_gate(self) -> None:
        """A broken deliverable has to break a GATE, not just lose points."""
        for brief in ALL_BRIEFS:
            files = rubric.reference_deliverable(brief)
            broken, _note = rubric.apply_defect(brief, files)
            result = _score(brief, broken)
            self.assertTrue(result["failed_gates"], brief["id"])


class TestTheSetIsABenchmarkNotAFloorCheck(unittest.TestCase):
    """A benchmark SPREADS. Identical scores are a floor check."""

    def test_the_broken_scores_spread(self) -> None:
        scores = []
        for brief in ALL_BRIEFS:
            files = rubric.reference_deliverable(brief)
            broken, _note = rubric.apply_defect(brief, files)
            scores.append(round(float(_score(brief, broken)["total"]), 4))
        self.assertGreaterEqual(len(set(scores)), 5,
                                "every brief fails in the same way")

    def test_no_brief_scores_1_000_on_its_own_defect(self) -> None:
        for brief in ALL_BRIEFS:
            files = rubric.reference_deliverable(brief)
            broken, _note = rubric.apply_defect(brief, files)
            self.assertLess(float(_score(brief, broken)["total"]), 1.0,
                            brief["id"])


if __name__ == "__main__":
    unittest.main()
