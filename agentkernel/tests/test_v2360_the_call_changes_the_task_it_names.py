"""v2.2.360. THE CALL CHANGES THE TASK IT NAMES.

The live failure this file exists for: Northwind Labs' CEO asked to park
one job and the kernel parked ANOTHER one.

    CEO update_task task_id mismatch: model said 5ba89a57, CEO is working
    on 5804c65b; using the current task.

`5ba89a57` was the RETIRED Tico logo job. `5804c65b` was the LIVE
dashboard job the CEO was woken for. The call named one job and changed
the other -- and the live job's record then carried three notes about the
other job's QC defects, a record that contradicts itself, before it went
on to fail with no progress.

v2.2.6 put that correction there for a reason: the CEO's SHIP step must
mark the job the CEO was woken for, not a stale id picked out of its
history, because delivering the wrong job is worse than delivering none.
But the correction was applied to EVERY status, and a park is not a ship.

THE RULES THESE TESTS PIN DOWN

* a SHIP naming another task keeps the v2.2.6 correction -- it is the
  one outcome where "the job I was woken for" IS what the call means;
* every OTHER outcome lands on the task the call NAMED;
* a call that names a task that does not exist is REFUSED, with the way
  out, and the current job is not touched;
* naming the current task, and naming a SUBTASK, are unchanged.

These tests fail on the OLD tree on ASSERTIONS. Nothing here imports a
module that the old tree does not have at import time.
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
from agentkernel.task import Task, TaskState  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402
from agentkernel.tools import ToolContext, _update_task  # noqa: E402

CID = "c-v2360"


class _Harness(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self._old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = self._tmp.name
        self.addCleanup(self._restore_env)
        root = Path(self._tmp.name) / "companies" / "companies" / CID
        (root / "workspace" / "jobs").mkdir(parents=True, exist_ok=True)
        self.store = TaskStore(root / "tasks.json")
        # the job the CEO is woken for
        self.live = Task.new("Dashboard", spec={"text": "build a dashboard"},
                              created_by="OWNER")
        # the other job: a real task, and one the CEO has seen before
        self.other = Task.new("Tico logo", spec={"text": "a logo"},
                              created_by="OWNER")
        self.store.save(self.live)
        self.store.save(self.other)
        self.bus = MessageBus(Path(self._tmp.name) / "messages.jsonl")

    def tearDown(self) -> None:
        try:
            self.bus.close()
        except Exception:  # noqa: BLE001
            pass
        self._tmp.cleanup()

    def _restore_env(self) -> None:
        if self._old is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old

    def _ctx(self) -> ToolContext:
        return ToolContext(role="CEO", company_id=CID, bus=self.bus,
                           tasks=self.store, state={}, meter=None,
                           current_task_id=self.live.id)

    def _call(self, task_id: str, status: str) -> dict:
        out = asyncio.run(_update_task.fn(
            {"task_id": task_id, "status": status, "note": "n"}, self._ctx()))
        return out if isinstance(out, dict) else {"raw": out}

    def _state(self, task_id: str) -> str:
        task = self.store.get(task_id)
        return str(getattr(task.state, "value", task.state))


class TestTheCallChangesTheTaskItNames(_Harness):
    """THE RULE."""

    # v2.2.390. The status these calls carry is "failed" -- an OUTCOME
    # the decider may set -- and not the parking state. Parking a job
    # for a person is refused now (the CEO may not hand the job away),
    # and a test about "the call changes the task it names" must use a
    # call the kernel ACCEPTS.

    def test_an_outcome_on_another_task_changes_that_task(self) -> None:
        """THE RULE. The call named the other job, so the other job changed."""
        out = self._call(self.other.id, "failed")
        self.assertNotIn("error", out, "the call was refused: %r" % (out,))
        self.assertEqual(
            self._state(self.other.id), "failed",
            "the task the call NAMED was not the one that changed")
        self.assertEqual(
            self._state(self.live.id), "submitted",
            "the LIVE job was changed by a call that named another job")

    def test_the_current_job_is_untouched_by_a_call_that_named_another(self) -> None:
        """THE LIVE PROOF. The record must not carry another job's state."""
        self._call(self.other.id, "failed")
        live = self.store.get(self.live.id)
        notes = " ".join(str(n.get("text") or "") for n in (live.notes or []))
        self.assertEqual(live.state, TaskState.SUBMITTED,
                         "the live job moved: %s" % (live.state,))
        self.assertNotIn("Tico", notes,
                         "the live job's record carries another job's note")

    def test_a_call_that_names_no_task_is_refused(self) -> None:
        """THE RULE. There is no job to change, so nothing is changed."""
        out = self._call("not-a-task", "failed")
        self.assertIn("error", out,
                      "a call naming a task that is not there was accepted: %r"
                      % (out,))
        self.assertEqual(
            self._state(self.live.id), "submitted",
            "the live job was changed by a call that named nothing")
        self.assertIn("refused", out, "the refusal does not name itself: %r"
                      % (out,))

    def test_the_refusal_names_the_way_out(self) -> None:
        """A refusal that names the way out ends the loop."""
        out = self._call("not-a-task", "failed")
        text = str(out.get("error") or "")
        self.assertIn(self.live.id[:8], text,
                      "the refusal does not name the job the CEO is on: %r"
                      % (text,))

    def test_a_ship_keeps_the_v226_correction(self) -> None:
        """THE OLD CASE STILL WORKS. A ship marks the job the CEO is on.

        The ship is the one outcome where "the job I was woken for" IS
        what the call means, so the v2.2.6 correction still applies and
        the ship lands on the CURRENT job -- not on the stale id.
        """
        out = self._call(self.other.id, "delivered")
        self.assertNotIn("error", out, "the ship was refused: %r" % (out,))
        self.assertEqual(
            self._state(self.live.id), "delivered",
            "the ship did not land on the job the CEO was woken for")
        self.assertEqual(
            self._state(self.other.id), "submitted",
            "the ship landed on the stale task the model named")

    def test_naming_the_current_task_is_unchanged(self) -> None:
        """THE OLD CASE STILL WORKS. The current job changes."""
        out = self._call(self.live.id, "failed")
        self.assertNotIn("error", out, "the call was refused: %r" % (out,))
        self.assertEqual(self._state(self.live.id), "failed")

    def test_the_counters_are_counted(self) -> None:
        """The behaviour is counted, so it survives a restart."""
        self._call(self.other.id, "failed")
        self._call("not-a-task", "failed")
        counters = self.bus.crutch_counters
        self.assertEqual(counters.get("ceo_task_id_named_another", 0), 1,
                         "the call that named another task was not counted")
        self.assertEqual(counters.get("unknown_task_refused", 0), 1,
                         "the refusal was not counted")
        self.assertEqual(counters.get("ceo_task_id_corrected", 0), 0,
                         "the correction fired on a call that was not a ship")


if __name__ == "__main__":
    unittest.main()
