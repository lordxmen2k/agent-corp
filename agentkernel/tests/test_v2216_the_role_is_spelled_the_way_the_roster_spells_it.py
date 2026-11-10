"""THE ROLE IS SPELLED THE WAY THE ROSTER SPELLS IT (v2.2.216).

THE BUG (live, 2026-10-27, the LumiGreet job 69d124c5).

The bus delivers a message to the queues of a role's CURRENT subscribers,
and a subscription is keyed by the EXACT role name. So a piece assigned
to "designer" is published to a role nobody holds: the message is written
to the log and DROPPED, and the piece sits in READY with nobody working
on it.

Live proof: the COO's plan at 23:20 assigned three pieces to "designer"
and "programmer" (lower case). ``role_exists`` compares case-insensitively,
so the plan was ACCEPTED -- and then those three pieces (fcb7106e
styles.css, 8fe3e38d manifest.webmanifest, 5e94640f sw.js) were never
picked up by anybody, while the job sat on files nobody was working on.

These tests fail on the old tree on the ASSERTION.
"""

from __future__ import annotations

import asyncio
import shutil
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

from agentkernel import roster as role_roster  # noqa: E402
from agentkernel.bus import MessageBus  # noqa: E402
from agentkernel.task import Task  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402
from agentkernel.tools import ToolContext, _submit_plan  # noqa: E402


class TestTheRosterSpellsTheRole(unittest.TestCase):
    """v2.2.216. ONE SPELLING FOR A ROLE."""

    def test_the_rosters_spelling_is_returned(self):
        self.assertEqual(
            role_roster.canonical_role("designer", ["Designer", "Programmer"]),
            "Designer")

    def test_the_spelling_of_the_roster_is_kept(self):
        self.assertEqual(
            role_roster.canonical_role("Designer", ["Designer", "Programmer"]),
            "Designer")

    def test_a_role_nobody_holds_is_not_rewritten(self):
        self.assertEqual(
            role_roster.canonical_role("Report Writer", ["Designer"]),
            "")

    def test_an_unknown_roster_rewrites_nothing(self):
        """The kernel must not rewrite a role it cannot look up."""
        self.assertEqual(role_roster.canonical_role("designer", []), "")
        self.assertEqual(role_roster.canonical_role("designer", None), "")


class _PlanCase(unittest.TestCase):
    _counter = 0

    def setUp(self) -> None:
        _PlanCase._counter += 1
        td = Path("/tmp/agent-corp-test-role-%d" % _PlanCase._counter)
        if td.exists():
            shutil.rmtree(td)
        td.mkdir(parents=True, exist_ok=True)
        self.bus = MessageBus(td / "messages.jsonl")
        self.tasks = TaskStore(td / "tasks.json")
        self.task = Task.new(title="t", spec={"brief": "b"}, created_by="OWNER")
        self.task.id = "task-1"
        self.tasks._cache[self.task.id] = self.task
        self.tasks.save(self.task)
        # The company staffs a Designer and a Programmer.
        self.designer_q = self.bus.subscribe("Designer")
        self.programmer_q = self.bus.subscribe("Programmer")
        self.ctx = ToolContext(role="COO", company_id="c1", bus=self.bus,
                               tasks=self.tasks, state={}, meter=None)

    def tearDown(self) -> None:
        try:
            self.bus.close()
        except Exception:  # noqa: BLE001
            pass

    def _plan(self, role: str):
        return asyncio.run(_submit_plan.fn({
            "task_id": "task-1",
            "subtasks": [
                {"title": "Write the stylesheet", "spec": {"x": 1},
                 "assigned_to": role},
            ],
        }, self.ctx))


class TestThePlanStoresTheRosterSpelling(_PlanCase):
    """v2.2.216. THE PIECE RECORD SAYS WHO WILL PICK IT UP."""

    def test_a_lower_case_role_is_stored_the_way_the_roster_spells_it(self):
        result = self._plan("designer")
        self.assertTrue(result.get("submitted"), result)
        subs = self.tasks.all_subtasks(parent_id="task-1")
        self.assertEqual(len(subs), 1, result)
        self.assertEqual(subs[0].assigned_to, "Designer",
                         "the piece is assigned to a role nobody holds")

    def test_the_piece_reaches_the_agent(self):
        """The assignment is DELIVERED, not dropped."""
        self._plan("designer")
        self.assertEqual(self.designer_q.qsize(), 1,
                         "the piece was never handed to the Designer")

    def test_a_role_nobody_holds_is_still_refused(self):
        """THE OLD RULE MUST KEEP WORKING."""
        result = self._plan("Report Writer")
        self.assertNotIn("submitted", result, result)
        self.assertIn("error", result)
        self.assertEqual(len(self.tasks.all_subtasks(parent_id="task-1")), 0)


class TestTheMessageReachesTheRoleThatExists(_PlanCase):
    """v2.2.216. THE BUS DOES NOT SWALLOW A MISSPELLED ROLE."""

    def test_a_message_to_another_spelling_is_delivered(self):
        from agentkernel.message import Message, MessageKind
        msg = Message.new(from_role="HARNESS", to_role="designer",
                           kind=MessageKind.REQUEST, body={"text": "write it"},
                           task_id="task-1")
        asyncio.run(self.bus.publish(msg))
        self.assertEqual(self.designer_q.qsize(), 1,
                         "the message was written to the log and dropped")

    def test_a_role_nobody_holds_is_still_dropped(self):
        from agentkernel.message import Message, MessageKind
        msg = Message.new(from_role="HARNESS", to_role="Report Writer",
                           kind=MessageKind.REQUEST, body={"text": "write it"},
                           task_id="task-1")
        asyncio.run(self.bus.publish(msg))
        self.assertEqual(self.designer_q.qsize(), 0)
        self.assertEqual(self.programmer_q.qsize(), 0)


if __name__ == "__main__":
    unittest.main()
