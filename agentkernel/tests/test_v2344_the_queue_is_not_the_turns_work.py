"""v2.2.344: THE KERNEL'S OWN QUEUE IS NOT THE TURN'S WORK.

THE DEFECT. The turn's model budget bounds the turn's model activity. But
the throttle -- the kernel's own rate and concurrency gate -- holds a call
until the provider has room for it, and that wait was charged to the turn's
budget as if the model had been working all that time.

So a company that is busy with ITSELF kills its own turns.

Live proof -- the neuragreet job (0c84157d) on the v2.2.342 build,
2026-11-23, measured over the eval company's own log:

| what the log says | how many |
|---|---|
| "the minimax provider is over its request rate and the throttle could not get a slot: no concurrency slot was free within 90s" | 195 |
| "model call timeout (attempt N/4, 900s of 900s turn budget used)" | 103 |
| the provider REFUSING (a dead key, an exhausted window, a 429) | **0** |

Every one of those 195 refusals happened inside the measurement window; there
were none in the nine hours before it. The provider never said no. The job
had a dozen agents sharing six slots, and the agents that lost the race paid
for the losing with their turn's WHOLE budget.

THE RULE. The queue wait is the kernel's, not the model's. It is REPORTED to
the agent (``ModelResponse.queued_seconds``) and it is NOT charged to the
turn -- and it does not eat the call's own timeout either.
"""
from __future__ import annotations

import asyncio
import os
import tempfile
import unittest
from pathlib import Path

from agentkernel.agent import Agent, AgentConfig
from agentkernel.bus import MessageBus
from agentkernel.message import Message, MessageKind
from agentkernel.meter import Meter, Usage
from agentkernel.model_client import (
    ModelResponse, ProviderThrottleRefused, ToolCall,
)
from agentkernel.task import Task
from agentkernel.task_store import TaskStore

#: How long the fake model stands in the kernel's queue before it answers.
QUEUE = 0.25
#: The turn's budget for the two cases where the model ANSWERS. It is
#: smaller than the queue wait plus the retry backoff, so a turn that pays
#: for the queue runs out of budget.
BUDGET = 0.9
#: The turn's budget for the REFUSED case. The retry backoff (1 s) is
#: charged on purpose -- it is the kernel's own chosen delay -- so this one
#: has to be bigger than the backoff for the turn to reach the second
#: attempt at all, and smaller than the backoff plus the queue wait, so a
#: turn that pays for the queue never gets there.
REFUSED_BUDGET = 1.4


class _QueuedModel:
    """A model that answers -- after standing in the kernel's queue."""

    def __init__(self, queue_seconds: float = QUEUE,
                 model_seconds: float = 0.0, refuse: bool = False):
        self.calls = 0
        self.queue_seconds = queue_seconds
        self.model_seconds = model_seconds
        self.refuse = refuse

    async def call(self, *a, **k):
        self.calls += 1
        # The call takes the queue wait AND the model's own time.
        await asyncio.sleep(self.queue_seconds + self.model_seconds)
        if self.refuse:
            exc = ProviderThrottleRefused(
                "minimax", "no concurrency slot was free within 90s")
            # v2.2.344. The refusal carries the queue wait: the request
            # never reached the provider.
            exc.queued_seconds = self.queue_seconds
            raise exc
        resp = ModelResponse(
            text="",
            tool_calls=[ToolCall(name="send_message", arguments={
                "to": "Sales", "kind": "request",
                # The text differs every time, so the repeat detector does
                # not fire first -- the BARRIER is what ends the turn.
                "body": {"text": "advice? (try %d)" % self.calls}})],
            usage=Usage(input_tokens=10, output_tokens=5),
            model="mock", finish_reason="stop")
        resp.queued_seconds = self.queue_seconds
        return resp


class TheQueueIsNotTheTurnsWork(unittest.TestCase):
    """The turn's budget is the model's time, and only the model's time."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.bus = MessageBus(self.root / "messages.jsonl")
        self.store = TaskStore(self.root / "tasks.json")
        self.bus.set_task_store(self.store)
        self.task = Task.new("job", spec={"brief": "x"}, created_by="OWNER")
        self.store.save(self.task)
        self._budget = os.environ.get("AGENT_TURN_MODEL_BUDGET")
        os.environ["AGENT_TURN_MODEL_BUDGET"] = str(BUDGET)
        os.environ["AGENT_CALL_RETRIES"] = "2"

    def tearDown(self):
        try:
            self.bus.close()
        except Exception:  # noqa: BLE001
            pass
        if self._budget is None:
            os.environ.pop("AGENT_TURN_MODEL_BUDGET", None)
        else:
            os.environ["AGENT_TURN_MODEL_BUDGET"] = self._budget
        os.environ.pop("AGENT_CALL_RETRIES", None)
        self._tmp.cleanup()

    def _run(self, client: _QueuedModel, budget: float = BUDGET) -> str:
        """Run one turn and return WHY it ended.

        The role is the CFO on purpose: the CEO has a lazy-model guard and
        a barrier, and both of them end the turn for reasons that have
        nothing to do with the budget.
        """
        os.environ["AGENT_TURN_MODEL_BUDGET"] = str(budget)
        cfg = AgentConfig(role="CFO", company_id="c1", system_prompt="cfo",
                          inbox=self.bus.subscribe("CFO"),
                          preferred_model="mock", max_iterations=5)
        agent = Agent(config=cfg, bus=self.bus, tasks=self.store,
                      meter=Meter(self.root / "meter.json"),
                      model_client=client)
        agent.current_task_id = self.task.id
        result = asyncio.run(agent.think_and_act(Message.new(
            from_role="OWNER", to_role="CFO", kind=MessageKind.REQUEST,
            body={"text": "new job"}, task_id=self.task.id)))
        return str(result.turn_stop_reason or "")

    # ------------------------------------------------------------------
    def test_the_queue_wait_is_not_charged_to_the_turn(self) -> None:
        """The turn must not die because it stood in the kernel's queue.

        The turn's budget here is smaller than one queue wait PLUS the
        retry backoff, so a turn that pays for the queue runs out of
        budget -- which is exactly what happened to 103 turns of the
        neuragreet job.
        """
        client = _QueuedModel()
        reason = self._run(client)
        self.assertNotIn(
            "model budget", reason,
            "the turn ran out of model budget because it waited in the "
            "kernel's own queue (%d call(s)); it ended with: %s"
            % (client.calls, reason))

    def test_a_refused_call_does_not_spend_the_turns_budget(self) -> None:
        """A call the THROTTLE refused never reached the provider.

        The whole elapsed time of such a call is queue. Charging it to
        the turn means the agents that lost the race are punished for
        losing -- and the turn never gets its second attempt.
        """
        client = _QueuedModel(refuse=True)
        reason = self._run(client, budget=REFUSED_BUDGET)
        self.assertGreaterEqual(
            client.calls, 2,
            "the turn never made its second attempt: the refused call's "
            "queue wait was charged to the turn's budget")
        self.assertNotIn(
            "model budget", reason,
            "the turn ran out of model budget on calls the throttle "
            "refused before they reached the provider; it ended with: %s"
            % reason)

    def test_the_models_own_time_is_still_charged(self) -> None:
        """The old case still works: the budget still bounds the model.

        A call with NO queue wait is charged in full, so a turn that
        really is slow still runs out of budget.
        """
        client = _QueuedModel(queue_seconds=0.0, model_seconds=QUEUE)
        reason = self._run(client)
        self.assertIn(
            "model budget", reason,
            "the budget must still bound the time the MODEL spends; the "
            "turn ended with: %s" % reason)

    def test_the_response_carries_the_queue_wait(self) -> None:
        """The wait is REPORTED, so the agent can tell the two apart."""
        resp = ModelResponse(text="ok")
        self.assertTrue(
            hasattr(resp, "queued_seconds"),
            "the response must carry the time the call spent in the "
            "kernel's own queue")
        self.assertEqual(0.0, float(resp.queued_seconds))


if __name__ == "__main__":
    unittest.main()
