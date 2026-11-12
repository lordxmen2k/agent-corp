"""v2.2.295 -- THE PRODUCTION BAR MUST NAME THE FILE.

THE LIVE DEFECT
---------------
The customer's LumiGreet job (8d350c8a) declared 28 files. One of
them -- ``backend/src/server.ts`` -- was FORTY-SEVEN BYTES of
"/* draft placeholder - replaced immediately */".

The production bar was RIGHT: the deliverable had no proof of a server
component. But the finding said only that:

    "the brief asks for a server component, and the deliverable has no
     proof of it -- a set of static files is not the product the brief
     describes"

A finding that names NO file is a problem with the set as a whole, and
only the piece that ships the set can fix it. So it went to the
shipper -- and the shipper was told about a product that does not
exist, because the message ended with advice about a WEB PAGE ("every
class the page uses must have a rule in the stylesheet"), and this
deliverable is a TypeScript API and a PostgreSQL schema.

Nothing ever named the file that had to carry the proof, so
``server.ts`` stayed a placeholder while the job spun for nine hours.

WHAT THIS TEST PROVES
---------------------
* The bar still says WHAT is missing -- the bar is not lowered.
* The finding now NAMES the declared file that must carry the proof.
* The name is the file's path inside the job folder, so the piece that
  owns it is the piece that is told.
* A component with no declared file to carry it stays a statement
  about the set, exactly as before.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel import production, static_check  # noqa: E402

BRIEF = """
THE PRODUCT IS A WEB APPLICATION, not a document.

WHAT TO BUILD
An installable web app with an API server (FastAPI or Fastify/Express),
PostgreSQL for the data it keeps, a scheduler that purges old posts, Web
Push with VAPID keys, and hosted environments behind HTTPS. The
deliverable includes a Dockerfile, docker compose for the services, CI
that runs the tests, and unit, integration and end-to-end tests.
"""

FILES = {
    "backend/src/server.ts": "/* draft placeholder - replaced immediately */",
    "backend/src/routes.ts": "export const routes = [];",
    "backend/src/worker.ts": "export const worker = 1;",
    "backend/migrations/001_initial.sql": "CREATE TABLE posts (id serial);",
    "compose.yaml": "services: {}",
    "tests/unit/rules.test.ts": "test('x', () => {});",
    ".github/workflows/ci.yml": "on: push",
    "frontend/index.html": "<html></html>",
}


def _carrier(testcase: unittest.TestCase):
    """The ONE reader for "the file that must carry this proof".

    The assertion is the point: on a kernel that has no such reader the
    test must fail on the ASSERTION, not on a missing attribute.
    """
    testcase.assertTrue(
        hasattr(production, "component_carrier"),
        "the kernel must have ONE reader for 'the file that carries the "
        "proof'")
    return production.component_carrier


class TestTheCarrierIsTheDeclaredFile(unittest.TestCase):
    """THE FIX. The file that must carry the proof is named."""

    def test_the_server_carrier_is_the_server_file(self) -> None:
        carrier = _carrier(self)
        self.assertEqual("backend/src/server.ts",
                         carrier(FILES, "server"))

    def test_the_database_carrier_is_the_migration(self) -> None:
        carrier = _carrier(self)
        self.assertEqual("backend/migrations/001_initial.sql",
                         carrier(FILES, "database"))

    def test_the_test_carrier_is_a_test_file(self) -> None:
        carrier = _carrier(self)
        self.assertEqual("tests/unit/rules.test.ts",
                         carrier(FILES, "tests"))

    def test_the_ci_carrier_is_the_workflow(self) -> None:
        carrier = _carrier(self)
        self.assertEqual(".github/workflows/ci.yml",
                         carrier(FILES, "ci"))

    def test_a_component_with_no_declared_file_has_no_carrier(self) -> None:
        """The Dockerfile is not a DECLARED file of this set, so the
        container finding stays a statement about the set -- as before."""
        carrier = _carrier(self)
        self.assertEqual("", carrier(FILES, "container"))

    def test_a_page_is_not_the_server(self) -> None:
        """The name "index.html" must not carry the server proof."""
        carrier = _carrier(self)
        self.assertEqual(
            "",
            carrier({"frontend/index.html": "<html/>"}, "server"))


class TestTheFindingNamesTheFile(unittest.TestCase):
    """THE FIX. The finding reaches the piece that can fix it."""

    def test_the_finding_names_the_file_that_must_carry_the_proof(self) -> None:
        findings = static_check.production_findings(FILES, BRIEF)

        self.assertTrue(findings, "the bar must still say something")
        named = [f for f in findings if f.file]
        self.assertTrue(named, "at least one finding must name a file")
        server = [f for f in named if f.file == "backend/src/server.ts"]
        self.assertEqual(1, len(server),
                         "the finding must name the server file: %r"
                         % [(f.file, f.detail[:40]) for f in findings])
        self.assertIn("backend/src/server.ts", server[0].detail,
                      "the detail must say which file")

    def test_the_bar_is_not_lowered(self) -> None:
        """A set that has everything says nothing."""
        complete = dict(FILES)
        complete["backend/src/server.ts"] = "app.listen(3000);"
        complete["Dockerfile"] = "FROM node"
        self.assertEqual([], static_check.production_findings(complete, BRIEF))

    def test_a_page_for_a_page_job_is_silent(self) -> None:
        self.assertEqual([], static_check.production_findings(
            {"index.html": "<html></html>", "styles.css": "body{}"},
            "Write a one-page landing page."))

    def test_a_brief_that_asks_for_nothing_is_silent(self) -> None:
        self.assertEqual([], static_check.production_findings(
            {"notes.md": "notes"}, "Write the notes."))


class TestTheOldCaseStillWorks(unittest.TestCase):
    """A change that widens a feature must prove the old case still works."""

    def test_the_sentences_still_say_what_is_missing(self) -> None:
        """The sentences are the projection of the named findings, and
        they still name the component."""
        findings = production.production_findings(FILES, BRIEF)

        self.assertTrue(findings)
        joined = " ".join(findings)
        self.assertIn("server component", joined)
        self.assertIn("container build", joined)

    def test_a_component_with_no_file_to_carry_it_says_what_it_always_said(self) -> None:
        """A component whose carrier is not in the set stays a statement
        about the set -- with no file, exactly as before."""
        without_db = {k: v for k, v in FILES.items()
                      if not k.endswith(".sql")}
        findings = static_check.production_findings(without_db, BRIEF)

        details = " ".join(f.detail for f in findings)
        self.assertIn("persistence", details,
                      "the bar must still say the persistence is missing")
        unnamed = [f for f in findings if not f.file]
        self.assertTrue(unnamed,
                        "a component with no file to carry it names no file")
        for f in unnamed:
            self.assertIn("the deliverable has no proof of it", f.detail)

    def test_the_sentences_are_unchanged_when_there_is_no_carrier(self) -> None:
        """A component with no declared file says what it always said."""
        files = {"frontend/index.html": "<html/>"}
        findings = production.production_findings(files, BRIEF)

        self.assertTrue(findings)
        self.assertIn("the deliverable has no proof of it",
                      " ".join(findings))


if __name__ == "__main__":
    unittest.main()
