"""A RUBRIC MAY NOT REQUIRE WHAT THE BRIEF NEVER SAID.

The difficulty ladder was built to find out whether the company can do graded
work, and the FIRST thing it found was not about the company at all. Three of
the three new briefs gated on something their prose never said:

  ``ridgeline-standfirst``     the rubric wanted 120 words; the brief never
                                said 120, so a good, complete, on-brief
                                standfirst of 114 words was FAILED for
                                breaking a rule it was never given.
  ``nimbusdesk-saas`` (tables) the rubric wanted the literal ``audit_log``;
                                the brief described three tables without
                                NAMING them.
  ``nimbusdesk-saas`` (paths)  the rubric wanted the literal
                                ``/api/customers``; the brief said the API
                                document "names the endpoints" and never said
                                they sit under ``/api``. The worker wrote
                                ``GET /customers`` and documented its choice.

So this file makes the rule a GATE instead of a habit.

WHAT IT CHECKS

1. Every brief that carries a ``min_words`` floor STATES a word count in its
   prose, and states one that is at least as high as the floor the rubric
   enforces. A worker who follows the brief exactly must not be failed.
2. The three ladder briefs state the specific facts their rubrics gate on.
3. Every brief names every file it declares, in its prose.
4. The list of briefs that do NOT yet satisfy (1) is EXACTLY the documented
   list. A brief that is fixed makes this fail until the list is updated, and
   a brief that breaks the rule makes it fail with the new name in the
   message. A known problem that cannot grow and cannot be forgotten.

WHY THE KNOWN LIST IS NOT EMPTY

Six briefs in the set predate the ladder and still disagree with their own
rubric. They are listed, with the reason, in ``KNOWN``. Moving their prose
would change what those briefs measure, and several of them are in reports
that have already shipped -- so the fix belongs to a release that re-measures
them, not to a release that is measuring something else. Leaving them
unlisted would be worse than leaving them broken: the point of the list is
that the debt is visible.

This test FAILS on the tree before the ladder's briefs were fixed, on
assertions: ``ridgeline-standfirst`` had no word count in its prose, and
``nimbusdesk-saas`` named neither the tables nor the endpoint prefix.
"""
from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "evals"))

import rubric  # noqa: E402

#: "At least 300 words." / "a ~350 word body" / "220 words or more"
WORD_RE = re.compile(r"(\d[\d,]*)\s*[-–—]?\s*words?\b", re.IGNORECASE)

#: The briefs whose prose still disagrees with their rubric, and why they are
#: not moved here. Each entry names the number that has to move.
KNOWN = {
    "bolt-brand-voice":
        "the prose says 'At least 300 words total.' and the rubric demands "
        "400 -- the prose must say 400. Measured by live-report-all20.json.",
    "reconcile-wallet-docs":
        "the prose says 'At least 300 words.' and the rubric demands 400 -- "
        "the prose must say 400. Measured by live-report-all20.json.",
    "pawpal-emails":
        "the prose says 'At least 300 words total across the three emails.' "
        "and the rubric demands 350 -- the prose must say 350. Measured by "
        "live-report-all20.json.",
    "tico-logo":
        "the prose states no word count at all and the rubric demands 400. "
        "Measured by live-report-all20.json.",
    "miratent-translation":
        "the prose states no word count at all and the rubric demands 100. "
        "Measured by live-report-all20.json.",
    "neuragreet-system-spec":
        "the prose states no word count at all and the rubric demands 800. "
        "It is in SEVEN shipped reports, the FINAL one among them, so its "
        "prose is the brief those reports measured.",
}

#: The ladder's briefs, and the facts their rubrics gate on.
LADDER_FACTS = {
    "ridgeline-standfirst": ["120 words"],
    "nimbusdesk-saas": ["customers", "subscriptions", "audit_log",
                        "/api/customers"],
}


def _prose(brief: dict) -> str:
    return str(brief.get("brief") or "")


def _floor_stated(prose: str) -> int:
    """The HIGHEST word count the prose states, or 0 for none."""
    best = 0
    for raw in WORD_RE.findall(prose):
        try:
            best = max(best, int(raw.replace(",", "")))
        except ValueError:
            continue
    return best


class TheBriefSaysWhatItsRubricGatesOn(unittest.TestCase):
    """Every gate a rubric enforces must be stated in the brief."""

    def test_every_word_floor_is_stated_and_is_at_least_the_gate(self):
        offenders: dict[str, str] = {}
        for brief in rubric.load_briefs():
            floor = (brief.get("rubric") or {}).get("min_words")
            if not floor:
                continue
            stated = _floor_stated(_prose(brief))
            if stated < int(floor):
                offenders[brief["id"]] = (
                    "the rubric demands %s words and the prose states %s"
                    % (floor, stated or "no word count at all"))
        for brief_id, why in offenders.items():
            if brief_id in KNOWN:
                continue
            self.fail("the brief does not say what its rubric gates on: "
                      "%s -- %s" % (brief_id, why))

    def test_the_known_list_is_exact(self):
        """A fixed brief must come off the list, and a broken one must go
        on it. Either way the list has to be right."""
        offenders = set()
        for brief in rubric.load_briefs():
            floor = (brief.get("rubric") or {}).get("min_words")
            if not floor:
                continue
            if _floor_stated(_prose(brief)) < int(floor):
                offenders.add(brief["id"])
        self.assertEqual(
            offenders, set(KNOWN),
            "the set of briefs whose prose disagrees with their rubric has "
            "moved. Update KNOWN with the name and the reason, and fix the "
            "brief if it should have been fixed.")

    def test_the_ladder_briefs_state_what_their_rubrics_gate_on(self):
        for brief_id, facts in LADDER_FACTS.items():
            brief = rubric.brief_by_id(brief_id)
            self.assertTrue(brief, "no brief with the id %r" % brief_id)
            prose = _prose(brief)
            for fact in facts:
                self.assertIn(
                    fact, prose,
                    "%s never says %r, and its rubric gates on it"
                    % (brief_id, fact))

    def test_every_brief_names_every_file_it_declares(self):
        for brief in rubric.load_briefs():
            declared = (brief.get("rubric") or {}).get("required_files") or []
            if not declared:
                continue
            prose = _prose(brief)
            for name in declared:
                self.assertIn(
                    name, prose,
                    "%s declares %r but never names it in the brief, so the "
                    "worker is never told to write it"
                    % (brief["id"], name))

    def test_a_brief_that_ships_markup_does_not_ban_an_attribute_name(self):
        """``placeholder`` is an HTML ATTRIBUTE, not only an unfilled field.

        The HARD brief's deliverable is an HTML page, and the worker's
        page had ``placeholder="Acme Support"`` on a text input -- a
        FILLED attribute whose whole purpose is to hold example text.
        The fidelity gate failed the deliverable for it.

        The set already says how this is handled: the **lumigreet** brief,
        whose deliverable is a real app, does not list ``placeholder`` in
        its banned phrases -- and neither does the Programmer's role card
        (``[TODO, FIXME, NotImplementedError]``). The word is banned for
        prose, where it means an unfilled field, and not for markup.

        The kernel's ALWAYS-ON template-slot rule is untouched: it still
        catches ``[FOUNDER ONE NAME]`` in any file.
        """
        for brief_id in ("nimbusdesk-saas", "lumigreet-web-app"):
            brief = rubric.brief_by_id(brief_id)
            self.assertTrue(brief, "no brief with the id %r" % brief_id)
            banned = (brief.get("rubric") or {}).get("no_banned_phrases") or []
            self.assertNotIn(
                "placeholder", [str(b).lower() for b in banned],
                "%s bans the word 'placeholder', so a deliverable that "
                "ships markup with a FILLED placeholder attribute is failed "
                "for using the attribute" % brief_id)

    def test_the_readme_check_accepts_the_spelling_the_brief_allows(self):
        """A check that demands ONE spelling is a spelling check.

        The brief says the README must say **where the data is kept**. The
        worker's README says *"the browser's local storage"*, which says
        it. The rubric checked that one file for the camelCase token
        ``localStorage``, so a README that answers the brief in prose
        failed it.

        The check now accepts both spellings -- and the reference, which
        writes the camelCase token, still passes it.
        """
        brief = rubric.brief_by_id("nimbusdesk-saas")
        checks = (brief.get("rubric") or {}).get("per_file_required") or {}
        readme = checks.get("nimbusdesk-readme.md") or []
        self.assertTrue(readme, "the README has no checks at all")
        matched = [r for r in readme if re.search(r, "the browser's local storage",
                                                  re.IGNORECASE)]
        self.assertTrue(
            matched,
            "the README's checks %s do not accept 'the browser's local "
            "storage', which is what the brief asked the README to say" % readme)


if __name__ == "__main__":
    unittest.main()
