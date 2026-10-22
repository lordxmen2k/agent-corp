"""An orchestrator must not interrupt a worker forever (v2.2.63).

The live failure this pins: on the Tico Coffee landing page (live job
``690829a3``) the COO sent the Engineer **twenty** messages about the
same subtask inside one turn -- "CORRECTION TO MY EARLIER INSTRUCTIONS",
"PRIORITY CORRECTION", "URGENT -- BUDGET DISCIPLINE", one every six
seconds. Each one corrected the previous one: the COO had quoted the
subscription price as EUR 21, then EUR 15, then EUR 13.

The Engineer was interrupted on every iteration, the job never shipped,
and the 40-minute live eval timed out with the job still in
"working:delivered".

The kernel already had a repeat-call detector -- "the same tool 3x in a
row" -- but it compares the tool NAME, and every correction had a
different body, so it never fired.

A healthy flow sends ONE brief and, after a QC rejection, ONE revision
instruction. So the channel gets a bound, and the refusal names the
legal options -- a refusal must never end the conversation with no way
forward.

These tests fail on the old code.
"""
from __future__ import annotations

import asyncio
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel.bus import MAX_WORKER_GUIDANCE, MessageBus  # noqa: E402
from agentkernel.task import Subtask, Task  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402
from agentkernel.tools import BUILTIN_TOOLS, ToolContext  # noqa: E402


class _StubState:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []


def _send_tool():
    for t in BUILTIN_TOOLS:
        if t.name == "send_message":
            return t
    raise AssertionError("the send_message tool is missing")


class _Harness:
    def __init__(self, tmp: str):
        self.store = TaskStore(Path(tmp) / "tasks.json")
        self.task = Task.new("job", spec={}, created_by="test")
        self.store.save(self.task)
        self.sub = Subtask.new(
            parent_id=self.task.id, assigned_to="Engineer",
            title="Build the landing page", spec={}, final=True,
        )
        self.store.save_subtask(self.sub)
        self.bus = MessageBus(Path(tmp) / "messages.jsonl")

    def ctx(self, role: str = "COO",
            subtask_id: str | None = None) -> ToolContext:
        return ToolContext(
            role=role, company_id="c1", bus=self.bus, tasks=self.store,
            state=_StubState(), meter=None, current_task_id=self.task.id,
            current_subtask_id=subtask_id if subtask_id is not None else self.sub.id,
            turn_written_paths=set(),
        )


class TestTheGuidanceChannelIsBounded(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.h = _Harness(self.tmp.name)

    def tearDown(self) -> None:
        try:
            self.h.bus.close()
        except Exception:
            pass
        self.tmp.cleanup()

    def _send(self, ctx: ToolContext, to: str, text: str,
              kind: str = "request") -> dict:
        loop = asyncio.new_event_loop()
        try:
            return loop.run_until_complete(_send_tool().fn(
                {"to": to, "kind": kind,
                 "body": {"text": text,
                          "subtask_id": ctx.current_subtask_id}}, ctx))
        finally:
            loop.close()

    def test_the_cap_is_refused_and_names_the_way_forward(self) -> None:
        ctx = self.h.ctx("COO")
        for i in range(MAX_WORKER_GUIDANCE):
            out = self._send(ctx, "Engineer", f"instruction {i}")
            self.assertTrue(out.get("sent"), f"message {i} was refused: {out}")

        out = self._send(ctx, "Engineer", "one more correction")
        # v2.2.76: the refusal is a CORRECTION, not an error.
        #
        # It used to be {"error": ...}, and an error result counts
        # toward the agent's 4-consecutive-errors tripwire. So an
        # orchestrator that kept correcting its worker collected four
        # refusals and the tripwire killed its turn -- leaving the job
        # stalled.
        #
        # Live proof: the Verdem Coffee job. The CEO told the COO to
        # revise the copy deck; the guidance cap refused (messages 7, 8,
        # 9, 10); the tripwire fired at 22:20:16 and the job never moved
        # again.
        #
        # The refusal still names the legal options and still does NOT
        # look like a delivery. What changed is that it is not an error,
        # and it ends the turn.
        self.assertNotIn("error", out,
                         "a guidance-cap refusal is a correction, not a "
                         "failure")
        self.assertTrue(out.get("guidance_capped"))
        self.assertTrue(out.get("stop_and_wait"))
        # A refusal must NOT look like a delivery: the agent loop reads
        # "sent" to decide that the role's contribution is out.
        self.assertFalse(out.get("sent"),
                         "the refusal claims it was sent")
        # A refusal must name the legal options.
        text = str(out.get("note"))
        self.assertIn("end your turn", text.lower(),
                      "the refusal does not tell the model what to do")
        self.assertIn("submit_plan", text,
                      "the refusal does not name the alternative")

    def test_the_message_is_not_delivered_past_the_cap(self) -> None:
        """A refused message must NOT reach the worker."""
        self.h.bus.subscribe("Engineer")
        ctx = self.h.ctx("COO")
        for i in range(MAX_WORKER_GUIDANCE + 3):
            self._send(ctx, "Engineer", f"instruction {i}")
        # The worker only ever receives the ones that were allowed.
        inboxes = self.h.bus._subscribers.get("Engineer") or []
        self.assertTrue(inboxes, "the Engineer has no inbox")
        delivered = sum(q.qsize() for q in inboxes)
        self.assertLessEqual(
            delivered, MAX_WORKER_GUIDANCE,
            f"messages past the cap were delivered to the worker anyway "
            f"({delivered} delivered)")

    def test_a_different_subtask_gets_its_own_allowance(self) -> None:
        """The bound is per SUBTASK: a job legitimately has several."""
        ctx = self.h.ctx("COO")
        for i in range(MAX_WORKER_GUIDANCE):
            self._send(ctx, "Engineer", f"instruction {i}")
        out = self._send(ctx, "Engineer", "one more correction")
        self.assertTrue(out.get("guidance_capped"), out)
        self.assertNotIn("error", out,
                         "a guidance-cap refusal is a correction, not a "
                         "failure")

        other = self.h.ctx("COO", subtask_id="sub-other-piece")
        out2 = self._send(other, "Engineer", "a different piece")
        self.assertTrue(out2.get("sent"),
                        f"a different subtask was blocked too: {out2}")

    def test_the_count_survives_a_restart(self) -> None:
        """A restart must not hand the model a fresh allowance."""
        ctx = self.h.ctx("COO")
        for i in range(MAX_WORKER_GUIDANCE):
            self._send(ctx, "Engineer", f"instruction {i}")
        self.h.bus.close()

        bus2 = MessageBus(Path(self.tmp.name) / "messages.jsonl")
        try:
            self.assertEqual(
                bus2.worker_guidance_count(self.h.task.id, "COO", "Engineer",
                                           self.h.sub.id),
                MAX_WORKER_GUIDANCE,
                "the guidance count was lost on restart, so the loop can "
                "restart from zero")
        finally:
            bus2.close()

    def test_a_response_is_not_guidance(self) -> None:
        """A worker ANSWERING is not guidance and must not be capped."""
        ctx = self.h.ctx("Engineer")
        for i in range(MAX_WORKER_GUIDANCE + 3):
            out = self._send(ctx, "QC", f"answer {i}", kind="response")
            self.assertTrue(out.get("sent"), f"response {i} was refused: {out}")

    def test_a_worker_asking_the_qc_is_never_capped(self) -> None:
        ctx = self.h.ctx("Programmer")
        for i in range(MAX_WORKER_GUIDANCE + 3):
            out = self._send(ctx, "QC", f"ready {i}", kind="request")
            self.assertTrue(out.get("sent"), f"request {i} was refused: {out}")

    def test_the_refusal_is_counted(self) -> None:
        ctx = self.h.ctx("COO")
        for i in range(MAX_WORKER_GUIDANCE + 1):
            self._send(ctx, "Engineer", f"instruction {i}")
        self.assertEqual(
            self.h.bus.crutch_counters.get("worker_guidance_cap_blocked"), 1,
            "the refusal was not counted, so the behaviour is invisible")

    def test_the_counter_is_registered_so_it_survives_a_restart(self) -> None:
        """A counter that is USED but never REGISTERED is dropped by the
        loader on every restart (v2.2.54)."""
        from agentkernel.bus import STATISTIC_COUNTERS
        self.assertIn("worker_guidance_cap_blocked",
                      self.h.bus.crutch_counters.keys())
        # It is a model behaviour (the kernel had to stop it), so it is
        # NOT a statistic -- but it is also not a deliverable-risk
        # counter: the cap is the rescue.
        self.assertNotIn("worker_guidance_cap_blocked", STATISTIC_COUNTERS)
        from agentkernel.bus import DELIVERABLE_RISK_COUNTERS
        self.assertNotIn("worker_guidance_cap_blocked",
                         DELIVERABLE_RISK_COUNTERS)


class TestTheGuidanceRefusalEndsTheTurn(unittest.TestCase):
    """v2.2.76: the guidance refusal is a CORRECTION, not a failure.

    The live failure this pins: on the Verdem Coffee job the CEO told
    the COO to revise the copy deck. The COO kept correcting it; the
    guidance cap refused; and because the refusal came back as an
    ERROR, four refusals tripped the stuck-on-errors tripwire at
    22:20:16 -- which killed the COO's turn and left the job in
    "in_progress" for ever.

    Two things were wrong and both are fixed here:

      * the refusal was an ERROR, so it counted toward the tripwire;
      * the refusal did not END the turn, so the model kept calling the
        tool until the tripwire (or the tool cap) killed it.

    A correction says "stop and wait". The turn ends, the harness wakes
    the agent when the worker reports, and the refusal never counts
    toward the tripwire.
    """

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self._tmp.name)
        self.store = TaskStore(self.root / "tasks.json")
        self.task = Task.new("job", spec={"brief": "x"}, created_by="OWNER")
        self.store.save(self.task)
        self.sub = Subtask.new(
            parent_id=self.task.id, assigned_to="Engineer",
            title="Build the landing page", spec={}, final=True,
        )
        self.store.save_subtask(self.sub)
        self.bus = MessageBus(self.root / "messages.jsonl")
        self.bus.set_task_store(self.store)

    def tearDown(self) -> None:
        try:
            self.bus.close()
        except Exception:  # noqa: BLE001
            pass
        self._tmp.cleanup()

    def _agent(self, model_client):
        from agentkernel.agent import Agent, AgentConfig
        from agentkernel.meter import Meter

        cfg = AgentConfig(
            role="COO", company_id="c1", system_prompt="coo",
            inbox=self.bus.subscribe("COO"), preferred_model="mock",
            max_iterations=20,
        )
        return Agent(config=cfg, bus=self.bus, tasks=self.store,
                     meter=Meter(self.root / "meter.json"),
                     model_client=model_client)

    def _run(self, agent):
        from agentkernel.message import Message, MessageKind

        asyncio.run(agent.think_and_act(Message.new(
            from_role="CEO", to_role="COO", kind=MessageKind.REQUEST,
            body={"text": "revise the deck", "subtask_id": self.sub.id},
            task_id=self.task.id)))

    def test_the_refusal_ends_the_turn_instead_of_tripping_the_wire(self) -> None:
        from agentkernel.model_client import ModelResponse, ToolCall
        from agentkernel.meter import Usage

        sub_id = self.sub.id

        class _Correcting:
            """An orchestrator that keeps correcting its worker."""

            def __init__(self):
                self.calls = 0

            async def call(self, *a, **k):
                self.calls += 1
                return ModelResponse(
                    text="",
                    tool_calls=[ToolCall(name="send_message", arguments={
                        "to": "Engineer", "kind": "request",
                        "body": {"text": "correction %d" % self.calls,
                                 "subtask_id": sub_id}})],
                    usage=Usage(input_tokens=10, output_tokens=5),
                    model="mock", finish_reason="stop")

        client = _Correcting()
        agent = self._agent(client)
        self._run(agent)

        # The turn ends ON THE FIRST REFUSAL. On the old code the
        # refusal was an error, so the turn ran on until the tripwire
        # fired (four refusals later).
        self.assertLessEqual(
            client.calls, MAX_WORKER_GUIDANCE + 1,
            "the turn must end on the guidance refusal, not keep "
            "correcting (%d model calls)" % client.calls)
        self.assertTrue(agent._turn_stopped,
                        "the refusal must stop the turn")
        self.assertIn("waiting on",
                      str(agent._turn_stop_reason or ""))
        # The tripwire must NOT have fired. It is the failure mode the
        # live job hit.
        self.assertEqual(
            [], list(agent._consecutive_errors),
            "the refusal counted toward the stuck-on-errors tripwire")
        self.assertNotIn(
            "stuck-on-errors",
            str(agent.state.get("last_note") or ""),
            "the tripwire killed the turn instead of the refusal ending it")

    def test_the_refusal_is_not_an_error_result(self) -> None:
        """The refusal's classification is what keeps the tripwire quiet."""
        from agentkernel.model_client import ModelResponse, ToolCall
        from agentkernel.meter import Usage

        sub_id = self.sub.id

        class _Correcting:
            def __init__(self):
                self.calls = 0

            async def call(self, *a, **k):
                self.calls += 1
                return ModelResponse(
                    text="",
                    tool_calls=[ToolCall(name="send_message", arguments={
                        "to": "Engineer", "kind": "request",
                        "body": {"text": "correction %d" % self.calls,
                                 "subtask_id": sub_id}})],
                    usage=Usage(input_tokens=10, output_tokens=5),
                    model="mock", finish_reason="stop")

        client = _Correcting()
        agent = self._agent(client)
        self._run(agent)

        # The refusal was delivered to the model as a tool result. It
        # must not look like an error to the tripwire, and it must not
        # look like a delivery either.
        self.assertGreaterEqual(
            self.bus.crutch_counters.get("stop_and_wait_turn_end", 0), 1,
            "the stop-and-wait turn end was not counted")
        self.assertGreaterEqual(
            self.bus.crutch_counters.get("worker_guidance_cap_blocked", 0), 1,
            "the guidance cap did not fire")


if __name__ == "__main__":
    unittest.main()
