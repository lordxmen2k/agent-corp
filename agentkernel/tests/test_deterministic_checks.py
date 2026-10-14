"""Tests for v3.7 deterministic QC checks."""
import os
import tempfile
import unittest
from pathlib import Path

from agentkernel.tools import _run_deterministic_checks


class TestDeterministicChecks(unittest.TestCase):
    def setUp(self):
        self.tmpdir = Path(tempfile.mkdtemp(prefix="ac-test-det-"))
        os.environ["AGENT_CORP_DATA"] = str(self.tmpdir)

    def _write(self, rel: str, content: str) -> Path:
        p = self.tmpdir / "companies" / "c1" / "workspace" / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
        return p

    def test_file_exists_pass(self):
        self._write("ok.md", "# Hello\nThis is a real document.")
        failures = _run_deterministic_checks("ok.md", {"file_exists": True})
        self.assertEqual(failures, [])

    def test_file_exists_fail(self):
        failures = _run_deterministic_checks(
            "missing.md", {"file_exists": True}
        )
        self.assertIn("file not found", failures[0])

    def test_min_words_pass(self):
        self._write("long.md", " ".join(["word"] * 25))
        failures = _run_deterministic_checks("long.md", {"min_words": 20})
        self.assertEqual(failures, [])

    def test_min_words_fail(self):
        self._write("short.md", "just a few words")
        failures = _run_deterministic_checks("short.md", {"min_words": 100})
        self.assertTrue(any("word count" in f for f in failures))

    def test_banned_phrases(self):
        self._write("bad.md", "This has TODO and FIXME in it.")
        failures = _run_deterministic_checks(
            "bad.md",
            {"no_banned_phrases": ["TODO", "FIXME"]},
        )
        self.assertEqual(len(failures), 2)

    def test_required_sections(self):
        self._write("sections.md", "# Design\n\n## concept\n\n## palette\n")
        failures = _run_deterministic_checks(
            "sections.md",
            {"required_sections": ["concept", "palette", "typography"]},
        )
        self.assertTrue(any("typography" in f for f in failures))

    def test_csv_has_columns(self):
        self._write("data.csv", "txn_id,category\n1,a\n2,b\n")
        failures = _run_deterministic_checks(
            "data.csv",
            {"csv_has_columns": ["txn_id", "category", "confidence"]},
        )
        self.assertTrue(any("missing columns" in f for f in failures))

    def test_csv_row_count(self):
        self._write("data.csv", "txn_id,category\n1,a\n2,b\n3,c\n")
        failures = _run_deterministic_checks(
            "data.csv",
            {"csv_has_columns": ["txn_id", "category"],
             "row_count_equals_input": True,
             "input_row_count": 3},
        )
        self.assertEqual(failures, [])

    def test_no_checks_returns_empty(self):
        self._write("x.md", "anything")
        self.assertEqual(_run_deterministic_checks("x.md", {}), [])

    def test_combined_pass(self):
        self._write("good.md", "# Title\n\n" + " ".join(["word"] * 30))
        failures = _run_deterministic_checks(
            "good.md",
            {
                "file_exists": True,
                "min_words": 20,
                "no_banned_phrases": ["TODO"],
                "required_sections": ["Title"],
            },
        )
        self.assertEqual(failures, [])


if __name__ == "__main__":
    unittest.main()
