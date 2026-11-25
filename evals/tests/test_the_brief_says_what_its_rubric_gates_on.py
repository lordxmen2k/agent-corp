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

WHY THE KNOWN LIST IS EMPTY NOW

It was not empty. Six briefs in the set predated the ladder and still
disagreed with their own rubric: ``bolt-brand-voice`` (300 in the prose,
400 in the rubric), ``reconcile-wallet-docs`` (300/400), ``pawpal-emails``
(300/350), ``tico-logo`` (none/400), ``miratent-translation`` (none/100)
and ``neuragreet-system-spec`` (none/800). Every one of them is a case
where a worker that followed the brief EXACTLY could be failed for
breaking a rule the brief never gave it.

v2.2.345 moved their prose to the floor their rubric already enforced.
The rubric did not move -- a correction moves a check TOWARD the brief,
never a bar the brief set -- and the reference deliverables still score
1.000, because they already satisfied the floors the rubrics demanded.

The list stays in the file because it is the gate. A brief that breaks
the rule again goes back on it, and this test fails until the list says
so. An empty list is a claim, and the claim is checked.

This test FAILS on the tree before the ladder's briefs were fixed, on
assertions: ``ridgeline-standfirst`` had no word count in its prose, and
``nimbusdesk-saas`` named neither the tables nor the endpoint prefix.
"""
from __future__ import annotations

import os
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

#: The briefs whose prose still disagrees with their rubric.
#:
#: v2.2.345. THE LIST IS EMPTY. The six briefs that were on it have had
#: their prose moved to the floor their own rubric enforces -- the rubric
#: already demanded those numbers, and the prose did not say them, so a
#: worker that followed the brief exactly could be failed for breaking a
#: rule it was never given. The list stays in the file because it is the
#: gate: a brief that breaks the rule again goes back on it, and this
#: test fails until the list says so.
KNOWN: dict[str, str] = {}

#: THE GATES A BRIEF MAKES THE WORKER COMPUTE.
#:
#: v2.2.349. The general gate -- every gate a rubric enforces
#: must be satisfiable from the brief's own prose -- has ONE
#: kind of exception, and it is not an exception at all: a
#: value the brief makes the worker CALCULATE from the data it
#: ships. ``grayling-settlement-reconciliation`` gates on the
#: fee (739) and the net (147471); both are 50 bps of each
#: settlement's gross, taken on that settlement alone, and
#: stating them in the prose would hand the worker its own
#: answer. The brief states the RULE and the data; the worker
#: does the arithmetic and is judged on the arithmetic.
#:
#: The list is EXACT: a brief that breaks the general gate goes
#: on it and this test fails until the list says so, and a
#: brief that is fixed comes off it and this test fails until
#: the list says so. A computed gate that grows by accident is
#: a gate that stops being one.
COMPUTED: dict[str, str] = {
    "grayling-settlement-reconciliation": (
        "the fee (739), the net (147471) and the TOTAL row of "
        "the price CSV are COMPUTED from the statement the "
        "brief ships -- 50 bps of each settlement's gross, taken "
        "on that settlement alone -- and stating them would "
        "hand the worker its own answer"),
}

#: The ladder's briefs, and the facts their rubrics gate on.
LADDER_FACTS = {
    "ridgeline-standfirst": ["120 words"],
    "nimbusdesk-saas": ["customers", "subscriptions", "audit_log",
                        "/api/customers"],
}


def _prose(brief: dict) -> str:
    return str(brief.get("brief") or "")


def _briefs_path() -> Path:
    """The briefs file this gate reads.

    The RED proof points ``AGENT_CORP_BRIEFS`` at the PRE-FIX briefs, so
    this same test file fails on the old briefs, on an assertion.
    """
    override = os.environ.get("AGENT_CORP_BRIEFS")
    if override:
        return Path(override)
    return REPO / "evals" / "briefs.json"


def _floor_stated(prose: str) -> int:
    """The HIGHEST word count the prose states, or 0 for none."""
    best = 0
    for raw in WORD_RE.findall(prose):
        try:
            best = max(best, int(raw.replace(",", "")))
        except ValueError:
            continue
    return best


def _unanchored(pattern: str) -> str:
    """Drop the LINE anchors of a gate, and nothing else.

    A ``^`` inside a CHARACTER CLASS is not an anchor:
    ``[^^*]`` is "any character that is not an asterisk", and a
    stripper that removes every ``^`` turns it into "an
    asterisk" -- which matches nothing else -- and then reports a
    brief that satisfies its gate as one that does not. That is
    not a theoretical worry: it is exactly what a first version
    of this checker did.
    """
    p = str(pattern)
    p = re.sub(r"(\(\?[aimsux]+\))\^", r"\1", p)
    p = re.sub(r"^\^", "", p)
    p = re.sub(r"\$$", "", p)
    return p


def _gates(brief: dict) -> list[tuple[str, str]]:
    """Every gate the brief's own rubric enforces."""
    rub = brief.get("rubric") or {}
    out: list[tuple[str, str]] = []
    for pat in rub.get("required_regex") or []:
        out.append(("required_regex", str(pat)))
    for pat in (rub.get("min_counts") or {}):
        out.append(("min_counts", str(pat)))
    for kind in ("required_sections", "required_elements",
                 "required_fields"):
        for item in rub.get(kind) or []:
            out.append((kind, str(item)))
    for name in sorted(rub.get("per_file_required") or {}):
        for pat in (rub.get("per_file_required") or {})[name] or []:
            out.append(("per_file_required:%s" % name, str(pat)))
    return out


def _missing(brief: dict) -> list[str]:
    """The gates the brief's prose does NOT satisfy.

    A plain-substring gate is checked the way the rubric checks
    it: a case-insensitive substring of the prose. A pattern gate
    is checked by running it against the prose with the line
    anchors removed -- because the question is not "does this
    pattern match the prose" but "does the prose contain a form
    that SATISFIES this gate". A brief that shows the shape
    somewhere else in its text is a brief that showed it.
    """
    prose = _prose(brief)
    low = prose.lower()
    out: list[str] = []
    for kind, pat in _gates(brief):
        if kind in ("required_sections", "required_elements",
                     "required_fields"):
            if pat.lower() not in low:
                out.append("%s %r" % (kind, pat))
            continue
        try:
            if not re.search(_unanchored(pat), prose, re.M):
                out.append("%s %r" % (kind, pat))
        except re.error as exc:
            out.append("%s %r does not compile: %s"
                       % (kind, pat, exc))
    return out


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

    def test_every_gate_is_stated_in_the_brief_that_enforces_it(self):
        """THE GENERAL GATE. A worker that follows the brief
        exactly must not be failed for breaking a rule the brief
        never gave it.

        v2.2.345 checked the word floors and three hardcoded ladder
        facts. It never checked the SHAPE gates, and the shape
        gates are where the measurement caught one:
        ``reconcile-wallet-docs`` gates on four ``### `` headings
        and its prose asked for six ``##`` sections -- and the
        worker wrote exactly what it was told and was failed for
        it (0.750, "must match '(?m)^### ' at least 4 time(s),
        found 0").
        """
        offenders: dict[str, list[str]] = {}
        for brief in rubric.load_briefs():
            missing = _missing(brief)
            if missing:
                offenders[brief["id"]] = missing
        for brief_id, missing in sorted(offenders.items()):
            if brief_id in COMPUTED:
                continue
            self.fail(
                "the brief does not say what its rubric gates on: "
                "%s -- %s" % (brief_id, "; ".join(missing)))

    def test_the_computed_list_is_exact(self):
        """A computed gate that grows by accident is not a gate.

        The list holds the briefs whose gates are COMPUTED rather
        than stated. A brief that breaks the general gate goes on
        it; a brief that is fixed comes off it. Either way the list
        has to be right.
        """
        offenders = {b["id"] for b in rubric.load_briefs()
                     if _missing(b)}
        self.assertEqual(
            offenders, set(COMPUTED),
            "the set of briefs whose prose disagrees with their "
            "rubric has moved. Update COMPUTED with the name and "
            "the reason, and fix the brief if it should have been "
            "fixed.")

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

        v2.2.349. The MEASUREMENT found the third one:
        ``beaconform-invoice-checker`` scored 0.550 with "contains
        banned phrase: 'placeholder'", and its deliverable is an HTML
        page with a textarea -- so the attribute is the natural way to
        hold the example text. The word comes off that brief's list
        too, and this test names it.

        The kernel's ALWAYS-ON template-slot rule is untouched: it still
        catches ``[FOUNDER ONE NAME]`` in any file.
        """
        for brief_id in ("nimbusdesk-saas", "lumigreet-web-app",
                          "beaconform-invoice-checker"):
            brief = rubric.brief_by_id(brief_id)
            self.assertTrue(brief, "no brief with the id %r" % brief_id)
            banned = (brief.get("rubric") or {}).get("no_banned_phrases") or []
            self.assertNotIn(
                "placeholder", [str(b).lower() for b in banned],
                "%s bans the word 'placeholder', so a deliverable that "
                "ships markup with a FILLED placeholder attribute is failed "
                "for using the attribute" % brief_id)

    def test_every_brief_declares_the_file_it_owes(self) -> None:
        """v2.2.351. A BRIEF THAT OWNS ONE FILE SAYS SO.

        THE DEFECT

        The kernel builds a job's file set by PARSING the brief's own
        contract block (``brief.declared_contract``). A brief with no
        block -- and whose prose names the file only as a path
        (``jobs/<task_id>/bolt-brand-voice.md``, which the heuristic scan
        does not read as a file name) -- gives the kernel NO file set at
        all. And then the kernel holds nothing::

            declared = [contract.get("required_files") or []]
            if not declared:
                # The brief declares no file set: the kernel has no
                # contract to hold the plan to, and it does not invent one.
                return items, [], []

        TWENTY-FIVE of the forty-one briefs declared no file set -- every
        document brief but one. The one that DID declare one
        (``ridgeline-standfirst``) is the only document brief that scored
        1.000.

        Live proof -- the Bolt brand-voice eval job (18b30851), measured
        on the deployed v2.2.349 build, 2026-11-25: the brief asks for ONE
        file, and the job reached EIGHT pieces, six of them owning the
        same file. The last QC verdict said the deliverable was
        "byte-identical to the version QC already rejected", because the
        fixes went to the other files.

        THE RULE. Every brief declares the file it owes, and the file it
        owes is the one its ``output_path`` names.

        The brief's own rubric is NOT moved: the rubric reads
        ``rubric.required_files`` and ``output_path``, never the prose, so
        no gate moves and the reference deliverables still score 1.000.
        """
        from agentkernel.brief import declared_contract

        offenders: dict[str, str] = {}
        for brief in rubric.load_briefs(_briefs_path()):
            prose = _prose(brief)
            contract = declared_contract(prose)
            files = [str(n).strip()
                     for n in (contract.get("required_files") or [])
                     if str(n).strip()]
            if not files:
                offenders[brief["id"]] = (
                    "the brief declares no file set, so the kernel has no "
                    "contract to hold the plan to")
                continue
            wanted = str(brief.get("output_path") or "").strip()
            if wanted and wanted not in files:
                offenders[brief["id"]] = (
                    "the brief declares %s but the job owes %s"
                    % (", ".join(files), wanted))
        for brief_id, why in sorted(offenders.items()):
            self.fail("the brief does not declare the file it owes: "
                      "%s -- %s" % (brief_id, why))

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
