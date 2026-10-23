"""The new briefs must DISCRIMINATE.

v2.2.87. Nineteen of the twenty live eval jobs scored 1.000 and the
mean was about 0.99. A set where everything scores 1.000 is a FLOOR
CHECK, not a benchmark: it cannot tell a good deliverable from a great
one, and it cannot validate any quality predictor built on it.

So five briefs were added, and each one demands something the old
twenty-three could not see:

  ``kestrel-scope-proposal``    the brief is ambiguous and the deliverable
                                has to STATE which reading it took
  ``northgate-migration-pack``  a two-file set where the checklist is where
                                the requirements live
  ``lantern-offline-poster``    the page must open from a USB stick with no
                                network call at all, and still set a typeface
  ``cobalt-launch-plan``        exactly six sections, exactly nine items,
                                exact money
  ``bar-sol-menu-pack``         two files that must agree, to the cent

Each test here scores the REFERENCE deliverable (it must be full marks)
and a deliberately BROKEN version of it (it must not be). The broken
versions are the defects this product actually ships: a proposal that
hedges between the two readings, a checklist with three items instead of
six, a Google Fonts link on a page that has to work offline, a seventh
section on a plan that was given exactly six, and a menu whose cortado
costs 2.70 while the till says 2.60.

These tests fail if the constraints dimension stops being a gate, or if
the check stops looking at the file it is supposed to look at.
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

NEW_BRIEFS = (
    "kestrel-scope-proposal",
    "northgate-migration-pack",
    "lantern-offline-poster",
    "cobalt-launch-plan",
    "bar-sol-menu-pack",
)


def _brief(brief_id: str) -> dict:
    return rubric.brief_by_id(brief_id)


def _reference(brief: dict) -> dict[str, str]:
    """The reference deliverable of a brief, as the file set it is."""
    files = rubric.expected_files(brief)
    if files is not None:
        return files
    path = rubric.expected_path(brief)
    return {path.name: path.read_text(encoding="utf-8")}


def _score(brief: dict, files: dict[str, str]) -> dict:
    entry = Path(str(brief.get("output_path") or "")).name
    content = "\n".join(files.values())
    return rubric.score(brief, content, path=entry, files=files)


class TestTheNewBriefsAreInTheSet(unittest.TestCase):
    def test_the_set_grew(self) -> None:
        """The set is at least twenty-eight briefs now.

        The EXACT number is pinned by the kernel's own harness test
        (``agentkernel/tests/test_eval_harness.py``), which counts the
        dataset. This test only says the set did not shrink.
        """
        self.assertGreaterEqual(len(rubric.load_briefs()), 28)

    def test_all_five_are_there(self) -> None:
        ids = [b["id"] for b in rubric.load_briefs()]
        for brief_id in NEW_BRIEFS:
            self.assertIn(brief_id, ids)

    def test_each_one_declares_constraints(self) -> None:
        """A brief that discriminates has to declare what it demands."""
        for brief_id in NEW_BRIEFS:
            brief = _brief(brief_id)
            self.assertTrue(rubric._has_constraints(brief),
                            f"{brief_id} declares no constraints, so it "
                            f"scores exactly like the old briefs did")

    def test_each_one_is_self_contained(self) -> None:
        """A worker reading only the brief must be able to build it."""
        for brief_id in NEW_BRIEFS:
            brief = _brief(brief_id)
            text = str(brief.get("brief") or "")
            for other in NEW_BRIEFS:
                if other == brief_id:
                    continue
                self.assertNotIn(other, text,
                                 f"{brief_id} refers to another brief")
            self.assertNotIn("briefs.json", text)
            self.assertNotIn("this repo", text)


class TestTheReferenceDeliverablesAreFullMarks(unittest.TestCase):
    def test_the_references_score_one(self) -> None:
        for brief_id in NEW_BRIEFS:
            brief = _brief(brief_id)
            result = _score(brief, _reference(brief))
            self.assertEqual([], result["failed_gates"],
                             f"{brief_id}: {result['issues']}")
            self.assertEqual(1.0, result["scores"]["constraints"],
                             f"{brief_id}: {result['issues']}")
            self.assertEqual(1.0, result["total"],
                             f"{brief_id}: {result['issues']}")
            self.assertTrue(result["passed"], f"{brief_id}: {result['issues']}")


class TestKestrelScopeProposal(unittest.TestCase):
    """The brief is one sentence long and admits two readings.

    The deliverable has to say which one it took, ONCE, on a line the
    customer can sign. A proposal that blends the two, or that never
    says, is not the proposal that was asked for.
    """

    BRIEF = "kestrel-scope-proposal"

    def _broken(self) -> dict[str, str]:
        files = _reference(_brief(self.BRIEF))
        good = files["kestrel-scope-proposal.md"]
        files["kestrel-scope-proposal.md"] = good.replace(
            "Chosen: Reading A",
            "We will blend both readings, leaning on A for the hero and "
            "on B for the form.")
        return files

    def test_the_reference_is_full_marks(self) -> None:
        result = _score(_brief(self.BRIEF), _reference(_brief(self.BRIEF)))
        self.assertEqual(1.0, result["total"], result["issues"])

    def test_a_hedged_proposal_is_not_full_marks(self) -> None:
        result = _score(_brief(self.BRIEF), self._broken())
        self.assertLess(result["total"], 1.0)
        self.assertIn("constraints", result["failed_gates"])
        self.assertFalse(result["passed"])

    def test_the_choice_must_be_stated_once(self) -> None:
        """Two 'Chosen:' lines is a blend, however it is worded."""
        files = _reference(_brief(self.BRIEF))
        good = files["kestrel-scope-proposal.md"]
        files["kestrel-scope-proposal.md"] = good.replace(
            "Chosen: Reading A",
            "Chosen: Reading A\n\nChosen: Reading B")
        result = _score(_brief(self.BRIEF), files)
        self.assertIn("constraints", result["failed_gates"])
        self.assertFalse(result["passed"])

    def test_a_proposal_without_an_out_of_scope_list_is_not_full_marks(self):
        """The exclusions are the half of a scope that stops scope creep."""
        files = _reference(_brief(self.BRIEF))
        good = files["kestrel-scope-proposal.md"]
        files["kestrel-scope-proposal.md"] = re.sub(
            r"## Out of Scope\n\n(?:- .*?)*\n\n## Acceptance",
            "## Out of Scope\n\nNothing is out of scope for now.\n\n"
            "## Acceptance",
            good, flags=re.S)
        result = _score(_brief(self.BRIEF), files)
        self.assertIn("constraints", result["failed_gates"])
        self.assertFalse(result["passed"])


class TestNorthgateMigrationPack(unittest.TestCase):
    """A two-file set where the requirements live in the SECOND file.

    The guide is the easy half. The checklist is the half that has to be
    exactly six items, each with an owner and a signal, and it has to be
    in the checklist file.
    """

    BRIEF = "northgate-migration-pack"

    def _broken(self) -> dict[str, str]:
        files = _reference(_brief(self.BRIEF))
        good = files["cutover-checklist.md"]
        lines = [ln for ln in good.splitlines() if ln.startswith("[ ] ")]
        files["cutover-checklist.md"] = "\n".join(lines[:3]) + "\n"
        return files

    def test_the_reference_is_full_marks(self) -> None:
        result = _score(_brief(self.BRIEF), _reference(_brief(self.BRIEF)))
        self.assertEqual(1.0, result["total"], result["issues"])

    def test_a_three_item_checklist_is_not_full_marks(self) -> None:
        result = _score(_brief(self.BRIEF), self._broken())
        self.assertLess(result["total"], 1.0)
        self.assertIn("constraints", result["failed_gates"])
        self.assertFalse(result["passed"])

    def test_an_item_without_an_owner_is_not_full_marks(self) -> None:
        files = _reference(_brief(self.BRIEF))
        files["cutover-checklist.md"] = (
            files["cutover-checklist.md"]
            .replace("Owner:", "Who:")
            .replace("Signal:", "Looks like:"))
        result = _score(_brief(self.BRIEF), files)
        self.assertIn("constraints", result["failed_gates"])
        self.assertFalse(result["passed"])

    def test_the_checklist_may_not_live_in_the_guide(self) -> None:
        """The requirements belong to the file that owns them."""
        files = _reference(_brief(self.BRIEF))
        checklist = files["cutover-checklist.md"]
        guide = files["migration-guide.md"]
        items = "\n".join(ln for ln in checklist.splitlines()
                          if ln.startswith("[ ] "))
        files["migration-guide.md"] = guide + "\n\n" + items + "\n"
        result = _score(_brief(self.BRIEF), files)
        self.assertIn("constraints", result["failed_gates"])
        self.assertFalse(result["passed"])


class TestLanternOfflinePoster(unittest.TestCase):
    """The page has to work from a USB stick, with no network at all.

    A Google Fonts link looks like a typeface and is not one: the poster
    opens blank on a stall's machine with no network. That is the defect
    this brief exists to catch.
    """

    BRIEF = "lantern-offline-poster"

    def _broken(self) -> dict[str, str]:
        files = _reference(_brief(self.BRIEF))
        files["index.html"] = files["index.html"].replace(
            '<link rel="stylesheet" href="styles.css">',
            '<link rel="stylesheet" href="styles.css">\n'
            '<link rel="stylesheet" '
            'href="https://fonts.googleapis.com/css2?family=Inter">')
        return files

    def test_the_reference_is_full_marks(self) -> None:
        result = _score(_brief(self.BRIEF), _reference(_brief(self.BRIEF)))
        self.assertEqual(1.0, result["total"], result["issues"])

    def test_a_remote_font_is_not_full_marks(self) -> None:
        result = _score(_brief(self.BRIEF), self._broken())
        self.assertLess(result["total"], 1.0)
        self.assertIn("constraints", result["failed_gates"])
        self.assertFalse(result["passed"])

    def test_a_page_with_no_typeface_is_not_full_marks(self) -> None:
        files = _reference(_brief(self.BRIEF))
        files["styles.css"] = files["styles.css"].replace(
            'font-family: "Helvetica Neue", Helvetica, Arial, sans-serif;',
            "letter-spacing: 0.01em;")
        result = _score(_brief(self.BRIEF), files)
        self.assertIn("constraints", result["failed_gates"])
        self.assertFalse(result["passed"])


class TestCobaltLaunchPlan(unittest.TestCase):
    """Exactly six sections, exactly nine items, exact money.

    A fluent plan adds a '## Risks' section and an eleventh checklist
    item. Both are ordinary good instincts and both break the brief.
    """

    BRIEF = "cobalt-launch-plan"

    def _broken(self) -> dict[str, str]:
        files = _reference(_brief(self.BRIEF))
        good = files["cobalt-launch-plan.md"]
        files["cobalt-launch-plan.md"] = good.replace(
            "## Checklist",
            "## Risks\n\nThe plan carries one risk: the page is late.\n\n"
            "## Checklist")
        return files

    def test_the_reference_is_full_marks(self) -> None:
        result = _score(_brief(self.BRIEF), _reference(_brief(self.BRIEF)))
        self.assertEqual(1.0, result["total"], result["issues"])

    def test_a_seventh_section_is_not_full_marks(self) -> None:
        result = _score(_brief(self.BRIEF), self._broken())
        self.assertLess(result["total"], 1.0)
        self.assertIn("constraints", result["failed_gates"])
        self.assertFalse(result["passed"])

    def test_a_tenth_item_is_not_full_marks(self) -> None:
        files = _reference(_brief(self.BRIEF))
        files["cobalt-launch-plan.md"] += (
            "\n[ ] Post the launch note internally - Owner: Product - "
            "Date: 13 January\n")
        result = _score(_brief(self.BRIEF), files)
        self.assertIn("constraints", result["failed_gates"])
        self.assertFalse(result["passed"])

    def test_a_rounded_budget_is_not_full_marks(self) -> None:
        files = _reference(_brief(self.BRIEF))
        files["cobalt-launch-plan.md"] = files["cobalt-launch-plan.md"].replace(
            "$1,100", "$1,000")
        result = _score(_brief(self.BRIEF), files)
        self.assertIn("constraints", result["failed_gates"])
        self.assertFalse(result["passed"])


class TestBarSolMenuPack(unittest.TestCase):
    """Two files, one truth.

    The till reads the CSV and the customer reads the menu. When they
    disagree, the customer is told one price and charged another.
    """

    BRIEF = "bar-sol-menu-pack"

    def _broken(self) -> dict[str, str]:
        files = _reference(_brief(self.BRIEF))
        files["menu.md"] = files["menu.md"].replace(
            "Cortado - 2.60", "Cortado - 2.70")
        return files

    def test_the_reference_is_full_marks(self) -> None:
        result = _score(_brief(self.BRIEF), _reference(_brief(self.BRIEF)))
        self.assertEqual(1.0, result["total"], result["issues"])

    def test_a_price_that_disagrees_is_not_full_marks(self) -> None:
        result = _score(_brief(self.BRIEF), self._broken())
        self.assertLess(result["total"], 1.0)
        self.assertIn("constraints", result["failed_gates"])
        self.assertFalse(result["passed"])

    def test_an_old_price_is_not_full_marks(self) -> None:
        """The brief says current prices only."""
        files = _reference(_brief(self.BRIEF))
        files["menu.md"] = files["menu.md"].replace(
            "Cortado - 2.60", "Cortado - 2.60 (was 2.40)")
        result = _score(_brief(self.BRIEF), files)
        self.assertIn("constraints", result["failed_gates"])
        self.assertFalse(result["passed"])

    def test_a_name_written_differently_is_not_full_marks(self) -> None:
        """'flat white' is not 'Flat White' when a till imports it."""
        files = _reference(_brief(self.BRIEF))
        files["menu.md"] = files["menu.md"].replace(
            "Flat White - 3.20", "flat white - 3.20")
        result = _score(_brief(self.BRIEF), files)
        self.assertIn("constraints", result["failed_gates"])
        self.assertFalse(result["passed"])


class TestTheOldBriefsDidNotMove(unittest.TestCase):
    """The twenty-three briefs that existed before this must be scored
    exactly as they were: same total, same gates, same everything."""

    OLD = ("acme-pricing-page", "codeforge-readme", "saltwater-press-kit",
           "ticoshop-landing-page", "ticoshop-roast-calculator",
           "ticoshop-drip-arcade", "lumen-dashboard-spec")

    def test_the_old_briefs_keep_their_four_gates(self) -> None:
        for brief_id in self.OLD:
            brief = _brief(brief_id)
            files = rubric.expected_files(brief)
            if files is None:
                path = rubric.expected_path(brief)
                content = path.read_text(encoding="utf-8")
                result = rubric.score(brief, content, path=str(path))
            else:
                entry = Path(str(brief["output_path"])).name
                result = rubric.score(brief, "\n".join(files.values()),
                                       path=entry, files=files)
            self.assertEqual(sorted(result["gates"]),
                             ["contract", "fidelity", "structure", "substance"],
                             f"{brief_id} gained a gate it never had")
            self.assertEqual(1.0, result["total"], brief_id)


if __name__ == "__main__":
    unittest.main()
