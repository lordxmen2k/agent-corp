"""NO HUMAN IN THE LOOP EVER, AND NO BUTTON FOR ONE (v2.2.390).

The customer ruled on this in v2.2.244::

    "all jobs and decisions are to be fully automated and decisions made
     by the bots"

    "So make sure to remove any human in the loop decision making"

    "ZERO HUMAN IN THE LOOP EVER"

    "CEO is the ultimate boss if you want to make it hierarchical he can
     act as the decider unless you have some other frame to make
     decisions"

    "even though he is the decider he does not get to stop the completion
     of the project, that is the ultimate goal, to deliver a complete and
     working project, nothing else matters more than that"

The kernel obeyed: it stopped parking jobs for a person, and it stopped
skipping a job that is in that state.

BUT THE LOOP STILL HAD A HUMAN IN IT, IN THREE PLACES.

1. **THE CEO COULD STILL PARK A JOB FOR ONE.**
   ``awaiting_user_approval`` was in ``MODEL_SETTABLE_STATES``, so the
   CEO -- a model -- could set it, and the kernel would ask the CEO to
   decide what to do next. Live proof, 2026-12-01, on the operator's own
   Northwind Labs rounds: BOTH rounds ended in ``awaiting_user_approval``
   and both sat there until a person carried them on by hand. The CEO is
   the decider, so the CEO may not park a job for somebody else.

2. **THE DASHBOARD STILL OFFERED A BUTTON.** "Approve & ship", and the
   ``needsRelease`` reader that decided whether to show it.

3. **A ROLE CARD COULD HOLD A DELIVERABLE FOR A PERSON.** The Report
   Writer's card said ``approval: human_before_delivery``, and the
   worker's own prompt said "Your deliverable is held for human approval
   before it is released". A worker told, in its own prompt, that a
   person would decide whether its work counted, is a worker whose job
   can wait on a person.

These tests fail on the old tree on the ASSERTION: the state was still
settable, the button was still there, and the card still held the work.
"""
from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel import task_flow  # noqa: E402
from agentkernel.agent import Agent, AgentConfig  # noqa: E402
from agentkernel.bus import MessageBus  # noqa: E402
from agentkernel.message import MessageKind  # noqa: E402
from agentkernel.task import Task, TaskState  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402
from agentkernel.tools import ToolContext, _update_task  # noqa: E402


class _StubState:
    def get(self, *a, **k):
        return None

    def set(self, *a, **k):
        return None


class TestTheCeoMayNotParkAJobForAPerson(unittest.TestCase):
    """THE DECIDER IS THE CEO, AND THE CEO MAY NOT HAND THE JOB AWAY."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self._old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)
        self.addCleanup(self._restore_env)
        self.cid = "co-v2390"
        base = self.root / "companies" / self.cid
        (base / "workspace" / "jobs").mkdir(parents=True, exist_ok=True)
        self.store = TaskStore(base / "tasks.json")
        self.bus = MessageBus(self.root / "messages.jsonl")
        self.bus._company_id = self.cid
        self.bus.set_task_store(self.store)
        self.task = Task.new("Build a dashboard", spec={}, created_by="OWNER")
        self.task.state = TaskState.IN_PROGRESS
        self.store.save(self.task)

    def tearDown(self) -> None:
        try:
            self.bus.close()
        except Exception:  # noqa: BLE001
            pass
        self.tmp.cleanup()

    def _restore_env(self) -> None:
        if self._old is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old

    def _ctx(self) -> ToolContext:
        return ToolContext(
            role="CEO", company_id=self.cid, bus=self.bus,
            tasks=self.store, state=_StubState(), meter=None,
            current_task_id=self.task.id, current_subtask_id=None)

    def test_parking_for_a_person_is_not_an_outcome_any_more(self) -> None:
        """THE RULE. The four outcomes are the decider's whole vocabulary."""
        self.assertNotIn(
            TaskState.AWAITING_USER_APPROVAL,
            task_flow.MODEL_SETTABLE_STATES,
            "the CEO can still park a job for a person to decide: a human is "
            "still in the loop")
        self.assertEqual(
            {"delivered", "declined", "failed", "retired"},
            {s.value for s in task_flow.MODEL_SETTABLE_STATES},
            "the outcomes a decider may set changed: the decider's "
            "vocabulary is the work done, the work refused, the work "
            "impossible, and the work abandoned on purpose")

    def test_the_tool_never_offers_the_park(self) -> None:
        """THE OFFER. A model is never even shown the state."""
        from agentkernel.tools import _update_task as tool
        schema = getattr(tool, "parameters", {}) or {}
        enum = ((schema.get("properties") or {}).get("status") or {}).get("enum")
        self.assertIsNotNone(enum, "the update_task schema has no status enum")
        self.assertNotIn(
            TaskState.AWAITING_USER_APPROVAL.value, enum,
            "the tool still offers to park a job for a person")

    def test_the_ceo_is_refused_and_told_what_it_may_do(self) -> None:
        """THE REFUSAL. It names the way out, the way the phase refusal
        does -- a refusal that names the options ends the turn."""
        out = asyncio.run(_update_task.fn({
            "task_id": self.task.id,
            "status": TaskState.AWAITING_USER_APPROVAL.value,
        }, self._ctx()))
        self.assertTrue(
            bool(out.get("refused")),
            "the CEO parked the job for a person and the kernel allowed it: "
            "%r" % (out,))
        self.assertEqual(
            "parked_for_a_human", str(out.get("refused") or ""),
            "the refusal must name the reason: %r" % (out,))
        message = str(out.get("error") or "")
        self.assertIn(
            "may not be parked for a person", message,
            "the refusal must say what is wrong: %r" % (message,))
        for option in ("delivered", "declined", "failed", "retired"):
            self.assertIn(
                option, message,
                "the refusal must name the outcomes the decider may set: %r"
                % (message,))

    def test_the_job_did_not_move(self) -> None:
        """THE CONSEQUENCE. The job is still the job's own."""
        asyncio.run(_update_task.fn({
            "task_id": self.task.id,
            "status": TaskState.AWAITING_USER_APPROVAL.value,
        }, self._ctx()))
        self.assertNotEqual(
            TaskState.AWAITING_USER_APPROVAL, self.store.get(self.task.id).state,
            "the job was parked for a person: it can now sit there until "
            "somebody decides")

    def test_no_person_is_pinged_to_decide(self) -> None:
        """THE CONSEQUENCE. Nobody is asked to press anything."""
        owner_q = self.bus.subscribe("OWNER")
        asyncio.run(_update_task.fn({
            "task_id": self.task.id,
            "status": TaskState.AWAITING_USER_APPROVAL.value,
        }, self._ctx()))
        people = []
        while not owner_q.empty():
            msg = owner_q.get_nowait()
            if msg.kind == MessageKind.PING_USER:
                people.append(msg)
        self.assertEqual(
            [], people, "a person was asked to decide: ZERO HUMAN IN THE "
            "LOOP EVER")


class TestNoRoleCardHoldsAWorkForAPerson(unittest.TestCase):
    """A WORKER IS NOT TOLD THAT A PERSON WILL DECIDE ITS WORK."""

    def test_no_card_can_hold_a_deliverable_for_a_person(self) -> None:
        from agentkernel import role_cards
        cards = Path(role_cards.__file__).resolve().parent
        offenders = []
        for card in sorted(cards.glob("*.yaml")):
            text = card.read_text(encoding="utf-8")
            if "human_before_delivery" in text:
                offenders.append(card.name)
        self.assertEqual(
            [], offenders,
            "these cards hold a deliverable for a person: a worker told, in "
            "its own prompt, that a person decides whether its work counts "
            "is a worker whose job can wait on a person: %r" % (offenders,))

    def test_the_card_does_not_hold_the_work_for_a_person(self) -> None:
        from agentkernel import role_cards
        card = role_cards.get_card("Report Writer")
        self.assertIsNotNone(card, "the Report Writer card is missing")
        self.assertNotIn(
            "approval", card or {},
            "the card still holds its deliverable for a person: %r" % (card,))

    def test_the_prompt_never_says_a_person_holds_the_work(self) -> None:
        from agentkernel import role_cards
        card = role_cards.get_card("Report Writer")
        self.assertIsNotNone(card, "the Report Writer card is missing")
        text = role_cards.render_worker_prompt(card)
        self.assertNotIn(
            "held for human approval", text,
            "the worker's own prompt still says a person holds its work")
        self.assertNotIn(
            "human_before_delivery", text,
            "the worker's own prompt still names the human approval gate")


if __name__ == "__main__":
    unittest.main()
