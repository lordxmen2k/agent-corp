"""THE CONTRACT SAYS WHAT THE DELIVERABLE MUST NOT CONTAIN (v2.2.177).

Found LIVE on the deployed build, 2026-10-27: the Neuragreet web-app job
(task ``13f6a6c9``) shipped a README that said "The sponsor slot is a
labelled placeholder" -- one word away from failing the customer's
acceptance test, and the kernel had no way to say so.

WHAT HAPPENED

The kernel already HAS the check that enforces this: ``no_banned_phrases``
is a deterministic check, it runs before the reviewer sees the file, and
it names the file that broke the rule. What was missing is the wire.

The contract's checks were merged into ONE piece only: the piece that
delivers the whole set ("is every file there", "does it run"). A job
split into one piece per file -- which is how a six-file deliverable is
built -- therefore never had its own per-file contract enforced. The
role card bans nothing for that role, so the machine check passed and
the reviewer passed the piece.

THE FIX

The checks that are about ONE file belong to the piece that writes that
file. The contract's banned phrases are now merged into every piece's
checks, and the card's own bans are kept (the union of both).

These tests fail on the old tree on the ASSERTION.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel.brief import (contract_checks,  # noqa: E402
                               contract_file_checks)


class TestTheContractBansWhatItForbids(unittest.TestCase):
    """The contract's per-file rules reach the piece that writes the file."""

    def test_a_banned_phrase_becomes_a_check(self) -> None:
        checks = contract_file_checks(
            {"required_files": ["README.md"], "no_banned_phrases": ["placeholder"]})
        self.assertEqual(checks, {"no_banned_phrases": ["placeholder"]})

    def test_one_banned_phrase_may_be_a_string(self) -> None:
        self.assertEqual(
            contract_file_checks({"no_banned_phrases": "TODO"}),
            {"no_banned_phrases": ["TODO"]},
        )

    def test_a_contract_that_bans_nothing_checks_nothing(self) -> None:
        self.assertEqual(contract_file_checks({}), {})
        self.assertEqual(contract_file_checks({"required_files": ["a.md"]}), {})
        self.assertEqual(contract_file_checks(None), {})

    def test_the_whole_set_checks_are_unchanged(self) -> None:
        """The whole-set checks belong to the piece that delivers the set."""
        checks = contract_checks(
            {"required_files": ["a.md", "b.md"], "entry": "a.md"})
        self.assertEqual(checks.get("required_files"), ["a.md", "b.md"])
        self.assertIn("runs", checks)

    def test_the_banned_phrases_are_not_a_whole_set_check(self) -> None:
        """A per-file rule must not fail a piece for another piece's file."""
        checks = contract_checks({"no_banned_phrases": ["placeholder"]})
        self.assertNotIn("no_banned_phrases", checks)


if __name__ == "__main__":
    unittest.main()
