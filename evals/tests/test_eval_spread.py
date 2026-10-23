"""The spread tool must MEASURE a spread, and must not pretend to have.

v2.2.94. Nineteen of the twenty live eval jobs scored exactly 1.000.
The mean (about 0.99) said "nothing is broken" and nothing else: a set
where every score is the SAME cannot rank a good result against a great
one, so it cannot calibrate a threshold and it cannot detect a
regression. It is a FLOOR CHECK, and it was being read as a benchmark.

``scripts/run_eval_spread.py`` is the measurement. These tests pin the
five things a measurement instrument has to get right, and none of them
spends a token or needs a provider:

  1. the dry-run has one row per reference deliverable, and the right
     total count;
  2. the spread maths (mean, minimum, maximum, spread, standard
     deviation) is right on a KNOWN set of scores;
  3. a set where every score is identical reports a spread of exactly
     zero -- the floor-check case, stated plainly, because that is the
     fact the whole tool exists to measure;
  4. the report says DRY-RUN when it scored the references and LIVE only
     when it really ran live: a number from one mode presented as a
     number from the other is worse than no number at all;
  5. the report never contains a provider key.

These tests fail on the old code: ``scripts/run_eval_spread.py`` does
not exist there, so the import fails.
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "evals"))
sys.path.insert(0, str(REPO / "scripts"))

import rubric  # noqa: E402
import run_eval_spread as spread  # noqa: E402

# A row of the PER BRIEF table: the id, the score, the maximum and the
# verdict against the rubric's threshold.
ROW = re.compile(
    r"^  (?P<id>\S+)\s+(?P<score>\d\.\d{3})/(?P<max>\d\.\d{3})\s+"
    r"(?P<mark>PASS|FAIL|ERROR)", re.M)


def fake_result(brief_id: str, total: float, passed: bool = True,
                error: bool = False) -> dict:
    """A scored brief, in the shape the rubric returns."""
    scores = {d: 1.0 for d in rubric.DIMENSIONS}
    return {
        "id": brief_id,
        "title": brief_id,
        "role": "Copywriter",
        "scores": scores,
        "gates": {d: True for d in rubric.DIMENSIONS},
        "failed_gates": [] if passed else ["structure"],
        "total": total,
        "threshold": 0.8,
        "passed": passed,
        "issues": [] if passed else ["missing section(s): Something"],
        "words": 100,
        "meta": {"error": True} if error else {},
    }


class TestTheDryRunHasOneRowPerReference(unittest.TestCase):
    """The dry-run scores the committed reference deliverables, so it
    must have exactly one row per brief and the right count."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.briefs = rubric.load_briefs()
        cls.results = spread.run_eval.run_fixture(cls.briefs)
        cls.report = spread.build_report(cls.results, mode="dry-run")

    def test_one_row_per_reference_deliverable(self) -> None:
        rows = ROW.findall(self.report)
        self.assertEqual(len(self.briefs), len(rows),
                         "the report must have one row per reference "
                         "deliverable")
        self.assertEqual([str(b["id"]) for b in self.briefs],
                         [r[0] for r in rows])

    def test_the_total_count_is_right(self) -> None:
        summary = spread.summarize(self.results)
        self.assertEqual(len(self.briefs), summary["briefs"])
        self.assertEqual(len(self.briefs), summary["scored"])
        self.assertIn(f"briefs scored        : {len(self.briefs)}",
                      self.report)

    def test_every_row_carries_the_max_and_the_threshold(self) -> None:
        for row in ROW.findall(self.report):
            self.assertEqual("1.000", row[2],
                             "every score must be shown against the maximum")
            self.assertIn("thr 0.800", self.report)


class TestTheSpreadMaths(unittest.TestCase):
    """The numbers have to be RIGHT: a spread tool with the wrong maths
    is worse than no tool."""

    KNOWN = [1.0, 0.8, 0.6, 0.4, 0.2]

    def _summary(self, scores):
        results = [fake_result(f"brief-{i}", s) for i, s in enumerate(scores)]
        return spread.summarize(results)

    def test_the_known_set(self) -> None:
        summary = self._summary(self.KNOWN)
        self.assertAlmostEqual(0.6, summary["mean"], places=6)
        self.assertAlmostEqual(0.2, summary["minimum"], places=6)
        self.assertAlmostEqual(1.0, summary["maximum"], places=6)
        self.assertAlmostEqual(0.8, summary["spread"], places=6)
        # population standard deviation of 1.0 0.8 0.6 0.4 0.2
        self.assertAlmostEqual(0.282843, summary["stdev"], places=5)

    def test_the_spread_is_the_maximum_minus_the_minimum(self) -> None:
        for scores in ([0.0, 1.0], [0.5, 0.5, 0.9], [0.12, 0.34, 0.56, 0.78]):
            summary = self._summary(scores)
            self.assertAlmostEqual(summary["maximum"] - summary["minimum"],
                                   summary["spread"], places=6)

    def test_the_histogram_counts_every_score(self) -> None:
        summary = self._summary(self.KNOWN)
        self.assertEqual(len(self.KNOWN), sum(summary["histogram"]))
        self.assertEqual(1, summary["histogram"][9])   # the 1.0
        self.assertEqual(1, summary["histogram"][2])   # the 0.2

    def test_a_brief_that_produced_nothing_is_not_in_the_spread(self) -> None:
        """A dropped connection is a fault of the RUN. Scoring it 0.000
        would put a fake 1.000-wide spread into a report whose whole job
        is to measure a spread."""
        results = [fake_result("ok-1", 0.9), fake_result("broke", 0.0,
                                                         error=True)]
        summary = spread.summarize(results)
        self.assertEqual(2, summary["briefs"])
        self.assertEqual(1, summary["scored"])
        self.assertEqual(1, summary["errored"])
        self.assertEqual(["broke"], summary["error_ids"])
        self.assertAlmostEqual(0.0, summary["spread"], places=6)


class TestAFlatSetReportsASpreadOfExactlyZero(unittest.TestCase):
    """The floor check, stated plainly.

    Nineteen of the twenty live eval jobs scored exactly 1.000. That set
    had no spread, and a set with no spread cannot rank a good result
    against a great one -- so it cannot calibrate a threshold and it
    cannot detect a regression. THIS is the fact the tool exists to
    measure, and the number it has to report for a flat set is exactly
    zero, not "about zero" and not a rounded 0.0 that hides a spread.
    """

    def test_the_spread_is_exactly_zero(self) -> None:
        results = [fake_result(f"b{i}", 1.0) for i in range(5)]
        summary = spread.summarize(results)
        self.assertEqual(0.0, summary["spread"])
        self.assertEqual(0.0, summary["stdev"])
        self.assertEqual(1.0, summary["mean"])
        self.assertEqual(1.0, summary["minimum"])
        self.assertEqual(1.0, summary["maximum"])

    def test_the_report_says_so_in_plain_words(self) -> None:
        results = [fake_result(f"b{i}", 1.0) for i in range(3)]
        report = spread.build_report(results, mode="live")
        self.assertIn("NO SPREAD", report)
        self.assertIn("FLOOR CHECK", report)


class TestTheReportSaysWhichModeItRan(unittest.TestCase):
    """A dry-run number presented as a live one is worse than no number.

    The reference deliverables are the rubric's own answer key: they
    score 1.000 by construction, and that says nothing about how a real
    run ranks. So the mode is not a detail of the report, it is the
    first thing in it.
    """

    def test_the_dry_run_never_claims_to_have_run_live(self) -> None:
        results = [fake_result("b1", 1.0)]
        report = spread.build_report(results, mode="dry-run")
        self.assertIn("DRY-RUN", report)
        self.assertIsNone(re.search(r"\blive\b", report, re.I),
                          "a dry-run report must not use the word live")

    def test_a_live_report_says_live(self) -> None:
        results = [fake_result("b1", 0.9)]
        report = spread.build_report(results, mode="live", engine="model",
                                      provider="openai", model="gpt-4o")
        self.assertIsNotNone(re.search(r"\blive\b", report, re.I))
        self.assertNotIn("DRY-RUN", report)

    def test_the_dry_run_says_no_agent_ran(self) -> None:
        results = [fake_result("b1", 1.0)]
        report = spread.build_report(results, mode="dry-run")
        self.assertIn("NO AGENT RAN", report)


class TestTheReportNeverContainsAKey(unittest.TestCase):
    """A key is a secret. The report may name where a key came from; it
    may never contain one."""

    KEY = "sk-planted-by-the-test-do-not-print-me-0123456789"

    def test_the_report_built_here_has_no_key(self) -> None:
        results = [fake_result("b1", 1.0)]
        report = spread.build_report(results, mode="live", engine="model",
                                     provider="openai", model="gpt-4o",
                                     key_source="OPENAI_API_KEY (environment)")
        self.assertNotIn(self.KEY, report)

    def test_the_cli_prints_no_key_that_is_planted_in_the_environment(
            self) -> None:
        env = dict(os.environ)
        env["OPENAI_API_KEY"] = self.KEY
        env["MINIMAX_API_KEY"] = self.KEY
        env["ANTHROPIC_API_KEY"] = self.KEY
        env["GOOGLE_API_KEY"] = self.KEY
        proc = subprocess.run(
            [sys.executable, str(REPO / "scripts" / "run_eval_spread.py"),
             "--dry-run", "--brief", "acme-pricing-page"],
            cwd=str(REPO), env=env, capture_output=True, text=True, timeout=300)
        combined = proc.stdout + proc.stderr
        self.assertNotIn(self.KEY, combined,
                         "the tool must never print a provider key")
        self.assertIn("DRY-RUN", proc.stdout)

    def test_a_missing_key_fails_loudly(self) -> None:
        """No key, no silent skip: the tool must say what is missing and
        stop, before it spends anything."""
        env = dict(os.environ)
        for name in ("OPENAI_API_KEY", "MINIMAX_API_KEY", "ANTHROPIC_API_KEY",
                     "GOOGLE_API_KEY"):
            env.pop(name, None)
        proc = subprocess.run(
            [sys.executable, str(REPO / "scripts" / "run_eval_spread.py"),
             "--brief", "acme-pricing-page", "--provider", "openai",
             "--model", "gpt-4o", "--no-key-file"],
            cwd=str(REPO), env=env, capture_output=True, text=True, timeout=300)
        self.assertNotEqual(0, proc.returncode,
                            "a live run with no key must not succeed")
        self.assertIn("OPENAI_API_KEY", proc.stderr)


if __name__ == "__main__":
    unittest.main()
