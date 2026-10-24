"""Tests for the agent kernel.

These run entirely offline using the MockModelClient. The point is to
prove:
- The ReAct loop completes
- Tool calls are routed correctly
- State persists across checkpoints
- The meter records correctly
- Watchdog verdict flow works
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock

# Make agentkernel importable
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel.agent import Agent, AgentConfig, make_mock_company
from agentkernel.bus import MessageBus
from agentkernel.message import Message, MessageKind, OWNER
from agentkernel.meter import Meter, Usage
from agentkernel.model_client import MockModelClient, ModelResponse, ToolCall
from agentkernel.state import StateStore
from agentkernel.task import Task, TaskState
from agentkernel.task_store import TaskStore
from agentkernel.tools import BUILTIN_TOOLS, capability_tools_for, to_openai_tool_schema


def _run(coro):
    return asyncio.get_event_loop().run_until_complete(coro) if False else asyncio.run(coro)


class TestMessageBus(unittest.TestCase):
    def test_publish_and_replay(self):
        with tempfile.TemporaryDirectory() as td:
            bus = MessageBus(Path(td) / "messages.jsonl")
            asyncio.run(bus.publish(Message.new("CEO", "CFO", MessageKind.REQUEST, {"x": 1})))
            asyncio.run(bus.publish(Message.new("CFO", "CEO", MessageKind.RESPONSE, {"y": 2})))
            replayed = bus.replay()
            self.assertEqual(len(replayed), 2)
            self.assertEqual(replayed[0].from_role, "CEO")
            self.assertEqual(replayed[1].to_role, "CEO")
            bus.close()

    def test_subscribers_receive_targeted_messages(self):
        async def go():
            with tempfile.TemporaryDirectory() as td:
                bus = MessageBus(Path(td) / "messages.jsonl")
                ceo_inbox = bus.subscribe("CEO")
                cfo_inbox = bus.subscribe("CFO")
                await bus.publish(Message.new("COO", "CFO", MessageKind.REQUEST, {"t": "quote"}))
                # CEO inbox should be empty
                self.assertEqual(ceo_inbox.qsize(), 0)
                # CFO inbox should have 1
                self.assertEqual(cfo_inbox.qsize(), 1)
                m = cfo_inbox.get_nowait()
                self.assertEqual(m.from_role, "COO")
                self.assertEqual(m.body["t"], "quote")
                bus.close()
        asyncio.run(go())

    def test_broadcast_fans_out(self):
        async def go():
            with tempfile.TemporaryDirectory() as td:
                bus = MessageBus(Path(td) / "messages.jsonl")
                a = bus.subscribe("A")
                b = bus.subscribe("B")
                await bus.publish(Message.new("CEO", "*", MessageKind.BROADCAST, {"hi": True}))
                self.assertEqual(a.qsize(), 1)
                self.assertEqual(b.qsize(), 1)
                bus.close()
        asyncio.run(go())


class TestTaskStore(unittest.TestCase):
    def test_create_and_persist(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "tasks.json"
            store = TaskStore(p)
            t = Task.new("Write copy", {"text": "Hello"}, created_by="OWNER")
            store.save(t)
            # reload
            store2 = TaskStore(p)
            got = store2.get(t.id)
            self.assertIsNotNone(got)
            self.assertEqual(got.title, "Write copy")

    def test_state_transitions(self):
        with tempfile.TemporaryDirectory() as td:
            store = TaskStore(Path(td) / "tasks.json")
            t = Task.new("Test", {}, created_by="OWNER")
            t.transition(TaskState.QUOTING, by="CFO")
            t.transition(TaskState.QUOTED, by="CFO")
            self.assertEqual(t.state, TaskState.QUOTED)
            self.assertEqual(len(t.history), 2)


class TestMeter(unittest.TestCase):
    def test_records_accumulate(self):
        with tempfile.TemporaryDirectory() as td:
            meter = Meter(Path(td) / "meter.json")
            meter.record("CEO", "gpt-4o", Usage(input_tokens=100, output_tokens=50), cost_credits=0.001)
            meter.record("Designer", "dalle-3", Usage(input_tokens=0, output_tokens=200), cost_credits=0.003)
            self.assertEqual(meter.total_tokens, 350)
            self.assertAlmostEqual(meter.total_credits, 0.004, places=6)
            # reload preserves totals
            meter2 = Meter(Path(td) / "meter.json")
            self.assertEqual(meter2.total_tokens, 350)
            self.assertAlmostEqual(meter2.total_credits, 0.004, places=6)


class TestMockModelClient(unittest.TestCase):
    def test_default_response(self):
        async def go():
            client = MockModelClient()
            r = await client.call("mock", [{"role": "user", "content": "hi"}])
            self.assertIn("Proceeding", r.text)
            self.assertEqual(r.usage.total, 144)
        asyncio.run(go())

    def test_scenario_match(self):
        async def go():
            client = MockModelClient()
            client.register("ping the user", ModelResponse(
                text=json.dumps({"action": "ping_user", "reason": "test"}),
                usage=Usage(input_tokens=10, output_tokens=10),
            ))
            r = await client.call("mock", [{"role": "user", "content": "please ping the user now"}])
            obj = json.loads(r.text)
            self.assertEqual(obj["action"], "ping_user")
        asyncio.run(go())


class TestAgentLoop(unittest.TestCase):
    def _setup(self) -> tuple[Path, MockModelClient, MessageBus, TaskStore, Meter, str]:
        td = Path(tempfile.mkdtemp())
        company_id = "test-co"
        (td / company_id).mkdir(parents=True, exist_ok=True)
        # write company.json so the agent can load context
        (td / company_id / "company.json").write_text(json.dumps(make_mock_company()))
        bus = MessageBus(td / company_id / "messages.jsonl")
        tasks = TaskStore(td / company_id / "tasks.json")
        meter = Meter(td / company_id / "meter.json")
        client = MockModelClient()
        return td, client, bus, tasks, meter, company_id

    def test_agent_runs_and_responds(self):
        async def go():
            td, client, bus, tasks, meter, cid = self._setup()
            # scenario: model says "respond" with a message
            client.register("job submitted", ModelResponse(
                text=json.dumps({"action": "respond", "message": "Got it. Will plan."}),
                usage=Usage(120, 24),
            ))
            inbox = bus.subscribe("CEO")
            cfg = AgentConfig(
                role="CEO",
                company_id=cid,
                system_prompt="You are the CEO.",
                inbox=inbox,
                preferred_model="mock",
                capabilities={"reasoning": ["mock"]},
            )
            agent = Agent(config=cfg, bus=bus, tasks=tasks, meter=meter, model_client=client)
            await bus.publish(Message.new("OWNER", "CEO", MessageKind.REQUEST, {"title": "Job", "spec": "Do X"}))
            # run the think_and_act once (not the infinite loop)
            event = await inbox.get()
            result = await agent.think_and_act(event)
            self.assertTrue(result.task_complete)
            self.assertEqual(meter.total_tokens, 144)
            bus.close()
        asyncio.run(go())

    def test_agent_calls_send_message_tool(self):
        async def go():
            td, client, bus, tasks, meter, cid = self._setup()
            # The model emits a real tool call to send_message
            client.register("Plan", ModelResponse(
                text="",
                tool_calls=[ToolCall(name="send_message", arguments={"to": "CFO", "kind": "request", "body": {"text": "Quote?"}})],
                usage=Usage(50, 30),
            ))
            inbox = bus.subscribe("CEO")
            cfo_inbox = bus.subscribe("CFO")
            cfg = AgentConfig(role="CEO", company_id=cid, system_prompt="x",
                              inbox=inbox, preferred_model="mock",
                              capabilities={"reasoning": ["mock"]})
            agent = Agent(config=cfg, bus=bus, tasks=tasks, meter=meter, model_client=client)
            await bus.publish(Message.new("OWNER", "CEO", MessageKind.REQUEST, {"title": "Plan the work"}))
            event = await inbox.get()
            result = await agent.think_and_act(event)
            # CFO should have received a message via the bus
            self.assertEqual(cfo_inbox.qsize(), 1)
            m = cfo_inbox.get_nowait()
            self.assertEqual(m.from_role, "CEO")
            self.assertEqual(m.body["text"], "Quote?")
            # And the bus log should record the tool call
            self.assertTrue(any("send_message" in str(line) for line in (td / cid / "messages.jsonl").read_text().splitlines()))
            bus.close()
        asyncio.run(go())

    def test_agent_pings_user_on_ping_action(self):
        async def go():
            td, client, bus, tasks, meter, cid = self._setup()
            client.register("Stuck", ModelResponse(
                text=json.dumps({"action": "ping_user", "reason": "Need help", "suggested_action": "Add key"}),
                usage=Usage(10, 10),
            ))
            inbox = bus.subscribe("Sales")
            owner_inbox = bus.subscribe(OWNER)
            cfg = AgentConfig(role="Sales", company_id=cid, system_prompt="x",
                              inbox=inbox, preferred_model="mock",
                              capabilities={"reasoning": ["mock"]})
            agent = Agent(config=cfg, bus=bus, tasks=tasks, meter=meter, model_client=client)
            await bus.publish(Message.new("OWNER", "Sales", MessageKind.REQUEST, {"title": "Stuck on this"}))
            event = await inbox.get()
            result = await agent.think_and_act(event)
            self.assertTrue(result.task_complete)
            # The OWNER inbox should have a ping
            self.assertEqual(owner_inbox.qsize(), 1)
            ping = owner_inbox.get_nowait()
            self.assertEqual(ping.kind, MessageKind.PING_USER)
            self.assertEqual(ping.body["reason"], "Need help")
            bus.close()
        asyncio.run(go())

    def test_state_persists_across_checkpoints(self):
        async def go():
            td, client, bus, tasks, meter, cid = self._setup()
            # v2.2.137. The role state is written to the folder that
            # actually holds this company's files. This test used to
            # assert a hard-coded "/tmp/agent-corp-data/<cid>/agents/"
            # path -- which does not exist in the deployed product, and
            # which passed here ONLY because a stale file from the old
            # behaviour was still lying on the disk. A test that passes
            # for the wrong reason is worse than no test.
            #
            # So the data root is pointed at this test's own temp dir,
            # and the file is asserted where the resolver says it goes.
            old_data = os.environ.get("AGENT_CORP_DATA")
            os.environ["AGENT_CORP_DATA"] = str(td)
            try:
                client.register("anything", ModelResponse(
                    text=json.dumps({"action": "respond", "message": "ok"}),
                    usage=Usage(10, 10),
                ))
                inbox = bus.subscribe("CEO")
                cfg = AgentConfig(role="CEO", company_id=cid, system_prompt="x",
                                  inbox=inbox, preferred_model="mock",
                                  capabilities={"reasoning": ["mock"]})
                agent = Agent(config=cfg, bus=bus, tasks=tasks, meter=meter, model_client=client)
                agent.state["foo"] = "bar"
                agent.checkpoint()
                # check the on-disk state file
                state_file = td / cid / "agents" / "CEO.json"
                self.assertTrue(state_file.exists(), state_file)
                data = json.loads(state_file.read_text())
                self.assertEqual(data["state"]["foo"], "bar")
            finally:
                if old_data is None:
                    os.environ.pop("AGENT_CORP_DATA", None)
                else:
                    os.environ["AGENT_CORP_DATA"] = old_data
            bus.close()
        asyncio.run(go())


class TestRealModelClientProviderClassification(unittest.TestCase):
    """Pure unit test: verify provider classification + missing-key
    fallback to a structured ping_user response (no network)."""

    def test_classify(self):
        from agentkernel.model_client import RealModelClient
        c = RealModelClient()
        # Don't init cache; just call the method
        self.assertEqual(c._classify("gpt-4o"), "openai")
        self.assertEqual(c._classify("claude-opus-4-8"), "anthropic")
        self.assertEqual(c._classify("gemini-3.1-pro"), "google")
        self.assertEqual(c._classify("minimax-MiniMax-M3"), "minimax")
        self.assertEqual(c._classify("sora-2"), "openai")
        self.assertEqual(c._classify("imagen-3"), "google")

    def test_missing_key_returns_ping_action(self):
        async def go():
            from agentkernel.model_client import RealModelClient
            c = RealModelClient()
            # No env vars set; should return a ping_user action instead of crashing
            os.environ.pop("OPENAI_API_KEY", None)
            os.environ.pop("ANTHROPIC_API_KEY", None)
            os.environ.pop("MINIMAX_API_KEY", None)
            os.environ.pop("GOOGLE_API_KEY", None)
            r = await c.call("claude-opus-4-8", [{"role": "user", "content": "hi"}])
            obj = json.loads(r.text)
            self.assertEqual(obj["action"], "ping_user")
            self.assertIn("anthropic", obj["reason"].lower())
        asyncio.run(go())


class TestToolRegistry(unittest.TestCase):
    def test_builtin_tools_have_schemas(self):
        for t in BUILTIN_TOOLS:
            schema = to_openai_tool_schema(t)
            self.assertEqual(schema["type"], "function")
            self.assertIn("name", schema["function"])
            self.assertIn("description", schema["function"])
            self.assertIn("parameters", schema["function"])

    def test_capability_tools_for_text_role(self):
        tools = capability_tools_for("Copywriter", {"reasoning": ["gpt-4o", "claude-opus-4-8"]})
        names = {t.name for t in tools}
        self.assertIn("text_generate", names)

    def test_capability_tools_for_designer(self):
        tools = capability_tools_for("Designer", {"image": ["gpt-image-2-5"]})
        names = {t.name for t in tools}
        self.assertIn("image_generate", names)

    def test_capability_tools_empty_when_no_caps(self):
        tools = capability_tools_for("COO", {})
        # No capability tools, but BUILTIN_TOOLS are always available
        names = {t.name for t in tools}
        self.assertNotIn("image_generate", names)
        self.assertNotIn("text_generate", names)

    def test_builtin_tools_validate_required_args(self):
        """Every built-in tool should return a graceful error when the
        model omits a required argument, instead of raising KeyError
        and crashing the agent loop."""
        import asyncio

        class Ctx:
            role = "CEO"
            company_id = "test"
            bus = None
            tasks = None
            model_client = None
            on_ping_user = None

        async def go():
            ctx = Ctx()
            for t in BUILTIN_TOOLS:
                if t.name in (
                    "send_message", "read_file", "write_file", "ping_user",
                    "update_task", "create_subtask",
                ):
                    r = await t.fn({}, ctx)
                    self.assertIn(
                        "error", r,
                        f"{t.name}({{}}) should return an error, got {r}",
                    )

        asyncio.run(go())


class TestJobLifecycle(unittest.TestCase):
    """End-to-end: CEO receives job -> quotes -> assigns -> worker -> QC -> delivered."""

    def test_ceo_cfo_worker_qc_happy_path(self):
        async def go():
            td = Path(tempfile.mkdtemp())
            cid = "happy-co"
            (td / cid).mkdir(parents=True, exist_ok=True)
            (td / cid / "company.json").write_text(json.dumps(make_mock_company()))
            bus = MessageBus(td / cid / "messages.jsonl")
            tasks = TaskStore(td / cid / "tasks.json")
            meter = Meter(td / cid / "meter.json")
            client = MockModelClient()
            # The model will be called multiple times in sequence. For each
            # agent, we set a deterministic scenario based on the prompt
            # text the agent sends. The agents get fresh inboxes; we drive
            # the test by manually publishing to those inboxes and calling
            # think_and_act.

            # 1) CEO receives a job, decides to ask CFO for a quote.
            client.register("100 words", ModelResponse(
                text="", tool_calls=[ToolCall(
                    name="send_message", arguments={
                        "to": "CFO", "kind": "request",
                        "body": {"text": "Please quote this job."},
                    })], usage=Usage(40, 30),
            ))
            # 2) CFO responds with a quote (text-only JSON action)
            client.register("quote this", ModelResponse(
                text=json.dumps({"action": "respond", "message": "Quote: $300 real, 2 credits virtual."}),
                usage=Usage(50, 30),
            ))

            ceo_inbox = bus.subscribe("CEO")
            cfo_inbox = bus.subscribe("CFO")
            ceo_cfg = AgentConfig(role="CEO", company_id=cid, system_prompt="x",
                                  inbox=ceo_inbox, preferred_model="mock",
                                  capabilities={"reasoning": ["mock"]})
            cfo_cfg = AgentConfig(role="CFO", company_id=cid, system_prompt="x",
                                  inbox=cfo_inbox, preferred_model="mock",
                                  capabilities={"reasoning": ["mock"]})
            ceo = Agent(ceo_cfg, bus, tasks, meter, client)
            cfo = Agent(cfo_cfg, bus, tasks, meter, client)

            # Owner sends a job to the CEO
            await bus.publish(Message.new("OWNER", "CEO", MessageKind.REQUEST, {
                "title": "Write 100 words", "spec": "Write a 100-word product description."
            }))
            ev = await ceo_inbox.get()
            result = await ceo.think_and_act(ev)
            self.assertTrue(result.task_complete)

            # CFO inbox should have a quote request
            self.assertEqual(cfo_inbox.qsize(), 1)
            quote_req = cfo_inbox.get_nowait()
            self.assertEqual(quote_req.body["text"], "Please quote this job.")

            # CFO processes and sends a response
            result2 = await cfo.think_and_act(quote_req)
            self.assertTrue(result2.task_complete)

            # Meter has accumulated tokens from both agents
            self.assertGreater(meter.total_tokens, 0)
            bus.close()
        asyncio.run(go())


class TestWatchdogAutoDeliver(unittest.TestCase):
    """The watchdog closes tasks that hit max_iterations without an
    explicit update_task(delivered) call, but ONLY if the agent did at
    least one piece of real work (write_file, send_message, run_python,
    update_task, create_subtask). If the agent only reads files, that's
    a real failure and the task should stay non-terminal."""

    def _setup(self, max_iterations: int = 2) -> tuple[Path, MockModelClient, MessageBus, TaskStore, Meter, str, Message, Task]:
        td = Path(tempfile.mkdtemp())
        cid = "watchdog-co"
        (td / cid).mkdir(parents=True, exist_ok=True)
        (td / cid / "company.json").write_text(json.dumps(make_mock_company()))
        bus = MessageBus(td / cid / "messages.jsonl")
        tasks = TaskStore(td / cid / "tasks.json")
        meter = Meter(td / cid / "meter.json")
        client = MockModelClient()
        # Create a task in IN_PROGRESS state with a real id
        from agentkernel.task import Task, TaskState
        t = Task.new(title="write a blog post", spec="100 words on churn", created_by="OWNER")
        t.transition(TaskState.IN_PROGRESS, by="OWNER")
        tasks.save(t)
        # event that points to the task id
        event = Message.new("OWNER", "CEO", MessageKind.REQUEST, {
            "title": "write a blog post",
            "spec": "100 words on churn",
            "task_id": t.id,
        })
        return td, client, bus, tasks, meter, cid, event, t

    def test_watchdog_fires_after_real_work(self):
        """Watchdog auto-deliver was disabled in v3. The CEO must call
        update_task(delivered) explicitly. The v0.4.1 content audit
        catches the real case where state says delivered but the file
        doesn't exist. This test now asserts the task stays in its
        pre-watchdog state when the CEO hits max_iter without an
        explicit close."""
        from agentkernel.task import TaskState
        async def go():
            td, client, bus, tasks, meter, cid, event, t = self._setup(max_iterations=2)
            # The mock will return these responses in order (one per iteration):
            # 1) write_file (real work)
            # 2) read_file (no work)
            # Then max_iterations is hit. The model will then keep looping.
            # We need to give 2 responses total.
            client.register("churn", ModelResponse(
                text="",
                tool_calls=[ToolCall(name="write_file", arguments={
                    "path": "draft.md",
                    "content": "Some draft content about churn.",
                })],
                usage=Usage(20, 30),
            ))
            # 2nd call: read_file (no real work)
            client.register("churn", ModelResponse(
                text="",
                tool_calls=[ToolCall(name="read_file", arguments={"path": "company.json"})],
                usage=Usage(20, 30),
            ))

            inbox = bus.subscribe("CEO")
            cfg = AgentConfig(
                role="CEO", company_id=cid, system_prompt="x",
                inbox=inbox, preferred_model="mock",
                max_iterations=2,
                capabilities={"reasoning": ["mock"]},
            )
            agent = Agent(config=cfg, bus=bus, tasks=tasks, meter=meter, model_client=client)
            agent.current_task_id = t.id
            result = await agent.think_and_act(event)
            # Watchdog is OFF in v3: task should NOT be auto-delivered.
            # The model must explicitly call update_task(delivered).
            self.assertFalse(result.task_complete, "watchdog must NOT auto-deliver in v3")
            t2 = tasks.get(t.id)
            self.assertNotEqual(t2.state, TaskState.DELIVERED,
                                f"v3: must NOT auto-deliver, got {t2.state}")
            bus.close()
        asyncio.run(go())

    def test_watchdog_does_not_fire_on_pure_read_loop(self):
        """Agent reads 2 files then hits max_iter. No real work = no
        fake deliver. The task should stay in IN_PROGRESS."""
        from agentkernel.task import TaskState
        async def go():
            td, client, bus, tasks, meter, cid, event, t = self._setup(max_iterations=2)
            client.register("churn", ModelResponse(
                text="",
                tool_calls=[ToolCall(name="read_file", arguments={"path": "company.json"})],
                usage=Usage(20, 30),
            ))
            client.register("churn", ModelResponse(
                text="",
                tool_calls=[ToolCall(name="read_file", arguments={"path": "tasks.json"})],
                usage=Usage(20, 30),
            ))
            inbox = bus.subscribe("CEO")
            cfg = AgentConfig(
                role="CEO", company_id=cid, system_prompt="x",
                inbox=inbox, preferred_model="mock",
                max_iterations=2,
                capabilities={"reasoning": ["mock"]},
            )
            agent = Agent(config=cfg, bus=bus, tasks=tasks, meter=meter, model_client=client)
            agent.current_task_id = t.id
            result = await agent.think_and_act(event)
            # Watchdog should NOT fire — no real work was done
            self.assertFalse(result.task_complete, "watchdog should NOT fire without real work")
            t2 = tasks.get(t.id)
            self.assertEqual(t2.state, TaskState.IN_PROGRESS,
                             f"expected IN_PROGRESS (no fake deliver), got {t2.state}")
            bus.close()
        asyncio.run(go())


if __name__ == "__main__":
    unittest.main()
