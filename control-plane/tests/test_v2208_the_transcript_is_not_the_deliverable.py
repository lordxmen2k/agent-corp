"""THE KERNEL'S TRANSCRIPT IS NOT THE DELIVERABLE (v2.2.208).

THE BUG (live, 2026-10-27).

The LumiGreet job had shipped NOTHING -- no index.html, no app.js, no
styles.css, no manifest.webmanifest, no sw.js, no README.md -- and the
dashboard scored it:

    score 0.850   band "good"

The one file in the job folder was ``conversation.jsonl``: the kernel's
OWN transcript of its own agents talking to each other. The kernel's
packager has always known that file is not the customer's
(``agentkernel.package.EXCLUDED_NAMES``), but the control plane's live
scorer had its own, narrower rule -- so it measured the transcript as
if it were the work, and the five dimensions that had nothing to check
each gave away a perfect 1.0.

The fix: ONE rule, the kernel's, so the number on the dashboard is
measured on the same files the customer would be handed.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "agentkernel"))
sys.path.insert(0, str(ROOT / "control-plane"))

from app.v2_api import _is_deliverable_file  # noqa: E402


class TestTheTranscriptIsNotTheDeliverable(unittest.TestCase):
    """v2.2.208. WHAT IS AND IS NOT THE CUSTOMER'S WORK."""

    def test_the_kernels_transcript_is_not_the_deliverable(self):
        self.assertFalse(_is_deliverable_file({"name": "conversation.jsonl"}),
                         "the kernel's own transcript was scored as the work")

    def test_the_customers_files_are_the_deliverable(self):
        for name in ("index.html", "app.js", "styles.css",
                     "manifest.webmanifest", "sw.js", "README.md"):
            self.assertTrue(_is_deliverable_file({"name": name}),
                            "%s is the customer's file" % name)

    def test_the_archive_and_its_manifest_are_not_the_deliverable(self):
        for name in ("deliverable.zip", "deliverable.zip.manifest.json",
                     "bundle.tar.gz"):
            self.assertFalse(_is_deliverable_file({"name": name}))

    def test_a_file_with_no_name_is_not_the_deliverable(self):
        self.assertFalse(_is_deliverable_file({}))
        self.assertFalse(_is_deliverable_file({"name": ""}))

    def test_the_rule_is_the_kernels_rule(self):
        """One rule. The live scorer and the packager cannot disagree."""
        from agentkernel.package import EXCLUDED_NAMES

        for name in EXCLUDED_NAMES:
            self.assertFalse(_is_deliverable_file({"name": name}),
                             "%s is excluded by the packager and must be "
                             "excluded by the scorer" % name)


if __name__ == "__main__":
    unittest.main()
