"""One scoring rule: the path handed to the rubric is the file that WAS delivered.

Three callers score work with the same rubric: the baseline harness
(``evals/baseline.py``), the live harness (``evals/run_eval.py``) and the
product's own score endpoint (``control-plane/app/v2_api.py``). They must
all hand the rubric the same thing, or the number the customer sees on the
dashboard is not the number the eval reports.

The rule: the path handed to the rubric is the path of the file that WAS
delivered -- or NOTHING, when nothing was delivered.

The live harness used to hand it the EXPECTED name when the file was
missing (``path=path_used or filename``). The rubric's contract gate
compares the name it is given with the name the brief asked for, so
handing it the expected name made the gate PASS on a job that shipped no
file at all -- and a document brief with a word count then scored 0.85
and PASSED, because the contract dimension is only worth 0.1.

A job that delivered nothing is not a 0.85. It is a failure, and the
gate that exists to catch it has to be allowed to.

These tests fail on the old code.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for _p in (str(ROOT), str(ROOT / "evals")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import run_eval  # noqa: E402

BRIEF = {
    "id": "acme-pricing-page",
    "title": "Write the pricing page copy for Acme Analytics",
    "role": "Copywriter",
    "output_path": "acme-pricing.md",
    "rubric": {"min_words": 120},
}


class _LiveScoringRule(unittest.TestCase):
    """The live harness, with the product's API faked out."""

    def setUp(self):
        self._old_get = run_eval._get
        self._old_post = run_eval._post
        self._old_fetch = run_eval._fetch_deliverable
        self._delivered = ""

        def _post(url, payload, *a, **kw):
            return {"id": "t1"}

        def _get(url, *a, **kw):
            return {"state": "delivered",
                    "legacy_company_id": "c1",
                    "legacy_task_id": "t1"}

        def _fetch(base, company_id, task_id, filename, want_files=None):
            if not self._delivered:
                return "", "", {}
            return self._delivered, "jobs/t1/acme-pricing.md", {}

        run_eval._post = _post
        run_eval._get = _get
        run_eval._fetch_deliverable = _fetch

    def tearDown(self):
        run_eval._get = self._old_get
        run_eval._post = self._old_post
        run_eval._fetch_deliverable = self._old_fetch

    def _run(self):
        return run_eval.run_live(BRIEF, base_url="http://x",
                                 timeout_s=0.05, poll_s=0.01)

    def test_a_job_that_delivered_nothing_does_not_pass(self):
        """The gate must still be a gate: no file, no pass."""
        self._delivered = ""
        result = self._run()
        self.assertEqual(0.0, result["scores"]["contract"],
                         "a job that delivered nothing must not pass the "
                         "contract gate: %s" % result.get("issues"))
        self.assertFalse(result["passed"],
                         "a job that delivered nothing must not pass: %s"
                         % result.get("issues"))
        joined = " ".join(result.get("issues") or [])
        self.assertIn("no deliverable file", joined,
                      "the failure must say the file was not delivered: %s"
                      % joined)

    def test_the_delivered_file_is_scored(self):
        """The old case still works: a delivered file is scored."""
        self._delivered = "Pricing\n" + ("word " * 300)
        result = self._run()
        self.assertEqual(1.0, result["scores"]["contract"],
                         "a delivered file must pass the contract gate: %s"
                         % result.get("issues"))
        self.assertTrue(result["passed"],
                        "a delivered file must pass: %s" % result.get("issues"))


if __name__ == "__main__":
    unittest.main()
