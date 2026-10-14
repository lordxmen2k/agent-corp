"""Tests for the fast-path triage module."""
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from agentkernel.triage import is_fast_path_eligible, fast_path_assignment


# Marketing company config (matches the marketing roster in role cards)
MARKETING = {
    "name": "Acme Marketing Co",
    "roster": ["Copywriter", "Designer"],
    "out_of_scope": [
        "medical advice",
        "legal opinions",
        "competitor logos",
    ],
}

# Bookkeeping company config
BOOKKEEPING = {
    "name": "Ledgerline Bookkeeping",
    "roster": ["Categorizer", "Reconciler", "Report Writer", "Integrator"],
    "out_of_scope": [
        "tax advice",
        "tax filing",
        "legal opinions",
        "payroll",
        "audit",
    ],
}


class TestIsFastPathEligible(unittest.TestCase):
    def test_short_copy_brief_eligible_for_marketing(self):
        eligible, reason = is_fast_path_eligible(
            "Write 3 email subject lines for a SaaS free trial campaign",
            MARKETING,
        )
        self.assertTrue(eligible, f"expected eligible, got reason: {reason}")
        self.assertEqual(reason, "")

    def test_short_design_brief_eligible_for_marketing(self):
        eligible, reason = is_fast_path_eligible(
            "Brainstorm 3 hero copy lines for a climate nonprofit homepage",
            MARKETING,
        )
        # Hero copy might match Copywriter only or both. Both is ambiguous.
        # Brainstorm hero copy -> Copywriter only (good_for: "writing landing page copy")
        # Should be eligible.
        self.assertTrue(eligible, f"expected eligible, got reason: {reason}")

    def test_long_brief_ineligible(self):
        long_brief = (
            "Write a comprehensive 2000-word whitepaper on the state of "
            "the marketing industry in 2026, covering all major trends "
            "and sub-trends, with detailed case studies of at least ten "
            "companies and quantitative analysis of campaign performance "
            "across twelve distinct verticals, plus in-depth interviews "
            "with five industry leaders, dozens of footnotes throughout, "
            "and a complete bibliography at the end"
        )
        eligible, reason = is_fast_path_eligible(long_brief, MARKETING)
        self.assertFalse(eligible)
        self.assertIn("too long", reason)

    def test_out_of_scope_blocks_fast_path(self):
        # Tax advice is out of scope for bookkeeping, even if brief is short
        eligible, reason = is_fast_path_eligible(
            "Should I deduct this home office as a business expense for tax purposes?",
            BOOKKEEPING,
        )
        self.assertFalse(eligible)
        self.assertIn("tax advice", reason)

    def test_ambiguous_match_blocks_fast_path(self):
        # A brief that doesn't strongly match a single role
        eligible, reason = is_fast_path_eligible(
            "Build me a thing for the marketing department",
            MARKETING,
        )
        # This doesn't match Copywriter or Designer strongly — should fall back
        # ("Build" doesn't match Copywriter or Designer first-word)
        self.assertFalse(eligible)
        # Either ambiguous or no role match — either is fine
        self.assertTrue("ambiguous" in reason or "no role" in reason)

    def test_no_role_match_blocks_fast_path(self):
        eligible, reason = is_fast_path_eligible(
            "Build me a rocket ship",
            MARKETING,
        )
        self.assertFalse(eligible)
        self.assertIn("no role", reason)

    def test_empty_brief_blocks(self):
        eligible, reason = is_fast_path_eligible("", MARKETING)
        self.assertFalse(eligible)
        self.assertIn("empty", reason)

    def test_bookkeeping_categorize_eligible(self):
        eligible, reason = is_fast_path_eligible(
            "Categorize 50 transactions from the September bank feed",
            BOOKKEEPING,
        )
        self.assertTrue(eligible, f"expected eligible, got reason: {reason}")


class TestFastPathAssignment(unittest.TestCase):
    def test_returns_dict_for_eligible_brief(self):
        a = fast_path_assignment(
            "Write 3 email subject lines for a SaaS free trial campaign",
            MARKETING,
        )
        self.assertIsNotNone(a)
        self.assertEqual(a["worker"], "Copywriter")
        self.assertEqual(a["reason"], "fast_path")
        self.assertIn("spec", a)
        self.assertIn("output_path", a["spec"])

    def test_returns_none_for_ineligible_brief(self):
        a = fast_path_assignment(
            "Should I deduct this home office expense for tax purposes?",
            BOOKKEEPING,
        )
        self.assertIsNone(a)

    def test_output_path_includes_role_name(self):
        a = fast_path_assignment(
            "Write 3 email subject lines for a SaaS free trial campaign",
            MARKETING,
        )
        self.assertIn("copywriter", a["spec"]["output_path"])


if __name__ == "__main__":
    unittest.main()
