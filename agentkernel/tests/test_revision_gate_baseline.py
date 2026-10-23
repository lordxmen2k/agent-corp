"""A revision is judged against the version it was asked to change.

v2.2.101. Live symptom: the customer delivered version of a landing page
already had 8 CSS rules for classes the page never used (``.btn``,
``.wordmark-name``, ``.hero-cta``, ...) and 29 page classes with no rule
at all. The customer then opened the "Changes" area and asked for ONE
small edit.

The consistency gate refused the revision's hand-off -- over those
PRE-EXISTING problems, not over anything the revision did -- and told
the worker "the deliverable does NOT hang together yet ... Fix every
problem below". The worker then spent 30 tool calls trying to rewrite
the whole stylesheet, hit the tool cap, and the revision could never
ship.

A revision can never ship when the delivered version it is based on
already has a problem. So the rule is:

* a problem ALREADY in the delivered version is the DELIVERED version's
  problem, not the revision's -- the revision's scope is the
  customer's change and nothing else;
* a problem the revision INTRODUCES is the revision's problem, and is
  still reported;
* a revision that FIXES a baseline problem is not punished for it.

Two things these tests are careful about:

* **A warning is advice, and advice is never subtracted.** A warning
  never blocked a hand-off before this rule existed, and it must not
  start blocking one now -- so it is reported even when the baseline
  has the same one.
* **The baseline is optional.** Without one, the gate says exactly what
  it always said: every error detail, in the same order.

They fail on the old code: ``handoff_problems`` took no ``baseline``
argument, so every call with one raises ``TypeError``, and
``new_findings`` did not exist at all.
"""
from __future__ import annotations

import inspect
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel import static_check  # noqa: E402
from agentkernel.static_check import check_web_set  # noqa: E402


# --------------------------------------------------------------------------
# the delivered version, and the revisions of it
# --------------------------------------------------------------------------

# The page the customer already has: one rule for a class the page never
# uses. That rule is INERT -- it applies to nothing -- and it is the
# delivered version's defect, not a revision's.
DELIVERED_HTML = """<!doctype html>
<html><head><link rel="stylesheet" href="styles.css"></head>
<body><main class="container"><h1 class="hero-title">Coffee</h1>
<section class="card"><h2 class="card-title">La Palma</h2></section>
</main></body></html>
"""

DELIVERED_CSS = """.container { max-width: 1100px; }
.hero-title { font-size: 2rem; }
.card { padding: 1rem; }
.card-title { font-size: 1.25rem; }
.ghost { color: blue; }
"""

DELIVERED_FILES = {
    "index.html": DELIVERED_HTML,
    "styles.css": DELIVERED_CSS,
}

# The revision: it adds ONE more dead rule on top of the delivered one.
REVISION_FILES = dict(DELIVERED_FILES)
REVISION_FILES["styles.css"] = DELIVERED_CSS + ".phantom { color: red; }\n"

# The revision that FIXES the delivered dead rule.
FIXED_FILES = dict(DELIVERED_FILES)
FIXED_FILES["styles.css"] = "".join(
    line + "\n" for line in DELIVERED_CSS.splitlines()
    if ".ghost" not in line)

# A set with one ERROR (the dead rule) and one WARNING (a class nothing
# styles, and nothing explains it). The warning is advice; the error is
# a defect.
MIXED_HTML = """<!doctype html>
<html><head><link rel="stylesheet" href="styles.css"></head>
<body><main class="real"><p class="mystery">hello</p></main></body></html>
"""

MIXED_CSS = """.real { color: red; }
.ghost { color: blue; }
"""

MIXED_FILES = {
    "index.html": MIXED_HTML,
    "styles.css": MIXED_CSS,
}

# A set with THREE errors, so the ORDER of the report can be held to
# something.
MANY_HTML = DELIVERED_HTML.replace(
    "</main>", "</main><script src=\"app.js\" defer></script>")

MANY_CSS = DELIVERED_CSS + ".phantom { color: red; }\n"

MANY_FILES = {
    "index.html": MANY_HTML,
    "styles.css": MANY_CSS,
}

# A baseline that already had ONE of the three errors.
MANY_BASE_FILES = {
    "index.html": MANY_HTML.replace(
        "<script src=\"app.js\" defer></script>", ""),
    "styles.css": "".join(line + "\n" for line in MANY_CSS.splitlines()
                           if ".phantom" not in line),
}

# The exact sentences the checker writes. Both sides of a comparison must
# be produced by the same checker, and the detail is what makes "the
# same problem" recognisable.
DEAD_GHOST = ("the stylesheet has a rule for 'ghost' but nothing in the "
              "page uses that class, so the rule applies to nothing")
DEAD_PHANTOM = ("the stylesheet has a rule for 'phantom' but nothing in "
                "the page uses that class, so the rule applies to nothing")
MISSING_APP_JS = ("the page loads 'app.js' with <script> but that file is "
                  "not part of the deliverable, so the browser gets a 404")
UNSTYLED_MYSTERY = ("the page uses class 'mystery' but no stylesheet rule "
                    "targets it")


class TestTheRevisionIsJudgedAgainstTheVersionItChanges(unittest.TestCase):
    """The gate must not punish a revision for the delivered version."""

    def test_a_dead_rule_with_no_baseline_is_reported(self):
        """The plain case: a set with a defect and no baseline."""
        problems = static_check.handoff_problems(DELIVERED_FILES)
        self.assertEqual([DEAD_GHOST], problems)

    def test_the_dead_rule_the_baseline_already_has_is_not_reported(self):
        """The live defect: the revision carries the defect over.

        The dead rule is in the DELIVERED version, so it is the
        delivered version's problem. The revision's scope is the
        customer's change -- it must not be refused over it.
        """
        problems = static_check.handoff_problems(DELIVERED_FILES,
                                                 DELIVERED_FILES)
        self.assertEqual([], problems,
                         "the revision must not be refused over a problem "
                         "the delivered version already had")

    def test_the_problem_the_revision_introduces_is_reported(self):
        """A revision that ADDS a defect is still refused."""
        problems = static_check.handoff_problems(REVISION_FILES,
                                                 DELIVERED_FILES)
        self.assertEqual([DEAD_PHANTOM], problems,
                         "the problem the revision introduced must be "
                         "reported")

    def test_a_revision_that_fixes_the_baseline_problem_reports_nothing(self):
        """A revision that FIXES a defect is not punished for it."""
        self.assertEqual([], static_check.handoff_problems(FIXED_FILES,
                                                            DELIVERED_FILES))
        # and it is clean on its own terms too
        self.assertEqual([], static_check.handoff_problems(FIXED_FILES))

    def test_the_baseline_none_result_is_exactly_the_old_result(self):
        """No baseline means the gate says what it always said."""
        expected = [f.detail for f in check_web_set(MANY_FILES)
                    if f.severity == "error"]
        self.assertEqual([MISSING_APP_JS, DEAD_GHOST, DEAD_PHANTOM],
                         expected)
        self.assertEqual(expected,
                         static_check.handoff_problems(MANY_FILES, None))
        self.assertEqual(expected,
                         static_check.handoff_problems(MANY_FILES))

    def test_an_empty_baseline_changes_nothing(self):
        """An empty baseline means "no baseline problems"."""
        expected = static_check.handoff_problems(DELIVERED_FILES, None)
        self.assertEqual(expected,
                         static_check.handoff_problems(DELIVERED_FILES, {}))
        self.assertEqual([DEAD_GHOST], expected)

    def test_a_baseline_that_is_not_a_web_set_changes_nothing(self):
        """A baseline of only ``index.html`` has nothing to subtract."""
        expected = static_check.handoff_problems(DELIVERED_FILES, None)
        self.assertEqual(
            expected,
            static_check.handoff_problems(
                DELIVERED_FILES, {"index.html": DELIVERED_HTML}),
            "a baseline that is not a web set must not crash the gate, and "
            "must not subtract anything")

    def test_the_baseline_may_be_given_positionally_or_by_keyword(self):
        """The callers hand the baseline in both shapes."""
        self.assertEqual([], static_check.handoff_problems(DELIVERED_FILES,
                                                           DELIVERED_FILES))
        self.assertEqual(
            [], static_check.handoff_problems(DELIVERED_FILES,
                                              baseline=DELIVERED_FILES))

    def test_the_order_of_the_remaining_problems_is_kept(self):
        """The revision reads its problems in the order they must be fixed."""
        self.assertEqual([MISSING_APP_JS, DEAD_PHANTOM],
                         static_check.handoff_problems(MANY_FILES,
                                                      MANY_BASE_FILES))


class TestNewFindings(unittest.TestCase):
    """``new_findings`` is the ONE deciding place."""

    def test_new_findings_returns_every_finding_with_no_baseline(self):
        """Errors AND warnings, in the order the checker returns them."""
        self.assertEqual(check_web_set(MIXED_FILES),
                         static_check.new_findings(MIXED_FILES))
        self.assertEqual(check_web_set(MIXED_FILES),
                         static_check.new_findings(MIXED_FILES, None))

    def test_new_findings_returns_finding_objects(self):
        """The caller gets the findings themselves, not the sentences."""
        findings = static_check.new_findings(MIXED_FILES)
        self.assertTrue(findings)
        for f in findings:
            self.assertTrue(f.detail)
            self.assertIn(f.severity, ("error", "warn"))
        errors = [f for f in findings if f.severity == "error"]
        self.assertEqual([DEAD_GHOST], [f.detail for f in errors])

    def test_new_findings_drops_the_error_the_baseline_already_had(self):
        """The carried-over error is the delivered version's problem."""
        findings = static_check.new_findings(MIXED_FILES, MIXED_FILES)
        self.assertEqual([], [f for f in findings if f.severity == "error"])

    def test_new_findings_keeps_the_error_the_revision_introduced(self):
        """The introduced error is the revision's problem."""
        findings = static_check.new_findings(REVISION_FILES, DELIVERED_FILES)
        errors = [f for f in findings if f.severity == "error"]
        self.assertEqual([DEAD_PHANTOM], [f.detail for f in errors])

    def test_new_findings_keeps_the_warning_even_with_a_baseline(self):
        """A warning is ADVICE. It never blocked, so it never blocks now."""
        findings = static_check.new_findings(MIXED_FILES, MIXED_FILES)
        self.assertIn("unstyled_class", {f.kind for f in findings})
        self.assertIn(UNSTYLED_MYSTERY, [f.detail for f in findings])

    def test_new_findings_never_turns_a_warning_into_an_error(self):
        """A warning stays a warning when it is carried over."""
        findings = static_check.new_findings(MIXED_FILES, MIXED_FILES)
        for f in findings:
            if f.kind == "unstyled_class":
                self.assertEqual("warn", f.severity)
        # and a warning is still never a blocking problem
        self.assertEqual([], static_check.handoff_problems(MIXED_FILES,
                                                           MIXED_FILES))

    def test_new_findings_is_the_one_deciding_place(self):
        """The two entry points must not drift apart."""
        self.assertIn("new_findings", static_check.__all__)
        sig = inspect.signature(static_check.handoff_problems)
        self.assertIn("baseline", sig.parameters)
        self.assertIsNone(sig.parameters["baseline"].default)
        sig = inspect.signature(static_check.new_findings)
        self.assertIn("baseline", sig.parameters)
        self.assertIsNone(sig.parameters["baseline"].default)


if __name__ == "__main__":
    unittest.main()
