"""v2.2.257: THE FILE WITHOUT AN EXTENSION IS STILL A FILE.

    "I asked you to fix it all why you give me excuses and unfinished jobs"

THE CUSTOMER'S CONTRACT. The LumiGreet job (8d350c8a) delivers a
30-file set, and two of the names have no extension::

    Dockerfile
    infra/Caddyfile

They are file names. No write can produce "Dockerfile.txt" instead,
and the customer's contract names them exactly.

WHAT THE KERNEL DID WITH THEM. v2.2.146 ruled that a declared file
must carry an extension -- a proxy for "this is not a word of prose" --
and the rule was written against an eval corpus that had no file
without one in it. The customer's corpus has two. So the parser
dropped both, quietly, and the contract the kernel built was NOT the
contract the customer wrote: 28 files where the customer wrote 30.

The whole point of the rule is that prose must not become a file name,
because the kernel then tells the worker to write a file that cannot
exist ("with no build step", 229 times, on the Tico Coffee job). A
CLOSED list of the conventional build and config names lets the real
files in and keeps the prose out.
"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "agentkernel"))

from agentkernel import brief as brief_contract  # noqa: E402


class TestTheFileWithoutAnExtension(unittest.TestCase):
    def test_a_dockerfile_is_a_file_name(self) -> None:
        """THE FIX. The customer's contract names it."""
        self.assertTrue(brief_contract.looks_like_file_name("Dockerfile"),
                        "Dockerfile is not a file name")

    def test_a_caddyfile_is_a_file_name(self) -> None:
        """THE FIX. In a folder, like every other file."""
        self.assertTrue(
            brief_contract.looks_like_file_name("infra/Caddyfile"),
            "infra/Caddyfile is not a file name")

    def test_the_prose_is_still_prose(self) -> None:
        """THE FIX. The rule that v2.2.146 was written for still holds."""
        for prose in ("with no build step", "no network calls",
                      "no frameworks", "and zero console errors.",
                      "errors", "step", "everything"):
            self.assertFalse(
                brief_contract.looks_like_file_name(prose),
                "%r became a file name" % (prose,))

    def test_a_file_with_a_space_is_still_not_a_file_name(self) -> None:
        """THE FIX. The v2.2.146 rule is not weakened."""
        self.assertFalse(brief_contract.looks_like_file_name("my report.md"))

    def test_the_customers_contract_keeps_every_file_it_names(self) -> None:
        """THE FIX. The contract the kernel builds IS the one written."""
        briefs = json.loads(
            (REPO / "evals" / "briefs.json").read_text(encoding="utf-8"))
        briefs = briefs["briefs"] if isinstance(briefs, dict) else briefs
        brief = next(b for b in briefs if b.get("id") == "lumigreet-web-app")
        want = list((brief.get("rubric") or {}).get("required_files") or [])
        got = brief_contract.contract_for(brief).get("required_files") or []
        self.assertEqual(sorted(want), sorted(got),
                         "the contract the kernel built is not the "
                         "contract the customer wrote")


if __name__ == "__main__":
    unittest.main()
