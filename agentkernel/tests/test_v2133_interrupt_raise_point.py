"""THE REVISION CAP RAISES A QUESTION A HUMAN CAN ANSWER.

v2.2.133.

The revision cap is the point where the kernel gives up on a piece that
will not converge: the QC has rejected it three times and the piece is
not getting better. Up to now the kernel did one thing there -- it
PINGED the owner with free text.

A ping is a notification, not a question. It cannot be answered, it
cannot be validated, and it cannot be resumed from. So the job sat
there with a message nobody could act on.

Now the kernel raises a **typed interrupt** at that point: a choice
between the four things a human can actually decide when a piece will
not converge -- retry with the QC's notes, ship it as it is, cut the
scope, or cancel the job. The job's own marker says it is waiting, and
the answer goes back into the job through one channel.

These tests fail on the old code: the old code raised nothing at all,
and the job had no marker.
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

from agentkernel import task_flow  # noqa: E402
from agentkernel.bus import MessageBus  # noqa: E402
from agentkernel.task import Subtask, SubtaskState, Task, TaskState  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402
from agentkernel.tools import ToolContext, _record_qc_verdict  # noqa: E402

# The interrupts module is NEW. It is imported defensively so this file
# LOADS on the old code and FAILS on its assertions -- a collection
# error proves nothing about the defect.
try:
    from agentkernel.interrupts import (  # noqa: E402
        TYPE_CHOICE, answer_interrupt, open_interrupts, store_for,
    )
    _HAVE_INTERRUPTS = True
except Exception:  # pragma: no cover - the old code
    TYPE_CHOICE = "choice"
    answer_interrupt = open_interrupts = store_for = None
    _HAVE_INTERRUPTS = False

if not hasattr(task_flow, "answered_on"):
    def answered_on(tasks, task_id):  # type: ignore[misc]
        return None
    task_flow.answered_on = answered_on  # type: ignore[attr-defined]


class _StubState:
    def __init__(self) -> None:
        self.calls: list = []


class _StubMeter:
    def record(self, *a, **k):
        pass

    def is_over_budget(self):
        return False

    def summary(self):
        return {}


class TestTheRevisionCapRaisesAQuestion(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self._old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = self.tmp.name
        self.company = "c-int"
        self.bus = MessageBus(Path(self.tmp.name) / "messages.jsonl")
        self.store = TaskStore(Path(self.tmp.name) / "tasks.json")
        self.task = Task.new("the brief", {"deliverable_filename": "out.md"},
                             "OWNER")
        self.task.state = TaskState.IN_PROGRESS
        self.store.save(self.task)
        self.sub = Subtask.new(self.task.id, "Writer", "the piece",
                                {"output_path": f"jobs/{self.task.id}/out.md"},
                                final=True)
        self.sub.state = SubtaskState.IN_QC
        self.store.save_subtask(self.sub)
        ws = Path(self.tmp.name) / "companies" / self.company / "workspace"
        (ws / "jobs" / self.task.id).mkdir(parents=True, exist_ok=True)
        (ws / "jobs" / self.task.id / "out.md").write_text(
            "# Out\n" + "x " * 90, encoding="utf-8")
        self.ctx = ToolContext(
            role="QC", company_id=self.company, bus=self.bus,
            tasks=self.store, state=_StubState(), meter=_StubMeter(),
            current_task_id=self.task.id,
        )

    def tearDown(self) -> None:
        if self._old is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old
        self.tmp.cleanup()

    def _fail(self, notes: str = "the section is missing"):
        # A verdict is tied to the CONTENT it judged, so a second
        # rejection of the same bytes is refused. In the real loop the
        # worker rewrites the file and the QC rejects the NEW version --
        # so the test rewrites it too.
        ws = Path(self.tmp.name) / "companies" / self.company / "workspace"
        path = ws / "jobs" / self.task.id / "out.md"
        path.write_text(f"# Out\n{notes}\n" + "x " * 90, encoding="utf-8")
        return asyncio.run(_record_qc_verdict(
            self.sub, "fail", notes,
            f"jobs/{self.task.id}/out.md", self.ctx))

    def _store(self):
        return store_for(self.company)

    def _require_interrupts(self) -> None:
        self.assertTrue(
            _HAVE_INTERRUPTS,
            "the kernel has NO typed interrupts at all: there is no way "
            "to ask a human a question that can be answered")

    # ---- the fix -------------------------------------------------------

    def test_the_cap_raises_a_typed_question(self) -> None:
        """THE FIX. A decision point raises a TYPED question.

        On the old code the kernel pinged the owner with free text and
        raised nothing. The human had no way to answer, and the job had
        no way to be resumed.
        """
        self._require_interrupts()
        self._fail("first")
        self._fail("second")
        self._fail("third")

        opened = open_interrupts(self._store(), self.task.id)
        self.assertTrue(
            opened,
            "the revision cap raised NO question: the job pinged the owner "
            "with free text and nothing could be answered or resumed")
        i = opened[0]
        self.assertEqual(i.key, "qc_fix_direction",
                         "the question is not the one the kernel declares")
        self.assertEqual(i.type, TYPE_CHOICE,
                         "the question is not typed: a decision with "
                         "options has to say what the options are")
        self.assertTrue(i.choices,
                        "a choice question with no choices cannot be "
                        "answered")
        self.assertIn(i.question, " ".join(i.choices) + " " + i.question)
        self.assertIn("out.md", str(i.context.get("qc_notes") or "")
                      + str(i.context.get("deliverable_path") or "")
                      + i.question + " " + " ".join(i.choices),
                      "the question does not carry what the QC said")

    def test_the_job_says_it_is_waiting(self) -> None:
        """THE FIX. The job's own marker says it is waiting.

        "Is this job waiting on a human, and on what?" has ONE answer,
        and it survives a restart.
        """
        self._require_interrupts()
        self._fail("first")
        self._fail("second")
        self._fail("third")

        marker = task_flow.waiting_on(self.store, self.task.id)
        self.assertIsNotNone(
            marker,
            "the job does not say it is waiting: the operator cannot find "
            "the job that needs a decision")
        self.assertEqual(marker.get("status"), task_flow.INTERRUPT_OPEN)
        self.assertEqual(marker.get("key"), "qc_fix_direction")

    def test_the_answer_comes_back_as_an_answer(self) -> None:
        """THE FIX. The answer is typed, validated and recorded.

        The answer must be one of the declared choices: a human who
        answers "ship it" when the question offered "ship_it_as_it_is"
        has not answered the question.
        """
        self._require_interrupts()
        self._fail("first")
        self._fail("second")
        self._fail("third")

        opened = open_interrupts(self._store(), self.task.id)
        self.assertTrue(opened)
        i = opened[0]

        bad, _value, why = _validate(i, "not one of the choices")
        self.assertFalse(bad, "an answer that is not one of the choices "
                              "was accepted: " + why)

        good, value, _why = _validate(i, i.choices[0])
        self.assertTrue(good, "one of the declared choices was refused")
        ok = answer_interrupt(self._store(), i.id, value,
                              by="operator", tasks=self.store)
        self.assertTrue(ok, "the answer was not accepted")

        # The job is no longer WAITING -- that is what waiting_on means.
        self.assertIsNone(
            task_flow.waiting_on(self.store, self.task.id),
            "the job still says it is waiting after the answer")
        # ...but the answer is still ON the job, because the operator has
        # to be able to find out what the human decided long afterwards.
        marker = task_flow.answered_on(self.store, self.task.id)
        self.assertIsNotNone(
            marker,
            "the answer is not on the job: the operator cannot find out "
            "what the human decided")
        self.assertEqual(marker.get("answer"), value)
        self.assertEqual(marker.get("key"), "qc_fix_direction")

    def test_the_answer_reaches_the_agent_that_wakes_on_the_job(self) -> None:
        """THE FIX. The agent that wakes on the job is TOLD the answer.

        The control plane wakes the CEO with the answer; the agent's own
        context has to carry it too, or the model asks the question
        again -- and a question that is asked again is a question
        nobody answered.
        """
        self._require_interrupts()
        self._fail("first")
        self._fail("second")
        self._fail("third")
        opened = open_interrupts(self._store(), self.task.id)
        self.assertTrue(opened)
        i = opened[0]
        answer_interrupt(self._store(), i.id, i.choices[0],
                         by="operator", tasks=self.store)

        blob = json.dumps(_agent_context(self.store, self.task.id))
        self.assertIn("ANSWER", blob,
                      "the agent's context does not carry the answer: the "
                      "model would ask the question again")
        self.assertIn(i.choices[0], blob,
                      "the agent's context does not carry the answer's "
                      "VALUE")

    def test_a_verdict_below_the_cap_raises_nothing(self) -> None:
        """The guard. The question is for the DECISION point.

        A piece that is converging does not need a human, and a kernel
        that asks for a decision on every rejection is a kernel nobody
        answers.
        """
        self._require_interrupts()
        self._fail("first")
        self._fail("second")
        self.assertFalse(
            open_interrupts(self._store(), self.task.id),
            "a question was raised while the piece was still converging")


def _validate(interrupt, value):
    from agentkernel.interrupts import validate_answer
    return validate_answer(interrupt, value)


def _agent_context(store, task_id):
    """The context an agent builds for a job -- the one that must carry
    the answer."""
    import asyncio
    from agentkernel.agent import Agent, AgentConfig
    from agentkernel.bus import MessageBus
    from agentkernel.message import Message, MessageKind

    bus = MessageBus(Path(os.environ["AGENT_CORP_DATA"]) / "ctx-probe.jsonl")
    bus._company_id = "c-int"
    bus.set_task_store(store)
    bus.set_task_lookup(store.get)

    class _M:
        def record(self, *a, **k):
            pass

        def is_over_budget(self):
            return False

        def summary(self):
            return {}

    cfg = AgentConfig(role="CEO", company_id="c-int", system_prompt="",
                      inbox=asyncio.Queue(), preferred_model="m")
    ag = Agent(config=cfg, bus=bus, tasks=store, meter=_M(),
               model_client=None)
    ag.current_task_id = task_id
    event = Message.new(from_role="OWNER", to_role="CEO",
                        kind=MessageKind.REQUEST,
                        body={"text": "carry on", "task_id": task_id},
                        task_id=task_id, company_id="c-int")
    return ag._build_context(event)


if __name__ == "__main__":
    unittest.main()
