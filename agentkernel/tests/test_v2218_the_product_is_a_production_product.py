"""THE PRODUCT IS A REAL PRODUCT (v2.2.218 - v2.2.223).

THE CUSTOMER'S WORDS (2026-10-27):

    "these are going to be strictly production ready apps when it comes
     to writing the files and delivering to the customers, so real
     production applications that need to run on servers so no crappy JS
     pages that wont work in the real world unless the job explicitly
     says it is so by the way it is expressed.  This would mean mostly
     containerized and real server components and orchestration."

    "Not only for this product, for any product that is generated when
     using the application"

WHAT WAS WRONG

The rule lived NOWHERE the product could reach it. The brief writer wrote
the customer's brief out of their documents and DROPPED the architecture:
the LumiGreet job (69d124c5) declares six CLIENT-SIDE files and says
"any runtime/API code bundled into app.js", while the customer's own
implementation plan names an API server, PostgreSQL, a scheduler, Web
Push, hosting, CI and end-to-end tests. The crew built six client-side
files: a page that calls an API nobody wrote.

So the rule is now ONE place -- ``agentkernel.production`` -- and it is
enforced where the product DECIDES what gets built:

  * the brief writer keeps the customer's ARCHITECTURE (v2.2.219),
  * the COO's plan covers the stack and the reviewer refuses a demo page
    (v2.2.220),
  * the worker knows what production means, and is told the spec is IN
    the message (v2.2.221),
  * the Programmer card stops calling landing pages its job (v2.2.222),
  * the deterministic check says a set of static files is not the product
    the brief asked for (v2.2.223).

These tests fail on the old tree on the ASSERTION.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
# The brief writer lives in the control plane.
sys.path.insert(0, str(REPO / "control-plane"))

from agentkernel import production  # noqa: E402
from agentkernel import prompts  # noqa: E402
from agentkernel import static_check  # noqa: E402
from agentkernel.role_cards import get_card, render_worker_prompt  # noqa: E402

# The customer's own words, taken from the two documents.
NEURAGREET_BRIEF = """
A reader must be able to unzip the deliverable, open index.html, and see
the app working: no build step, no install, no network. The job folder
holds the six deliverable files and nothing else.
"""

LUMIGREET_BRIEF = """
THE PRODUCT IS A WEB APPLICATION, not a document.

WHAT TO BUILD
An installable web app with an API server (FastAPI or Fastify/Express),
PostgreSQL for the data it keeps, a scheduler that purges old posts, Web
Push with VAPID keys, and hosted environments behind HTTPS. The
deliverable includes a Dockerfile, docker compose for the services, CI
that runs the tests, and unit, integration and end-to-end tests.
"""


class TestTheRuleItself(unittest.TestCase):
    """THE RULE, AND ITS ONE EXCEPTION."""

    def test_the_rule_is_one_text(self) -> None:
        self.assertIn("production-ready application", production.PRODUCTION_RULE)
        self.assertIn("containerized and orchestrated", production.PRODUCTION_RULE)
        self.assertIn("own brief EXPLICITLY says", production.PRODUCTION_RULE)

    def test_a_job_that_says_the_product_is_a_page_is_exempt(self) -> None:
        self.assertTrue(
            production.is_static_only(NEURAGREET_BRIEF),
            "the Neuragreet job says there is no build step and that opening "
            "index.html is the whole thing: it is exempt")

    def test_a_job_with_a_server_is_not_exempt(self) -> None:
        self.assertFalse(
            production.is_static_only(LUMIGREET_BRIEF),
            "a brief that names PostgreSQL and an API server is never exempt")

    def test_an_empty_brief_is_not_exempt(self) -> None:
        self.assertFalse(production.is_static_only(""))
        self.assertFalse(production.is_static_only(None))

    def test_the_brief_names_the_components_it_asks_for(self) -> None:
        asked = production.required_components(LUMIGREET_BRIEF)
        for key in ("server", "database", "container", "orchestration",
                    "tests", "ci"):
            self.assertIn(key, asked,
                          "the brief asks for %s, and the checker must see it"
                          % key)

    def test_a_page_brief_asks_for_nothing(self) -> None:
        self.assertEqual(set(), production.required_components(NEURAGREET_BRIEF))


class TestWhatTheDeliverableHas(unittest.TestCase):
    """THE FILES, NOT THE PROMISES."""

    def test_a_server_is_a_server(self) -> None:
        files = {"server/app.py": "from fastapi import FastAPI\n"
                                  "app = FastAPI()\n"}
        self.assertIn("server", production.present_components(files))

    def test_a_schema_is_a_database(self) -> None:
        files = {"db/schema.sql": "CREATE TABLE posts (id serial);"}
        self.assertIn("database", production.present_components(files))

    def test_a_dockerfile_is_a_container(self) -> None:
        self.assertIn("container",
                      production.present_components({"Dockerfile": "FROM x"}))
        self.assertIn("orchestration",
                      production.present_components(
                          {"docker-compose.yml": "services: {}"}))
        self.assertIn("tests",
                      production.present_components(
                          {"tests/test_api.py": "def test_x(): pass"}))
        self.assertIn("ci",
                      production.present_components(
                          {".github/workflows/ci.yml": "on: push"}))

    def test_a_page_is_not_a_product(self) -> None:
        files = {
            "index.html": "<html><link rel=stylesheet href=styles.css></html>",
            "styles.css": "body{}",
            "app.js": "console.log(1)",
        }
        missing = production.missing_components(files, LUMIGREET_BRIEF)
        self.assertTrue(missing, "a page is not the product the brief asked for")
        self.assertTrue(any("server component" in m for m in missing))
        self.assertTrue(any("persistence" in m for m in missing))

    def test_a_page_is_the_right_answer_for_a_page_job(self) -> None:
        files = {"index.html": "<html></html>", "styles.css": "body{}"}
        self.assertEqual([], production.missing_components(files,
                                                          NEURAGREET_BRIEF))


class TestTheDeterministicCheck(unittest.TestCase):
    """v2.2.223. THE PART THAT DOES NOT NEED A MODEL."""

    def test_a_page_for_a_server_product_is_an_error(self) -> None:
        files = {"index.html": "<html></html>", "styles.css": "body{}"}
        findings = static_check.production_findings(files, LUMIGREET_BRIEF)
        self.assertTrue(findings, "the check must say something")
        for f in findings:
            self.assertEqual("error", f.severity,
                             "a set that is not the product is an error")
            self.assertEqual("not_a_product", f.kind)

    def test_a_page_for_a_page_job_is_silent(self) -> None:
        files = {"index.html": "<html></html>", "styles.css": "body{}"}
        self.assertEqual([], static_check.production_findings(
            files, NEURAGREET_BRIEF))

    def test_a_brief_that_asks_for_nothing_is_silent(self) -> None:
        files = {"index.html": "<html></html>"}
        self.assertEqual([], static_check.production_findings(
            files, "write a short note about the meeting."))

    def test_a_product_with_everything_is_silent(self) -> None:
        files = {
            "server/app.py": "app = FastAPI()\napp.listen(3000)\n",
            "db/schema.sql": "CREATE TABLE posts (id serial);",
            "Dockerfile": "FROM python:3.12",
            "docker-compose.yml": "services: {}",
            "tests/test_api.py": "def test_x(): pass",
            ".github/workflows/ci.yml": "on: push",
        }
        self.assertEqual([], static_check.production_findings(
            files, LUMIGREET_BRIEF))


class TestThePrompts(unittest.TestCase):
    """WHERE THE PRODUCT DECIDES WHAT GETS BUILT."""

    def test_the_brief_writer_keeps_the_architecture(self) -> None:
        from app import auto_brief
        prompt = auto_brief.SYSTEM
        self.assertIn("KEEP THE ARCHITECTURE", prompt)
        self.assertIn("Do not collapse the product into a smaller one", prompt)
        self.assertIn("THE PRODUCT IS A REAL PRODUCT", prompt)

    def test_the_coo_plans_the_whole_stack(self) -> None:
        prompt = prompts.build_system_prompt("COO", {"name": "Test Co"})
        self.assertIn("THE PRODUCT IS A REAL PRODUCT", prompt)
        self.assertIn("the WHOLE stack the brief names", prompt)

    def test_the_reviewer_refuses_a_demo_page(self) -> None:
        prompt = prompts.build_system_prompt("QC", {"name": "Test Co"})
        self.assertIn("THE PRODUCTION BAR", prompt)
        self.assertIn("a FAIL", prompt)

    def test_the_worker_knows_what_production_means(self) -> None:
        card = get_card("Programmer") or {}
        prompt = render_worker_prompt(card)
        self.assertIn("WHAT PRODUCTION MEANS", prompt)
        self.assertIn("production-ready application", prompt)

    def test_the_worker_is_not_told_to_call_a_tool_it_does_not_have(self) -> None:
        """v2.2.221. There is no ``read_messages`` tool (v2.2.4)."""
        card = get_card("Programmer") or {}
        prompt = render_worker_prompt(card)
        self.assertNotIn("call read_messages", prompt)
        self.assertIn("Do NOT go looking for it on disk", prompt)

    def test_the_programmer_card_is_not_a_landing_page_agency(self) -> None:
        """v2.2.222. The bias that produced the six client-side files."""
        card = get_card("Programmer") or {}
        good_for = " ".join(str(g) for g in (card.get("good_for") or []))
        self.assertNotIn("landing pages", good_for)
        self.assertNotIn("small self-contained web apps", good_for)
        self.assertIn("the WHOLE stack of a web product", good_for)

    def test_the_whole_stack_reaches_the_coo(self) -> None:
        """The COO's roster is what the COO reads when it assigns work."""
        from agentkernel.role_cards import (get_card, render_roster_block)
        card = get_card("Programmer") or {}
        roster = render_roster_block([card])
        self.assertIn("the WHOLE stack of a web product", roster)

    def test_the_server_is_part_of_the_finished_standard(self) -> None:
        card = get_card("Programmer") or {}
        prompt = render_worker_prompt(card)
        self.assertIn("A page that calls an API nobody wrote", prompt)


if __name__ == "__main__":
    unittest.main()
