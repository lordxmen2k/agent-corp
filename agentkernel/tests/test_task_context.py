"""Regression tests: an agent only ever sees its own task (v2.2.12).

Live failure on the six-job verification run, 2026-10-21:

    00:27:11  CEO -> Sales  request  task_id=50d7dde7
              body: "Please assess viability and price these two
                     brand/marketing deliverables ... BRIEF A -- Tico
                     Coffee Roasters (task_id 3a709d48-...) ..."

    00:27:11  CEO -> CFO    request  task_id=50d7dde7
              body: "Please produce cost quotes for these three
                     deliverables ... BRIEF A -- Tico Coffee Roasters ..."

Task 50d7dde7 is the FlowSync landing page. Tico (3a709d48) was a task
from the PREVIOUS batch that had already been retired. The CEO asked
the advisors to price the wrong briefs, the barrier opened on the
wrong content, and the job went nowhere.

Two context sources leaked across tasks:

1. ``MessageBus.replay(limit=30)`` returns the tail of the WHOLE bus
   log, whatever task it belongs to. The agent loop rebuilds its
   context from it on every model turn, so the last jobs' traffic was
   in the CEO's window.

2. ``Agent.history`` holds the assistant messages (with reasoning and
   tool calls) the provider requires us to preserve. It was never
   reset, so the CEO carried every brief it had ever seen.

Two smaller leaks fixed alongside:

3. A model can drag the phase ladder backwards with
   ``update_task(status="quoted")``. The live run showed
   ``in_progress -> quoted`` while the worker was still writing.

4. Sales answered the FlowSync job with ``task_id=3a709d48`` -- a
   finished task from the previous batch. The reply was recorded
   against the wrong task, so the barrier never saw a Sales response.
"""
import asyncio
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel.bus import MessageBus  # noqa: E402
from agentkernel.message import Message, MessageKind  # noqa: E402
from agentkernel.task import Task, TaskState  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402
from agentkernel.tools import ToolContext  # noqa: E402


class _StubState:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []


class TestReplayIsTaskScoped(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.bus = MessageBus(Path(self.tmp.name) / "messages.jsonl")
        self.other_q = self.bus.subscribe("Sales")

    def tearDown(self) -> None:
        self.bus.close()
        self.tmp.cleanup()

    def _publish(self, task_id: str | None, body: str) -> None:
        loop = asyncio.new_event_loop()
        try:
            loop.run_until_complete(self.bus.publish(Message.new(
                from_role="CEO", to_role="Sales", kind=MessageKind.REQUEST,
                body={"text": body}, task_id=task_id,
            )))
        finally:
            loop.close()

    def test_replay_only_returns_the_named_task(self) -> None:
        self._publish("task-A", "brief for A")
        self._publish("task-B", "brief for B")
        self._publish("task-A", "second message for A")

        a = self.bus.replay(limit=30, task_id="task-A")
        b = self.bus.replay(limit=30, task_id="task-B")

        self.assertEqual([m.body["text"] for m in a],
                         ["brief for A", "second message for A"])
        self.assertEqual([m.body["text"] for m in b], ["brief for B"])

    def test_untagged_messages_are_kept(self) -> None:
        self._publish(None, "company wide note")
        self._publish("task-A", "brief for A")
        a = self.bus.replay(limit=30, task_id="task-A")
        texts = [m.body["text"] for m in a]
        self.assertIn("company wide note", texts)
        self.assertIn("brief for A", texts)

    def test_status_messages_are_dropped(self) -> None:
        loop = asyncio.new_event_loop()
        try:
            loop.run_until_complete(self.bus.publish(Message.new(
                from_role="CEO", to_role="DASHBOARD", kind=MessageKind.STATUS,
                body={"action": "thinking"}, task_id="task-A",
            )))
        finally:
            loop.close()
        self.assertEqual(self.bus.replay(limit=30, task_id="task-A"), [])

    def test_unscoped_replay_still_returns_everything(self) -> None:
        self._publish("task-A", "brief for A")
        self._publish("task-B", "brief for B")
        both = self.bus.replay(limit=30)
        self.assertEqual(len(both), 2)

    def test_replay_reads_far_enough_back(self) -> None:
        """The task's own brief must still be in range even when other
        jobs' traffic is interleaved after it."""
        self._publish("task-A", "the brief for A")
        for i in range(400):
            self._publish("task-B", f"noise {i}")
        a = self.bus.replay(limit=30, task_id="task-A")
        self.assertTrue(a, "the task's own messages must survive the noise")


class TestAgentContextIsTaskScoped(unittest.TestCase):
    """The agent's own history must not carry briefs across tasks."""

    def _agent(self, tmp: str):
        from agentkernel.agent import Agent, AgentConfig

        tasks = TaskStore(Path(tmp) / "tasks.json")
        bus = MessageBus(Path(tmp) / "messages.jsonl")
        agent = Agent(
            AgentConfig(role="CEO", company_id="c1", system_prompt="",
                        inbox=bus.subscribe("CEO"), preferred_model="mock",
                        max_iterations=2),
            bus, tasks, None, None,
        )
        return agent, bus

    def test_history_is_reset_on_a_task_switch(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            agent, bus = self._agent(tmp)
            try:
                agent.history = [{"role": "assistant", "content": "old brief for task-A"}]
                agent.current_task_id = "task-A"

                # A wake-up for a different task switches the agent over.
                agent._build_context(Message.new(
                    from_role="OWNER", to_role="CEO", kind=MessageKind.REQUEST,
                    body={"title": "new", "spec": {"text": "brief for task-B"},
                          "task_id": "task-B"},
                    task_id="task-B",
                ))

                self.assertEqual(agent.current_task_id, "task-B")
                self.assertEqual(agent.history, [],
                                 "the previous task's history must be dropped")
            finally:
                bus.close()

    def test_history_survives_a_same_task_turn(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            agent, bus = self._agent(tmp)
            try:
                agent.history = [{"role": "assistant", "content": "earlier turn"}]
                agent.current_task_id = "task-A"

                agent._build_context(Message.new(
                    from_role="CEO", to_role="CEO", kind=MessageKind.REQUEST,
                    body={"event": "barrier_complete", "task_id": "task-A"},
                    task_id="task-A",
                ))

                self.assertEqual(len(agent.history), 1,
                                 "the same task's history must be preserved")
            finally:
                bus.close()

    def test_the_context_holds_no_other_task_messages(self) -> None:
        """The assembled prompt must not carry another job's brief."""
        with tempfile.TemporaryDirectory() as tmp:
            agent, bus = self._agent(tmp)
            try:
                loop = asyncio.new_event_loop()
                try:
                    for task_id, text in (("task-A", "BRIEF FOR TASK A"),
                                           ("task-B", "BRIEF FOR TASK B")):
                        loop.run_until_complete(bus.publish(Message.new(
                            from_role="CEO", to_role="Sales",
                            kind=MessageKind.REQUEST, body={"text": text},
                            task_id=task_id,
                        )))
                finally:
                    loop.close()

                agent.current_task_id = "task-A"
                msgs = agent._build_context(Message.new(
                    from_role="OWNER", to_role="CEO", kind=MessageKind.REQUEST,
                    body={"title": "A", "spec": {"text": "BRIEF FOR TASK A"},
                          "task_id": "task-A"},
                    task_id="task-A",
                ))
                blob = "\n".join(str(m.get("content", "")) for m in msgs)
                self.assertIn("BRIEF FOR TASK A", blob)
                self.assertNotIn("BRIEF FOR TASK B", blob,
                                 "another task's brief must not reach the prompt")
            finally:
                bus.close()


class TestBackwardPhaseIsRefused(unittest.TestCase):
    """The phase ladder belongs to the KERNEL (v2.2.41).

    Before v2.2.41 a model could set any phase, and the kernel only
    blocked the BACKWARD ones. The live run showed what the model did
    with that freedom: the CEO slid a qc_review task back to
    in_progress 46 times and an in_progress task back to coo_assigned
    36 times, and Sales tried to set "quoted" on jobs that were
    already delivered or retired -- 139 refused transitions, each one
    a model turn spent learning nothing.

    Now the model may set the OUTCOME only. The kernel advances the
    phase when it observes the work happen.
    """

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.store = TaskStore(Path(self.tmp.name) / "tasks.json")
        self.task = Task.new("job", spec={}, created_by="test")
        self.store.save(self.task)
        self.bus = MessageBus(Path(self.tmp.name) / "messages.jsonl")

    def tearDown(self) -> None:
        self.bus.close()
        self.tmp.cleanup()

    def _ctx(self, role: str = "CEO"):
        return ToolContext(
            role=role, company_id="c1", bus=self.bus, tasks=self.store,
            state=_StubState(), meter=None, current_task_id=self.task.id,
        )

    def _update(self, status: str) -> dict:
        from agentkernel.tools import _update_task
        loop = asyncio.new_event_loop()
        try:
            return loop.run_until_complete(
                _update_task.fn({"task_id": self.task.id, "status": status},
                                self._ctx())
            )
        finally:
            loop.close()

    def test_in_progress_does_not_go_back_to_quoted(self) -> None:
        self.task.transition(TaskState.IN_PROGRESS, by="kernel")
        self.store.save(self.task)
        out = self._update("quoted")
        self.assertIn("error", out)
        self.assertEqual(self.store.get(self.task.id).state, TaskState.IN_PROGRESS)
        self.assertEqual(self.bus.crutch_counters["phase_write_refused"], 1)

    def test_a_model_cannot_set_a_phase_even_forwards(self) -> None:
        """The kernel owns the ladder, so even a legal-looking phase
        write is refused -- otherwise the model keeps using the tool
        to move bookkeeping it has no business touching."""
        self.task.transition(TaskState.IN_PROGRESS, by="kernel")
        self.store.save(self.task)
        out = self._update("qc_review")
        self.assertIn("error", out)
        self.assertEqual(self.store.get(self.task.id).state, TaskState.IN_PROGRESS)
        self.assertEqual(out.get("refused"), "phase_write")

    def test_terminal_moves_are_always_allowed(self) -> None:
        self.task.transition(TaskState.IN_PROGRESS, by="kernel")
        self.store.save(self.task)
        out = self._update("delivered")
        self.assertNotIn("error", out)
        self.assertEqual(self.store.get(self.task.id).state, TaskState.DELIVERED)

    def test_declined_is_allowed_from_any_phase(self) -> None:
        self.task.transition(TaskState.QUOTING, by="kernel")
        self.store.save(self.task)
        out = self._update("declined")
        self.assertNotIn("error", out)
        self.assertEqual(self.store.get(self.task.id).state, TaskState.DECLINED)

    def test_the_refusal_names_the_legal_options(self) -> None:
        """A refusal that only says "no" costs the model another turn.

        The refusal has to name what the model MAY set, and where the
        task actually is.
        """
        self.task.transition(TaskState.IN_PROGRESS, by="kernel")
        self.store.save(self.task)
        out = self._update("quoted")
        msg = out["error"]
        self.assertIn("in_progress", msg)
        self.assertIn("delivered", msg)
        self.assertIn("declined", msg)
        self.assertIn("retired", msg)
        self.assertNotIn("awaiting_user_approval", msg,
                         "a human is still in the decider's vocabulary")
        self.assertIn("Do NOT call update_task again", msg)


class TestStaleTaskIdCorrectionForOtherRoles(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.store = TaskStore(Path(self.tmp.name) / "tasks.json")
        self.finished = Task.new("old", spec={}, created_by="test")
        self.finished.transition(TaskState.RETIRED, by="OWNER", force=True)
        self.store.save(self.finished)
        self.live = Task.new("live", spec={}, created_by="test")
        self.store.save(self.live)
        self.bus = MessageBus(Path(self.tmp.name) / "messages.jsonl")
        self.sales_q = self.bus.subscribe("CEO")

    def tearDown(self) -> None:
        self.bus.close()
        self.tmp.cleanup()

    def _send(self, role: str, task_id: str, current_task_id: str) -> dict:
        from agentkernel.tools import _send_message
        ctx = ToolContext(
            role=role, company_id="c1", bus=self.bus, tasks=self.store,
            state=_StubState(), meter=None, current_task_id=current_task_id,
        )
        loop = asyncio.new_event_loop()
        try:
            return loop.run_until_complete(
                _send_message.fn({"to": "CEO", "kind": "response",
                                  "body": {"text": "here is my answer"},
                                  "task_id": task_id}, ctx)
            )
        finally:
            loop.close()

    def test_a_finished_task_id_is_corrected(self) -> None:
        out = self._send("Sales", self.finished.id, self.live.id)
        self.assertNotIn("error", out)
        self.assertEqual(self.bus.crutch_counters["stale_task_id_corrected"], 1)
        msg = self.sales_q.get_nowait()
        self.assertEqual(msg.task_id, self.live.id)

    def test_a_live_task_id_is_left_alone(self) -> None:
        other = Task.new("other", spec={}, created_by="test")
        self.store.save(other)
        self._send("Sales", other.id, self.live.id)
        self.assertEqual(self.bus.crutch_counters["stale_task_id_corrected"], 0)
        msg = self.sales_q.get_nowait()
        self.assertEqual(msg.task_id, other.id)

    def test_the_current_task_is_left_alone(self) -> None:
        self._send("Sales", self.live.id, self.live.id)
        self.assertEqual(self.bus.crutch_counters["stale_task_id_corrected"], 0)


if __name__ == "__main__":
    unittest.main()
