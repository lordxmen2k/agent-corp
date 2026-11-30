"""v2.2.368 -- A COMMENT IS NOT THE DELIVERABLE.

Measured on the operator's own live job (48f3ba8f), 2026-11-30, on the
deployed v2.2.367 build -- and again, before it, on job cc334418.

THE MEASUREMENT

The brief asks for "a static stylesheet (frontend/styles.css)". The
Designer wrote a real stylesheet, and its design-notes comment says
which CSS pseudo-element carries the input's hint text::

    # On-asset text   (exact strings; CSS only styles these)
    - #symbol  placeholder          "Enter ticker, e.g. AAPL"
    - #symbol  aria-label           "Ticker symbol"

    #symbol::placeholder {
      color: var(--muted);
    }

The QC's deterministic check failed the file for "contains banned
phrase: 'placeholder'". The file was CORRECT. The word is in a COMMENT,
and a comment is not what the customer reads.

v2.2.352 already said the word is banned FOR PROSE, NOT FOR MARKUP: a
stylesheet that styles ``::placeholder`` is real work, and the check
failed it for the word in the middle of a token. A comment is the next
step, and it is the same step: the word in a source comment is not the
word on the page.

THE RULE

* THE BAN REACHES WHAT THE CUSTOMER READS. An occurrence inside a source
  comment is not the deliverable's content, so the banned-phrase check
  does not see it.
* THE TEMPLATE-SLOT RULE IS UNCHANGED. A file with "[FOUNDER ONE NAME]"
  in it -- even in a comment -- is still a file with an unfilled field,
  and that rule still fails it. The two rules are different rules: the
  banned-phrase list is the list of words the CUSTOMER would read as an
  unfilled field, and the slot rule is about the file's own fields.

These tests fail on the old tree on the ASSERTION and not on an import.
"""
from __future__ import annotations

import unittest

from agentkernel.drafts import check_text

BAN = {"no_banned_phrases": ["placeholder"]}

THE_STYLESHEET = """/* Northwind Labs -- stock dashboard
   On-asset text (exact strings; CSS only styles these)
   - #symbol  placeholder          "Enter ticker, e.g. AAPL"
   - #symbol  aria-label           "Ticker symbol"
*/

#symbol::placeholder {
  color: var(--muted);
}

.hint {
  color: var(--muted);
}
"""

THE_PAGE = """<!doctype html>
<html>
  <!-- the placeholder text of the search box -->
  <body><h1>Northwind Labs</h1></body>
</html>
"""

THE_MODULE = '''"""Northwind Labs -- the fetcher."""
# the placeholder text the field starts with
COLOR = "#ffffff"


def fetch(tickers=None):
    return {"source": "live"}
'''


class TestACommentIsNotTheDeliverable(unittest.TestCase):
    def test_a_banned_word_in_a_css_comment_is_not_a_failure(self) -> None:
        """THE DEFECT. The stylesheet was CORRECT."""
        failures = check_text(THE_STYLESHEET, BAN, "frontend/styles.css")
        self.assertEqual(
            failures, [],
            "the word is in a COMMENT: a comment is not what the customer "
            "reads, so the ban does not reach it")

    def test_a_banned_word_in_the_visible_css_is_still_a_failure(self) -> None:
        """THE KEPT INVARIANT. The ban still reaches the page."""
        css = ".hint {\n  content: \"a placeholder for the price\";\n}\n"
        failures = check_text(css, BAN, "frontend/styles.css")
        self.assertEqual(
            len(failures), 1,
            "a word the customer READS is still a failure: %r" % (failures,))
        self.assertIn("banned phrase", failures[0])

    def test_a_banned_word_in_an_html_comment_is_not_a_failure(self) -> None:
        failures = check_text(THE_PAGE, BAN, "frontend/index.html")
        self.assertEqual(
            failures, [],
            "an HTML comment is not what the customer reads")

    def test_a_banned_word_in_the_visible_html_is_still_a_failure(self) -> None:
        html = "<p>a placeholder for the price</p>\n"
        failures = check_text(html, BAN, "frontend/index.html")
        self.assertEqual(
            len(failures), 1,
            "a word the customer READS is still a failure: %r" % (failures,))

    def test_a_banned_word_in_a_python_comment_is_not_a_failure(self) -> None:
        failures = check_text(THE_MODULE, BAN, "data/fetcher.py")
        self.assertEqual(
            failures, [],
            "a # comment is not what the customer reads")

    def test_a_banned_word_in_a_python_string_is_still_a_failure(self) -> None:
        """THE KEPT INVARIANT. A string IS content."""
        code = 'HINT = "a placeholder for the price"\n'
        failures = check_text(code, BAN, "data/fetcher.py")
        self.assertEqual(
            len(failures), 1,
            "a string is content, and the ban still reaches it: %r"
            % (failures,))

    def test_the_template_slot_rule_still_sees_a_comment(self) -> None:
        """THE KEPT INVARIANT. The slot rule is a different rule."""
        css = "/* the founder is [FOUNDER ONE NAME] */\n.hint { color: red; }\n"
        failures = check_text(css, {}, "frontend/styles.css")
        self.assertTrue(
            failures,
            "a file with an unfilled field in it is still a file with an "
            "unfilled field -- the slot rule is not the banned-phrase rule")
        self.assertIn("unfilled template slot", failures[0])

    def test_a_file_with_no_comments_is_unchanged(self) -> None:
        """THE KEPT INVARIANT. A word in plain text still fails."""
        text = "placeholder\n"
        failures = check_text(text, BAN, "notes.txt")
        self.assertEqual(
            len(failures), 1,
            "a file type with no comment syntax is not affected at all: %r"
            % (failures,))


if __name__ == "__main__":
    unittest.main()
