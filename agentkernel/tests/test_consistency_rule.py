"""The consistency check must MATCH the page, not look up class names.

v2.2.90. The kernel checks a web deliverable for internal consistency
before the reviewer sees it. That check has to be right in BOTH
directions: it must not let a broken set through, and it must not send
the worker off to fix a page that is fine.

The live Tico Coffee landing page (job ``fd52ea79``) showed the second
kind of failure. The checker reported twelve classes as unstyled. Ten
of them were styled -- through their parent (``.field input``) or
through their tag (``input[type=email]``). A checker that says "you
have no rule for ``field-input``" is not wrong about the vocabulary and
is wrong about the page, and a worker that believes it goes and writes
rules it does not need. That is what burned the revision turn on that
job.

So the check now matches selectors the way a browser does. These tests
hold it to that, and they hold the parts that were already right to
that.

They fail on the old code: the old checker had no matcher, so it
reported the ancestor-styled, the attribute-styled and the type-styled
classes as unstyled, and it had no ``handoff_problems`` at all.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel import static_check  # noqa: E402
from agentkernel.static_check import check_web_set  # noqa: E402


# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------


def _errors(findings) -> list[str]:
    """The findings that make the deliverable broken."""
    return [f.detail for f in findings if f.severity == "error"]


def _unstyled(findings) -> list[str]:
    """The findings about classes the page uses with no rule."""
    return [f.detail for f in findings if f.kind == "unstyled_class"]


# --------------------------------------------------------------------------
# the live page, in the shape the live checker saw it
# --------------------------------------------------------------------------

# The Tico Coffee Roasters landing page: a handful of classes styled
# through their parent or their tag (the ten the old checker called
# unstyled) and two rules for classes nothing uses (the two real
# defects).
TICO_HTML = """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <link rel="stylesheet" href="styles.css">
  <script src="app.js" defer></script>
</head>
<body>
  <header class="site-header">
    <a class="wordmark" href="#top"><span class="wordmark__label">Tico Coffee</span></a>
    <button class="nav-toggle" type="button" aria-expanded="false">
      <span class="nav-toggle__label">Menu</span>
    </button>
  </header>
  <main class="container">
    <section class="hero">
      <h1 class="hero-title">Roasted in the highlands</h1>
      <p class="hero-copy">Small batches, slow roasted.</p>
      <a class="cta" href="#contact">Order coffee</a>
    </section>
    <section class="farm-list">
      <article class="farm-card">
        <h2 class="section-title">La Palma</h2>
        <p class="section-copy">Notes of cocoa and orange peel.</p>
      </article>
    </section>
    <section class="contact">
      <h2 class="section-title">Say hello</h2>
      <form class="contact-form">
        <div class="field">
          <label class="field-label" for="email">Email</label>
          <input class="field-input" id="email" type="email" name="email">
        </div>
        <div class="field">
          <label class="field-label" for="phone">Phone</label>
          <input class="entry" id="phone" type="tel" name="phone">
        </div>
        <button class="cta" type="submit">Send</button>
      </form>
    </section>
  </main>
</body>
</html>
"""

TICO_CSS = """body { margin: 0; font-family: system-ui, sans-serif; }
.container { max-width: 1100px; margin: 0 auto; }
.site-header { display: flex; justify-content: space-between; padding: 1rem; }
.wordmark { font-weight: 700; text-decoration: none; }
.wordmark span { font-size: 1.25rem; }
.nav-toggle { display: none; }
.nav-toggle span { font-size: 0.875rem; }
.hero { padding: 4rem 1rem; text-align: center; }
h1 { font-size: 2.5rem; }
.hero-copy { font-size: 1.1rem; }
.cta { display: inline-block; padding: 0.75rem 1.25rem; }
.farm-list { display: grid; gap: 1rem; }
.farm-card { padding: 1rem; border: 1px solid #ddd; }
h2 { font-size: 1.5rem; }
.section-copy { color: #555; }
.contact { padding: 3rem 1rem; }
.contact-form { display: grid; gap: 1rem; }
.field { display: grid; gap: 0.25rem; }
.field label { font-size: 0.875rem; }
.field input { padding: 0.5rem; }
input[type=email] { border-color: #7a4; }
button[type=submit] { justify-self: start; }
.contact-wrap { width: 44rem; }
.wordmark-name { font-size: 2rem; }
"""

TICO_JS = """(function () {
  var toggle = document.querySelector('.nav-toggle');
  var form = document.querySelector('.contact-form');
  if (toggle) {
    toggle.addEventListener('click', function () {
      document.querySelector('.site-header').classList.toggle('nav-open');
    });
  }
  if (form) {
    form.addEventListener('submit', function (event) { event.preventDefault(); });
  }
})();
"""

TICO_FILES = {
    "index.html": TICO_HTML,
    "styles.css": TICO_CSS,
    "app.js": TICO_JS,
}


class TestTheCheckerMatchesThePage(unittest.TestCase):
    """The question is "does a rule reach this element?", not "is this
    class NAME in the stylesheet?"."""

    def test_a_class_styled_only_by_an_ancestor_rule_is_not_reported(self):
        """``.field input`` styles the input inside ``.field``.

        This is the live false positive. The old checker asked whether
        a rule NAMED the class; a browser asks whether a rule MATCHES
        the element. The second input carries a name that is not
        related to any class in the stylesheet, so the old check called
        it unstyled -- and the old check was wrong.
        """
        html = ('<div class="field">'
                '<input class="field-input" name="email">'
                '<input class="contact-email" name="email">'
                '</div>')
        css = ".field input { color: red; }"
        findings = check_web_set({"index.html": html, "styles.css": css})
        self.assertEqual(
            [], _unstyled(findings),
            "a class styled through its parent is styled -- the old "
            "checker reported it as unstyled and sent the worker off to "
            "write a rule the page does not need")

    def test_a_class_styled_only_by_an_attribute_rule_is_not_reported(self):
        """``input[type=email]`` styles the input that has that type."""
        html = '<input class="field-input" type="email" name="email">'
        css = 'input[type="email"] { color: red; }'
        findings = check_web_set({"index.html": html, "styles.css": css})
        self.assertEqual(
            [], _unstyled(findings),
            "a class styled through an attribute is styled -- the old "
            "checker reported it as unstyled")

    def test_a_class_styled_only_by_an_attribute_rule_needs_no_quotes(self):
        """``[type=email]`` and ``[type="email"]`` are the same rule."""
        html = '<input class="field-input" type="email" name="email">'
        css = "input[type=email] { color: red; }"
        findings = check_web_set({"index.html": html, "styles.css": css})
        self.assertEqual([], _unstyled(findings))

    def test_a_class_styled_only_by_a_type_rule_is_not_reported(self):
        """``h2`` styles the ``<h2 class="section-title">``."""
        html = '<h2 class="section-title">Farms</h2>'
        css = "h2 { font-size: 1.5rem; }"
        findings = check_web_set({"index.html": html, "styles.css": css})
        self.assertEqual(
            [], _unstyled(findings),
            "a class styled through its element type is styled -- the old "
            "checker reported it as unstyled")

    def test_a_class_styled_only_by_a_child_rule_is_not_reported(self):
        """``.card > h2`` styles the heading inside the card."""
        html = '<article class="card"><h2 class="card-title">Farms</h2></article>'
        css = ".card > h2 { font-size: 1.5rem; }"
        findings = check_web_set({"index.html": html, "styles.css": css})
        self.assertEqual([], _unstyled(findings))

    def test_a_class_styled_only_by_a_sibling_rule_is_not_reported(self):
        """``h2 + p`` styles the paragraph that follows the heading."""
        html = '<h2>Title</h2><p class="lead">Body</p>'
        css = "h2 + p { color: #555; }"
        findings = check_web_set({"index.html": html, "styles.css": css})
        self.assertEqual([], _unstyled(findings))

    def test_a_grouped_selector_styles_every_class_it_names(self):
        """``.a, .b`` styles both of them."""
        html = '<p class="farm-card">a</p><p class="farm-note">b</p>'
        css = ".farm-card, .farm-note { color: red; }"
        findings = check_web_set({"index.html": html, "styles.css": css})
        self.assertEqual([], _unstyled(findings))

    def test_a_pseudo_class_does_not_hide_the_rule(self):
        """``:hover`` says WHEN, not WHICH. The element is styled."""
        html = '<button class="nav-toggle">Menu</button>'
        css = (".nav-toggle:hover { color: red; }"
               "p::before { content: 'x'; }"
               ":root { --brand: #7a4; }"
               "input::placeholder { color: #999; }")
        findings = check_web_set({"index.html": html, "styles.css": css})
        self.assertEqual(
            [], _unstyled(findings),
            "a pseudo-class must not turn a styled class into an unstyled "
            "one, and it must not break the parse of the rule after it")

    def test_a_rule_inside_a_media_query_still_styles(self):
        """A media query decides WHEN the rule applies."""
        html = '<button class="nav-toggle">Menu</button>'
        css = "@media (max-width: 700px) { .nav-toggle { display: flex; } }"
        findings = check_web_set({"index.html": html, "styles.css": css})
        self.assertEqual([], _unstyled(findings))

    def test_an_inline_style_is_still_a_style(self):
        html = '<p class="mystery" style="color: red">x</p>'
        css = ".other { color: red; }"
        findings = check_web_set({"index.html": html, "styles.css": css})
        self.assertEqual([], _unstyled(findings))

    def test_a_class_with_no_rule_anywhere_is_still_reported(self):
        """The matcher must not become a rubber stamp."""
        html = '<p class="mystery">x</p>'
        css = ".other { color: red; }"
        findings = check_web_set({"index.html": html, "styles.css": css})
        self.assertEqual(1, len(_unstyled(findings)), findings)


class TestTheRealDefectsAreStillErrors(unittest.TestCase):
    """The check was right about these before. It must stay right."""

    def test_a_dead_rule_is_an_error(self):
        """A rule for a class nothing has applies to nothing."""
        html = ('<header class="site-header">'
                '<span class="wordmark">Tico</span></header>')
        css = (".site-header { display: flex; }"
               ".wordmark { font-weight: 700; }"
               ".wordmark-name { font-size: 2rem; }")
        findings = check_web_set({"index.html": html, "styles.css": css})
        errors = _errors(findings)
        self.assertEqual(1, len(errors), findings)
        self.assertIn("wordmark-name", errors[0])

    def test_a_broken_selector_is_still_an_error(self):
        findings = check_web_set({
            "index.html": '<html><body><p class="hi">x</p></body></html>',
            "styles.css": ".hi { color: red; }",
            "app.js": "document.querySelector('.missing').style.color = 'red';",
        })
        errors = _errors(findings)
        self.assertTrue(errors, findings)
        self.assertIn("missing", errors[0])

    def test_a_missing_local_asset_is_still_an_error(self):
        findings = check_web_set({
            "index.html": ('<html><head><link rel="stylesheet" '
                           'href="theme.css"></head><body>x</body></html>'),
            "styles.css": "body { color: red; }",
        })
        errors = _errors(findings)
        self.assertTrue(errors, findings)
        self.assertIn("theme.css", errors[0])

    def test_two_vocabularies_are_still_an_error(self):
        """The page says ``site-nav``; the stylesheet says ``primary-nav``."""
        html = '<nav class="site-nav"><ul class="site-nav-list"></ul></nav>'
        css = (".primary-nav { display: flex; }"
               ".primary-nav-list { list-style: none; }")
        findings = check_web_set({"index.html": html, "styles.css": css})
        errors = _errors(findings)
        self.assertTrue(errors, findings)
        joined = " ".join(errors)
        self.assertIn("site-nav", joined)
        self.assertIn("primary-nav", joined)


class TestTheLivePageYieldsOnlyItsRealDefects(unittest.TestCase):
    """THE REGRESSION. The live page had two dead rules and ten classes
    that were styled after all."""

    def test_only_the_two_dead_rules_are_reported(self):
        findings = check_web_set(TICO_FILES)
        errors = _errors(findings)
        self.assertEqual(
            2, len(errors),
            "the live page had exactly two defects: " + str(findings))
        joined = " ".join(errors)
        self.assertIn("contact-wrap", joined)
        self.assertIn("wordmark-name", joined)

    def test_no_class_is_called_unstyled(self):
        """Ten of the twelve the old checker called unstyled were
        styled through their parent or their tag."""
        findings = check_web_set(TICO_FILES)
        self.assertEqual(
            [], _unstyled(findings),
            "the old checker sent the worker off writing rules the page "
            "does not need: " + str(_unstyled(findings)))

    def test_the_rename_hint_does_not_rename_a_styled_class(self):
        """The hint pairs a DEAD rule with a class NOTHING styles.

        ``field-input`` is styled by ``.field input`` -- it is not a
        candidate for a rename, even though its name is related to the
        dead ``field-wrap``. The old checker offered it anyway.
        """
        html = '<div class="field"><input class="field-input"></div>'
        css = ".field input { color: red; }\n.field-wrap { width: 40rem; }"
        findings = check_web_set({"index.html": html, "styles.css": css})
        joined = " ".join(_errors(findings))
        self.assertNotIn(
            "field-input", joined,
            "the hint offered a rename for a class that IS styled: "
            + joined)


class TestTheHandOffProblems(unittest.TestCase):
    """The ONE place a worker is told what is wrong with its own set."""

    def test_a_consistent_page_has_no_problems(self):
        files = dict(TICO_FILES)
        # the same page without the two dead rules
        files["styles.css"] = "\n".join(
            line for line in TICO_CSS.splitlines()
            if ".contact-wrap" not in line and ".wordmark-name" not in line)
        self.assertEqual([], static_check.handoff_problems(files))

    def test_a_dead_rule_is_a_problem_to_fix_before_the_hand_off(self):
        problems = static_check.handoff_problems(TICO_FILES)
        self.assertTrue(problems, "the dead rules must block the hand-off")
        joined = " ".join(problems)
        self.assertIn("contact-wrap", joined)
        self.assertIn("wordmark-name", joined)

    def test_a_warning_is_never_a_problem(self):
        """Only a defect blocks. A warning is advice."""
        html = '<p class="mystery">x</p>'
        css = "p { color: red; }"
        problems = static_check.handoff_problems({
            "index.html": html, "styles.css": css})
        self.assertEqual([], problems)

    def test_a_set_that_is_not_a_web_set_has_no_problems(self):
        self.assertEqual([], static_check.handoff_problems({
            "README.md": "# Title\n\nSome prose about the API.",
        }))

    def test_a_page_with_no_stylesheet_has_no_problems(self):
        self.assertEqual([], static_check.handoff_problems({
            "index.html": "<html><body><p class='x'>hi</p></body></html>",
        }))

    def test_no_files_at_all_have_no_problems(self):
        self.assertEqual([], static_check.handoff_problems({}))


if __name__ == "__main__":
    unittest.main()
