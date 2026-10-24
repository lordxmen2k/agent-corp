"""The typed interrupt: raise it, answer it once, answer it right.

v2.2.133.

These are the rules the interrupt has to keep, and every one of them
has a test here:

  * raising an interrupt records it DURABLY, and the job says it is
    waiting for THAT question;
  * a typed answer resumes the job: the answer is recorded, the job
    stops waiting, and the answer reaches the agent that asked;
  * a wrong-typed answer is REFUSED and the interrupt stays open;
  * an answer is accepted EXACTLY ONCE;
  * nothing is ever coerced.
"""
from __future__ import annotations

import asyncio
import os
import tempfile
import unittest
from pathlib import Path

from agentkernel import interrupts
from agentkernel import task_flow
from agentkernel.task import Task
from agentkernel.task_store import TaskStore


class _Bus:
    """A bus that only remembers what was published."""

    def __init__(self) -> None:
        self.published: list = []

    async def publish(self, msg) -> None:
        self.published.append(msg)


def _run(coro):
    return asyncio.run(coro)


class TestRaise(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.store = interrupts.InterruptStore(self.root / "interrupts.json")
        self.tasks = TaskStore(self.root / "tasks.json")
        self.task = Task.new("a job", spec={"text": "write it"},
                             created_by="test")
        self.tasks.save(self.task)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_raising_records_the_interrupt_durably(self) -> None:
        i = interrupts.raise_interrupt(
            self.task.id, "qc_fix_direction", "which fix?",
            type=interrupts.TYPE_CHOICE,
            choices=["accept", "revise"],
            point="qc_rejected", by="QC", store=self.store)
        self.assertTrue(i.id)
        # A NEW store, as if the process had restarted: the record is
        # on disk, not in a cache.
        again = interrupts.InterruptStore(self.root / "interrupts.json")
        found = again.get(i.id)
        self.assertIsNotNone(found)
        self.assertEqual(found.key, "qc_fix_direction")
        self.assertEqual(found.question, "which fix?")
        self.assertEqual(found.type, interrupts.TYPE_CHOICE)
        self.assertEqual(found.choices, ["accept", "revise"])
        self.assertEqual(found.point, "qc_rejected")
        self.assertEqual(found.status, interrupts.STATUS_OPEN)

    def test_raising_makes_the_job_say_it_is_waiting(self) -> None:
        i = interrupts.raise_interrupt(
            self.task.id, "brief_scope", "what exactly?",
            type=interrupts.TYPE_STRING, point="ambiguous_brief",
            store=self.store, tasks=self.tasks)
        marker = task_flow.waiting_on(self.tasks, self.task.id)
        self.assertIsNotNone(marker)
        self.assertEqual(marker["id"], i.id)
        self.assertEqual(marker["key"], "brief_scope")
        self.assertEqual(marker["question"], "what exactly?")
        self.assertEqual(marker["type"], interrupts.TYPE_STRING)
        self.assertEqual(marker["status"], task_flow.INTERRUPT_OPEN)

    def test_the_waiting_state_survives_a_restart(self) -> None:
        interrupts.raise_interrupt(
            self.task.id, "brief_scope", "what exactly?",
            store=self.store, tasks=self.tasks)
        # Re-read the task store from disk: the pause must still be
        # there, or a restart would silently lose it.
        reread = TaskStore(self.root / "tasks.json")
        marker = task_flow.waiting_on(reread, self.task.id)
        self.assertIsNotNone(marker)
        self.assertEqual(marker["key"], "brief_scope")

    def test_the_same_key_does_not_stack(self) -> None:
        first = interrupts.raise_interrupt(
            self.task.id, "brief_scope", "what exactly?", store=self.store)
        second = interrupts.raise_interrupt(
            self.task.id, "brief_scope", "what exactly?", store=self.store)
        self.assertEqual(first.id, second.id)
        self.assertEqual(len(self.store.open_for(self.task.id)), 1)

    def test_a_malformed_declaration_is_refused(self) -> None:
        with self.assertRaises(interrupts.InterruptError):
            interrupts.raise_interrupt(self.task.id, "", "no key", store=self.store)
        with self.assertRaises(interrupts.InterruptError):
            interrupts.raise_interrupt(self.task.id, "k", "", store=self.store)
        with self.assertRaises(interrupts.InterruptError):
            interrupts.raise_interrupt(self.task.id, "k", "q",
                                       type="colour", store=self.store)
        with self.assertRaises(interrupts.InterruptError):
            # A closed set without choices is not a closed set.
            interrupts.raise_interrupt(self.task.id, "k", "q",
                                       type=interrupts.TYPE_CHOICE,
                                       store=self.store)


class TestAnswer(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.store = interrupts.InterruptStore(self.root / "interrupts.json")
        self.tasks = TaskStore(self.root / "tasks.json")
        self.task = Task.new("a job", spec={"text": "write it"},
                             created_by="test")
        self.tasks.save(self.task)
        self.bus = _Bus()
        self.interrupt = interrupts.raise_interrupt(
            self.task.id, "qc_fix_direction", "which fix?",
            type=interrupts.TYPE_CHOICE, choices=["accept", "revise"],
            point="qc_rejected", by="QC", store=self.store, tasks=self.tasks)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_a_typed_answer_resumes_the_job(self) -> None:
        answered = interrupts.answer_interrupt(
            self.store, self.interrupt.id, "revise", by="operator",
            tasks=self.tasks)
        self.assertEqual(answered.status, interrupts.STATUS_ANSWERED)
        self.assertEqual(answered.answer, "revise")
        self.assertEqual(answered.answered_by, "operator")
        self.assertIsNotNone(answered.answered_at)
        # The job stopped waiting.
        self.assertIsNone(task_flow.waiting_on(self.tasks, self.task.id))
        # And the answer is on the task, so the operator can find it
        # after the fact.
        marker = self.tasks.get(self.task.id).spec["interrupt"]
        self.assertEqual(marker["status"], task_flow.INTERRUPT_ANSWERED)
        self.assertEqual(marker["answer"], "revise")
        # The answer reaches the agent that asked.
        _run(interrupts.publish_answer(self.bus, answered, company_id="c1"))
        self.assertEqual(len(self.bus.published), 1)
        msg = self.bus.published[0]
        self.assertEqual(msg.to_role, "CEO")
        self.assertEqual(msg.task_id, self.task.id)
        self.assertEqual(msg.body["answer"], "revise")
        self.assertEqual(msg.body["interrupt_id"], self.interrupt.id)

    def test_a_wrong_typed_answer_is_refused(self) -> None:
        with self.assertRaises(interrupts.InterruptTypeMismatch):
            interrupts.answer_interrupt(self.store, self.interrupt.id, 42)
        # The interrupt is still OPEN, and nothing was written.
        again = interrupts.InterruptStore(self.root / "interrupts.json")
        found = again.get(self.interrupt.id)
        self.assertTrue(found.is_open)
        self.assertIsNone(found.answer)
        # And the job is still waiting for it.
        self.assertIsNotNone(task_flow.waiting_on(self.tasks, self.task.id))

    def test_answering_twice_is_refused(self) -> None:
        interrupts.answer_interrupt(self.store, self.interrupt.id, "accept")
        with self.assertRaises(interrupts.InterruptAlreadyAnswered):
            interrupts.answer_interrupt(self.store, self.interrupt.id, "revise")
        # The first answer stands.
        again = interrupts.InterruptStore(self.root / "interrupts.json")
        self.assertEqual(again.get(self.interrupt.id).answer, "accept")

    def test_an_unknown_interrupt_is_refused(self) -> None:
        with self.assertRaises(interrupts.InterruptError):
            interrupts.answer_interrupt(self.store, "nope", "accept")

    def test_nothing_is_coerced(self) -> None:
        number = interrupts.raise_interrupt(
            self.task.id, "how_many", "how many?", type=interrupts.TYPE_NUMBER,
            store=self.store)
        with self.assertRaises(interrupts.InterruptTypeMismatch):
            interrupts.answer_interrupt(self.store, number.id, "42")
        # A real number is accepted.
        interrupts.answer_interrupt(self.store, number.id, 42)
        self.assertEqual(
            interrupts.InterruptStore(self.root / "interrupts.json")
            .get(number.id).answer, 42.0)

    def test_a_boolean_is_not_a_number(self) -> None:
        number = interrupts.raise_interrupt(
            self.task.id, "how_many", "how many?", type=interrupts.TYPE_NUMBER,
            store=self.store)
        with self.assertRaises(interrupts.InterruptTypeMismatch):
            interrupts.answer_interrupt(self.store, number.id, True)

    def test_a_number_is_not_a_string(self) -> None:
        text = interrupts.raise_interrupt(
            self.task.id, "why", "why?", type=interrupts.TYPE_STRING,
            store=self.store)
        with self.assertRaises(interrupts.InterruptTypeMismatch):
            interrupts.answer_interrupt(self.store, text.id, 7)

    def test_a_closed_set_only_takes_one_of_its_choices(self) -> None:
        with self.assertRaises(interrupts.InterruptTypeMismatch):
            interrupts.answer_interrupt(self.store, self.interrupt.id, "ship it")
        self.assertTrue(
            interrupts.InterruptStore(self.root / "interrupts.json")
            .get(self.interrupt.id).is_open)

    def test_the_answer_of_another_job_is_not_reachable(self) -> None:
        other = Task.new("another job", spec={}, created_by="test")
        self.tasks.save(other)
        other_interrupt = interrupts.raise_interrupt(
            other.id, "brief_scope", "what exactly?", store=self.store)
        self.assertNotEqual(other_interrupt.id, self.interrupt.id)
        # The store separates them by job.
        ids = [i.id for i in self.store.open_for(other.id)]
        self.assertEqual(ids, [other_interrupt.id])


class TestStoreLocation(unittest.TestCase):
    def test_the_store_sits_next_to_the_task_store(self) -> None:
        # The data root is read at call time, so it is set here and put
        # back the way it was -- a test that leaves the environment
        # pointing somewhere else breaks the tests that run after it.
        old = os.environ.get("AGENT_CORP_DATA")
        with tempfile.TemporaryDirectory() as tmp:
            os.environ["AGENT_CORP_DATA"] = tmp
            try:
                store = interrupts.store_for("company-1")
            finally:
                if old is None:
                    os.environ.pop("AGENT_CORP_DATA", None)
                else:
                    os.environ["AGENT_CORP_DATA"] = old
            self.assertEqual(store.path.name, "interrupts.json")
            self.assertEqual(store.path.parent.name, "company-1")


if __name__ == "__main__":
    unittest.main()
