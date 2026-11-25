"""A BAN ON A TECHNOLOGY IS A BAN ON ITS USE -- UNLESS THE PROSE NAMES IT.

v2.2.352. THE EIGHTH DEFECT, AND IT IS THE BENCHMARK'S RULE AGAIN.

The v2.2.352 ladder measured MEDIUM for the first time: ``beaconform-
invoice-checker`` COMPLETED (state ``done``, 14.5 minutes, where the
v2.2.351 build timed out at 3,600 s), and scored **0.700**. One gate
failed -- ``constraints``, on *"must not match '(?i)XMLHttpRequest'"*.

The delivered set was CORRECT. Measured on the shipped files::

    beaconform-checker.js:8 | * XMLHttpRequest, no web fonts, no external assets.

ONE line, and it is a COMMENT: the file says which technologies it does
NOT use. The app itself contains no ``fetch(``, no ``XMLHttpRequest`` call
and no remote font. The delivered set was 31,206 bytes across three files.

Now compare the two briefs that ban this technology:

* ``beaconform-invoice-checker`` -- the prose says *"no network **calls**
  of any kind -- no web fonts, no data sent anywhere"*. That is a
  BEHAVIOUR. The word ``XMLHttpRequest`` is never given to the worker.
* ``lantern-offline-poster`` -- the prose says *"No fetch, no
  XMLHttpRequest, no @import"*. That is a WORD, and the worker is given it.

So one brief's gate measured a behaviour and the other's measured a word --
and the worker only ever saw the prose, never the rubric. A worker who
follows the brief exactly was failed for a rule the brief never gave it.

THE RULE: A GATE MUST ENFORCE WHAT THE PROSE GAVE THE WORKER.

  * a prose that promises a CALL gets a call-shaped gate
    (``beaconform-invoice-checker``, ``nimbusdesk-saas``);
  * a prose that NAMES the technology gets the token gate it was given
    (``lantern-offline-poster``), and that gate does NOT move.

The bar does not move either: a file that really calls
``new XMLHttpRequest()`` fails under the new rule exactly as it failed
under the old one. The same delivered bytes score **0.700** under the
token ban and **1.000** under the call ban.

This is a change to the BENCHMARK, not to the product, and it is reported
as one.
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

#: a line of JavaScript that NAMES the technology and says it is not used
MENTION = " * XMLHttpRequest, no web fonts, no external assets."
#: a line of JavaScript that USES the technology
CALL = "var xhr = new XMLHttpRequest();"


def _briefs() -> dict:
    return json.loads(BRIEFS.read_bytes().decode("utf-8", "replace"))


def _patterns(brief: dict) -> list[str]:
    """Every ban pattern the brief declares, file-wide or per-file."""
    r = brief.get("rubric") or {}
    out = [str(p) for p in (r.get("forbidden_regex") or [])]
    for pats in (r.get("per_file_forbidden") or {}).values():
        out.extend(str(p) for p in (pats or []))
    return out


class TestTheBanMeasuresACallNotAWord(unittest.TestCase):
    """THE EIGHTH DEFECT: the gate measured a word the prose never gave."""

    def setUp(self) -> None:
        self.briefs = {b["id"]: b for b in _briefs()["briefs"]}

    # ------------------------------------------------------------------
    # THE FIX
    # ------------------------------------------------------------------
    def test_the_beaconform_ban_is_call_shaped(self):
        """THE FIX. The MEDIUM brief's ban measures a CALL.

        This is the assertion that fails on the pre-fix briefs: the ban
        was ``(?i)XMLHttpRequest`` -- the token -- so a COMMENT naming
        the technology to say it is not used failed the deliverable.
        """
        patterns = _patterns(self.briefs["beaconform-invoice-checker"])
        hits = [p for p in patterns if re.search(p, CALL)]
        self.assertTrue(
            hits,
            "the ban on the network APIs no longer matches a call, so an "
            "app that really calls new XMLHttpRequest() would pass")
        for p in patterns:
            if not re.search(p, CALL):
                continue
            self.assertIsNone(
                re.search(p, MENTION),
                "the ban %r still matches a MENTION of the technology, so a "
                "comment that says the app does not use it fails the "
                "deliverable" % p)

    def test_the_nimbusdesk_ban_is_call_shaped(self):
        """THE SAME BAN, IN THE OTHER BRIEF THAT PROMISES NO CALLS.

        v2.2.352 scoped the nimbusdesk ban to the three code files. The
        token could still bite INSIDE a code file, in a comment.
        """
        patterns = _patterns(self.briefs["nimbusdesk-saas"])
        hits = [p for p in patterns if re.search(p, CALL)]
        self.assertTrue(
            hits,
            "the ban on the network APIs no longer matches a call in the "
            "HARD brief")
        for p in patterns:
            if not re.search(p, CALL):
                continue
            self.assertIsNone(
                re.search(p, MENTION),
                "the ban %r still matches a MENTION of the technology in the "
                "HARD brief" % p)

    # ------------------------------------------------------------------
    # THE BAR DOES NOT MOVE
    # ------------------------------------------------------------------
    def test_a_real_call_is_still_caught(self):
        """THE BAR FOR THE CODE DOES NOT MOVE.

        A file that really calls the API fails under the new rule exactly
        as it failed under the old one.
        """
        for brief_id in ("beaconform-invoice-checker", "nimbusdesk-saas"):
            brief = self.briefs[brief_id]
            patterns = _patterns(brief)
            self.assertTrue(
                any(re.search(p, CALL) for p in patterns),
                "%s no longer catches a real call" % brief_id)

    def test_a_fetch_call_is_still_caught(self):
        """``fetch(`` was already a call-shaped ban. It stays."""
        for brief_id in ("beaconform-invoice-checker", "nimbusdesk-saas"):
            patterns = _patterns(self.briefs[brief_id])
            self.assertTrue(
                any(re.search(p, "fetch(url)") for p in patterns),
                "%s no longer catches a fetch() call" % brief_id)

    # ------------------------------------------------------------------
    # THE RULE THAT WAS GIVEN IS KEPT
    # ------------------------------------------------------------------
    def test_the_brief_that_names_the_technology_keeps_its_token_ban(self):
        """A PROSE THAT NAMES THE TECHNOLOGY GETS THE TOKEN GATE.

        ``lantern-offline-poster`` says *"No fetch, no XMLHttpRequest, no
        @import"* -- the worker is given the WORD, so the token ban is
        exactly the rule it was given and it does NOT move.
        """
        patterns = _patterns(self.briefs["lantern-offline-poster"])
        hits = [p for p in patterns if re.search(p, MENTION)]
        self.assertTrue(
            hits,
            "the lantern brief's prose names XMLHttpRequest, so its ban must "
            "still match the word -- moving it would weaken a rule the "
            "worker was actually given")

    # ------------------------------------------------------------------
    # THE RUBRIC DID NOT MOVE
    # ------------------------------------------------------------------
    def test_every_reference_deliverable_still_scores_one(self):
        """All 41 reference deliverables still score 1.000."""
        for brief in rubric.load_briefs(BRIEFS):
            files = rubric.reference_deliverable(brief)
            result = rubric.score(brief, "\n".join(files.values()),
                                  path=str(brief.get("output_path") or ""),
                                  files=files)
            self.assertTrue(
                result.get("passed"),
                "%s: %s" % (brief["id"], result.get("issues")))
            self.assertEqual(
                1.0, float(result.get("total")),
                "%s: the reference is no longer full marks" % brief["id"])


if __name__ == "__main__":
    unittest.main()
