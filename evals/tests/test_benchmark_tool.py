"""The benchmark tool has to tell the truth about the set.

v2.2.132. scripts/eval_benchmark.py is the thing that makes the spread
VISIBLE: per brief, the score the reference deliverable gets and the
score the brief's own defect gets. A brief whose defect still passes is a
floor check, and the tool has to say so rather than rounding it up to a
success.

These tests pin the three states a brief can be in -- CAN FAIL, NO DEFECT
MODEL, DEFECT DID NOT APPLY -- and they pin that the tool only ever READS
a live report.
"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "evals"))
sys.path.insert(0, str(REPO / "scripts"))

import rubric  # noqa: E402
import eval_benchmark  # noqa: E402


def _synthetic_brief(brief_id: str, defect: dict | None) -> dict:
    return {
        "id": brief_id,
        "title": brief_id,
        "role": "Writer",
        "output_path": f"{brief_id}.md",
        "brief": "A brief.",
        "requirements": ["Something checkable."],
        "rubric": {
            "required_sections": ["Summary"],
            "min_words": 10,
            "no_banned_phrases": ["TODO"],
        },
        "defect": defect or {},
    }


class TestTheToolScoresEveryBriefTwice(unittest.TestCase):
    def test_every_brief_gets_a_row(self) -> None:
        rows = eval_benchmark.evaluate()
        self.assertEqual(len(rubric.load_briefs()), len(rows))

    def test_the_row_carries_the_reference_and_the_broken_score(self) -> None:
        rows = {r["id"]: r for r in eval_benchmark.evaluate()}
        for row in rows.values():
            self.assertEqual(1.0, row["reference"], row["id"])
            self.assertIsNotNone(row["broken"], row["id"])
            self.assertLess(row["broken"], 1.0, row["id"])
            self.assertTrue(row["can_fail"], row["id"])
            self.assertEqual("CAN FAIL", row["kind"], row["id"])

    def test_the_summary_counts_the_floor_checks(self) -> None:
        rows = eval_benchmark.evaluate()
        summary = eval_benchmark._summary(rows)
        self.assertIn("can fail", summary)
        self.assertIn("floor checks: 0", summary)


class TestTheToolIsHonestAboutABriefThatCannotFail(unittest.TestCase):
    """A brief with no defect model is a floor check, and it is named."""

    def test_a_brief_with_no_defect_is_reported_as_one(self) -> None:
        rows = eval_benchmark.evaluate(
            briefs=[_synthetic_brief("no-defect-brief", None)])
        self.assertEqual(1, len(rows))
        self.assertEqual("NO DEFECT MODEL", rows[0]["kind"])
        self.assertFalse(rows[0]["can_fail"])
        self.assertIsNone(rows[0]["broken"])

    def test_a_defect_that_does_not_apply_is_reported_as_one(self) -> None:
        brief = _synthetic_brief("stale-defect-brief", {
            "summary": "the defect names text the reference does not have",
            "op": "replace",
            "find": "a string that is not in the reference",
            "replace": "something else",
        })
        rows = eval_benchmark.evaluate(briefs=[brief])
        self.assertEqual("DEFECT DID NOT APPLY", rows[0]["kind"])
        self.assertFalse(rows[0]["can_fail"])

    def test_the_summary_names_the_floor_check(self) -> None:
        rows = eval_benchmark.evaluate(
            briefs=[_synthetic_brief("no-defect-brief", None)])
        summary = eval_benchmark._summary(rows)
        self.assertIn("floor checks: 1", summary)
        self.assertIn("no-defect-brief", summary)


class TestTheToolOnlyReadsTheLiveReport(unittest.TestCase):
    def test_the_live_report_is_read_and_not_written(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            report = Path(tmp) / "live-report.json"
            payload = {"results": [{"id": "cobalt-launch-plan", "total": 0.5}]}
            report.write_text(json.dumps(payload), encoding="utf-8")
            before = report.read_bytes()
            scores = eval_benchmark._live_scores(report)
            self.assertEqual(0.5, scores["cobalt-launch-plan"])
            self.assertEqual(before, report.read_bytes())

    def test_a_missing_live_report_is_not_an_error(self) -> None:
        self.assertEqual({}, eval_benchmark._live_scores(
            Path("does-not-exist.json")))


class TestTheCommandLine(unittest.TestCase):
    def test_the_json_output_parses(self) -> None:
        import io
        import contextlib

        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            code = eval_benchmark.main(["--json"])
        self.assertEqual(0, code)
        payload = json.loads(buffer.getvalue())
        self.assertIn("briefs", payload)
        self.assertIn("can_fail", payload)
        self.assertEqual([], payload["floor_checks"])

    def test_strict_is_zero_when_every_brief_can_fail(self) -> None:
        self.assertEqual(0, eval_benchmark.main(["--strict"]))


if __name__ == "__main__":
    unittest.main()
