"""v2.2.256: THE ENTRY POINT IS THE FILE THE CONTRACT NAMES.

The rubric judges the entry file of a set deliverable against the
brief's ``output_path``: that is the contract gate, and it is what
answers "did the customer get the file they asked for?".

The reference deliverable's entry used to be "the first file in
``required_files``". For every set brief in the set that was also the
file ``output_path`` named -- until the LumiGreet brief arrived, whose
``output_path`` is ``compose.yaml`` and whose ``required_files`` list
is the CUSTOMER'S contract, in the order the customer wrote it,
starting with ``package.json``.

So the reference deliverable of a delivered job came back with "the
file is named package.json, the brief asked for compose.yaml", and the
fixture sat at 37 of 38: the real deliverable of the real job failed
its own rubric because of the ORDER of the contract.

The order of a contract is not the contract's entry point. The fix
belongs in the one place that reads the brief -- not in the customer's
file list, whose order means something else.

These tests fail on the old code.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for _p in (str(ROOT), str(ROOT / "evals")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import rubric  # noqa: E402


class TestTheEntryPointIsTheNamedOutput(unittest.TestCase):
    def test_the_entry_is_the_file_the_brief_names(self) -> None:
        """THE FIX. ``output_path`` is the contract's entry point."""
        brief = rubric.brief_by_id("lumigreet-web-app")
        self.assertEqual("compose.yaml", brief["output_path"])
        self.assertEqual("compose.yaml",
                         rubric.expected_path(brief).name,
                         "the reference's entry is not the contract's entry")

    def test_the_entry_is_still_one_of_the_contract_s_files(self) -> None:
        """THE FIX. The entry is a file the contract names."""
        for brief in rubric.load_briefs():
            names = (brief.get("rubric") or {}).get("required_files") or []
            if not names:
                continue
            entry = rubric.expected_path(brief).name
            self.assertIn(entry, [str(n) for n in names],
                          f"{brief['id']}: the entry is not in the contract")

    def test_the_first_file_is_not_the_entry_when_they_differ(self) -> None:
        """THE FIX. The order of the contract is not its entry point."""
        brief = rubric.brief_by_id("lumigreet-web-app")
        first = brief["rubric"]["required_files"][0]
        self.assertNotEqual(first, brief["output_path"],
                            "the fixture no longer proves the rule")
        self.assertNotEqual(rubric.expected_path(brief).name, first,
                            "the reference's entry is still the first file")

    def test_a_brief_whose_entry_is_the_first_file_is_unchanged(self) -> None:
        """THE FIX. The rule does not move the other 37 briefs."""
        for brief in rubric.load_briefs():
            names = (brief.get("rubric") or {}).get("required_files") or []
            if not names:
                continue
            if str(names[0]).lstrip("./") == str(brief.get("output_path") or ""):
                self.assertEqual(Path(str(names[0])).name,
                                 rubric.expected_path(brief).name)


if __name__ == "__main__":
    unittest.main()
