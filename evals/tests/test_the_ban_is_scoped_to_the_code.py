"""The nimbusdesk ban on network APIs is scoped to the app's CODE.

v2.2.352. THE SEVENTH DEFECT, AND IT IS THE BENCHMARK'S RULE.

The HARD brief (``nimbusdesk-saas``) scored **0.700** on the v2.2.351
build: the job COMPLETED (state=done, six files, 93 KB) and exactly one
gate failed -- ``constraints``, on *"must not match '(?i)XMLHttpRequest'"*.

The delivered set was CORRECT. Measured on the shipped files::

    $ grep -in "xmlhttprequest" nimbusdesk-app.js nimbusdesk-app.html \
          nimbusdesk-app.css nimbusdesk-readme.md
    (nothing)
    $ grep -in "xmlhttprequest" nimbusdesk-api.md
    7:> `fetch` or `XMLHttpRequest`, and the page loads no remote resource.

One sentence in the API DOCUMENT -- and it says the app does NOT use
them. The brief asks for that document: *"nimbusdesk-api.md is the API
the app is written against, and it names the endpoints for reading the
customers, adding a customer and changing a customer."*

So the rule as written failed a deliverable for a document the brief
asked for, and the rule's own subject -- the APP -- was clean.

THE RULE: A BAN ON A TECHNOLOGY IN THE CODE IS A BAN ON THE CODE. The
ban moves from ``forbidden_regex`` (every file in the set) to
``per_file_forbidden`` (the three files that are code), and the bar for
those three files does not move at all.

This is a change to the BENCHMARK, not to the product, and it is
reported as one.
"""
from __future__ import annotations

import json
import os
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BRIEFS = Path(os.environ.get("AGENT_CORP_BRIEFS",
                             ROOT / "evals" / "briefs.json"))


def _briefs() -> dict:
    return json.loads(BRIEFS.read_bytes().decode("utf-8", "replace"))


class TestTheNetworkApiBanIsScopedToTheCode(unittest.TestCase):
    """THE SEVENTH DEFECT: the rule failed a correct deliverable."""

    def setUp(self) -> None:
        self.briefs = {b["id"]: b for b in _briefs()["briefs"]}

    def test_the_hard_brief_has_no_file_wide_ban_on_the_network_apis(self):
        """THE FIX. The ban is not file-wide any more.

        This is the assertion that fails on the pre-fix briefs: the ban
        was ``forbidden_regex``, which the scorer applies to every file
        of the set -- including the API document that describes the API.
        """
        brief = self.briefs["nimbusdesk-saas"]
        rubric = brief.get("rubric") or {}
        self.assertEqual(
            [], list(rubric.get("forbidden_regex") or []),
            "the ban on the network APIs is file-wide again, so the API "
            "document that names them fails the deliverable")
        self.assertTrue(
            (rubric.get("per_file_forbidden") or {}),
            "the ban on the network APIs must be scoped to the files that "
            "are code")

    def test_the_ban_still_covers_the_three_code_files(self):
        """THE BAR FOR THE CODE DOES NOT MOVE."""
        rubric = self.briefs["nimbusdesk-saas"].get("rubric") or {}
        per_file = rubric.get("per_file_forbidden") or {}
        for name in ("nimbusdesk-app.html", "nimbusdesk-app.css",
                     "nimbusdesk-app.js"):
            self.assertIn(name, per_file,
                          "the code file %s is not covered by the ban on "
                          "the network APIs" % name)
            patterns = " ".join(str(p) for p in per_file.get(name) or [])
            self.assertIn("XMLHttpRequest", patterns,
                          "the ban no longer forbids XMLHttpRequest in %s"
                          % name)
            self.assertIn("fetch", patterns,
                          "the ban no longer forbids fetch() in %s" % name)

    def test_the_documents_are_not_covered(self):
        """The API document and the README are prose, not code."""
        rubric = self.briefs["nimbusdesk-saas"].get("rubric") or {}
        per_file = rubric.get("per_file_forbidden") or {}
        for name in ("nimbusdesk-api.md", "nimbusdesk-readme.md"):
            self.assertNotIn(
                name, per_file,
                "the ban on the network APIs is applied to %s, which is a "
                "document the brief asked for" % name)


if __name__ == "__main__":
    unittest.main()
