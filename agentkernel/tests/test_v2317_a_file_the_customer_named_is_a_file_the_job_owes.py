"""A FILE THE CUSTOMER NAMED IS A FILE THE JOB OWES (v2.2.317).

Found LIVE on the customer's own job, measured on the deployed v2.2.315
build, 2026-11-22: the LumiGreet job
``44c4247c-b201-4c5f-aa68-6a773cb85135`` (Software Developer Corp
``b0882d0f5ac3``).

WHAT HAPPENED

The job's brief carries the customer's own contract, at the end of their
document::

    Deliverable contract:
      files: package.json, ..., infra/Caddyfile, infra/compose.production.yaml,
             Dockerfile, compose.yaml, ..., docs/tone-guide.md
      entry: compose.yaml
      package: zip

**THIRTY** files. The kernel's parser reads all thirty -- it has read
them since v2.2.257, which put ``Dockerfile`` and ``Caddyfile`` on the
closed list of names that are files without an extension.

But the spec also carried a STRUCTURED ``deliverable_spec`` with
**TWENTY-EIGHT**, and ``contract_for`` -- the ONE reader every check
goes through -- let the structured copy overwrite the parsed one. So the
contract the kernel enforced was NOT the contract the customer wrote:
``infra/Caddyfile`` and ``Dockerfile`` were gone from it.

And the reviewer, who reads the customer's BRIEF, knew:

    (B) PACKAGE -- six contract files are still missing from
    deliverable.zip.manifest.json and from disk: infra/Caddyfile, ...

The reviewer was right and the kernel was wrong, and the job could not
ship: every package the workers finished was missing a file the
customer had named, and the QC failed it for exactly that.

Live proof, measured in the container:

    PARSED from the customer's text : 30
    STRUCTURED on the spec          : 28
    contract_for(spec) -- THE ONE   : 28

    in the PARSED list but NOT in the structured one:
       LOST BY THE STRUCTURED SPEC: infra/Caddyfile
       LOST BY THE STRUCTURED SPEC: Dockerfile

THE RULE

A file the customer named is a file the job owes. The structured
contract may ADD to what the customer wrote; it may not silently DROP
what they wrote.

The asymmetry is the point. Over-delivering a file the customer named
is harmless -- they asked for it. Under-delivering one is a job that
cannot ship.

These tests fail on the old tree on the ASSERTION.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel import brief as brief_contract  # noqa: E402

#: The customer's own contract block, verbatim, from the LumiGreet brief.
CUSTOMER_CONTRACT = """Deliverable contract:
  files: package.json, package-lock.json, frontend/index.html, frontend/src/main.tsx, frontend/src/App.tsx, frontend/public/manifest.webmanifest, frontend/public/sw.js, backend/src/server.ts, backend/src/routes.ts, backend/src/domain.ts, backend/src/config.ts, backend/src/db.ts, backend/src/worker.ts, backend/src/scheduler.ts, backend/src/push.ts, backend/migrations/001_initial.sql, infra/Caddyfile, infra/compose.production.yaml, Dockerfile, compose.yaml, .env.example, tests/unit/rules.test.ts, tests/integration/api.test.ts, tests/e2e/flows.spec.ts, playwright.config.ts, .github/workflows/ci.yml, .github/workflows/deploy.yml, README.md, prompts/first-30.md, docs/tone-guide.md
  entry: compose.yaml
  package: zip"""

#: The THIRTY files the customer named.
CUSTOMER_FILES = [
    "package.json", "package-lock.json", "frontend/index.html",
    "frontend/src/main.tsx", "frontend/src/App.tsx",
    "frontend/public/manifest.webmanifest", "frontend/public/sw.js",
    "backend/src/server.ts", "backend/src/routes.ts",
    "backend/src/domain.ts", "backend/src/config.ts", "backend/src/db.ts",
    "backend/src/worker.ts", "backend/src/scheduler.ts",
    "backend/src/push.ts", "backend/migrations/001_initial.sql",
    "infra/Caddyfile", "infra/compose.production.yaml", "Dockerfile",
    "compose.yaml", ".env.example", "tests/unit/rules.test.ts",
    "tests/integration/api.test.ts", "tests/e2e/flows.spec.ts",
    "playwright.config.ts", ".github/workflows/ci.yml",
    ".github/workflows/deploy.yml", "README.md", "prompts/first-30.md",
    "docs/tone-guide.md",
]

#: The TWENTY-EIGHT the structured spec carried -- the same list with
#: ``infra/Caddyfile`` and ``Dockerfile`` quietly gone.
NARROWED = [n for n in CUSTOMER_FILES
            if n not in ("infra/Caddyfile", "Dockerfile")]


def _spec(text: str = "", structured: dict | None = None) -> dict:
    out = {"text": text}
    if structured is not None:
        out["deliverable_spec"] = structured
    return out


class TestTheCustomerNamedFileIsOwed(unittest.TestCase):
    """v2.2.317. THE CONTRACT IS WHAT THE CUSTOMER WROTE."""

    def test_the_parser_reads_the_thirty_files_the_customer_named(self):
        parsed = brief_contract.declared_contract(CUSTOMER_CONTRACT)
        self.assertEqual(len(parsed.get("required_files") or []), 30,
                         "the parser must read every file the customer "
                         "named")

    def test_the_contract_keeps_the_file_the_structured_spec_dropped(self):
        contract = brief_contract.contract_for(_spec(
            CUSTOMER_CONTRACT,
            {"required_files": NARROWED, "entry": "compose.yaml",
             "package_format": "zip"}))
        names = list(contract.get("required_files") or [])
        self.assertIn("infra/Caddyfile", names,
                      "the customer named it: the job owes it")
        self.assertIn("Dockerfile", names,
                      "the customer named it: the job owes it")

    def test_the_contract_is_the_thirty_the_customer_named(self):
        contract = brief_contract.contract_for(_spec(
            CUSTOMER_CONTRACT,
            {"required_files": NARROWED, "entry": "compose.yaml",
             "package_format": "zip"}))
        names = list(contract.get("required_files") or [])
        self.assertEqual(len(names), 30,
                         "the contract the kernel enforces must be the "
                         "contract the customer wrote")
        for name in CUSTOMER_FILES:
            self.assertIn(name, names,
                          "the customer's file %s must be in the contract"
                          % name)

    def test_the_structured_contract_still_adds_what_the_customer_did_not(self):
        contract = brief_contract.contract_for(_spec(
            "Deliverable contract:\n  files: index.html\n  entry: index.html",
            {"required_files": ["index.html", "extra.csv"]}))
        names = list(contract.get("required_files") or [])
        self.assertIn("index.html", names, "the customer named it")
        self.assertIn("extra.csv", names,
                      "the structured contract may add a file")

    def test_the_entry_still_comes_from_the_structured_contract(self):
        contract = brief_contract.contract_for(_spec(
            CUSTOMER_CONTRACT,
            {"required_files": NARROWED, "entry": "compose.yaml",
             "package_format": "zip"}))
        self.assertEqual(contract.get("entry"), "compose.yaml")
        self.assertEqual(contract.get("package_format"), "zip")


class TestTheOldCasesStillHold(unittest.TestCase):
    """A change that widens a feature must also prove the old case works."""

    def test_a_job_with_only_a_structured_contract_is_unchanged(self):
        contract = brief_contract.contract_for(_spec(
            "", {"required_files": ["index.html", "styles.css"]}))
        self.assertEqual(list(contract.get("required_files") or []),
                         ["index.html", "styles.css"])

    def test_a_job_with_only_a_text_contract_is_unchanged(self):
        contract = brief_contract.contract_for(_spec(CUSTOMER_CONTRACT))
        self.assertEqual(len(contract.get("required_files") or []), 30)

    def test_a_spec_that_is_not_a_dict_is_still_empty(self):
        self.assertEqual(brief_contract.contract_for("not a spec"), {})
        self.assertEqual(brief_contract.contract_for(None), {})

    def test_a_brief_with_no_contract_declares_nothing(self):
        contract = brief_contract.contract_for(_spec(
            "Write me a landing page about coffee."))
        self.assertEqual(contract.get("required_files"), None)

    def test_the_scoped_contract_of_a_piece_is_not_widened(self):
        """A piece's own file list must stay the piece's own."""
        scoped = {"deliverable_spec": {"required_files": ["index.html"]}}
        contract = brief_contract.contract_for(scoped)
        self.assertEqual(list(contract.get("required_files") or []),
                         ["index.html"],
                         "a scoped contract carries no brief, so nothing "
                         "can widen it")


if __name__ == "__main__":
    unittest.main()
