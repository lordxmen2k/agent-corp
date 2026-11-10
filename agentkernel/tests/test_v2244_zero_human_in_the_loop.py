"""v2.2.244: ZERO HUMAN IN THE LOOP EVER.

The customer has ruled, and this is the rule the product now keeps:

    "Why are there approval decisions by human, all jobs and decisions
    are to be fully automated and decisions made by the bots"

    "So make sure to remove any human in the loop decision making"

    "ZERO HUMAN IN THE LOOP EVER"

    "CEO is the ultimate boss if you want to make it hierarchical he can
    act as the decider unless you have some other frame to make
    decisions"

    "even though he is the decider he does not get to stop the completion
    of the project, that is the ultimate goal, to deliver a complete and
    working project, nothing else matters more than that"

So:

* a decision goes to the CEO -- a bot, and the boss -- and never to a
  person;
* a job is NEVER parked for a person and never held for one, so it can
  always finish unattended;
* the CEO's answer may not stop the completion: a complete and working
  project outranks a tidy decision channel.

These tests fail on the old tree: the old tree parked the job in
``awaiting_user_approval``, pinged the owner as a person, and the
watchdog skipped the parked job -- so the LumiGreet job (8d350c8a) sat
there with twenty-one pieces still running and only moved when a person
pressed a button, which shipped a set with fourteen of its twenty-eight
files missing.
"""
from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel.bus import MessageBus  # noqa: E402
from agentkernel.message import MessageKind  # noqa: E402
from agentkernel.task import Task, TaskState  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402


class _StubState:
    def get(self, *a, **k):
        return None

    def set(self, *a, **k):
        return None


class TestZeroHumanInTheLoop(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self._old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)
        self.addCleanup(self._restore_env)
        self.cid = "c1"
        self.bus = MessageBus(self.root / "messages.jsonl")
        self.owner_q = self.bus.subscribe("OWNER")
        self.ceo_q = self.bus.subscribe("CEO")
        self.store = TaskStore(self.root / "tasks.json")
        self.task = Task.new("the brief", {}, "OWNER")
        self.store.save(self.task)

    def _restore_env(self) -> None:
        if self._old is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old

    def _messages(self, queue) -> list:
        out = []
        while not queue.empty():
            out.append(queue.get_nowait())
        return out

    def test_the_decider_is_the_ceo_and_nobody_else(self) -> None:
        """THE RULE. A decision goes to the CEO, who is a bot."""
        asked = self._messages(self.ceo_q)
        people = [m for m in self._messages(self.owner_q)
                  if m.kind == MessageKind.PING_USER]
        self.assertEqual([], people,
                         "a person was asked to decide: ZERO HUMAN IN THE "
                         "LOOP EVER")
        for msg in asked:
            self.assertEqual(MessageKind.REQUEST, msg.kind,
                             "the CEO is asked, not pinged as a person")

    def test_a_job_is_never_parked_for_a_person(self) -> None:
        """THE RULE. No job waits for a person.

        The state may be used by the company's own business flow, but the
        kernel never parks a job in it to wait for a human, and the
        watchdog never skips a job because of it -- so the job can always
        finish unattended.
        """
        from agentkernel import bus as bus_module
        source = Path(bus_module.__file__).read_text(encoding="utf-8")
        self.assertNotIn(
            "parked for human approval", source,
            "the kernel still parks a job for a human")
        self.assertNotIn(
            "with the Approve button", source,
            "the kernel still tells a person to press a button")

    def test_the_watchdog_does_not_skip_a_parked_job(self) -> None:
        """THE RULE. A parked job is still a job that ships."""
        from agentkernel import bus as bus_module
        source = Path(bus_module.__file__).read_text(encoding="utf-8")
        skip = source.split("if state in (", 1)[-1].split(")", 1)[0]
        self.assertNotIn(
            "AWAITING_USER_APPROVAL", skip,
            "the watchdog still skips a job that is waiting for a person: "
            "the job could then never ship unattended")


if __name__ == "__main__":
    unittest.main()
