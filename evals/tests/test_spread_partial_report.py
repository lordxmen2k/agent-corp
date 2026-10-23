"""A measurement that is lost measures nothing.

A live spread runs the real product path: a thread, a dispatch, a
company, a worker, a review. That takes TENS OF MINUTES per brief, and
the first live run of five briefs was cut short after an hour -- with no
report at all, because the report was written only when the LAST brief
finished. Four briefs of real work, measured, and thrown away.

So the report is written after every brief. A reader either sees the
previous report or the new one, never half of one: the file is written
to a temporary name and moved onto the target, which is atomic on the
same filesystem.

These tests fail on the old code: the old writer wrote the report once,
at the end, and the live engine never told anyone that a brief was done.
"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from tempfile import mkdtemp

ROOT = Path(__file__).resolve().parents[2]
for _p in (str(ROOT), str(ROOT / "evals"), str(ROOT / "scripts")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import run_eval_spread as spread  # noqa: E402


class PartialReport(unittest.TestCase):
    def setUp(self) -> None:
        self.dir = Path(mkdtemp(prefix="agent-corp-spread-"))
        self.report = str(self.dir / "live-report.json")

    def test_the_report_is_written_after_every_brief(self) -> None:
        """A brief that is done is a brief that is measured."""
        briefs = [{"id": "a", "title": "A"}, {"id": "b", "title": "B"}]
        written: list[int] = []

        def _fake_run_live(brief, base_url="", timeout_s=0, **kw):  # noqa: ANN003
            return {"id": brief["id"], "title": brief["title"],
                    "scores": {"contract": 1.0}, "total": 1.0,
                    "threshold": 0.8, "passed": True, "issues": [],
                    "words": 10, "state": "done", "thread_id": "t",
                    "task_id": "j", "timed_out": False, "attached": False}

        old_run_live = spread.run_eval.run_live
        spread.run_eval.run_live = _fake_run_live
        try:
            spread.run_live_company(
                briefs, "http://x", timeout_s=1,
                on_result=lambda done: (
                    written.append(len(done)),
                    spread._write_report_file(self.report, done, "live",
                                              "company", "", "", None),
                ))
        finally:
            spread.run_eval.run_live = old_run_live

        self.assertEqual([1, 2], written,
                         "the report must be written after EVERY brief, not "
                         "only at the end: %s" % written)
        data = json.loads(Path(self.report).read_text(encoding="utf-8"))
        self.assertEqual(2, data["briefs_run"])
        self.assertEqual(2, len(data["results"]))
        self.assertEqual("live", data["mode"])
        self.assertIn("summary", data)

    def test_the_report_is_never_half_written(self) -> None:
        """A reader sees the old report or the new one, never a fragment."""
        results = [{"id": "a", "scores": {"contract": 1.0}, "total": 1.0,
                    "threshold": 0.8, "passed": True, "issues": [],
                    "words": 3, "state": "done", "title": "A",
                    "role": "Writer", "thread_id": "t", "task_id": "j",
                    "timed_out": False, "attached": False}]
        spread._write_report_file(self.report, results, "live", "company",
                                   "", "", None)
        data = json.loads(Path(self.report).read_text(encoding="utf-8"))
        self.assertEqual(1, data["briefs_run"])
        leftovers = [p.name for p in Path(self.report).parent.iterdir()
                     if p.name.endswith(".tmp")]
        self.assertEqual([], leftovers,
                         "the temporary file must not be left behind: %s"
                         % leftovers)

    def test_no_report_path_writes_nothing(self) -> None:
        """No path, no file, no error."""
        spread._write_report_file("", [], "live", "company", "", "", None)


if __name__ == "__main__":
    unittest.main()
