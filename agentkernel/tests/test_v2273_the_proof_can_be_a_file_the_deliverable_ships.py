"""v2.2.273: THE PROOF CAN BE A FILE THE DELIVERABLE SHIPS.

    "All this is your garbage, nothing works:"
    (the job folder's log, every few seconds)
    "qc hand-off refused: the deliverable is not consistent yet -- the
     brief asks for a container build, and the deliverable has no proof
     of it -- a set of static files is not the product the brief
     describes"

WHAT WAS TRUE. The LumiGreet job (8d350c8a) had a Dockerfile on disk
(1,826 bytes) and in the customer's archive. The brief's file list did
not NAME it, and the production bar reads the declared set -- so it said
there was no proof of a container build, and refused the hand-over of
every single file. The job could not ship.

THE RULE. The bar asks "is the product made of this?", so the answer
must be read off the DELIVERABLE -- the job folder the archive is built
from -- and not off the brief's list of files, which is a SUBSET of it.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel import production  # noqa: E402

BRIEF = ("Ship the app: a Docker image, docker compose, a CI pipeline "
         "and the unit tests.")


class TestTheProof(unittest.TestCase):
    def test_a_shipped_dockerfile_is_the_proof(self) -> None:
        """THE FIX. The customer's job."""
        files = {"frontend/index.html": "<html/>"}
        self.assertIn("a container build",
                      production.missing_components(files, BRIEF))
        self.assertEqual(
            [],
            production.missing_components(
                files, BRIEF, extra_names=["Dockerfile", "compose.yaml",
                                           ".github/workflows/ci.yml",
                                           "tests/unit/rules.test.ts"]))

    def test_the_bar_still_speaks_when_there_is_no_proof(self) -> None:
        """THE FIX. The bar is not lowered."""
        files = {"frontend/index.html": "<html/>"}
        findings = production.production_findings(files, BRIEF)
        self.assertTrue(findings)
        self.assertIn("container build", " ".join(findings))

    def test_a_nested_dockerfile_counts(self) -> None:
        """THE FIX. The name of the folder does not matter."""
        files = {"frontend/index.html": "<html/>"}
        self.assertEqual(
            [],
            production.missing_components(
                files, BRIEF,
                extra_names=["backend/Dockerfile", "compose.yaml",
                             ".github/workflows/ci.yml",
                             "tests/unit/rules.test.ts"]))

    def test_a_brief_that_asks_for_nothing_is_not_judged(self) -> None:
        """THE FIX. The check stays silent about a document job."""
        self.assertEqual([], production.missing_components(
            {"notes.md": "notes"}, "Write the notes."))


if __name__ == "__main__":
    unittest.main()
