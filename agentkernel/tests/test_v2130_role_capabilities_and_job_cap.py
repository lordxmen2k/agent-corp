"""Two kernel fixes, one file (v2.2.130).

FIX A -- A CAPABILITY MUST REACH THE ROLE THAT OWNS THE WORK.

The company image computed ONE company-wide capability set -- the
config's capabilities UNION the enabled bots' stamped model chains --
and handed the SAME set to every agent's ``AgentConfig``. So the Sales
agent held ``image_generate``.

Live symptom: on the Marigold Press cover job the Sales agent -- asked
for a scope VERDICT -- rendered the cover artwork instead of answering,
and the job stalled until a watchdog papered over it.

The rule is the ROLE'S JOB, and the role cards already say what each
role produces. ``designer.yaml``: "Produces the visual asset
deliverable: rendered images, and videos when the company has a video
model". ``copywriter.yaml``: "Writes finished marketing copy".
``programmer.yaml``: "Writes production-quality code". The CEO, CFO,
COO, QC and Sales reason and judge; they produce no artifact.

FIX B -- A SPEND CAP MUST BE PER JOB, NOT PER TURN.

The live run bought TWENTY-FOUR paid renders for ONE cover. The cap was
three -- ``Agent._MAX_DELIVERABLE_REPLACEMENTS`` -- but
``self._deliverable_replacements`` was reset at the START OF EVERY
TURN, and the agent is recreated every turn while the TASK is not. So
every turn was allowed another three.

These tests fail on the old code: there was no role -> capability map
in the kernel at all (``roster.role_capabilities`` did not exist), and
the task carried no render counter (``Task.render_count`` did not
exist, and neither did ``budgets.max_job_renders``).
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel import budgets, roster  # noqa: E402
from agentkernel.task import Task  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402


# ---- FIX A: the role -> capability attribution ----

class TestTheRoleThatOwnsTheWork(unittest.TestCase):
    """A capability belongs to the ROLE that produces the artifact."""

    def test_sales_owns_no_capability(self) -> None:
        """The bug itself: Sales held ``image_generate``.

        A verdict is not a deliverable. Sales prices and vets; it does
        not draw.
        """
        self.assertEqual(roster.role_capabilities("Sales"), frozenset())
        self.assertNotIn("image", roster.role_capabilities("Sales"))
        self.assertNotIn("video", roster.role_capabilities("Sales"))
        self.assertNotIn("tts", roster.role_capabilities("Sales"))

    def test_the_orchestrators_own_no_capability(self) -> None:
        """CEO, CFO, COO and QC reason and judge. They produce no
        artifact, so they hold no capability tool at all."""
        owned = {role: roster.role_capabilities(role)
                 for role in ("CEO", "CFO", "COO", "QC")}
        for role, caps in owned.items():
            with self.subTest(role=role):
                self.assertEqual(caps, frozenset())

    def test_the_designer_owns_the_media(self) -> None:
        """The whole image product depends on this one line.

        ``designer.yaml``: "Produces the visual asset deliverable:
        rendered images, and videos when the company has a video model".
        Its card also names ``tts_generate``.
        """
        caps = roster.role_capabilities("Designer")
        self.assertIn("image", caps)
        self.assertIn("video", caps)
        self.assertIn("tts", caps)

    def test_the_copywriter_reasons_but_does_not_render(self) -> None:
        """``copywriter.yaml``: "Writes finished marketing copy"."""
        caps = roster.role_capabilities("Copywriter")
        self.assertIn("reasoning", caps)
        self.assertNotIn("image", caps)
        self.assertNotIn("video", caps)
        self.assertNotIn("tts", caps)

    def test_the_programmer_reasons_but_does_not_render(self) -> None:
        """``programmer.yaml``: "Writes production-quality code"."""
        caps = roster.role_capabilities("Programmer")
        self.assertIn("reasoning", caps)
        self.assertNotIn("image", caps)
        self.assertNotIn("video", caps)
        self.assertNotIn("tts", caps)

    def test_the_map_agrees_with_the_role_cards(self) -> None:
        """The map must match the CARDS, not the author's memory of them.

        A card that names ``image_generate`` must not be denied the
        image bucket; a card that does not name it must not be given
        one. This is the guard that keeps the map honest as the cards
        change.
        """
        from agentkernel.role_cards import list_roles

        for role in list_roles():
            card_media = roster.card_capabilities(role)
            map_media = frozenset(
                b for b in roster.ROLE_CAPABILITIES.get(role, frozenset())
                if b != "reasoning")
            self.assertEqual(map_media, card_media, role)

    def test_an_unknown_role_owns_nothing(self) -> None:
        """An unknown role must not inherit every capability the
        company bought -- that is the bug this map exists to kill."""
        self.assertEqual(roster.role_capabilities("Video Editor"),
                         frozenset())
        self.assertEqual(roster.role_capabilities(""), frozenset())

    def test_the_lookup_is_case_insensitive(self) -> None:
        """A company's config writes the roster in whatever casing the
        operator used."""
        self.assertEqual(roster.role_capabilities("designer"),
                         roster.role_capabilities("Designer"))
        self.assertEqual(roster.role_capabilities("SALES"), frozenset())

    def test_capabilities_for_role_is_the_intersection(self) -> None:
        """What the company HAS, minus what the role does not own."""
        company = {"reasoning": ["MiniMax-M3"], "image": ["image-01"],
                   "video": ["video-01"], "tts": ["tts-01"]}

        designer = roster.capabilities_for_role("Designer", company)
        self.assertEqual(designer["image"], ["image-01"])
        self.assertEqual(designer["video"], ["video-01"])
        self.assertEqual(designer["tts"], ["tts-01"])

        sales = roster.capabilities_for_role("Sales", company)
        self.assertEqual(sales, {}, "Sales must hold no capability")

        copy = roster.capabilities_for_role("Copywriter", company)
        self.assertEqual(copy, {"reasoning": ["MiniMax-M3"]})

    def test_a_company_with_no_capability_gives_nothing(self) -> None:
        self.assertEqual(roster.capabilities_for_role("Designer", {}), {})
        self.assertEqual(roster.capabilities_for_role("Designer", None), {})

    def test_a_role_never_gets_a_capability_the_company_does_not_have(self) -> None:
        """The other half of the intersection."""
        caps = roster.capabilities_for_role("Designer", {"reasoning": ["m"]})
        self.assertNotIn("image", caps)
        self.assertNotIn("video", caps)
        self.assertNotIn("tts", caps)

    def test_the_image_tool_reaches_the_designer_and_nobody_else(self) -> None:
        """The end-to-end statement of the fix, in tool names."""
        from agentkernel.tools import capability_tools_for

        company = {"reasoning": ["MiniMax-M3"], "image": ["image-01"]}
        designer_tools = {t.name for t in capability_tools_for(
            "Designer", roster.capabilities_for_role("Designer", company))}
        sales_tools = {t.name for t in capability_tools_for(
            "Sales", roster.capabilities_for_role("Sales", company))}
        self.assertIn("image_generate", designer_tools)
        self.assertNotIn("image_generate", sales_tools)
        self.assertNotIn("video_generate", sales_tools)
        self.assertNotIn("tts_generate", sales_tools)


# ---- FIX B: the spend cap is per JOB ----

class TestTheRenderCapIsPerJob(unittest.TestCase):
    """A cap that resets each turn is not a cap."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "tasks.json"
        self.store = TaskStore(self.path)
        self.task = Task.new("cover", spec={}, created_by="test")
        self.store.save(self.task)

    def _agent(self):
        """A fresh Agent -- the agent is recreated every turn."""
        from agentkernel.agent import Agent, AgentConfig

        cfg = AgentConfig(role="Designer", company_id="c1", system_prompt="",
                          inbox=asyncio.Queue())
        return Agent(config=cfg, bus=None, tasks=self.store, meter=None,
                     model_client=None)

    def test_a_new_job_has_bought_nothing(self) -> None:
        self.assertEqual(self.task.render_count, 0)
        self.assertEqual(self.store.job_render_count(self.task.id), 0)

    def test_the_counter_survives_a_save_and_load(self) -> None:
        """The store writes tasks.json atomically (temp file + replace).
        The count has to come back out of it."""
        self.store.record_job_render(self.task.id)
        self.store.record_job_render(self.task.id)
        reopened = TaskStore(self.path)
        self.assertEqual(reopened.job_render_count(self.task.id), 2)
        self.assertEqual(reopened.get(self.task.id).render_count, 2)

    def test_a_new_turn_does_not_buy_a_free_render(self) -> None:
        """THE BUG.

        Turn 1 buys a render. The turn ends, the agent is destroyed and
        a NEW agent is created for turn 2. The JOB's count must still
        be 1 -- not 0 -- so turn 2 continues from there.
        """
        self._agent()                      # turn 1's agent
        self.store.record_job_render(self.task.id)
        self._agent()                      # turn 2's agent -- a NEW one
        self.assertEqual(self.store.job_render_count(self.task.id), 1,
                         "the job's render count was reset by a new turn")
        self.store.record_job_render(self.task.id)
        self.assertEqual(self.store.job_render_count(self.task.id), 2)

    def test_a_restart_does_not_reset_the_count(self) -> None:
        """A whole new process reads the same number off the disk."""
        for _ in range(3):
            self.store.record_job_render(self.task.id)
        restarted = TaskStore(self.path)
        self.assertEqual(restarted.job_render_count(self.task.id), 3)
        restarted.record_job_render(self.task.id)
        self.assertEqual(TaskStore(self.path).job_render_count(self.task.id), 4)

    def test_the_count_is_on_the_task_not_on_the_agent(self) -> None:
        """The counter belongs to the JOB, so it must be the task's
        field -- not something an agent instance carries."""
        agent = self._agent()
        self.store.record_job_render(self.task.id)
        self.assertEqual(self.task.render_count, 1)
        self.assertEqual(self.store.get(self.task.id).render_count, 1)
        self.assertFalse(any("render_count" in k for k in vars(agent)),
                         "the render count must not live on the agent")

    def test_the_policy_has_one_reading_place(self) -> None:
        self.assertEqual(budgets.max_job_renders(), 3)

    def test_the_policy_is_env_overridable(self) -> None:
        saved = os.environ.get("AGENT_MAX_JOB_RENDERS")
        os.environ["AGENT_MAX_JOB_RENDERS"] = "7"
        try:
            self.assertEqual(budgets.max_job_renders(), 7)
        finally:
            if saved is None:
                os.environ.pop("AGENT_MAX_JOB_RENDERS", None)
            else:
                os.environ["AGENT_MAX_JOB_RENDERS"] = saved

    def test_a_broken_env_value_falls_back_to_the_default(self) -> None:
        saved = os.environ.get("AGENT_MAX_JOB_RENDERS")
        os.environ["AGENT_MAX_JOB_RENDERS"] = "not-a-number"
        try:
            self.assertEqual(budgets.max_job_renders(), 3)
        finally:
            if saved is None:
                os.environ.pop("AGENT_MAX_JOB_RENDERS", None)
            else:
                os.environ["AGENT_MAX_JOB_RENDERS"] = saved

    def test_the_cap_is_reached_after_the_policy_allows(self) -> None:
        """Three renders are allowed; the fourth is over the line."""
        for _ in range(budgets.max_job_renders()):
            self.store.record_job_render(self.task.id)
            self.assertFalse(budgets.job_render_cap_reached(
                self.store.job_render_count(self.task.id)),
                "the cap fired before the policy said so")
        self.store.record_job_render(self.task.id)
        self.assertTrue(budgets.job_render_cap_reached(
            self.store.job_render_count(self.task.id)))

    def test_the_cap_is_measured_on_the_job_not_the_turn(self) -> None:
        """Three renders spread over three turns still trip the cap.

        With a per-TURN counter the job would look like it had bought
        ONE render by the end of turn 3, and the cap would never fire.
        """
        for _ in range(budgets.max_job_renders()):
            self._agent()              # a new turn, a new agent
            self.store.record_job_render(self.task.id)
        self.assertEqual(self.store.job_render_count(self.task.id),
                         budgets.max_job_renders(),
                         "the count followed the turn, not the job")
        self.store.record_job_render(self.task.id)
        self.assertTrue(budgets.job_render_cap_reached(
            self.store.job_render_count(self.task.id)))

    def test_an_unknown_task_is_charged_nothing(self) -> None:
        self.assertEqual(self.store.job_render_count("nope"), 0)
        self.assertEqual(self.store.record_job_render("nope"), 0)


class TestTheTaskCarriesTheCount(unittest.TestCase):
    """The counter round-trips through the task's own serialization."""

    def test_the_task_json_round_trips(self) -> None:
        task = Task.new("cover", spec={}, created_by="test")
        task.record_render()
        task.record_render()
        again = Task.from_json(task.to_json())
        self.assertEqual(again.render_count, 2)

    def test_a_task_written_before_the_field_existed_reads_zero(self) -> None:
        """Old tasks.json files carry no ``render_count``."""
        task = Task.new("cover", spec={}, created_by="test")
        payload = {"id": task.id, "title": task.title, "spec": {},
                   "state": task.state.value, "created_at": task.created_at,
                   "updated_at": task.updated_at, "created_by": task.created_by}
        again = Task.from_json(json.dumps(payload))
        self.assertEqual(again.render_count, 0)


if __name__ == "__main__":
    unittest.main()
