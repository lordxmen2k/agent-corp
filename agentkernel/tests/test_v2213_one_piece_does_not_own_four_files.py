"""ONE PIECE DOES NOT OWN FOUR FILES (v2.2.213).

THE BUG (live, 2026-10-27, twice).

  * the first LumiGreet job: ONE piece owned all six files. The
    Engineer hit the 30-call tool cap with five of them written.
  * the second LumiGreet job: the Programmer's piece owned FOUR (app.js,
    index.html, sw.js, manifest.webmanifest). Its model call was cut by
    the turn budget and the piece never produced a file.

Both are the same mistake and the plan was allowed to make it.

So a plan item may not CLAIM more than two of the files the job must
deliver, and the claim is read as an OWNERSHIP claim -- "you own
app.js, index.html" -- not a mention -- "it must serve index.html".
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

from agentkernel import paths  # noqa: E402

DECLARED = ["index.html", "app.js", "styles.css", "manifest.webmanifest",
            "sw.js", "README.md"]


class TestOnePieceDoesNotOwnFourFiles(unittest.TestCase):
    """v2.2.213. THE CLAIM IS READ, NOT GUESSED."""

    def test_a_piece_that_claims_four_files_is_counted(self):
        spec = {"brief": (
            "Build the working LumiGreet MVP. You own the runtime, the "
            "entry point and the offline shell: app.js, index.html, "
            "sw.js, manifest.webmanifest.")}
        claims = paths.piece_claimed_files(spec, DECLARED)
        self.assertEqual(sorted(claims),
                         ["app.js", "index.html", "manifest.webmanifest",
                          "sw.js"])

    def test_a_piece_that_only_references_a_file_owns_nothing(self):
        """A reference is not a claim."""
        spec = {"brief": (
            "Write the runtime. It must serve the static shell "
            "(index.html, styles.css, sw.js) and the JSON API.")}
        self.assertEqual(paths.piece_claimed_files(spec, DECLARED), [])

    def test_a_piece_that_owns_two_files_is_fine(self):
        spec = {"brief": (
            "You own app.js and index.html. Another worker owns "
            "styles.css.")}
        claims = paths.piece_claimed_files(spec, DECLARED)
        self.assertEqual(sorted(claims), ["app.js", "index.html"])

    def test_a_file_that_is_not_declared_is_not_counted(self):
        spec = {"brief": (
            "You own app.js, index.html, sw.js, manifest.webmanifest and "
            "server.js.")}
        claims = paths.piece_claimed_files(spec, DECLARED)
        self.assertNotIn("server.js", claims)

    def test_a_piece_with_no_brief_claims_nothing(self):
        self.assertEqual(paths.piece_claimed_files({}, DECLARED), [])
        self.assertEqual(paths.piece_claimed_files(None, DECLARED), [])

    def test_no_declared_files_means_no_claim(self):
        spec = {"brief": "You own app.js, index.html, sw.js and sw.js."}
        self.assertEqual(paths.piece_claimed_files(spec, []), [])


if __name__ == "__main__":
    unittest.main()
