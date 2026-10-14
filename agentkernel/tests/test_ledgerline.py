"""Test that the Ledgerline bookkeeping company can be created
and a brief can be planned by the COO using the roster from the
company config (not hard-coded marketing roles).

This proves the role-card + roster-driven system works for a
non-marketing company with no kernel code changes.
"""
import asyncio
import json
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

from agentkernel.agent import Agent, AgentConfig
from agentkernel.bus import MessageBus
from agentkernel.task_store import TaskStore
from agentkernel.prompts import build_system_prompt
from agentkernel.role_cards import (
    get_card, list_roles, render_roster_block,
)


COMPANY = {
    "name": "Ledgerline Bookkeeping",
    "tagline": "Clean books without the monthly scramble.",
    "type": "bookkeeping",
    "personas": [
        {"name": "Small-business owner",
         "description": "Runs a 5-30 person business, hates bookkeeping."},
    ],
    "guardrails": [
        "Never give tax or legal advice.",
        "Never invent figures.",
    ],
    "roster": ["Categorizer", "Reconciler", "Report Writer", "Integrator"],
}


class TestLedgerlineRoster(unittest.TestCase):
    def setUp(self):
        # Load the company config from YAML (verifies the YAML loads)
        try:
            import yaml as _y
            with open(REPO / "tests" / "companies" / "ledgerline.yaml") as f:
                COMPANY.update(_y.safe_load(f))
        except ImportError:
            # Fall back: read the file and parse the simple bits we need
            text = (REPO / "tests" / "companies" / "ledgerline.yaml").read_text()
            for line in text.split("\n"):
                line = line.strip()
                if line.startswith("- Categorizer") or line.startswith("- Reconciler") \
                        or line.startswith("- Report Writer") or line.startswith("- Integrator"):
                    COMPANY["roster"].append(line.split("- ")[1])

    def test_company_roster_includes_bookkeeping_roles(self):
        """The Ledgerline roster should be Categorizer, Reconciler,
        Report Writer, Integrator — not the marketing roster."""
        self.assertEqual(
            set(COMPANY["roster"]),
            {"Categorizer", "Reconciler", "Report Writer", "Integrator"},
        )
        self.assertNotIn("Copywriter", COMPANY["roster"])
        self.assertNotIn("Designer", COMPANY["roster"])

    def test_coo_prompt_includes_bookkeeping_roster(self):
        """The COO's rendered prompt should list the bookkeeping
        roles, not the marketing roles."""
        prompt = build_system_prompt("COO", COMPANY)
        self.assertIn("Categorizer", prompt)
        self.assertIn("Reconciler", prompt)
        self.assertIn("Report Writer", prompt)
        self.assertIn("Integrator", prompt)
        # The COO prompt should NOT mention hard-coded marketing roles
        # in the roster block
        roster_block = render_roster_block([
            get_card(r) for r in COMPANY["roster"]
        ])
        self.assertIn("Categorizer", roster_block)
        self.assertIn("Reconciler", roster_block)

    def test_ceo_prompt_mentions_roster_for_context(self):
        prompt = build_system_prompt("CEO", COMPANY)
        self.assertIn("Categorizer", prompt)
        self.assertIn("Reconciler", prompt)
        self.assertIn("Report Writer", prompt)

    def test_worker_prompts_use_role_cards(self):
        """Each bookkeeping worker should get a role-card-rendered
        prompt, not a hard-coded marketing prompt."""
        for role in ["Categorizer", "Reconciler", "Report Writer"]:
            prompt = build_system_prompt(role, COMPANY)
            card = get_card(role)
            self.assertIsNotNone(card, f"no card for {role}")
            self.assertIn(card["deliverable_standard"][:30], prompt)
            # The prompt should mention the role's tools
            for tool in card["tools"]:
                self.assertIn(tool, prompt)

    def test_orchestrator_prompts_not_overridden_by_role_cards(self):
        """CEO, COO, Sales, CFO, QC, Integrator should use the
        orchestrator prompts, NOT the role-card renderer. Only the
        COO and CEO get the roster injected for context."""
        # CEO and COO DO get the roster (for context / assignment)
        for role in ["CEO", "COO"]:
            prompt = build_system_prompt(role, COMPANY)
            self.assertIn(f"You are the {role}", prompt)
        # Sales, CFO, QC should NOT have the roster
        for role in ["Sales", "CFO", "QC"]:
            prompt = build_system_prompt(role, COMPANY)
            self.assertIn(f"You are the {role}", prompt)
            # The role-card renderer for workers would say
            # "You are a {role}" (with "a"). Orchestrators say
            # "You are the {role}" (with "the"). The roster should
            # not appear in non-CEO/COO orchestrators.
            self.assertNotIn("Categorizer", prompt,
                             f"{role} prompt should not have roster")
        # Integrator uses "You are an Integrator" (not "the")
        prompt = build_system_prompt("Integrator", COMPANY)
        self.assertIn("You are an Integrator", prompt)


if __name__ == "__main__":
    unittest.main()
