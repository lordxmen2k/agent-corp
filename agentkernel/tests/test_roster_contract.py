"""Regression tests: an assignment must go to a role that EXISTS (v2.2.46).

Live failure during the 20-brief live eval, 2026-10-21. The BlueWave
job stalled and eventually failed. The chain:

1. The COO's ROSTER prompt was rendered from the ROLE-CARD CATALOG --
   seven cards -- while the company actually staffed a DIFFERENT list of
   eight roles. The two lists were almost disjoint.

2. The Programmer's card says "long design docs (use Report Writer)", so
   the COO assigned a revision to "Report Writer" -- a card role the
   company never staffed.

3. The bus delivers a message to the queues of a role's CURRENT
   subscribers. "Report Writer" had none, so the assignment was written
   to the log and DROPPED. No error, no reply, no trace.

4. The subtask sat in READY while the stall watchdog re-asked it four
   times (04:55:09, 04:55:39, 05:07:02, 05:12:02, 05:12:19) and then
   failed the job at the 3-reask cap.

The fix is a contract, in three places:

* the bus exposes WHO IS LIVE (``MessageBus.live_roles``);
* the kernel REFUSES an assignment to a role with no agent, naming the
  roles that do exist, so the model can fix it in the same turn;
* the COO's roster prompt is built from the live roster, so the prompt
  and the runtime are the same list.

And one list, in one module: ``agentkernel.roster``. Four copies of the
worker roster used to live in this repo and they had drifted.
"""
import asyncio
import inspect
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel import roster as role_roster  # noqa: E402
from agentkernel.bus import MessageBus  # noqa: E402
from agentkernel.task import Task  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402
from agentkernel.tools import ToolContext  # noqa: E402


class _StubState:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []


class _Harness:
    """A store + bus + one task, with the given roles staffed."""

    def __init__(self, tmp: str, roles: list[str]):
        self.store = TaskStore(Path(tmp) / "tasks.json")
        self.task = Task.new("job", spec={}, created_by="test")
        self.store.save(self.task)
        self.bus = MessageBus(Path(tmp) / "messages.jsonl")
        self.roles = roles
        for role in roles:
            self.bus.subscribe(role)

    def ctx(self, role: str = "COO") -> ToolContext:
        return ToolContext(
            role=role, company_id="c1", bus=self.bus, tasks=self.store,
            state=_StubState(), meter=None, current_task_id=self.task.id,
        )


def _run(fn, args: dict, ctx: ToolContext) -> dict:
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(fn(args, ctx))
    finally:
        loop.close()


class TestOneRoster(unittest.TestCase):
    """The worker roster is ONE list, not four copies of it."""

    def test_budgets_and_pools_read_the_canonical_roster(self) -> None:
        from agentkernel import budgets, pools
        self.assertEqual(tuple(budgets.WORKER_ROLES), role_roster.WORKER_ROLES)
        self.assertEqual(set(pools.WORKER_ROLES),
                         set(role_roster.WORKER_ROLES))

    def test_the_programmer_is_pooled(self) -> None:
        """v2.2.46: pools.WORKER_ROLES was missing "Programmer", so the
        role that writes code ran one-deep while the Designer got three."""
        from agentkernel import pools
        self.assertIn("Programmer", pools.WORKER_ROLES)
        self.assertGreaterEqual(pools.pool_size_for("Programmer"), 1)

    def test_report_writer_is_a_real_role(self) -> None:
        """The Programmer's card points at "Report Writer". A role the
        catalog references must be one the company can staff."""
        from agentkernel.role_cards import get_card
        card = get_card("Programmer") or {}
        self.assertIn("Report Writer", " ".join(
            str(x) for x in (card.get("not_for") or []) + (card.get("good_for") or [])))
        self.assertIn("Report Writer", role_roster.WORKER_ROLES)

    def test_the_company_image_has_no_roster_literal(self) -> None:
        """The company image used to carry its own copy of the roster."""
        src = (Path(__file__).resolve().parents[2]
               / "company-image" / "app" / "main.py").read_text(encoding="utf-8")
        self.assertIn("agentkernel.roster", src.replace("import roster as _roster",
                                                         "agentkernel.roster"))
        self.assertNotIn('"Copywriter", "Designer", "Engineer", "Marketer"', src)

    def test_the_roster_has_no_duplicates(self) -> None:
        self.assertEqual(len(role_roster.WORKER_ROLES),
                         len(set(role_roster.WORKER_ROLES)))


class TestLiveRoles(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.bus = MessageBus(Path(self.tmp.name) / "messages.jsonl")

    def tearDown(self) -> None:
        self.bus.close()
        self.tmp.cleanup()

    def test_a_subscribed_role_is_live(self) -> None:
        self.bus.subscribe("Copywriter")
        self.assertIn("Copywriter", self.bus.live_roles())

    def test_the_dashboard_feed_is_not_an_agent(self) -> None:
        self.bus.subscribe("DASHBOARD")
        self.assertNotIn("DASHBOARD", self.bus.live_roles())

    def test_a_role_with_no_queue_is_not_live(self) -> None:
        self.bus.subscribe("Copywriter")
        self.bus.unsubscribe("Copywriter", self.bus._subscribers["Copywriter"][0])
        self.assertNotIn("Copywriter", self.bus.live_roles())

    def test_a_bus_with_nobody_is_empty(self) -> None:
        self.assertEqual(self.bus.live_roles(), [])


class TestCreateSubtaskRefusesAHole(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.h = _Harness(self.tmp.name, ["CEO", "COO", "Copywriter", "Programmer"])

    def tearDown(self) -> None:
        self.h.bus.close()
        self.tmp.cleanup()

    def _create(self, role: str) -> dict:
        from agentkernel.tools import _create_subtask
        return _run(_create_subtask.fn, {
            "parent_id": self.h.task.id,
            "assigned_to": role,
            "title": "Write the thing",
            "spec": {"output_path": "thing.md"},
        }, self.h.ctx())

    def test_a_role_with_no_agent_is_refused(self) -> None:
        out = self._create("Report Writer")
        self.assertIn("error", out)
        self.assertIn("Report Writer", out["error"])

    def test_the_refusal_names_the_roles_that_exist(self) -> None:
        """A refusal that says "no" starts another turn. A refusal that
        says "no, use one of THESE" lets the model fix it immediately."""
        out = self._create("Report Writer")
        self.assertIn("assignable_roles", out)
        self.assertIn("Copywriter", out["assignable_roles"])
        self.assertIn("Programmer", out["assignable_roles"])
        self.assertNotIn("Report Writer", out["assignable_roles"])
        self.assertIn("Copywriter", out["error"])

    def test_the_refusal_is_a_statistic_not_an_intervention(self) -> None:
        from agentkernel.bus import STATISTIC_COUNTERS
        self.assertIn("assignment_refused", STATISTIC_COUNTERS)
        self._create("Report Writer")
        self.assertEqual(self.h.bus.crutch_counters["assignment_refused"], 1)

    def test_a_live_role_is_accepted(self) -> None:
        out = self._create("Copywriter")
        self.assertNotIn("error", out, f"refused a live role: {out}")
        self.assertTrue(out.get("subtask_id"))

    def test_the_role_name_is_matched_case_insensitively(self) -> None:
        out = self._create("copywriter")
        self.assertNotIn("error", out, f"refused a live role: {out}")

    def test_an_unknown_roster_refuses_nothing(self) -> None:
        """A bus with no subscribers means the kernel cannot look. It must
        not refuse on a guess -- that would break every headless run."""
        empty = _Harness(self.tmp.name + "-empty", [])
        try:
            from agentkernel.tools import _create_subtask
            out = _run(_create_subtask.fn, {
                "parent_id": empty.task.id,
                "assigned_to": "Report Writer",
                "title": "Write the thing",
                "spec": {"output_path": "thing.md"},
            }, empty.ctx())
            self.assertNotIn("error", out, f"refused on a guess: {out}")
        finally:
            empty.bus.close()


class TestSubmitPlanRefusesAHole(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.h = _Harness(self.tmp.name, ["CEO", "COO", "Copywriter", "Designer"])

    def tearDown(self) -> None:
        self.h.bus.close()
        self.tmp.cleanup()

    def _plan(self, roles: list[str]) -> dict:
        from agentkernel.tools import _submit_plan
        return _run(_submit_plan.fn, {
            "task_id": self.h.task.id,
            "subtasks": [
                {"title": f"Piece {i}", "assigned_to": role,
                 "spec": {"output_path": f"piece-{i}.md"}, "final": i == 0}
                for i, role in enumerate(roles)
            ],
        }, self.h.ctx())

    def test_a_plan_naming_a_hole_is_refused(self) -> None:
        out = self._plan(["Copywriter", "Report Writer"])
        self.assertIn("error", out)
        self.assertIn("Report Writer", out["error"])

    def test_every_bad_role_is_reported_at_once(self) -> None:
        """A plan is atomic. Reporting one hole at a time would burn a
        turn per role and the COO would keep rediscovering the same
        hole."""
        out = self._plan(["Report Writer", "Copywriter", "Categorizer"])
        self.assertIn("error", out)
        self.assertEqual(sorted(out["unassignable_roles"]),
                         ["Categorizer", "Report Writer"])

    def test_the_refusal_names_the_roles_that_exist(self) -> None:
        out = self._plan(["Report Writer"])
        self.assertIn("assignable_roles", out)
        self.assertIn("Copywriter", out["assignable_roles"])
        self.assertIn("Designer", out["assignable_roles"])

    def test_a_plan_of_live_roles_is_accepted(self) -> None:
        out = self._plan(["Copywriter", "Designer"])
        self.assertNotIn("error", out, f"refused a live plan: {out}")
        self.assertEqual(len(out.get("subtask_ids", [])), 2)


class TestThePromptListsTheRolesThatExist(unittest.TestCase):
    """The COO's roster block must be the runtime's roster."""

    def _coo_prompt(self, live: list[str] | None) -> str:
        from agentkernel.prompts import build_system_prompt
        return build_system_prompt("COO", {}, roster=live)

    def test_a_live_role_appears_in_the_roster_block(self) -> None:
        prompt = self._coo_prompt(["Copywriter", "Designer", "Programmer"])
        self.assertIn("**Copywriter**", prompt)
        self.assertIn("**Programmer**", prompt)

    def test_a_role_with_no_agent_does_not_appear(self) -> None:
        """The bug itself: the prompt offered roles the company never
        staffed, and the COO assigned one."""
        prompt = self._coo_prompt(["Copywriter", "Designer", "Programmer"])
        self.assertNotIn("**Report Writer**", prompt)

    def test_the_card_catalog_is_not_the_roster(self) -> None:
        """Regression guard: the roster used to be built from the card
        catalog, which is a different list."""
        from agentkernel.role_cards import list_roles
        live = ["Copywriter", "Designer", "Programmer"]
        prompt = self._coo_prompt(live)
        for card_role in list_roles("worker"):
            if card_role not in live:
                self.assertNotIn(f"**{card_role}**", prompt,
                                 f"{card_role} has no agent but is in the roster")

    def test_every_live_worker_role_is_named(self) -> None:
        """A role missing from the block is a role the COO will not
        consider -- and the job then waits for a worker who was never
        told."""
        live = ["Copywriter", "Designer", "Engineer", "Marketer",
                "Researcher", "Writer", "Programmer", "Report Writer"]
        prompt = self._coo_prompt(live)
        for role in live:
            self.assertIn(f"**{role}**", prompt,
                          f"{role} is live but missing from the roster")

    def test_a_role_with_no_card_is_still_named(self) -> None:
        """Engineer, Marketer, Researcher and Writer have no card. They
        must still appear -- honestly, but they must appear."""
        from agentkernel.role_cards import get_card
        prompt = self._coo_prompt(["Engineer"])
        self.assertIsNone(get_card("Engineer"))
        self.assertIn("**Engineer**", prompt)
        self.assertNotIn("Finished means: \n", prompt)

    def test_the_ceo_is_told_the_same_roles(self) -> None:
        from agentkernel.prompts import build_system_prompt
        live = ["Copywriter", "Designer", "Programmer"]
        prompt = build_system_prompt("CEO", {}, roster=live)
        self.assertIn("Copywriter", prompt)
        self.assertNotIn("Report Writer", prompt.split("YOUR COMPANY'S ROLES")[-1])

    def test_without_a_live_roster_the_canonical_one_is_used(self) -> None:
        prompt = self._coo_prompt(None)
        self.assertIn("**Copywriter**", prompt)
        self.assertIn("**Report Writer**", prompt)

    def test_the_prompt_never_invents_a_role(self) -> None:
        """Every role the prompt names must be one the company has."""
        from agentkernel.prompts import build_system_prompt
        live = ["Copywriter", "Programmer"]
        prompt = build_system_prompt("COO", {}, roster=live)
        block = prompt.split("# ROSTER (the ONLY roles you may assign)")[-1]
        named = [line.split("**")[1] for line in block.splitlines()
                 if line.startswith("- **")]
        self.assertEqual(sorted(named), ["Copywriter", "Programmer"])


class TestTheRefusalIsWired(unittest.TestCase):
    """Guards against the enforcement being edited out of the tools."""

    def test_create_subtask_calls_the_refusal(self) -> None:
        from agentkernel import tools
        src = inspect.getsource(tools._create_subtask.fn)
        self.assertIn("_assignment_refusal", src)

    def test_submit_plan_calls_the_refusal(self) -> None:
        from agentkernel import tools
        src = inspect.getsource(tools._submit_plan.fn)
        self.assertIn("role_exists", src)

    def test_the_agent_passes_the_live_roster_to_the_prompt(self) -> None:
        from agentkernel import agent as agent_mod
        src = inspect.getsource(agent_mod.Agent._run_turn) \
            if hasattr(agent_mod.Agent, "_run_turn") else ""
        if not src:
            # the method may be named differently; search the module
            src = inspect.getsource(agent_mod)
        self.assertIn("live_roles", src)


if __name__ == "__main__":
    unittest.main()
