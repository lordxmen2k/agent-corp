"""v2.2.145: a PERIODIC limit parks the job; a DEAD KEY ends it.

The owner's rule, in their words:

    "some providers have daily weekly and monthly limits so when
     requests are made if an api key comes back on its own then it
     should be fine to keep going keep that in mind."

That is the correction to v2.2.143 and v2.2.144, and it is worth
being precise about what those two got wrong.

v2.2.143 was RIGHT about the wire. MiniMax's own answer when the
Token Plan runs out is HTTP 402 with
``{"error": {"type": "insufficient_balance_error", "message": "The
Token Plan usage limit has been reached. ... please upgrade your plan
or buy credits and turn on auto consumption."}}``, and before v2.2.143
the kernel did not hear it at all: it was read as "permanent", so the
provider was never blocked and the owner was never told. v2.2.143
learned the wording. Good.

v2.2.144 was RIGHT about the job, for the WRONG reason. It ended the
job whose credential was refused, because the deployed product showed a
job sitting in "submitted" for ever while the eval burned its whole
timeout. A job that cannot ask the provider cannot produce a
deliverable -- true. But it filed the 402 under "the credential was
refused", and a 402 is not a refused credential: it is a WINDOW that
resets. So the rule that fixed the dangling job also killed jobs whose
only problem was a plan that had not reset yet.

So the refusals are split, and the split is the whole point:

* ``dead_key`` -- 401/403, an invalid key. The key does not fix
  itself. The job is dead and it ENDS (v2.2.144).
* ``periodic`` -- 402, out of quota, out of credit. The window resets.
  The job is PARKED, the provider stays blocked, the owner is told
  once, and the kernel resumes the job when the provider answers
  again (v2.2.145).

The wire behaviour is identical for both -- one request, provider
blocked, one page -- so everything v2.2.141 and v2.2.143 proved still
holds. What changed is the JOB's fate, and that is what this file is
about.

And the old cases are proved here too, because the company runs on ONE
provider: a false "periodic" reading would park the whole company the
first time it hit a busy minute, and a false "dead key" reading would
kill work that had nothing wrong with it.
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
from agentkernel.model_client import (  # noqa: E402
    DEAD_KEY_STATUS,
    RealModelClient,
    classify_provider_error,
)
from agentkernel.task_store import Task, TaskStore  # noqa: E402
from agentkernel.task import TaskState  # noqa: E402
from test_provider_faults import _Faults, _completion, _status  # noqa: E402
from test_v2141_dead_key import (  # noqa: E402
    _DeadKeyTestBase,
    _provider_faults,
)

# The v2.2.145 names are imported DEFENSIVELY on purpose. A test that
# cannot even be collected proves nothing about the OLD code -- the
# point is to run the SAME file against both trees and see the
# individual checks fail. So a missing name is a missing name, and the
# checks that need it fail (loudly) instead of the file erroring out.
try:
    from agentkernel.model_client import PERIODIC_LIMIT_STATUS  # noqa: E402
except ImportError:  # pragma: no cover - the pre-v2.2.145 tree
    PERIODIC_LIMIT_STATUS = frozenset()

#: The park state. v2.2.145 added it. On the pre-v2.2.145 tree this is
#: None, and every check that needs it fails loudly -- which is the
#: point: the old tree has no way to park a job at all.
PARKED = getattr(TaskState, "PARKED", None)

#: The provider's own answer when the account cannot pay. Verbatim from
#: the deployed product, 2026-10-24.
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

#: The provider REJECTED the credential. This one does not fix itself.
_KEY_REJECTED = _status(401, {
    "error": {
        "message": "Incorrect API key provided: sk-live-AAAABBBBCCCCDDDD",
        "type": "invalid_request_error",
        "code": "invalid_api_key",
    },
})

#: A plain rate limit: worth retrying, and NOT a provider problem.
_RATE_LIMITED = _status(429, {
    "error": {"message": ("Rate limit reached for MiniMax-M3 in requests "
                          "per min. Limit: 1000, Used: 1000."),
              "type": "requests", "code": "rate_limit_exceeded"},
})


def _exc(status: int, message: str = "", code: str = "") -> Exception:
    """A provider error shaped like the ones the SDK raises."""
    exc = Exception(f"Error code: {status} - {{'error': {{'message': {message!r}}}}}")
    exc.status_code = status  # type: ignore[attr-defined]
    exc.code = code  # type: ignore[attr-defined]
    return exc


class TestThePeriodicLimitIsItsOwnVerdict(unittest.TestCase):
    """The ONE place that decides what a provider error means."""

    def test_a_402_is_periodic(self) -> None:
        self.assertEqual(
            classify_provider_error(_exc(402, "Payment Required")),
            "periodic",
            "a 402 was not read as a periodic limit",
        )

    def test_402_is_not_a_dead_key_status(self) -> None:
        """The list that says "the credential was refused".

        402 left it in v2.2.145: a plan window is not a broken key, and
        a job that is only waiting for a window must not be ended.
        """
        self.assertNotIn(402, DEAD_KEY_STATUS,
                         "a payment refusal is still filed as a dead key")
        self.assertIn(402, PERIODIC_LIMIT_STATUS,
                      "a payment refusal is not filed as a periodic limit")

    def test_the_providers_own_wording_is_periodic(self) -> None:
        """The code the provider actually sends."""
        exc = _exc(400, "no balance", "insufficient_balance_error")
        self.assertEqual(
            classify_provider_error(exc), "periodic",
            "the provider's own error code was not read as a periodic limit",
        )

    def test_the_providers_own_sentence_is_periodic(self) -> None:
        """And the sentence a human would read."""
        exc = _exc(400, ("The Token Plan usage limit has been reached. "
                         "Please upgrade your plan or buy credits and turn "
                         "on auto consumption."))
        self.assertEqual(
            classify_provider_error(exc), "periodic",
            "the provider's own sentence was not read as a periodic limit",
        )

    def test_an_out_of_quota_429_is_periodic(self) -> None:
        exc = _exc(429, "You exceeded your current quota", "insufficient_quota")
        self.assertEqual(
            classify_provider_error(exc), "periodic",
            "an exhausted quota was not read as a periodic limit",
        )


class _JobTestBase(_DeadKeyTestBase):
    """The v2.2.141 harness with a REAL task store and a REAL job."""

    def setUp(self) -> None:
        super().setUp()
        self.store = TaskStore(Path(self.tmp.name) / "tasks.json")
        self.task = Task.new("the press kit", spec={"text": "write it"},
                             created_by="OWNER")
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


class TestTheJobIsParkedNotEnded(_JobTestBase):
    """The fix."""

    def test_the_job_is_parked(self) -> None:
        os.environ["AGENT_CALL_RETRIES"] = "4"
        faults = _Faults([_PAYMENT_REFUSED])
        with _provider_faults(faults):
            agent = self._agent_with_the_job()
            asyncio.run(agent.think_and_act(self._event()))
        task = self._task()
        self.assertEqual(
            task.state, PARKED,
            f"the job was not parked on the provider's limit: "
            f"state={task.state}",
        )

    def test_a_parked_job_is_not_terminal(self) -> None:
        """A parked job can still ship. That is the whole point."""
        self.assertIsNotNone(
            PARKED,
            "there is no park state at all -- the kernel cannot wait for "
            "anything",
        )
        self.assertNotIn(
            PARKED, TaskState.terminal(),
            "a parked job can never be delivered",
        )

    def test_the_job_says_why(self) -> None:
        """A job that waits must say what it is waiting for.

        The note is what the customer sees on the dashboard, and the
        park marker is what the kernel uses to resume the job.
        """
        os.environ["AGENT_CALL_RETRIES"] = "4"
        faults = _Faults([_PAYMENT_REFUSED])
        with _provider_faults(faults):
            agent = self._agent_with_the_job()
            asyncio.run(agent.think_and_act(self._event()))
        task = self._task()
        notes = " ".join(str(n.get("text") or n) for n in (task.notes or []))
        self.assertIn("quota", notes.lower(),
                      f"the job's note does not say why it is parked: {notes}")
        self.assertIn("parked", notes.lower(),
                      f"the job's note does not say it is parked: {notes}")

    def test_the_job_records_which_provider_to_wait_for(self) -> None:
        """The marker rides on the JOB, so the resume knows the provider."""
        os.environ["AGENT_CALL_RETRIES"] = "4"
        faults = _Faults([_PAYMENT_REFUSED])
        with _provider_faults(faults):
            agent = self._agent_with_the_job()
            asyncio.run(agent.think_and_act(self._event()))
        task = self._task()
        self.assertEqual(
            getattr(task, "parked_provider", ""), "minimax",
            f"the job does not know which provider to wait for: "
            f"{getattr(task, 'parked_provider', '')!r}",
        )
        self.assertTrue(getattr(task, "parked_at", 0.0),
                        "the job does not record WHEN it was parked")

    def test_the_park_is_counted(self) -> None:
        os.environ["AGENT_CALL_RETRIES"] = "4"
        faults = _Faults([_PAYMENT_REFUSED])
        with _provider_faults(faults):
            agent = self._agent_with_the_job()
            asyncio.run(agent.think_and_act(self._event()))
        self.assertEqual(
            self.bus.crutch_counters.get("job_parked_periodic_limit"), 1,
            "the park was not counted",
        )
        self.assertEqual(
            self.bus.crutch_counters.get("job_failed_dead_provider", 0), 0,
            "a periodic limit was counted as a dead job",
        )

    def test_the_outage_is_counted_as_periodic(self) -> None:
        os.environ["AGENT_CALL_RETRIES"] = "4"
        faults = _Faults([_PAYMENT_REFUSED])
        with _provider_faults(faults):
            agent = self._agent_with_the_job()
            asyncio.run(agent.think_and_act(self._event()))
        self.assertEqual(
            self.bus.crutch_counters.get("provider_periodic_limit"), 1,
            "the outage was not counted as a periodic limit",
        )
        self.assertEqual(
            self.bus.crutch_counters.get("provider_dead_key", 0), 0,
            "a periodic limit was counted as a dead key",
        )

    def test_the_owner_is_told(self) -> None:
        """If an API key is not working, FLAG it and say so.

        The message has to say WHICH provider, and it has to say that
        the limit is periodic -- because a periodic limit needs no
        action, and a message that cried "your key is broken" would
        send the operator to fix something that is not broken.
        """
        os.environ["AGENT_CALL_RETRIES"] = "4"
        faults = _Faults([_PAYMENT_REFUSED])
        with _provider_faults(faults):
            agent = self._agent_with_the_job()
            asyncio.run(agent.think_and_act(self._event()))
        text = self._ping_text().lower()
        self.assertTrue(self._pings(), "the owner was never told")
        self.assertIn("minimax", text,
                      f"the owner was not told WHICH provider: {text}")
        self.assertIn("periodic", text,
                      f"the owner was not told the limit is periodic: {text}")

    def test_the_owner_is_told_once_per_outage(self) -> None:
        os.environ["AGENT_CALL_RETRIES"] = "4"
        faults = _Faults([_PAYMENT_REFUSED])
        with _provider_faults(faults):
            agent = self._agent_with_the_job()
            asyncio.run(agent.think_and_act(self._event()))
            second = self._agent_with_the_job()
            asyncio.run(second.think_and_act(self._event()))
        self.assertEqual(
            len(self._pings()), 1,
            "the operator was paged more than once for one outage",
        )

    def test_the_next_job_puts_no_request_on_the_wire(self) -> None:
        """Stopping is still the rule. Parking must not undo it.

        The account cannot pay, so the second job must not make a
        request: it costs the customer money and it cannot succeed.
        """
        os.environ["AGENT_CALL_RETRIES"] = "4"
        faults = _Faults([_PAYMENT_REFUSED])
        with _provider_faults(faults) as f:
            agent = self._agent_with_the_job()
            asyncio.run(agent.think_and_act(self._event()))
            after_first = len(f.calls)
            second = self._agent_with_the_job()
            asyncio.run(second.think_and_act(self._event()))
        self.assertEqual(after_first, 1,
                         "the first job should have cost exactly one request")
        self.assertEqual(
            len(f.calls), 1,
            "the second job put another request on the wire for an account "
            "that is out of quota",
        )

    def test_the_park_survives_a_restart(self) -> None:
        """A company that restarts mid-outage still knows the job is parked.

        The marker is on the JOB, because the job IS the thing that has
        to be resumed -- and the fields are written on every save.
        """
        os.environ["AGENT_CALL_RETRIES"] = "4"
        faults = _Faults([_PAYMENT_REFUSED])
        with _provider_faults(faults):
            agent = self._agent_with_the_job()
            asyncio.run(agent.think_and_act(self._event()))
        reopened = TaskStore(Path(self.tmp.name) / "tasks.json").get("t1")
        self.assertIsNotNone(reopened, "the job did not survive the restart")
        self.assertEqual(reopened.state, PARKED,
                         f"the job came back as {reopened.state}")
        self.assertEqual(getattr(reopened, "parked_provider", ""), "minimax",
                         "the job came back without the provider to wait for")


class TestTheOldCasesStillWork(_JobTestBase):
    """A change that WIDENS a feature must also prove the old case.

    The company runs on ONE provider, so a false "periodic" reading
    parks the whole company, and a false "dead key" reading throws away
    work that could have shipped.
    """

    def test_a_rejected_key_still_ends_the_job(self) -> None:
        """A key that was refused does not fix itself."""
        os.environ["AGENT_CALL_RETRIES"] = "4"
        faults = _Faults([_KEY_REJECTED])
        with _provider_faults(faults):
            agent = self._agent_with_the_job()
            asyncio.run(agent.think_and_act(self._event()))
        self.assertEqual(
            self._task().state, TaskState.FAILED,
            f"a refused key did not end the job: {self._task().state}",
        )

    def test_a_rejected_key_is_not_parked(self) -> None:
        os.environ["AGENT_CALL_RETRIES"] = "4"
        faults = _Faults([_KEY_REJECTED])
        with _provider_faults(faults):
            agent = self._agent_with_the_job()
            asyncio.run(agent.think_and_act(self._event()))
        self.assertNotEqual(
            self._task().state, PARKED,
            "a refused key parked the job -- it can never come back",
        )
        self.assertEqual(
            self.bus.crutch_counters.get("job_parked_periodic_limit", 0), 0,
            "a refused key was counted as a periodic limit",
        )

    def test_a_rate_limit_is_still_transient_and_retried(self) -> None:
        """The company runs on ONE provider.

        If a busy minute were read as a provider limit, the whole
        company would park itself and nothing would ever ship.
        """
        os.environ["AGENT_CALL_RETRIES"] = "4"
        faults = _Faults([
            _RATE_LIMITED,
            _status(200, _completion("recovered from the rate limit")),
        ])
        with _provider_faults(faults) as f:
            agent = self._agent_with_the_job()
            asyncio.run(agent.think_and_act(self._event()))
        self.assertEqual(len(f.calls), 2,
                         "a rate limit was treated as a provider limit")
        self.assertEqual(
            self.bus.crutch_counters.get("provider_periodic_limit", 0), 0,
            "a rate limit was counted as a periodic limit",
        )
        self.assertEqual(
            self.bus.crutch_counters.get("job_parked_periodic_limit", 0), 0,
            "a rate limit parked the job",
        )
        self.assertNotEqual(
            self._task().state, PARKED,
            "a rate limit parked the job -- it is worth retrying",
        )

    def test_a_500_is_still_transient(self) -> None:
        os.environ["AGENT_CALL_RETRIES"] = "4"
        faults = _Faults([
            _status(500, {"error": {"message": "upstream is down"}}),
            _status(200, _completion("recovered")),
        ])
        with _provider_faults(faults) as f:
            agent = self._agent_with_the_job()
            asyncio.run(agent.think_and_act(self._event()))
        self.assertEqual(len(f.calls), 2, "a 500 was treated as a limit")

    def test_a_healthy_call_changes_nothing(self) -> None:
        os.environ["AGENT_CALL_RETRIES"] = "4"
        faults = _Faults([_status(200, _completion("on it"))])
        with _provider_faults(faults):
            agent = self._agent_with_the_job()
            asyncio.run(agent.think_and_act(self._event()))
        task = self._task()
        self.assertNotEqual(task.state, PARKED,
                            "a healthy call parked the job")
        self.assertNotEqual(task.state, TaskState.FAILED,
                            "a healthy call failed the job")
        self.assertEqual(
            self.bus.crutch_counters.get("provider_periodic_limit", 0), 0,
            "a healthy call was counted as a provider outage",
        )

    def test_a_job_that_is_already_terminal_is_not_parked(self) -> None:
        """A delivered job is not re-parked by a late refusal."""
        os.environ["AGENT_CALL_RETRIES"] = "4"
        task = self._task()
        task.transition(TaskState.DELIVERED, by="kernel", note="shipped")
        self.store.save(task)
        faults = _Faults([_PAYMENT_REFUSED])
        with _provider_faults(faults):
            agent = self._agent_with_the_job()
            asyncio.run(agent.think_and_act(self._event()))
        self.assertEqual(
            self._task().state, TaskState.DELIVERED,
            "a shipped job was parked by a late refusal",
        )


if __name__ == "__main__":
    unittest.main()
