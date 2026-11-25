"""A GATE ON A FACT MUST MEASURE THE FACT, NOT ONE SPELLING OF IT.

v2.2.353. THE TENTH DEFECT, found while measuring the Bolt brand-voice eval
job (008ce9e4) on the v2.2.352 build, 2026-11-25.

THE DEFECT

The job COMPLETED and scored **0.750**. One gate failed, ``constraints``,
and the guide it failed carried every one of the ten facts the brief gave::

    line 31  The window is 30 days, in-ride...
    line 43  Two-year warranty on the frame and fork...
    line 61  The return window is 30 days...
    line 63  The warranty is two years on the frame and fork...

The gate wanted the strings ``30-day`` and ``two-year``. The gate is
CASE-SENSITIVE, and so is its spelling of the phrase -- while the brief's
own substring checks (``required_elements``, ``required_sections``) are
case-INsensitive. Two answers to one fact, and the deliverable was failed
for the difference.

THE RULE

A gate must enforce what the prose gave the worker. There are two kinds
of gate, and the prose says which:

* a gate on a FACT STATED IN PROSE -- a duration, a number written in
  words, a phrase. The capitalisation is the writer's choice, and a
  phrase may be hyphenated or spaced. The gate measures the FACT.
* a gate on a TOKEN THE BRIEF SPELLS OUT -- a code identifier, an HTTP
  header, a URL, a CSS declaration, an exact heading, a line that must
  read a certain way. There the SPELLING IS THE CONTRACT, so the gate
  stays case-sensitive.

So the fifteen prose gates move, and the twenty-four token gates do NOT.

THE BAR DOES NOT MOVE

Every reference still scores 1.000, and every defect still breaks a gate.
And a defect that changes a FACT must change it in EVERY spelling: the
ironclad defect said "the case study says nine steps instead of eleven",
but its pattern matched only the lowercase ``eleven`` and left the
capitalised ``Eleven steps`` standing -- so widening the gate would have
left the brief unable to fail. Its pattern is case-insensitive now, and
the brief fails on every spelling.
"""
from __future__ import annotations

import json
import os
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BRIEFS = Path(os.environ.get("AGENT_CORP_BRIEFS",
                             ROOT / "evals" / "briefs.json"))
sys.path.insert(0, str(ROOT / "evals"))
import rubric  # noqa: E402


def _briefs() -> dict:
    return json.loads(BRIEFS.read_bytes().decode("utf-8", "replace"))


def _required(brief: dict) -> list[str]:
    return [str(p) for p in ((brief.get("rubric") or {})
                              .get("required_regex") or [])]


#: The gates that measure a FACT stated in prose.
#:
#: Each entry is (spellings the gate must SEE, spelling it must REJECT).
#: The spellings differ in capitalisation and in the hyphen/space, so a
#: gate that sees all of them is measuring the fact.
PROSE_GATES = {
    "bolt-brand-voice": [
        (["30 days", "30-day", "30 Days", "The window is 30 days, in-ride"],
         "The return window is 45 days"),
        (["two years", "Two-year", "Two years",
          "Two-year warranty on the frame and fork"],
         "The warranty is three years on the frame and fork"),
        (["one business day", "one-business-day", "One Business Day"],
         "two business days"),
    ],
    "reconcile-wallet-docs": [
        (["50 bps", "50 BPS", "the fee is 50 bps"], "the fee is 40 bps"),
        (["per transaction", "per-transaction", "Per transaction"],
         "per invoice"),
    ],
    "ironclad-case-study": [
        (["eleven", "Eleven", "ELEVEN steps"], "nine steps"),
        (["four stages", "Four Stages"], "six stages"),
        (["three and four weeks", "Three and Four Weeks"],
         "two and three weeks"),
        (["shared spreadsheet", "Shared Spreadsheet"], "shared database"),
        (["fleet system", "Fleet System"], "fleet tracker"),
        (["daily status meeting", "Daily Status Meeting"],
         "weekly status meeting"),
    ],
    "meridian-api-reference": [
        (["600 per minute", "600 Per Minute"], "500 per minute"),
    ],
    "juniper-release-notes": [
        (["paused and resumed", "Paused and Resumed"], "paused and deleted"),
        (["half-up", "Half-up", "half up"], "half-even"),
        (["40 percent", "40 Percent"], "45 percent"),
    ],
}

#: The gates where the SPELLING IS THE CONTRACT. They must not move.
TOKEN_GATES = {
    "bluewave-api-client": [
        "class BlueWaveClient", r"def send\(", "import bluewave",
        r"https://api\.bluewave\.test", "Bearer",
    ],
    "reconcile-wallet-docs": ["missing_txs", "delta_cents", r"0\.5%"],
    "juniper-release-notes": ["row_id", r"invoice\.paid"],
    "meridian-api-reference": ["Retry-After"],
    "lantern-offline-poster": [
        r"font-family\s*:[^;}]*\b(sans-serif|serif|monospace)"],
    "kestrel-scope-proposal": [r"Chosen\s*:\s*Reading\s+[AB]"],
    "ridgeline-standfirst": [
        r"(?m)^##\s+New on the menu\s*$",
        r"(?m)^##\s+Where to find it\s*$",
        r"(?m)^##\s+What it costs\s*$",
    ],
    "bolt-brand-voice": [
        r"\$49", r"\$900", r"\$1,600", r"\$1,200", r"\$0\.08", r"\$250",
        r"boltbike\.co/test-ride",
    ],
}


class TestAGateOnAFactMeasuresTheFact(unittest.TestCase):
    """THE TENTH DEFECT: the gate measured one spelling of the fact."""

    def setUp(self) -> None:
        self.briefs = {b["id"]: b for b in _briefs()["briefs"]}

    # ------------------------------------------------------------------
    # THE FIX
    # ------------------------------------------------------------------
    def test_every_prose_gate_sees_every_spelling_of_its_fact(self):
        """A fact stated in prose has no capitalisation of its own."""
        for bid, cases in PROSE_GATES.items():
            required = _required(self.briefs[bid])
            for positives, negative in cases:
                with self.subTest(brief=bid, fact=positives[0]):
                    matching = [p for p in required
                                if all(re.search(p, s) for s in positives)]
                    self.assertTrue(
                        matching,
                        "%s: no gate of this brief sees %r -- the deliverable "
                        "carried the fact and was failed for its spelling"
                        % (bid, positives))
                    for p in matching:
                        self.assertFalse(
                            re.search(p, negative),
                            "%s: the gate %r accepts %r, which does not carry "
                            "the fact at all" % (bid, p, negative))

    def test_the_spellings_that_failed_the_guide_now_pass(self):
        """THE MEASUREMENT. These are the lines the deliverable wrote."""
        required = _required(self.briefs["bolt-brand-voice"])
        for line in (
            "The window is 30 days, in-ride...",
            "Two-year warranty on the frame and fork...",
            "The return window is 30 days...",
            "The warranty is two years on the frame and fork...",
        ):
            with self.subTest(line=line):
                hit = [p for p in required if re.search(p, line)]
                self.assertTrue(
                    hit,
                    "the guide says %r and no gate of the brief sees it: the "
                    "deliverable carried every fact and was failed for its "
                    "capitalisation" % (line,))

    # ------------------------------------------------------------------
    # THE KEPT INVARIANTS
    # ------------------------------------------------------------------
    def test_every_token_gate_is_still_case_sensitive(self):
        """THE SPELLING IS THE CONTRACT. Those gates do not move."""
        for bid, pats in TOKEN_GATES.items():
            required = _required(self.briefs[bid])
            for p in pats:
                with self.subTest(brief=bid, gate=p):
                    self.assertIn(p, required,
                                  "%s lost the token gate %r" % (bid, p))
                    self.assertFalse(
                        p.startswith("(?i)"),
                        "%s: the gate %r names a token the brief spells out, "
                        "so its capitalisation is part of the contract"
                        % (bid, p))

    def test_the_code_tokens_still_catch_the_wrong_spelling(self):
        """A gate that measures a token must still catch a wrong one."""
        bluewave = _required(self.briefs["bluewave-api-client"])
        for p in bluewave:
            with self.subTest(gate=p):
                wrong = (p.replace("BlueWaveClient", "bluewaveclient")
                          .replace("bluewave", "BLUEWAVE")
                          .replace("Bearer", "bearer")
                          .replace("send(", "Send("))
                self.assertFalse(
                    re.search(p, wrong),
                    "the gate %r must still catch a token spelled wrongly"
                    % (p,))

    def test_every_reference_still_scores_one(self):
        """THE BAR DOES NOT MOVE, part two."""
        bad = []
        for br in rubric.load_briefs():
            files = rubric.reference_deliverable(br)
            res = rubric.score(br, "\n".join(files.values()),
                               path=str(br.get("output_path") or ""),
                               files=files)
            if not res.get("passed") or float(res.get("total")) != 1.0:
                bad.append((br["id"], res.get("total")))
        self.assertEqual(
            bad, [],
            "the reference deliverables must all score 1.000: %r" % (bad,))

    def test_every_defect_still_breaks_a_gate(self):
        """A brief that cannot fail is not a brief."""
        broken = []
        for br in rubric.load_briefs():
            files = rubric.reference_deliverable(br)
            bf, _what = rubric.apply_defect(br, files)
            res = rubric.score(br, "\n".join(bf.values()),
                               path=str(br.get("output_path") or ""),
                               files=bf)
            if res.get("passed") or float(res.get("total")) >= 1.0:
                broken.append((br["id"], res.get("total")))
        self.assertEqual(
            broken, [],
            "every brief's defect must break a gate: %r" % (broken,))

    def test_a_defect_that_changes_a_fact_changes_it_in_every_spelling(self):
        """THE IRONCLAD DEFECT. It left a capitalised ``Eleven`` standing."""
        brief = self.briefs["ironclad-case-study"]
        files = rubric.reference_deliverable(brief)
        broken, _what = rubric.apply_defect(brief, files)
        body = "\n".join(broken.values())
        self.assertFalse(
            re.search("eleven", body, re.I),
            "the defect says the case study says nine steps instead of "
            "eleven, and an 'Eleven' survived it in a different spelling: "
            "the gate measures the fact, so the defect must change it in "
            "EVERY spelling")


if __name__ == "__main__":
    unittest.main()
