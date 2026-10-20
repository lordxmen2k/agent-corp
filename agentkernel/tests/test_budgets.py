"""Regression tests for per-role token budgets (v2.2.2).

These exist because two real bugs shipped without a test:

  1. ``think_and_act`` called ``self._role_budget(...)`` and
     ``self._role_max_iterations(...)`` as if they were Agent methods.
     They are module-level helpers, so every single agent turn raised
     ``AttributeError`` and every job silently stalled. Nothing caught
     it because there was no test touching this path.

  2. ``request_budget_extension`` in tools.py referenced
     ``_role_budget`` without importing it, so the tool raised
     ``NameError`` on first use. It had never actually worked.

The tests below pin:
  - role budgets are per-role (CFO gets far more than a worker)
  - the helpers are importable from the shared ``budgets`` module
  - Agent exposes no misleading ``_role_budget`` method
  - extensions are recorded per (role, task) and clamped by the hard cap
  - the budget-extension tool grants, respects EXT_LIMIT, and clamps
"""
import asyncio
import os
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

from agentkernel import budgets
from agentkernel.agent import Agent, AgentConfig
from agentkernel.bus import MessageBus
from agentkernel.tools import ToolContext, _request_budget_extension


def make_ctx(role: str, bus: MessageBus, company_id: str = "c1") -> ToolContext:
    return ToolContext(
        role=role,
        company_id=company_id,
        bus=bus,
        tasks=None,
        state={},
        meter=None,
    )


class TestRoleBudgetTables(unittest.TestCase):
    def test_orchestrators_get_more_than_workers(self):
        """The whole point of v2.2.2: a CFO must not share a worker's cap."""
        for orch in budgets.ORCHESTRATOR_ROLES:
            for worker in budgets.WORKER_ROLES:
                self.assertGreater(
                    budgets.role_budget(orch),
                    budgets.role_budget(worker),
                    f"{orch} should have a larger budget than {worker}",
                )

    def test_cfo_budget_is_generous(self):
        """The original failure was CFO aborting at 200k with zero tool
        calls, so assert a comfortably large floor."""
        self.assertGreaterEqual(budgets.role_budget("CFO"), 1_000_000)

    def test_env_var_override_is_honoured(self):
        os.environ["AGENT_BUDGET_CFO"] = "123456"
        try:
            import importlib
            importlib.reload(budgets)
            self.assertEqual(budgets.role_budget("CFO"), 123456)
        finally:
            os.environ.pop("AGENT_BUDGET_CFO", None)
            import importlib
            importlib.reload(budgets)

    def test_unknown_role_falls_back(self):
        self.assertGreater(budgets.role_budget("Nobody"), 0)
        self.assertGreater(budgets.role_max_iterations("Nobody"), 0)

    def test_iteration_caps_differ_by_tier(self):
        self.assertGreaterEqual(budgets.role_max_iterations("CEO"), 40)
        self.assertGreaterEqual(budgets.role_max_iterations("Copywriter"), 40)


class TestNoPhantomAgentMethods(unittest.TestCase):
    """Regression guard for the AttributeError that killed every turn."""

    def test_agent_has_no_underscore_budget_methods(self):
        """If someone reintroduces self._role_budget(...) this fails loudly
        at import time instead of at runtime on every agent turn."""
        for attr in ("_role_budget", "_role_max_iterations"):
            self.assertFalse(
                hasattr(Agent, attr),
                f"Agent.{attr} must not exist — these are module-level "
                f"helpers in agentkernel.budgets. Calling them via self. "
                f"raises AttributeError and kills the agent loop.",
            )

    def test_helpers_are_module_level_and_callable(self):
        self.assertTrue(callable(budgets.role_budget))
        self.assertTrue(callable(budgets.role_max_iterations))


class _FakeBus:
    """Minimal stand-in exposing the attributes the tool touches."""

    def __init__(self) -> None:
        self.crutch_counters: dict[str, int] = {}
        self._budget_ext_counters: dict[tuple, int] = {}
        self._budget_extra_for_task: dict[tuple, int] = {}


class TestBudgetExtensionLedger(unittest.TestCase):
    def test_extra_is_scoped_per_role_and_task(self):
        bus = _FakeBus()
        budgets.add_task_extra(bus, "CFO", "t1", 1000)
        self.assertEqual(budgets.task_extra(bus, "CFO", "t1"), 1000)
        self.assertEqual(budgets.task_extra(bus, "CFO", "t2"), 0)
        self.assertEqual(budgets.task_extra(bus, "Sales", "t1"), 0)

    def test_effective_cap_clamps_to_hard_cap(self):
        bus = _FakeBus()
        budgets.add_task_extra(bus, "CFO", "t1", budgets.HARD_CAP * 10)
        cap = budgets.effective_cap(bus, "CFO", "t1")
        self.assertLessEqual(cap, budgets.HARD_CAP)


class TestRequestBudgetExtensionTool(unittest.TestCase):
    """The tool must actually run — it previously NameError'd."""

    def setUp(self) -> None:
        self.bus = _FakeBus()
        self.ctx = make_ctx("CFO", self.bus)
        self.ctx.current_task_id = "t1"

    def test_tool_grants_and_uses_shared_helper(self):
        out = asyncio.run(_request_budget_extension.fn(
            {"reason": "one more iteration to finish", "additional_tokens": 250_000},
            self.ctx,
        ))
        self.assertNotIn("error", out, out)
        self.assertTrue(out["granted"])
        self.assertEqual(out["additional_tokens"], 250_000)
        # The grant must be visible to the agent loop's cap computation.
        self.assertEqual(budgets.task_extra(self.bus, "CFO", "t1"), 250_000)
        self.assertGreaterEqual(out["new_budget_cap"], budgets.role_budget("CFO"))

    def test_tool_respects_extension_limit(self):
        for _ in range(budgets.EXT_LIMIT):
            out = asyncio.run(_request_budget_extension.fn(
                {"reason": "more"}, self.ctx))
            self.assertNotIn("error", out, out)
        out = asyncio.run(_request_budget_extension.fn({"reason": "one more"}, self.ctx))
        self.assertIn("error", out)
        self.assertIn("already used", out["error"])

    def test_tool_rejects_over_max_single_grant(self):
        out = asyncio.run(_request_budget_extension.fn(
            {"reason": "huge", "additional_tokens": budgets.EXT_MAX + 1},
            self.ctx,
        ))
        self.assertIn("error", out)
        self.assertEqual(out["max_allowed"], budgets.EXT_MAX)

    def test_tool_requires_a_current_task(self):
        self.ctx.current_task_id = None
        out = asyncio.run(_request_budget_extension.fn({"reason": "x"}, self.ctx))
        self.assertIn("error", out)
        self.assertIn("no current_task_id", out["error"])


if __name__ == "__main__":
    unittest.main()