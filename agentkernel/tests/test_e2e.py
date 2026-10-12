"""End-to-end test: walk a job through the full 7-agent kernel.

This is as close to a live test as we can get without a working model
API key. It exercises all 7 agents, the message bus, the task state
machine, the meter, the ReAct loop, the tool registry, and the
watchdog gating (Sales -> COO -> Workers -> QC -> CEO).

The MockModelClient drives each agent's response with deterministic
scenarios registered per-agent role. The test driver pumps messages
through the bus until the job reaches DELIVERED.
"""
from __future__ import annotations

import asyncio
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel.agent import Agent, AgentConfig
from agentkernel.bus import MessageBus
from agentkernel.message import Message, MessageKind, OWNER
from agentkernel.meter import Meter, Usage
from agentkernel.model_client import MockModelClient, ModelResponse, ToolCall
from agentkernel.task import Task, TaskState
from agentkernel.task_store import TaskStore


def _set(client, role, match, response):
    client.register_for_role(role, match, response)


def _make_company(td, cid):
    v = td / cid
    v.mkdir(parents=True, exist_ok=True)
    (v / "company.json").write_text(json.dumps({
        "id": cid, "name": "E2E Co", "tagline": "End-to-end test co",
        "type": "marketing_agency",
        "personas": [{"name": "Skeptical SMB owner", "description": "Watches every dollar"}],
        "guardrails": ["no competitor logos", "no AI watermarks"],
        "capabilities": {"reasoning": ["mock-reasoning-v1"], "image": ["mock-image-v1"]},
    }))
    return v


class TestEndToEnd(unittest.TestCase):

    def test_full_job_lifecycle_through_7_agents(self):
        async def go():
            td = Path(tempfile.mkdtemp(prefix="acp-e2e-"))
            cid = "e2e-co"
            _make_company(td, cid)
            bus = MessageBus(td / cid / "messages.jsonl")
            tasks = TaskStore(td / cid / "tasks.json")
            meter = Meter(td / cid / "meter.json")
            client = MockModelClient()

            # ---- Scenario wiring (role-specific) ----
            # CEO
            _set(client, "CEO", "[OWNER → CEO]", ModelResponse(
                text="", tool_calls=[ToolCall(name="send_message", arguments={
                    "to": "CFO", "kind": "request",
                    "body": {"text": "Please quote this job."}
                })], usage=Usage(200, 80),
            ))
            _set(client, "CEO", "[CFO → CEO]", ModelResponse(
                text="", tool_calls=[ToolCall(name="send_message", arguments={
                    "to": "Sales", "kind": "request",
                    "body": {"text": "Market fit check on the job."}
                })], usage=Usage(220, 90),
            ))
            _set(client, "CEO", "[Sales → CEO]", ModelResponse(
                text="", tool_calls=[ToolCall(name="send_message", arguments={
                    "to": "COO", "kind": "request",
                    "body": {"text": "Please assign this job. Sales approved."}
                })], usage=Usage(140, 60),
            ))
            _set(client, "CEO", "deliverable", ModelResponse(
                text="", tool_calls=[
                    ToolCall(name="update_task", arguments={
                        "task_id": "ROOT", "status": "delivered", "note": "delivered"
                    }),
                    ToolCall(name="send_message", arguments={
                        "to": "OWNER", "kind": "request",
                        "body": {"text": "Job delivered: 100 words + hero image, both passed QC."}
                    }),
                ], usage=Usage(250, 130),
            ))

            # CFO
            _set(client, "CFO", "Please quote this job", ModelResponse(
                text="", tool_calls=[ToolCall(name="send_message", arguments={
                    "to": "CEO", "kind": "response",
                    "body": {"real_cost": 300.0, "virtual_cost": 0.05, "savings_pct": 99.98}
                })], usage=Usage(180, 120),
            ))

            # Sales
            _set(client, "Sales", "Market fit", ModelResponse(
                text="", tool_calls=[ToolCall(name="send_message", arguments={
                    "to": "CEO", "kind": "response",
                    "body": {"verdict": "green", "reasoning": "SMB owners want this."}
                })], usage=Usage(180, 90),
            ))

            # COO
            _set(client, "COO", "Please assign this job", ModelResponse(
                text="", tool_calls=[
                    ToolCall(name="create_subtask", arguments={
                        "parent_id": "ROOT", "assigned_to": "Copywriter",
                        "title": "Write 100 words",
                        "spec": {"text": "Write 100 words for an eco bamboo bottle."}
                    }),
                    ToolCall(name="create_subtask", arguments={
                        "parent_id": "ROOT", "assigned_to": "Designer",
                        "title": "Design hero image",
                        "spec": {"text": "Generate hero image for the product."}
                    }),
                ], usage=Usage(220, 110),
            ))

            # Copywriter
            _set(client, "Copywriter", "[COO → Copywriter]", ModelResponse(
                text="", tool_calls=[ToolCall(name="send_message", arguments={
                    "to": "QC", "kind": "request",
                    "body": {"text": "Copy draft: 'Sip sustainably with our eco bamboo bottle.'"}
                })], usage=Usage(300, 200),
            ))

            # Designer
            _set(client, "Designer", "[COO → Designer]", ModelResponse(
                text="", tool_calls=[ToolCall(name="send_message", arguments={
                    "to": "QC", "kind": "request",
                    "body": {"text": "Hero image: <placeholder PNG>"}
                })], usage=Usage(280, 180),
            ))

            # QC
            _set(client, "QC", "[Copywriter → QC]", ModelResponse(
                text="", tool_calls=[ToolCall(name="send_message", arguments={
                    "to": "CEO", "kind": "request",
                    "body": {"verdict": "pass", "deliverable": "copy",
                             "notes": "Copy meets brand voice."}
                })], usage=Usage(200, 110),
            ))
            _set(client, "QC", "[Designer → QC]", ModelResponse(
                text="", tool_calls=[ToolCall(name="send_message", arguments={
                    "to": "CEO", "kind": "request",
                    "body": {"verdict": "pass", "deliverable": "image",
                             "notes": "Image is on-brand."}
                })], usage=Usage(200, 110),
            ))

            # ---- Spawn 7 agents ----
            roles = ["CEO", "CFO", "COO", "Designer", "Copywriter", "QC", "Sales"]
            inboxes: dict[str, asyncio.Queue[Message]] = {}
            agents: dict[str, Agent] = {}
            for role in roles:
                inboxes[role] = bus.subscribe(role)
                cfg = AgentConfig(
                    role=role, company_id=cid, system_prompt="",
                    inbox=inboxes[role], preferred_model="mock",
                    capabilities={"reasoning": ["mock-reasoning-v1"],
                                  "image": ["mock-image-v1"]},
                )
                agents[role] = Agent(cfg, bus, tasks, meter, client)

            # ---- Submit the job (OWNER -> CEO) ----
            t = Task.new(title="Write 100 words",
                        spec={"text": "Write 100 words for an eco bamboo bottle."},
                        created_by="OWNER")
            t.id = "ROOT"
            tasks.save(t)
            await bus.publish(Message.new("OWNER", "CEO", MessageKind.REQUEST, {
                "title": "Submit a job",
                "spec": t.spec,
                "task_id": t.id,
            }))

            # ---- Drive the kernel until DELIVERED or no progress ----
            iterations = 0
            delivered = False
            trace = []
            while iterations < 40:
                iterations += 1
                made_progress = False
                for role in roles:
                    q = inboxes[role]
                    if q.qsize() == 0:
                        continue
                    msg = q.get_nowait()
                    made_progress = True
                    trace.append(f"iter {iterations:02d} {role:11s} <- {msg.from_role:8s} {msg.kind.value}")
                    result = await agents[role].think_and_act(msg)
                    trace.append(f"               -> task_complete={result.task_complete} new_msgs={len(result.new_messages)} tokens={meter.total_tokens}")
                    for nm in result.new_messages:
                        await bus.publish(nm)
                current = tasks.get(t.id)
                if current and current.state == TaskState.DELIVERED:
                    delivered = True
                    trace.append(f"=== DELIVERED at iter {iterations} ===")
                    break
                if not made_progress:
                    sizes = {r: inboxes[r].qsize() for r in roles}
                    trace.append(f"=== No progress at iter {iterations}, breaking ===")
                    trace.append(f"    inbox sizes: {sizes}")
                    trace.append(f"    scenarios left: {len(client.scenarios)}")
                    for i, sc in enumerate(client.scenarios):
                        trace.append(f"      [{i}] role={sc.get('role')!r} match={sc['match']!r}")
                    break

            print(f"\n=== E2E Trace ({len(trace)} lines) ===")
            for line in trace:
                print(line)
            log = bus.replay(limit=500)
            from_set = sorted({m.from_role for m in log})
            print(f"\n=== Final State ===")
            print(f"Task: {t.id} state={tasks.get(t.id).state.value if tasks.get(t.id) else '?'}")
            print(f"Total tokens: {meter.total_tokens}")
            print(f"Roles that sent messages: {from_set}")
            print(f"Total messages in log: {len(log)}")
            bus.close()

            # ---- Assertions ----
            self.assertTrue(delivered,
                           f"Task should be DELIVERED, got {tasks.get(t.id).state.value if tasks.get(t.id) else '?'}")
            self.assertGreater(meter.total_tokens, 0,
                               "Meter should have recorded tokens from the 7 agents")
            for role in roles:
                self.assertIn(role, from_set, f"Role {role} never sent a message")
            self.assertIn("OWNER", from_set, "OWNER should have sent the job submission")
        asyncio.run(go())


if __name__ == "__main__":
    unittest.main()
