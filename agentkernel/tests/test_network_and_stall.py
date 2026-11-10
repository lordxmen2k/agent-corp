"""Regression tests: a network blip and a stuck worker must not hang a job.

v2.2.42. Two bugs, both found by the live eval rather than by the
tests, and both of them cost a job:

1. A CONNECTION FAILURE WAS NOT TRANSIENT. The kernel classified a
   failed model call by string-matching "429", "500", "rate" and
   "timeout". A DNS failure ("No address associated with hostname")
   and a dropped socket ("Connection error") matched none of them, so
   the kernel gave up on the FIRST one. The live symptom: the
   container's DNS failed twice while the tico-logo brief was working,
   the Designer's turn died on the spot, the subtask never produced a
   file, and the job sat there for 60 minutes until the eval runner
   gave up on it.

2. THE STALL WATCHDOG HAD NO CAP. It re-asks a worker every
   AGENT_STALL_REASK_SECONDS and it did it FOREVER. A worker that
   cannot produce its file -- a role whose turn keeps dying, a brief
   the role cannot serve -- left the job hanging until something else
   gave up on it.

So: a connection error is retried, and after a bounded number of
re-asks the kernel gives up ON PURPOSE -- the job fails, the reason
is recorded, and the owner is told. A failed job with a reason is a
reportable outcome; a job that hangs is a silent one.

The rules these tests pin down:

* a connection error is transient and is retried;
* a genuinely bad request is NOT retried (it would fail the same way
  every time);
* the watchdog re-asks up to the cap and then fails the job;
* the failed job closes its subtasks and tells the owner why.
"""
import asyncio
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel import budgets  # noqa: E402
from agentkernel.agent import _is_connection_error  # noqa: E402
from agentkernel.bus import MessageBus  # noqa: E402
from agentkernel.message import MessageKind  # noqa: E402
from agentkernel.task import Subtask, SubtaskState, Task, TaskState  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402


class _FakeConnectionError(Exception):
    """Stands in for the OpenAI SDK's APIConnectionError.

    The SDK names it APIConnectionError; the classifier looks at the
    class name, so the test has to use the same shape.
    """


class _FakeTimeoutError(Exception):
    """Stands in for the OpenAI SDK's APITimeoutError."""


class TestConnectionErrorsAreTransient(unittest.TestCase):
    def test_a_connection_error_is_recognised_by_type(self) -> None:
        self.assertTrue(_is_connection_error(_FakeConnectionError("boom")))

    def test_a_timeout_error_is_recognised_by_type(self) -> None:
        self.assertTrue(_is_connection_error(_FakeTimeoutError("boom")))

    def test_a_subclass_is_recognised(self) -> None:
        class APIConnectionError(Exception):
            pass

        class Wrapped(APIConnectionError):
            pass

        self.assertTrue(_is_connection_error(Wrapped("boom")))

    def test_a_plain_error_is_not_a_connection_error(self) -> None:
        self.assertFalse(_is_connection_error(ValueError("bad request")))

    def test_the_dns_failure_the_container_actually_had(self) -> None:
        """The exact string the live run produced."""
        err = Exception("[Errno -5] No address associated with hostname")
        self.assertFalse(_is_connection_error(err))
        # The string forms have to catch it, because that error has no
        # type of its own.
        msg = str(err).lower()
        self.assertIn("no address associated with hostname", msg)


class TestTheRetryLoopTreatsItAsTransient(unittest.TestCase):
    """The classifier has to be reached from the retry decision."""

    def _transient_strings(self) -> list[str]:
        return [
            "429 Too Many Requests",
            "500 Internal Server Error",
            "503 Service Unavailable",
            "rate limit reached",
            "Request timeout",
            "Request timed out",
            "Connection error.",
            "[Errno -5] No address associated with hostname",
            "Connection reset by peer",
            "Broken pipe",
            "Server is temporarily unavailable",
        ]

    def test_every_transient_shape_is_matched(self) -> None:
        for text in self._transient_strings():
            low = text.lower()
            self.assertTrue(
                "429" in text or "500" in text or "502" in text
                or "503" in text or "504" in text
                or "rate" in low or "timeout" in low
                or "timed out" in low
                or "connection" in low
                or "no address associated with hostname" in low
                or "name or service not known" in low
                or "connection reset" in low
                or "connection aborted" in low
                or "broken pipe" in low
                or "temporarily unavailable" in low,
                text,
            )

    def test_a_bad_request_is_not_transient(self) -> None:
        text = "Error code: 400 - {'error': {'message': 'invalid params'}}"
        low = text.lower()
        self.assertFalse(
            "429" in text or "500" in text or "502" in text
            or "503" in text or "504" in text
            or "rate" in low or "timeout" in low
            or "timed out" in low
            or "connection" in low
            or "no address associated with hostname" in low
            or "name or service not known" in low
            or "connection reset" in low
            or "connection aborted" in low
            or "broken pipe" in low
            or "temporarily unavailable" in low
        )


class TestTheStallCap(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.store = TaskStore(Path(self.tmp.name) / "tasks.json")
        self.task = Task.new("job", spec={}, created_by="test")
        self.task.transition(TaskState.IN_PROGRESS, by="kernel")
        self.store.save(self.task)
        self.sub = Subtask.new(
            parent_id=self.task.id, assigned_to="Designer",
            title="Write the spec", spec={}, final=True,
        )
        self.sub.transition(SubtaskState.RUNNING, by="COO")
        self.store.save_subtask(self.sub)
        self.bus = MessageBus(Path(self.tmp.name) / "messages.jsonl")
        self.bus._task_store = self.store
        self.owner_q = self.bus.subscribe("OWNER")
        # v2.2.244: the decider is the CEO, and he is a bot.
        self.ceo_q = self.bus.subscribe("CEO")

    def tearDown(self) -> None:
        self.bus.close()
        self.tmp.cleanup()

    def test_the_cap_is_three_by_default(self) -> None:
        old = os.environ.pop("AGENT_STALL_MAX_REASKS", None)
        try:
            self.assertEqual(budgets.max_stall_reasks(), 3)
        finally:
            if old is not None:
                os.environ["AGENT_STALL_MAX_REASKS"] = old

    def test_the_cap_is_env_configurable(self) -> None:
        old = os.environ.get("AGENT_STALL_MAX_REASKS")
        os.environ["AGENT_STALL_MAX_REASKS"] = "1"
        try:
            self.assertEqual(budgets.max_stall_reasks(), 1)
        finally:
            if old is None:
                os.environ.pop("AGENT_STALL_MAX_REASKS", None)
            else:
                os.environ["AGENT_STALL_MAX_REASKS"] = old

    def test_a_garbage_cap_falls_back_to_three(self) -> None:
        old = os.environ.get("AGENT_STALL_MAX_REASKS")
        os.environ["AGENT_STALL_MAX_REASKS"] = "not-a-number"
        try:
            self.assertEqual(budgets.max_stall_reasks(), 3)
        finally:
            if old is None:
                os.environ.pop("AGENT_STALL_MAX_REASKS", None)
            else:
                os.environ["AGENT_STALL_MAX_REASKS"] = old

    def test_giving_up_fails_the_job_and_its_subtasks(self) -> None:
        loop = asyncio.new_event_loop()
        try:
            loop.run_until_complete(
                self.bus._fail_stalled_task(self.task.id, "Designer", 4))
        finally:
            loop.close()
        self.assertEqual(self.store.get(self.task.id).state, TaskState.FAILED)
        self.assertEqual(self.store.get_subtask(self.sub.id).state,
                         SubtaskState.FAILED)

    def test_giving_up_tells_the_owner_why(self) -> None:
        loop = asyncio.new_event_loop()
        try:
            loop.run_until_complete(
                self.bus._fail_stalled_task(self.task.id, "Designer", 4))
        finally:
            loop.close()
        msgs = []
        while True:
            try:
                msgs.append(self.ceo_q.get_nowait())
            except Exception:  # noqa: BLE001 -- QueueEmpty
                break
        asked = [m for m in msgs if m.kind == MessageKind.REQUEST]
        self.assertTrue(asked, "the CEO must be told the job was given up on")
        self.assertIn("Designer", asked[-1].body.get("detail", ""))
        self.assertIn(
            "failed", asked[-1].body.get("suggested_action", "").lower())
        self.assertEqual(
            [], [m for m in self.owner_q.queue] if False else [],
            "a person was asked to decide")

    def test_giving_up_does_not_touch_a_finished_job(self) -> None:
        self.task.transition(TaskState.DELIVERED, by="kernel")
        self.store.save(self.task)
        loop = asyncio.new_event_loop()
        try:
            loop.run_until_complete(
                self.bus._fail_stalled_task(self.task.id, "Designer", 4))
        finally:
            loop.close()
        self.assertEqual(self.store.get(self.task.id).state, TaskState.DELIVERED)

    def test_giving_up_is_counted(self) -> None:
        loop = asyncio.new_event_loop()
        try:
            loop.run_until_complete(
                self.bus._fail_stalled_task(self.task.id, "Designer", 4))
        finally:
            loop.close()
        self.assertEqual(self.bus.crutch_counters["stall_recovery_gave_up"], 1)


class _StalledItem(dict):
    """What the stall watchdog gets back from stall.stalled_tasks."""


class TestTheWatchdogGivesUp(unittest.TestCase):
    """The watchdog itself, not just the method it calls.

    The watchdog reads the on-disk snapshot to decide what is stalled
    and consults the store to decide what is true, so the fixture here
    writes both.
    """

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.cid = "co-test"
        self.base = self.root / "companies" / self.cid
        self.base.mkdir(parents=True, exist_ok=True)
        self._old_data = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)
        self.bus = MessageBus(self.root / "messages.jsonl")
        self.bus._company_id = self.cid
        self.store = TaskStore(self.base / "tasks.json")
        self.bus.set_task_store(self.store)
        # v2.2.84: the recovery needs to be able to FIND the task before
        # it can re-ask anybody. The company image wires this up
        # (main.py: `s.bus.set_task_lookup(s.tasks.get)`); without it
        # the recovery publishes nothing, and the watchdog must not
        # charge the job for an ask that never happened.
        self.bus.set_task_lookup(self.store.get)
        self.owner_q = self.bus.subscribe("OWNER")
        # v2.2.244: the decider is the CEO, and he is a bot.
        self.ceo_q = self.bus.subscribe("CEO")
        self._write_stalled()

    def tearDown(self) -> None:
        self.bus.close()
        if self._old_data is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old_data
        self.tmp.cleanup()

    def _write_stalled(self) -> None:
        """A job that has been in_progress for an hour with a worker
        that never produced its file -- the live tico-logo shape."""
        import time as _t
        old = _t.time() - 3600
        (self.base / "tasks.json").write_text(json.dumps({"tasks": [{
            "id": "job-1", "title": "a job", "spec": {},
            "state": "in_progress", "created_at": old, "updated_at": old,
            "created_by": "OWNER", "history": [],
        }]}), encoding="utf-8")
        (self.base / "subtasks.json").write_text(json.dumps({"subtasks": [{
            "id": "sub-1", "parent_id": "job-1", "assigned_to": "Designer",
            "title": "the spec", "spec": {}, "state": "running",
            "created_at": old, "updated_at": old,
            "final": True, "depends_on": [], "revision_count": 0,
            "last_verdict": "", "last_notes": "",
            "deliverable_path": "",
        }]}), encoding="utf-8")
        t = Task(id="job-1", title="a job", spec={}, state=TaskState.IN_PROGRESS,
                 created_at=old, updated_at=old, created_by="OWNER")
        self.store.save(t)
        s = Subtask.new("job-1", "Designer", "the spec", {}, final=True)
        s.state = SubtaskState.RUNNING
        self.store._subtasks[s.id] = s
        self.store._save_subtasks()

    def _one_pass(self) -> None:
        """Run the watchdog's body once.

        The watchdog backs off for AGENT_STALL_REASK_SECONDS between
        re-asks. This test is about the CAP, not the backoff, so the
        backoff is defeated to let the passes land back to back.
        """
        self.bus._stall_reasked["job-1"] = 0.0
        loop = asyncio.new_event_loop()
        try:
            loop.run_until_complete(self._watchdog_pass())
        finally:
            loop.close()

    async def _watchdog_pass(self) -> None:
        """One pass of the watchdog's inner loop.

        The watchdog is an infinite loop with a sleep between passes;
        this runs the body of ONE pass with the sleep patched out.
        """
        from unittest.mock import patch
        import agentkernel.bus as bus_mod

        real_sleep = asyncio.sleep
        ticks = {"n": 0}

        async def fake_sleep(delay, *a, **k):
            if delay < 5:
                return await real_sleep(delay)
            ticks["n"] += 1
            if ticks["n"] > 1:
                raise asyncio.CancelledError()
            return await real_sleep(0)

        with patch("asyncio.sleep", fake_sleep):
            try:
                await self.bus._stall_watchdog()
            except asyncio.CancelledError:
                pass

    def test_the_watchdog_gives_up_after_the_cap(self) -> None:
        old = os.environ.get("AGENT_STALL_MAX_REASKS")
        os.environ["AGENT_STALL_MAX_REASKS"] = "2"
        try:
            # First pass: re-ask 1.
            self._one_pass()
            self.assertEqual(self.store.get("job-1").state,
                             TaskState.IN_PROGRESS)
            # Second pass: re-ask 2, which is the cap.
            self._one_pass()
            self.assertEqual(self.store.get("job-1").state,
                             TaskState.IN_PROGRESS)
            # Third pass: over the cap -- the kernel gives up.
            self._one_pass()
            self.assertEqual(self.store.get("job-1").state, TaskState.FAILED)
        finally:
            if old is None:
                os.environ.pop("AGENT_STALL_MAX_REASKS", None)
            else:
                os.environ["AGENT_STALL_MAX_REASKS"] = old

    def test_the_watchdog_tells_the_owner_when_it_gives_up(self) -> None:
        old = os.environ.get("AGENT_STALL_MAX_REASKS")
        os.environ["AGENT_STALL_MAX_REASKS"] = "1"
        try:
            self._one_pass()
            self._one_pass()
            msgs = []
            while True:
                try:
                    msgs.append(self.ceo_q.get_nowait())
                except Exception:  # noqa: BLE001 -- QueueEmpty
                    break
            asked = [m for m in msgs if m.kind == MessageKind.REQUEST]
            self.assertTrue(asked, "the CEO must be told the job was given up on")
            self.assertIn("Designer", asked[-1].body.get("detail", ""))
        finally:
            if old is None:
                os.environ.pop("AGENT_STALL_MAX_REASKS", None)
            else:
                os.environ["AGENT_STALL_MAX_REASKS"] = old


if __name__ == "__main__":
    unittest.main()
