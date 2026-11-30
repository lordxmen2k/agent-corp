"""v2.2.362. A BUSY PROVIDER IS NOT A REFUSED REQUEST.

The live failure this file exists for: the planner's turn ended with

    the provider refused the request as invalid (the custom provider is
    over its request rate and the throttle could not get a slot: no
    concurrency slot was free within 90s); retrying it would repeat the
    mistake

The provider refused NOTHING. The KERNEL's own throttle -- the company
waiting for itself -- ran out of time waiting for a concurrency slot,
and that refusal has always been classified as TRANSIENT
(``ProviderThrottleRefused`` carries a 429). It was retried. The retries
ran out. And the last attempt fell through to the permanent path, which
blamed the provider for a request the provider never saw.

THE RULE: the retries being spent does not change WHAT the error was. A
transient error that runs out of retries is still a hiccup, the turn
says so, and the operator is told the truth about what is slow.

These tests fail on the OLD tree on ASSERTIONS: the old tree's own
message is in the failure output.
"""
from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel.agent import Agent, AgentConfig  # noqa: E402
from agentkernel.bus import MessageBus  # noqa: E402
from agentkernel.message import Message, MessageKind  # noqa: E402
from agentkernel.meter import Meter  # noqa: E402
from agentkernel.model_client import (  # noqa: E402
    ModelResponse, ProviderThrottleRefused, classify_provider_error,
)
from agentkernel.task import Task  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402

LOCAL_MODEL = "custom:ornith-1.5-9b"

COMPANY = {
    "name": "Northwind Labs",
    "tagline": "We build software and apps.",
    "type": "software_studio",
    "personas": [{"name": "Skeptical SMB owner",
                  "description": "Wants a product that works."}],
    "guardrails": ["no fabricated statistics"],
    "capabilities": {},
}


class _BusyModel:
    """A model client whose provider is too busy to answer.

    The refusal is the kernel's OWN throttle: the company waiting for
    itself. The provider never saw the request.
    """

    def __init__(self) -> None:
        self.calls = 0

    async def call(self, **kwargs):  # noqa: ANN003, ANN201
        self.calls += 1
        raise ProviderThrottleRefused(
            "custom", "no concurrency slot was free within 90s")


class _Harness(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self._old = {name: os.environ.get(name) for name in
                     ("AGENT_CORP_DATA", "AGENT_CALL_RETRIES")}
        os.environ["AGENT_CORP_DATA"] = self._tmp.name
        # Two attempts: the first is retried, the second is the LAST one --
        # and the last one is where the old tree fell through to the
        # permanent path.
        os.environ["AGENT_CALL_RETRIES"] = "2"
        self.addCleanup(self._restore_env)
        self.cid = "c-v2362"
        root = Path(self._tmp.name) / "companies" / "companies" / self.cid
        (root / "workspace" / "jobs").mkdir(parents=True, exist_ok=True)
        self.store = TaskStore(root / "tasks.json")
        self.task = Task.new("Local", spec={"text": "build a dashboard"},
                             created_by="OWNER")
        self.store.save(self.task)
        self.bus = MessageBus(Path(self._tmp.name) / "messages.jsonl")

    def tearDown(self) -> None:
        try:
            self.bus.close()
        except Exception:  # noqa: BLE001
            pass
        self._tmp.cleanup()

    def _restore_env(self) -> None:
        for name, old in self._old.items():
            if old is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = old

    def _agent(self, client: object) -> Agent:
        cfg = AgentConfig(role="COO", company_id=self.cid,
                          system_prompt="", inbox=self.bus.subscribe("COO"),
                          preferred_model=LOCAL_MODEL, max_iterations=3)
        meter = Meter(Path(self._tmp.name) / "meter.json")
        agent = Agent(config=cfg, bus=self.bus, tasks=self.store,
                      meter=meter, model_client=client)  # type: ignore[arg-type]
        agent.current_task_id = self.task.id
        return agent

    def _event(self) -> Message:
        return Message.new(
            from_role="CEO", to_role="COO", kind=MessageKind.REQUEST,
            body={"text": "Plan the dashboard job."},
            task_id=self.task.id, company_id=self.cid)


class TestTheThrottleRefusalIsAHiccup(unittest.TestCase):
    """THE KERNEL'S OWN QUEUE IS NOT THE PROVIDER'S REFUSAL."""

    def test_it_is_classified_transient(self) -> None:
        exc = ProviderThrottleRefused(
            "custom", "no concurrency slot was free within 90s")
        self.assertEqual(
            classify_provider_error(exc), "transient",
            "the throttle's own refusal is not a transient failure, so the "
            "turn ends instead of retrying")


class TestABusyProviderIsNotARefusedRequest(_Harness):
    """THE RETRIES BEING SPENT DOES NOT CHANGE WHAT THE ERROR WAS."""

    def _turn(self) -> tuple[_BusyModel, str, str]:
        client = _BusyModel()
        agent = self._agent(client)
        result = asyncio.run(agent.think_and_act(self._event()))
        return (client,
                str(getattr(result, "turn_stop_reason", "") or ""),
                str(getattr(result, "turn_outcome", "") or ""))

    def test_the_turn_does_not_blame_the_provider(self) -> None:
        _client, reason, _outcome = self._turn()
        self.assertNotIn(
            "refused the request as invalid", reason,
            "the turn blamed the provider for a request the provider never "
            "saw: %r" % (reason,))

    def test_the_turn_says_the_provider_was_busy(self) -> None:
        _client, reason, _outcome = self._turn()
        self.assertIn(
            "busy", reason,
            "the turn did not say what was actually wrong: %r" % (reason,))

    def test_the_turn_says_the_next_turn_picks_it_up(self) -> None:
        _client, reason, outcome = self._turn()
        self.assertIn(
            "next turn picks it up", reason,
            "the turn did not say that the work is still to do: %r"
            % (reason,))
        self.assertIn(
            "next turn picks it up", outcome,
            "the turn did not say what happens to the request now: %r"
            % (outcome,))

    def test_the_job_is_not_failed_by_a_busy_provider(self) -> None:
        self._turn()
        task = self.store.get(self.task.id)
        self.assertNotEqual(
            str(task.state), "failed",
            "a busy provider failed the job: %s" % (task.state,))


if __name__ == "__main__":
    unittest.main()
