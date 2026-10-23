"""A brief DECLARES files with a colon (v2.2.107).

Two live defects, one cause: the reader that finds a brief's declared
files matched the WORDS "deliverable files" anywhere in a line, and
stripped the prefix with a different pattern than the one that matched.

1. The kernel's OWN revision brief says "Write ONLY the deliverable
   files named above. NEVER write a zip, an archive, a manifest" -- and
   the reader turned that sentence into a file list of "an archive" and
   "a manifest". The deliverable set then looked unfinished when every
   file was on disk, so the job could not ship. That is how the live
   Tico Coffee revision (fd52ea79) was re-asked with a set that had
   never been missing anything.

2. The kernel's OWN brief for a normal job says "REQUIRED deliverable
   files: index.html, styles.css" -- and the reader returned the first
   file as the string "REQUIRED deliverable files: index.html",
   because the prefix was stripped with a pattern that did not match
   "deliverable files".

A declaration ends with a COLON. Prose that mentions the files is not
a declaration.

These tests fail on the old code.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel.brief import declared_files  # noqa: E402


class TestABriefDeclaresFilesWithAColon(unittest.TestCase):
    def test_the_block_form_still_works(self):
        """THE OLD CASE: a brief that declares a block of files."""
        text = ("Build the site.\n\nRequired files:\nindex.html\n"
                "styles.css\napp.js\n")
        self.assertEqual(declared_files(text),
                         ["index.html", "styles.css", "app.js"])

    def test_the_inline_form_still_works(self):
        """THE OLD CASE: a brief that declares files inline, in backticks."""
        text = "Build the site. Required files: `index.html`, `styles.css`"
        self.assertEqual(declared_files(text),
                         ["index.html", "styles.css"])

    def test_the_inline_form_without_backticks_still_works(self):
        text = "Build the site. Required files: index.html, styles.css"
        self.assertEqual(declared_files(text),
                         ["index.html", "styles.css"])

    def test_the_kernels_own_brief_declares_the_files_correctly(self):
        """THE DEFECT: the first file came back as the whole phrase.

        This is the brief the kernel writes for a normal job
        (``bus.py``), so it is the form that matters most.
        """
        text = ("Build the landing page.\n\nREQUIRED deliverable files: "
                "index.html, styles.css, app.js")
        self.assertEqual(declared_files(text),
                         ["index.html", "styles.css", "app.js"])

    def test_prose_that_mentions_the_files_is_not_a_declaration(self):
        """THE DEFECT: a sentence became a file list."""
        text = ("The kernel builds deliverable.zip and "
                "deliverable.zip.manifest.json itself, at delivery, from "
                "the files you write. Write ONLY the deliverable files "
                "named above. NEVER write a zip, an archive, a manifest, "
                "or a second copy of the files anywhere else.")
        self.assertEqual(declared_files(text), [])

    def test_a_sentence_about_the_files_is_not_a_declaration(self):
        text = "the declared deliverable files are not on disk yet"
        self.assertEqual(declared_files(text), [])

    def test_a_brief_that_declares_nothing_declares_nothing(self):
        text = "Build the site. It should look nice and load fast."
        self.assertEqual(declared_files(text), [])


if __name__ == "__main__":
    import unittest  # noqa: E402

    unittest.main()
