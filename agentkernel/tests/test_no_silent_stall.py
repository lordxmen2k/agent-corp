"""A job must never hang because nobody was told (v2.2.80).

Two compounding defects stranded the Verdem Coffee job (83f44f0f):

1. THE ESCALATION NEVER FIRED.

   The kernel dispatches with ``from_role="harness"`` (lower case) and
   the run loop compared the originator against
   ``("CEO", "COO", "HARNESS", "OWNER")`` (upper case). So when a
   worker's turn gave up -- no progress, no messages -- the "could not
   make progress" response was SUPPRESSED. Nobody was told. The subtask
   stayed as it was and the job hung.

2. THE BACKSTOP REQUIRED A QC VERDICT.

   The stall watchdog's "nothing is running and a subtask was rejected,
   so the COO owes a revision" rule required
   ``last_verdict == "fail"``. Only the QC sets that. A subtask failed
   by the deterministic check, by the model-time budget, or by the COO
   itself left the job with nobody owing a revision.

   Live trace of the Verdem job:

     23:28:28  the Programmer's turn ends with no progress
     23:28:30  the COO fails the subtask
               "Subtask failed as STUCK: Programmer exhausted its 900s
                model budget over 4 attempts, rewriting index.html in a
                probe/rewrite loop and never reported."
               (no QC verdict anywhere in the subtask's history)
     ...       the job stays in in_progress for ever

The rule: **a failed subtask with nobody working on it means nobody is
doing the job.** And a role is a role, whatever case it is written in.

These tests fail on the old code.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel.stall import stalled_tasks  # noqa: E402


def _task(task_id: str = "t1", state: str = "in_progress",
          changed_at: float = 1000.0) -> dict:
    return {"id": task_id, "state": state, "title": "a job",
            "created_by": "OWNER", "updated_at": changed_at,
            "history": [{"at": changed_at, "from": "submitted",
                         "to": state, "by": "kernel", "note": "planned"}]}


def _sub(sid: str = "s1", state: str = "failed",
         verdict: str = "", assigned: str = "Programmer") -> dict:
    return {"id": sid, "parent_id": "t1", "state": state,
            "assigned_to": assigned, "final": True,
            "last_verdict": verdict, "deliverable_path": "",
            "title": "the page", "spec": {}}


class TestAFailedSubtaskOwesARevision(unittest.TestCase):
    """THE BACKSTOP: a failed subtask with nobody working on it."""

    def test_a_failed_subtask_without_a_verdict_still_owes_a_revision(self):
        """THE DEFECT: the rule required a QC verdict."""
        out = stalled_tasks([_task()], [_sub(verdict="")],
                            now=1000.0 + 4000.0, stall_seconds=420.0)
        self.assertTrue(
            out, "nobody owes a revision: the job hangs in in_progress "
                 "with a failed subtask and nobody working on it")
        self.assertEqual("COO", out[0]["role"])
        self.assertEqual("revision needed", out[0]["reason"])

    def test_a_failed_subtask_with_a_verdict_still_owes_a_revision(self):
        """The old case must keep working."""
        out = stalled_tasks([_task()], [_sub(verdict="fail")],
                            now=1000.0 + 4000.0, stall_seconds=420.0)
        self.assertTrue(out)
        self.assertEqual("COO", out[0]["role"])

    def test_a_running_subtask_is_not_a_stall(self):
        """A worker that is still working is not a stall.

        (A running subtask with no file IS a stall -- but that is the
        OTHER rule, the one that re-asks the worker, not the one that
        asks for a revision.)
        """
        out = stalled_tasks([_task()],
                            [_sub(state="running", verdict="")],
                            now=1000.0 + 4000.0, stall_seconds=420.0)
        self.assertEqual([], [o for o in out
                              if o.get("reason") == "revision needed"])

    def test_a_healthy_job_is_not_a_stall(self):
        out = stalled_tasks([_task(state="delivered")],
                            [_sub(state="passed", verdict="pass")],
                            now=1000.0 + 4000.0, stall_seconds=420.0)
        self.assertEqual([], out)


class TestTheEscalationIsNotSuppressedByCase(unittest.TestCase):
    """THE ESCALATION: a role is a role, whatever case it is written in.

    The test drives the REAL run loop: the agent gets a REQUEST, its
    turn makes no progress, and the loop must tell the originator. The
    originator is written in lower case ("harness") because that is how
    the kernel dispatches.
    """

    def _drive(self, from_role: str) -> list:
        import asyncio
        import tempfile

        from agentkernel.agent import Agent, AgentConfig, _ActResult
        from agentkernel.bus import MessageBus
        from agentkernel.message import Message, MessageKind
        from agentkernel.meter import Meter
        from agentkernel.task_store import TaskStore

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        store = TaskStore(root / "tasks.json")
        bus = MessageBus(root / "messages.jsonl")
        self.addCleanup(bus.close)
        inbox = bus.subscribe("Programmer")
        origin = bus.subscribe(from_role)
        class _NoModel:
            async def call(self, *a, **k):
                raise AssertionError("the model must not be called")

        cfg = AgentConfig(role="Programmer", company_id="c1",
                          system_prompt="p", inbox=inbox,
                          preferred_model="mock")
        agent = Agent(config=cfg, bus=bus, tasks=store,
                      meter=Meter(root / "meter.json"),
                      model_client=_NoModel())

        async def _stuck(ev):
            return _ActResult(new_messages=[], task_complete=False,
                              made_progress=False)
        agent.think_and_act = _stuck

        async def scenario():
            await bus.publish(Message.new(
                from_role=from_role, to_role="Programmer",
                kind=MessageKind.REQUEST, body={"text": "go"},
                task_id="t1"))
            runner = asyncio.ensure_future(agent.run())
            await asyncio.sleep(0.3)
            agent.stop()
            try:
                await asyncio.wait_for(runner, timeout=3)
            except Exception:  # noqa: BLE001
                runner.cancel()
            got = []
            while True:
                try:
                    got.append(origin.get_nowait())
                except Exception:  # noqa: BLE001
                    break
            return got

        return asyncio.run(scenario())

    def test_the_originator_case_does_not_suppress_the_escalation(self):
        """THE DEFECT: 'harness' did not match 'HARNESS'."""
        for from_role in ("harness", "HARNESS", "CEO", "COO", "OWNER"):
            with self.subTest(from_role=from_role):
                got = self._drive(from_role)
                stuck = [m for m in got
                         if isinstance(m.body, dict) and m.body.get("stuck")]
                self.assertTrue(
                    stuck,
                    "the escalation was suppressed for from_role=%r: the "
                    "worker gave up and nobody was told" % from_role)


if __name__ == "__main__":
    unittest.main()
