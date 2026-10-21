"""Regression tests: a deliverable may not be an unfilled template.

v2.2.38. Live symptom (job 1b35506f, the saltwater press kit): the brief
demanded the founding year, the founders' names and the press contact and
supplied none of them. The worker did the only honest thing and left the
fields empty -- "[FOUNDER ONE NAME]", "[EMAIL]", "[FOUNDING YEAR]" -- and
the company SHIPPED it. The QC passed it and the eval scored it 1.000 on
every dimension.

Why it shipped: "no placeholders" was enforced by a list of five words
(TODO, FIXME, placeholder, TBD, lorem ipsum), and none of those words is
in "[EMAIL]". A word list cannot see a template.

The rules these tests pin down:

* an unfilled template slot is a FAILURE -- always, for every role, even
  when the role card defines no checks of its own;
* a note to a human in prose ("[pending client confirmation: ...]") is NOT
  a slot, and neither is a markdown link, a citation, a checkbox or
  anything inside a code span;
* a role that legitimately writes ABOUT templates can opt out;
* the kernel, the QC path and the rubric all agree, because they share
  one implementation;
* a clean draft always beats a template, so keep-the-best refuses the
  template and the pinned deliverable survives.
"""
import os
import tempfile
import unittest
from pathlib import Path

from agentkernel.drafts import (
    DraftScore,
    check_text,
    compare,
    find_template_slots,
    score_content,
)

TEMPLATE = """# Press kit

## Contact

Press inquiries: [PRESS CONTACT NAME], [TITLE]
Email: [EMAIL]
Phone: [PHONE]
Founded: [FOUNDING YEAR]

## Founders

[FOUNDER ONE NAME], [TITLE] -- [WHAT THEY DO: confirm the split]
"""

CLEAN = """# Press kit

## Contact

Press inquiries: Jonah Pike, Studio Manager
Email: press@saltwatercreative.test
Phone: (207) 555-0148
Founded: 2016
"""


class TestTemplateSlotsAreFound(unittest.TestCase):
    def test_a_field_name_is_a_slot(self) -> None:
        slots = find_template_slots(TEMPLATE)
        self.assertIn("[EMAIL]", slots)
        self.assertIn("[FOUNDING YEAR]", slots)
        self.assertIn("[PRESS CONTACT NAME]", slots)
        self.assertIn("[WHAT THEY DO: confirm the split]", slots)

    def test_a_clean_document_has_no_slots(self) -> None:
        self.assertEqual(find_template_slots(CLEAN), [])

    def test_a_prose_note_is_not_a_slot(self) -> None:
        """A note to a human is a sentence; a slot is a field."""
        text = ("We still need to confirm which booking details PawPal "
                "lets you add or edit. [pending client confirmation: "
                "which booking details PawPal lets you add or edit]\n")
        self.assertEqual(find_template_slots(text), [])

    def test_markdown_links_are_not_slots(self) -> None:
        text = "See [the spec](https://example.com/spec) and [Bolt site](https://x.co).\n"
        self.assertEqual(find_template_slots(text), [])

    def test_citations_are_not_slots(self) -> None:
        self.assertEqual(find_template_slots("As shown [1] and [12].\n"), [])

    def test_checkboxes_are_not_slots(self) -> None:
        text = "- [ ] one thing\n- [x] another thing\n"
        self.assertEqual(find_template_slots(text), [])

    def test_code_is_not_prose(self) -> None:
        text = "Use `values[0]` and:\n\n```\nitems = [ALPHA, BETA]\n```\n"
        self.assertEqual(find_template_slots(text), [])

    def test_duplicate_slots_are_reported_once(self) -> None:
        text = "[EMAIL]\n\n[EMAIL]\n"
        self.assertEqual(find_template_slots(text), ["[EMAIL]"])


class TestTheRuleIsAlwaysOn(unittest.TestCase):
    """The rule does not depend on a role card asking for it."""

    def test_it_fires_with_no_checks_at_all(self) -> None:
        failures = check_text(TEMPLATE, {}, path="press-kit.md")
        self.assertTrue(failures)
        self.assertIn("unfilled template slot", failures[0])
        self.assertIn("[EMAIL]", failures[0])

    def test_it_fires_alongside_the_other_checks(self) -> None:
        failures = check_text(
            TEMPLATE,
            {"min_words": 5, "no_banned_phrases": ["TODO"]},
            path="press-kit.md")
        self.assertTrue(any("unfilled template slot" in f for f in failures))

    def test_a_clean_document_still_passes(self) -> None:
        self.assertEqual(check_text(CLEAN, {}, path="press-kit.md"), [])

    def test_a_role_can_opt_out(self) -> None:
        """A guide that writes ABOUT templates is allowed to show one."""
        failures = check_text(
            TEMPLATE,
            {"allow_template_slots": True},
            path="copy-guide.md")
        self.assertEqual(failures, [])

    def test_csv_is_exempt(self) -> None:
        """A data value in brackets is data, not a template field."""
        failures = check_text("a,b\n[N/A],2\n", {}, path="data.csv")
        self.assertEqual(failures, [])


class TestTheQcPathAgrees(unittest.TestCase):
    """One implementation, two callers -- they cannot drift."""

    def test_the_qc_path_rejects_a_template(self) -> None:
        from agentkernel.tools import _run_deterministic_checks
        tmp = tempfile.TemporaryDirectory()
        try:
            os.environ["AGENT_CORP_DATA"] = tmp.name
            company = "co-1"
            ws = Path(tmp.name) / "companies" / company / "workspace"
            (ws / "jobs" / "t-1").mkdir(parents=True, exist_ok=True)
            (ws / "jobs" / "t-1" / "press-kit.md").write_text(
                TEMPLATE, encoding="utf-8")
            failures = _run_deterministic_checks(
                "jobs/t-1/press-kit.md", {},
                company_id=company, task_id="t-1")
            self.assertTrue(failures)
            self.assertIn("unfilled template slot", failures[0])
        finally:
            os.environ.pop("AGENT_CORP_DATA", None)
            tmp.cleanup()

    def test_the_scorer_and_the_qc_path_agree(self) -> None:
        from agentkernel.tools import _run_deterministic_checks
        tmp = tempfile.TemporaryDirectory()
        try:
            os.environ["AGENT_CORP_DATA"] = tmp.name
            company = "co-1"
            ws = Path(tmp.name) / "companies" / company / "workspace"
            (ws / "jobs" / "t-1").mkdir(parents=True, exist_ok=True)
            (ws / "jobs" / "t-1" / "press-kit.md").write_text(
                TEMPLATE, encoding="utf-8")
            failures = _run_deterministic_checks(
                "jobs/t-1/press-kit.md", {},
                company_id=company, task_id="t-1")
            scored = score_content(TEMPLATE, {}, path="press-kit.md")
            self.assertEqual(bool(failures), not scored.ok)
        finally:
            os.environ.pop("AGENT_CORP_DATA", None)
            tmp.cleanup()


class TestKeepTheBestRefusesATemplate(unittest.TestCase):
    """A template must never replace the pinned deliverable."""

    def test_a_clean_candidate_beats_a_template(self) -> None:
        clean = score_content(CLEAN, {}, path="press-kit.md")
        template = score_content(TEMPLATE, {}, path="press-kit.md")
        self.assertGreater(compare(clean, template), 0)

    def test_a_template_candidate_is_refused_even_with_no_role_checks(self) -> None:
        """The rule applies to a role that defines no checks of its own."""
        existing = score_content(CLEAN, {}, path="press-kit.md")
        candidate = score_content(TEMPLATE, {}, path="press-kit.md")
        self.assertLess(compare(candidate, existing), 0,
                        "a template candidate must be strictly worse")

    def test_a_template_is_never_ok(self) -> None:
        self.assertFalse(score_content(TEMPLATE, {}, path="press-kit.md").ok)


if __name__ == "__main__":
    unittest.main()
