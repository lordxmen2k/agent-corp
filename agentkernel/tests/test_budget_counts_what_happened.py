"""The re-ask budget must count the re-asks that HAPPENED (v2.2.84).

Live symptom: the Verdem Coffee job (``83f44f0f``).

```
00:32:40  stall watchdog: task 83f44f0f has been in in_progress for 4765s
           with nobody acting -- re-asking COO
00:39:37  stall watchdog: giving up on task 83f44f0f -- no progress: COO
           never produced the file after 4 re-asks (limit 3)
```

The job was given up after FOUR re-asks -- and at most ONE of them had
actually reached anybody.

The watchdog charged the job for the re-ask BEFORE it made it. So the
phantom re-asks -- the ones the recovery silently dropped (v2.2.82) --
spent the whole budget, and the first REAL re-ask found the job already
over its cap and gave up on it.

A counter charged for something that did not happen is not a budget. It
is a countdown to the wrong thing.

The same defect had a second live face. The v2.2.66 rule (the watchdog
must not work against the locked plan) means the recovery can find
NOTHING to re-dispatch: a running piece the plan does not name is
dropped on purpose. With the old accounting, that dropped re-ask was
charged to the job as well -- so a job whose only orphan piece was
correctly ignored would be FAILED by the watchdog for "no progress",
after the watchdog had done nothing at all.

These tests fail on the old code.
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel.bus import MessageBus  # noqa: E402
from agentkernel.task import (Subtask, SubtaskState, Task,  # noqa: E402
                              TaskState)
from agentkernel.task_store import TaskStore  # noqa: E402


class _WatchdogHarness(unittest.TestCase):
    """A company directory the stall watchdog can actually read."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.cid = "c1"
        self._old_env = {k: os.environ.get(k) for k in
                         ("AGENT_CORP_DATA", "AGENT_STALL_TICK",
                          "AGENT_STALL_REASK_SECONDS")}
        os.environ["AGENT_CORP_DATA"] = str(self.root)
        os.environ["AGENT_STALL_TICK"] = "0.05"
        os.environ["AGENT_STALL_REASK_SECONDS"] = "0"

        company = self.root / "companies" / self.cid
        company.mkdir(parents=True, exist_ok=True)
        self.store = TaskStore(company / "tasks.json")
        self.bus = MessageBus(company / "messages.jsonl")
        self.addCleanup(self.bus.close)
        self.bus._company_id = self.cid
        self.bus.set_task_store(self.store)
        self.bus._task_lookup_fn = self.store.get

        self.task = Task.new("job-1", spec={}, created_by="test")
        # The job is IN PROGRESS and has been in this phase for a long
        # time: that is the only phase where the "nobody is working on
        # it" rules apply.
        self.task.state = TaskState.IN_PROGRESS
        self.task.updated_at = time.time() - 5000
        self.task.history.append({"at": time.time() - 5000,
                                  "from": "submitted", "to": "in_progress",
                                  "by": "kernel", "note": "planned"})
        self.store.save(self.task)

    def tearDown(self) -> None:
        for k, v in self._old_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def _piece(self, role: str, state: SubtaskState,
               created_at: float) -> Subtask:
        s = Subtask.new(self.task.id, role, f"the {role} piece", {},
                        final=True)
        s.state = state
        s.created_at = created_at
        s.updated_at = created_at
        return s

    async def _run_watchdog(self, seconds: float = 0.6) -> None:
        runner = asyncio.ensure_future(self.bus._stall_watchdog())
        await asyncio.sleep(seconds)
        runner.cancel()
        try:
            await runner
        except (asyncio.CancelledError, Exception):  # noqa: BLE001
            pass


class TestTheBudgetCountsWhatHappened(_WatchdogHarness):
    """A recovery that published nothing must not be charged."""

    def test_a_dropped_re_ask_is_not_charged(self) -> None:
        """THE DEFECT: the budget was charged before the re-ask.

        The v2.2.66 rule drops a running piece the locked plan does not
        name -- on purpose, so the watchdog does not steal the worker
        pool. That dropped re-ask re-asked NOBODY, and the job was
        charged for it anyway.
        """
        from agentkernel.stall import stalled_tasks

        now = time.time()
        planned = self._piece("Programmer", SubtaskState.SUPERSEDED, now - 900)
        orphan = self._piece("Programmer", SubtaskState.RUNNING, now - 600)
        self.store._subtasks[planned.id] = planned
        self.store._subtasks[orphan.id] = orphan
        self.store._save_subtasks()
        self.bus._existing_plans[self.task.id] = [
            {"subtask_id": planned.id, "title": "the page",
             "assigned_to": "Programmer", "final": True}]

        # The stall rule MUST fire, or this test would pass for the
        # wrong reason. The watchdog reads the tables from disk, so the
        # test reads them the same way.
        company = self.root / "companies" / self.cid
        tasks_on_disk = json.loads(
            (company / "tasks.json").read_text(encoding="utf-8")).get("tasks", [])
        subs_on_disk = json.loads(
            (company / "subtasks.json").read_text(encoding="utf-8")).get("subtasks", [])
        items = stalled_tasks(tasks_on_disk, subs_on_disk,
                              now=time.time(), stall_seconds=420.0)
        self.assertTrue(
            [i for i in items if i.get("redispatch_subtask")],
            "the stall rule did not fire, so the test would prove nothing")

        asyncio.run(self._run_watchdog())

        self.assertEqual(
            0, self.bus._stall_reask_count.get(self.task.id, 0),
            "the job was charged for a re-ask that re-asked nobody: the "
            "plan filter dropped the piece on purpose, so the watchdog "
            "must not spend the job's budget on it")

    def test_a_real_re_ask_is_charged(self) -> None:
        """THE OLD CASE MUST KEEP WORKING: a real re-ask counts."""
        from agentkernel.budgets import max_stall_reasks

        now = time.time()
        planned = self._piece("Programmer", SubtaskState.RUNNING, now - 600)
        self.store._subtasks[planned.id] = planned
        self.store._save_subtasks()
        self.bus._existing_plans[self.task.id] = [
            {"subtask_id": planned.id, "title": "the page",
             "assigned_to": "Programmer", "final": True}]

        asyncio.run(self._run_watchdog())

        charged = self.bus._stall_reask_count.get(self.task.id, 0)
        self.assertGreaterEqual(
            charged, 1,
            "a real re-ask was not charged: the cap only works if the "
            "re-asks that happen are counted")
        self.assertLessEqual(
            charged, max_stall_reasks(),
            "the re-ask budget was not capped: a job that cannot finish "
            "must not be re-asked for ever")

    def test_the_recovery_says_whether_it_published(self) -> None:
        """The contract the watchdog charges against."""
        loop = asyncio.new_event_loop()
        try:
            # A task the bus cannot find: nothing can be published.
            published = loop.run_until_complete(
                self.bus._publish_stall_recovery(
                    "no-such-task", "COO", "revision needed", redispatch=True))
            self.assertIs(
                published, False,
                "the recovery must say it published nothing -- the old "
                "code returned None, which is not a contract the watchdog "
                "can charge against")
        finally:
            loop.close()


if __name__ == "__main__":
    unittest.main()
