"""THE KERNEL HAD TWO ANSWERS TO "WHERE DOES THIS COMPANY LIVE".

v2.2.137. Found live, on the deployed product, during the final spread.

The kernel kept a second, hard-coded copy of the data root:

    Path(f"/tmp/agent-corp-data/{company_id}")

written into the source in four places. In the deployed product the
company's files live under ``AGENT_CORP_DATA`` (``/data/companies``),
so the hard-coded copy pointed at a folder that holds nothing.

The consequences were silent, and they were bad:

* the agent's COMPANY CONTEXT (``company.json`` -- its name, its
  guardrails) was read from a path that did not exist, so every agent
  ran with an EMPTY company context. The guardrail that says "don't
  fabricate file paths" was never in the CFO's prompt;
* the on-disk meter was never found;
* the role state written for crash recovery went to a tree nobody
  reads; and
* when ``read_file`` could not find a file, it reported the path it
  had tried LAST -- the hard-coded one -- so the model was told, in a
  confident-looking message, that the file "should" be at a path that
  does not exist.

That last one is what this version fixes at the source: the error now
names a path that is REALLY there and lists what IS there, so a model
that guesses a filename gets one honest correction instead of seven
wasted calls.

These tests fail on the old code: ``paths`` had no resolver at all, so
the question "where does this company live" had no single answer.
"""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

from agentkernel import paths


class TestOneDataRoot(unittest.TestCase):
    def setUp(self) -> None:
        self._old = os.environ.get("AGENT_CORP_DATA")
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        os.environ["AGENT_CORP_DATA"] = str(self.root)

    def tearDown(self) -> None:
        if self._old is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old
        self.tmp.cleanup()

    # ---- the candidate list ------------------------------------------------

    def test_the_environment_layout_is_tried_first(self) -> None:
        cands = paths.company_root_candidates("abc123")
        self.assertTrue(cands, "there must be at least one candidate")
        self.assertEqual(cands[0], self.root / "companies" / "abc123")

    def test_every_real_layout_is_in_the_list(self) -> None:
        cands = [str(c) for c in paths.company_root_candidates("abc123")]
        self.assertIn(str(self.root / "companies" / "abc123"), cands)
        self.assertIn(str(self.root / "companies" / "companies" / "abc123"), cands)
        self.assertIn(str(self.root / "abc123"), cands)
        self.assertIn(str(Path(paths.LEGACY_DATA_ROOT) / "abc123"), cands)

    def test_the_list_has_no_duplicates(self) -> None:
        cands = paths.company_root_candidates("abc123")
        self.assertEqual(len(cands), len(set(cands)))

    def test_an_empty_company_id_has_no_candidates(self) -> None:
        self.assertEqual(paths.company_root_candidates(""), [])

    # ---- the resolver ------------------------------------------------------

    def test_it_picks_the_folder_that_holds_company_files(self) -> None:
        real = self.root / "companies" / "companies" / "abc123"
        (real / "workspace").mkdir(parents=True)
        self.assertEqual(paths.resolve_company_root("abc123"), real)

    def test_it_does_not_trust_a_folder_that_merely_exists(self) -> None:
        """The production trap.

        The legacy ``/tmp/agent-corp-data/<cid>`` folder EXISTS in the
        deployed product -- the kernel used to create it -- and holds
        nothing but an empty ``agents`` directory. A resolver that
        trusted mere existence would pick it and read the company's
        context from it again.
        """
        old_legacy = paths.LEGACY_DATA_ROOT
        legacy_root = self.root / "legacy"
        paths.LEGACY_DATA_ROOT = str(legacy_root)
        try:
            legacy = legacy_root / "abc123"
            legacy.mkdir(parents=True, exist_ok=True)
            (legacy / "agents").mkdir(exist_ok=True)
            real = self.root / "companies" / "abc123"
            real.mkdir(parents=True, exist_ok=True)
            (real / "company.json").write_text("{}", encoding="utf-8")
            self.assertEqual(paths.resolve_company_root("abc123"), real)
        finally:
            paths.LEGACY_DATA_ROOT = old_legacy

    def test_a_brand_new_company_gets_the_preferred_layout(self) -> None:
        self.assertEqual(
            paths.resolve_company_root("newco"),
            self.root / "companies" / "newco",
        )

    def test_the_resolver_reads_the_environment_at_call_time(self) -> None:
        """A test points AGENT_CORP_DATA at a temp dir AFTER import."""
        real = self.root / "companies" / "abc123"
        (real / "workspace").mkdir(parents=True)
        self.assertEqual(paths.resolve_company_root("abc123"), real)
        other = Path(tempfile.mkdtemp())
        os.environ["AGENT_CORP_DATA"] = str(other)
        try:
            self.assertEqual(
                paths.resolve_company_root("abc123"),
                other / "companies" / "abc123",
            )
        finally:
            os.environ["AGENT_CORP_DATA"] = str(self.root)

    def test_the_legacy_root_is_never_hard_coded_into_the_kernel(self) -> None:
        """The bug itself: the source must not name the legacy root
        except through ``paths.LEGACY_DATA_ROOT``."""
        src = Path(paths.__file__).parent / "agent.py"
        text = src.read_text(encoding="utf-8")
        self.assertNotIn(
            '/tmp/agent-corp-data/{',
            text,
            "agent.py must resolve the company root through paths, not "
            "through a hard-coded path",
        )


if __name__ == "__main__":
    unittest.main()
