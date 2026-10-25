"""v2.2.144: a job whose CREDENTIAL is refused must END.

The live proof is the deployed product on 2026-10-24, with the MiniMax
account out of credit (HTTP 402, "The Token Plan usage limit has been
reached"). Every job the CEO was given stayed in "submitted" for ever.

The CEO auto-failed the REQUEST -- which is a message to the owner --
but the TASK stayed in "submitted", and so:

* the customer saw a job that never ended;
* the submitted-task wake-up watchdog re-asked every 90 seconds, so
  the job was FORCED, over and over; and
* the eval waited the whole 2400 s timeout for every brief -- five
  briefs, three and a third hours, for five zeros that were already
  known.

A job that cannot ask the provider cannot produce a deliverable. It is
a dead job, and a dead job ends.

The control plane already knows how to show that: "failed" is in its
legacy-state map, so a failed task is a failed job on the dashboard and
a terminal state for the eval.

These tests are about the JOB, not the wire. The wire is v2.2.141's
job and it is proved there.

v2.2.145 UPDATE -- READ THIS BEFORE TRUSTING THE FILE NAME.

The live refusal that provoked this version was an HTTP 402, and v2.2.145
split the refusals apart:

* a refused CREDENTIAL (401/403, an invalid key) does not fix itself,
  so the job behind it is dead and it ENDS -- that is what this file
  still proves, and it now proves it with a 401, which is what a
  refused credential actually looks like;
* an exhausted ACCOUNT (402, out of quota, out of credit) is a WINDOW
  that resets, so the job behind it is PARKED and resumed by the
  kernel -- that is proved in ``test_v2145_periodic_limit.py``.

The owner's rule that drove the split: "some providers have daily
weekly and monthly limits so when requests are made if an api key comes
back on its own then it should be fine to keep going keep that in mind."

So the 402 no longer ends a job. That is a deliberate change to the
behaviour this file originally pinned, and it is recorded here rather
than quietly edited away.
"""
from __future__ import annotations

import asyncio
import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel.agent import Agent, AgentConfig  # noqa: E402
from agentkernel.meter import Meter  # noqa: E402
from agentkernel.model_client import RealModelClient  # noqa: E402
from agentkernel.task_store import Task, TaskStore  # noqa: E402
from agentkernel.task import TaskState  # noqa: E402
from test_provider_faults import _Faults, _completion, _status  # noqa: E402
from test_v2141_dead_key import (  # noqa: E402
    _DeadKeyTestBase,
    _provider_faults,
)

#: v2.2.145. The provider REJECTED the credential. A key that was
#: refused does not fix itself, so the job behind it is dead and it
#: ends. (The 402 -- an exhausted plan window -- is in
#: ``test_v2145_periodic_limit.py``: that one is PARKED, not ended.)
_KEY_REJECTED = _status(401, {
    "error": {
        "message": "Incorrect API key provided: sk-live-AAAABBBBCCCCDDDD",
        "type": "invalid_request_error",
        "code": "invalid_api_key",
    },
})

#: The provider's answer when the account cannot pay. v2.2.145: this is
#: a PERIODIC limit, so the job is parked rather than ended.
_PAYMENT_REFUSED = _status(402, {
    "type": "error",
    "error": {
        "type": "insufficient_balance_error",
        "message": ("The Token Plan usage limit has been reached. To avoid "
                    "interruption, please upgrade your plan or buy credits "
                    "and turn on auto consumption. (2067)"),
        "http_code": "402",
    },
})

#: A plain rate limit: worth retrying, NOT a dead key.
_RATE_LIMITED = _status(429, {
    "error": {"message": ("Rate limit reached for MiniMax-M3 in requests "
                          "per min. Limit: 1000, Used: 1000."),
              "type": "requests", "code": "rate_limit_exceeded"},
})


class _JobTestBase(_DeadKeyTestBase):
    """The same harness, with a REAL task store and a REAL task.

    The v2.2.141 harness deliberately wires the agent with no task
    store (it was testing the wire). This one needs the job.
    """

    def setUp(self) -> None:
        super().setUp()
        self.store = TaskStore(Path(self.tmp.name) / "tasks.json")
        self.task = Task.new("the press kit", spec={}, created_by="OWNER")
        self.task.id = "t1"
        self.store.save(self.task)

    def _agent_with_the_job(self, model: str = "MiniMax-M3") -> Agent:
        cfg = AgentConfig(
            role="CEO",
            company_id="c1",
            system_prompt="test",
            inbox=asyncio.Queue(),
            model_chain=[],
            thinking_mode_override="off",
            max_tool_calls_per_turn=8,
            max_iterations=8,
            preferred_model=model,
        )
        return Agent(
            config=cfg,
            bus=self.bus,
            tasks=self.store,
            meter=Meter(Path(self.tmp.name) / "meter.json"),
            model_client=RealModelClient(),
        )

    def _task(self) -> Task:
        return self.store.get("t1")


class TestARefusedCredentialEndsTheJob(_JobTestBase):
    """The fix."""

    def test_the_job_fails(self) -> None:
        os.environ["AGENT_CALL_RETRIES"] = "4"
        faults = _Faults([_KEY_REJECTED])
        with _provider_faults(faults):
            agent = self._agent_with_the_job()
            asyncio.run(agent.think_and_act(self._event()))
        task = self._task()
        self.assertEqual(
            task.state, TaskState.FAILED,
            f"the job did not end: state={task.state}",
        )

    def test_the_job_says_why(self) -> None:
        """A job that ends must say WHY -- in a NOTE.

        The note is not decoration: the control plane reads the task's
        notes for the failure_reason it shows on the dashboard. A job
        that ends and says nothing is a job the customer cannot act on.
        """
        os.environ["AGENT_CALL_RETRIES"] = "4"
        faults = _Faults([_KEY_REJECTED])
        with _provider_faults(faults):
            agent = self._agent_with_the_job()
            asyncio.run(agent.think_and_act(self._event()))
        task = self._task()
        notes = " ".join(str(n.get("text") or n) for n in (task.notes or []))
        self.assertIn("credential", notes.lower(),
                      f"the job's note does not say why it ended: {notes}")
        history = " ".join(str(h.get("note") or "") for h in (task.history or []))
        self.assertIn("credential", history.lower(),
                      f"the job's history does not say why it ended: {history}")

    def test_the_death_is_counted(self) -> None:
        os.environ["AGENT_CALL_RETRIES"] = "4"
        faults = _Faults([_KEY_REJECTED])
        with _provider_faults(faults):
            agent = self._agent_with_the_job()
            asyncio.run(agent.think_and_act(self._event()))
        self.assertEqual(
            self.bus.crutch_counters.get("job_failed_dead_provider"), 1,
            "the job's death was not counted",
        )

    def test_the_owner_is_still_told(self) -> None:
        """The old case: the page does not go away."""
        os.environ["AGENT_CALL_RETRIES"] = "4"
        faults = _Faults([_KEY_REJECTED])
        with _provider_faults(faults):
            agent = self._agent_with_the_job()
            asyncio.run(agent.think_and_act(self._event()))
        self.assertTrue(self._pings(), "the owner was never told")


class TestAPeriodicLimitDoesNotEndTheJob(_JobTestBase):
    """v2.2.145: the 402 that started this file no longer ends a job.

    The 402 is not a refused key -- it is a plan window that resets. So
    the job is PARKED (proved in ``test_v2145_periodic_limit.py``) and
    the customer is not handed a failed job for a reason that was
    going to fix itself.
    """

    def test_the_job_is_not_failed(self) -> None:
        os.environ["AGENT_CALL_RETRIES"] = "4"
        faults = _Faults([_PAYMENT_REFUSED])
        with _provider_faults(faults):
            agent = self._agent_with_the_job()
            asyncio.run(agent.think_and_act(self._event()))
        self.assertNotEqual(
            self._task().state, TaskState.FAILED,
            "an exhausted plan window killed the job -- it resets by itself",
        )

    def test_the_death_is_not_counted(self) -> None:
        os.environ["AGENT_CALL_RETRIES"] = "4"
        faults = _Faults([_PAYMENT_REFUSED])
        with _provider_faults(faults):
            agent = self._agent_with_the_job()
            asyncio.run(agent.think_and_act(self._event()))
        self.assertEqual(
            self.bus.crutch_counters.get("job_failed_dead_provider", 0), 0,
            "a periodic limit was counted as a dead credential",
        )


class TestTheOldCasesStillWork(_JobTestBase):
    """A change that WIDENS a feature must also prove the old case.

    The kernel now ENDS a job. If it ends a job it should not, it
    throws away work that could have shipped.
    """

    def test_a_rate_limit_does_not_end_the_job(self) -> None:
        """A rate limit is transient: the job must keep its chance."""
        os.environ["AGENT_CALL_RETRIES"] = "4"
        faults = _Faults([
            _RATE_LIMITED,
            _status(200, _completion("recovered from the rate limit")),
        ])
        with _provider_faults(faults):
            agent = self._agent_with_the_job()
            asyncio.run(agent.think_and_act(self._event()))
        self.assertNotEqual(
            self._task().state, TaskState.FAILED,
            "a rate limit ended the job -- it is worth retrying",
        )
        self.assertEqual(
            self.bus.crutch_counters.get("job_failed_dead_provider", 0), 0,
            "a rate limit was counted as a dead credential",
        )

    def test_a_healthy_call_does_not_end_the_job(self) -> None:
        os.environ["AGENT_CALL_RETRIES"] = "4"
        faults = _Faults([_status(200, _completion("on it"))])
        with _provider_faults(faults):
            agent = self._agent_with_the_job()
            asyncio.run(agent.think_and_act(self._event()))
        self.assertNotEqual(
            self._task().state, TaskState.FAILED,
            "a healthy call ended the job",
        )

    def test_a_500_does_not_end_the_job(self) -> None:
        os.environ["AGENT_CALL_RETRIES"] = "4"
        faults = _Faults([
            _status(500, {"error": {"message": "upstream is down"}}),
            _status(200, _completion("recovered")),
        ])
        with _provider_faults(faults):
            agent = self._agent_with_the_job()
            asyncio.run(agent.think_and_act(self._event()))
        self.assertNotEqual(
            self._task().state, TaskState.FAILED,
            "a 500 ended the job -- it is transient",
        )

    def test_a_job_that_is_already_terminal_is_not_failed_again(self) -> None:
        """A delivered job is not re-failed by a late refusal."""
        os.environ["AGENT_CALL_RETRIES"] = "4"
        task = self._task()
        task.transition(TaskState.DELIVERED, by="kernel", note="shipped")
        self.store.save(task)
        faults = _Faults([_KEY_REJECTED])
        with _provider_faults(faults):
            agent = self._agent_with_the_job()
            asyncio.run(agent.think_and_act(self._event()))
        self.assertEqual(
            self._task().state, TaskState.DELIVERED,
            "a shipped job was failed by a late refusal",
        )


if __name__ == "__main__":
    unittest.main()
