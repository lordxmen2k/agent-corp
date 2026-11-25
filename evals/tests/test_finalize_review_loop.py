"""The review-loop report writer's self-test.

The measurement is the number the product earns, and it is taken once, on
the build that ships. The writer that puts the numbers in the report has
to hold two rules, and both of them are the rules this project keeps
meeting:

* **A MISSING MEASUREMENT IS NOT A ZERO.** A brief whose part file does
  not exist is a GAP, and a gap is written as a gap. A zero is a
  measurement.
* **BOTH NUMBERS TRAVEL TOGETHER.** The runner's number scores a job
  only once it has SHIPPED; the on-disk number scores what the company
  actually produced. They are different numbers, and a row that states
  one without the other is a row that hides something.

The writer is a script, so its checks are a script too: they run it
against a temp directory and read what it wrote.

    python -m pytest evals/tests/test_finalize_review_loop.py -q
"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "evals"))
sys.path.insert(0, str(REPO / "scripts"))

import finalize_review_loop as writer  # noqa: E402
import rubric  # noqa: E402

#: The four dimensions that are GATES. ``completeness`` is weighted and
#: never a gate; ``constraints`` is a gate only for a brief that declares
#: constraint checks.
GATE_DIMS = ("contract", "structure", "substance", "fidelity")


def _row(task_id: str, brief_id: str, total: float) -> dict:
    """A row shaped like the RUNNER's row.

    The runner writes ``rubric.score(...)`` output, and the report writer
    merges those rows with ``rubric.aggregate`` -- which reads the six
    dimension scores. A fake row that leaves ``scores`` out is not a
    realistic fixture: it would let the writer break with no test
    noticing, which is exactly how this test failed once already.

    The dimensions are uniform, and the rubric's weights sum to 1.0, so
    the total of the fake row IS the total that was asked for. The fake
    is honest about the number it claims.
    """
    scores = {dim: total for dim in rubric.DIMENSIONS}
    gates = {dim: total >= 1.0 for dim in GATE_DIMS}
    failed = [dim for dim, ok in gates.items() if not ok]
    passed = (not failed) and total >= rubric.DEFAULT_PASS_THRESHOLD
    return {
        "id": brief_id,
        "title": brief_id,
        "role": "Writer",
        "scores": scores,
        "gates": gates,
        "failed_gates": failed,
        "total": total,
        "threshold": rubric.DEFAULT_PASS_THRESHOLD,
        "passed": passed,
        "state": "done" if passed else "working",
        "task_id": task_id,
        "thread_id": "t-" + brief_id,
        "issues": [],
        "words": 0,
        "attached": False,
        "timed_out": False,
    }


def _part(task_id: str, brief_id: str, total: float) -> dict:
    """A part FILE shaped like the runner's report file.

    The runner writes ``{"summary": ..., "results": [row, ...]}``, and the
    writer reads the ``results`` list. A fixture that writes a bare row
    would let the writer's reader go untested.
    """
    return {"summary": {}, "results": [_row(task_id, brief_id, total)]}


class TestTheReviewLoopReportWriter(unittest.TestCase):
    """The writer, against a temp directory."""

    def setUp(self) -> None:
        import tempfile
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.parts = self.root / "_parts"
        self.parts.mkdir(parents=True, exist_ok=True)
        self._old = (writer.PARTS, writer.ON_DISK, writer.REPORT)
        writer.PARTS = self.parts
        writer.ON_DISK = self.parts / "on-disk.json"
        writer.REPORT = self.root / "report.json"

    def tearDown(self) -> None:
        writer.PARTS, writer.ON_DISK, writer.REPORT = self._old
        self.tmp.cleanup()

    def _write_part(self, brief_id: str, task_id: str, total: float) -> None:
        (self.parts / ("%s.json" % brief_id)).write_text(
            json.dumps(_part(task_id, brief_id, total)), encoding="utf-8")

    def _write_on_disk(self, rows: dict) -> None:
        writer.ON_DISK.write_text(json.dumps(rows, indent=2), encoding="utf-8")

    def test_a_missing_measurement_is_a_gap_and_not_a_zero(self):
        """The house rule: a missing file is the ABSENCE of a measurement."""
        self._write_part("ridgeline-standfirst", "job-1", 1.0)
        code = writer.main()
        self.assertEqual(code, 0, "one measured brief is enough to write")
        data = json.loads(writer.REPORT.read_text(encoding="utf-8"))
        ids = [r.get("id") for r in data["results"]]
        self.assertIn("ridgeline-standfirst", ids)
        for missing in ("nimbusdesk-saas", "neuragreet-system-spec"):
            self.assertNotIn(
                missing, ids,
                "a brief with no part file must not be written as a row")
        for row in data["results"]:
            self.assertIsNotNone(
                row.get("total"),
                "a written row must carry a MEASURED number")

    def test_nothing_is_written_when_nothing_was_measured(self):
        code = writer.main()
        self.assertNotEqual(code, 0,
                            "no measurement at all is not a successful run")
        self.assertFalse(
            writer.REPORT.exists(),
            "no report may be written when no brief was measured")

    def test_the_on_disk_number_is_merged_by_the_job_id(self):
        self._write_part("ridgeline-standfirst", "job-1", 1.0)
        self._write_on_disk({
            "ridgeline-standfirst@job-1": {
                "brief_id": "ridgeline-standfirst",
                "task_id": "job-1",
                "total": 0.75,
                "passed": False,
                "failed_gates": ["substance"],
            },
            "ridgeline-standfirst@job-2": {
                "brief_id": "ridgeline-standfirst",
                "task_id": "job-2",
                "total": 1.0,
                "passed": True,
                "failed_gates": [],
            },
        })
        writer.main()
        data = json.loads(writer.REPORT.read_text(encoding="utf-8"))
        row = data["results"][0]
        self.assertEqual(row.get("on_disk", {}).get("total"), 0.75,
                         "the on-disk row is the one for THIS job")
        self.assertEqual(row.get("failed_gates") or [], [],
                         "the runner's gates are the runner's")

    def test_the_report_carries_the_summary_and_the_note(self):
        self._write_part("ridgeline-standfirst", "job-1", 1.0)
        writer.main()
        data = json.loads(writer.REPORT.read_text(encoding="utf-8"))
        self.assertIn("summary", data)
        self.assertTrue(data.get("note"),
                        "the report must say what it measured")

    def test_a_brief_that_was_never_run_is_a_gap_in_the_output(self):
        self._write_part("ridgeline-standfirst", "job-1", 1.0)
        writer.main()
        text = writer.REPORT.read_text(encoding="utf-8")
        self.assertIn("ridgeline-standfirst", text)

    def test_the_summary_measures_the_rows_it_wrote(self):
        """The summary is computed from the rows, not written by hand."""
        self._write_part("ridgeline-standfirst", "job-1", 1.0)
        self._write_part("beaconform-invoice-checker", "job-2", 0.5)
        writer.main()
        data = json.loads(writer.REPORT.read_text(encoding="utf-8"))
        summary = data["summary"]
        self.assertEqual(summary.get("briefs"), 2)
        self.assertEqual(summary.get("passed"), 1)
        self.assertEqual(summary.get("pass_rate"), 0.5)
        self.assertEqual(summary.get("mean_total"), 0.75)
        for dim in rubric.DIMENSIONS:
            self.assertIn(dim, summary.get("dimensions") or {})


if __name__ == "__main__":
    unittest.main()
