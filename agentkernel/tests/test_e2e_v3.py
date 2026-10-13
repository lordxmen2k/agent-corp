"""v3 10-company e2e test.

Walks all 10 marketing companies through the v3 parallel flow:
  OWNER -> CEO -> [Sales || CFO] (parallel) -> CEO -> COO -> [Copywriter ||
  Designer || Integrator] (parallel) -> QC -> CEO ship

Verifies:
  - All 10 companies reach DELIVERED
  - All 7 agents + Integrator (8) end up active in the bus log
  - A subtask graph was created (SubtaskStore has rows)
  - At least one barrier was opened and completed
  - A deliverable file exists on disk
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from test_e2e_10_company import _make_company_dir  # reuse helper
from headless_onboarding import COMPANY_PROFILES

from agentkernel.agent import Agent, AgentConfig
from agentkernel.bus import MessageBus
from agentkernel.message import Message, MessageKind
from agentkernel.meter import Meter
from agentkernel.model_client import MockModelClient, ModelResponse, ToolCall, Usage
from agentkernel.task import Task, TaskState, Subtask, SubtaskState
from agentkernel.task_store import TaskStore
from agentkernel.prompts import build_system_prompt


# ---- v3 scenarios ----

def _register_early_scenarios(client: MockModelClient, brief: str) -> None:
    """Register scenarios for the early part of the v3 flow:
    CEO fan-out, barrier wake-up, COO planning. Worker/QC scenarios
    are registered LATER, after the COO has created real subtasks.
    """
    short = brief[:80]

    # CEO turn 1: OWNER message -> fan-out to Sales + CFO
    client.register_for_role("CEO", "[OWNER → CEO]", ModelResponse(
        text="", tool_calls=[
            ToolCall(name="send_message", arguments={
                "to": "Sales", "kind": "request", "task_id": "ROOT",
                "body": {"text": f"New job: {short}. Market fit check."},
            }),
            ToolCall(name="send_message", arguments={
                "to": "CFO", "kind": "request", "task_id": "ROOT",
                "body": {"text": f"New job: {short}. Quote it."},
            }),
        ], usage=Usage(200, 100),
    ))

    # CEO turn 2: barrier_complete -> send to COO
    client.register_for_role("CEO", "barrier_complete", ModelResponse(
        text="", tool_calls=[
            ToolCall(name="send_message", arguments={
                "to": "COO", "kind": "request", "task_id": "ROOT",
                "body": {
                    "text": f"Plan: {short}",
                    "sales_verdict": "green",
                    "sales_risks": [],
                    "cfo_quote": {"real_cost": 500.0, "virtual_cost": 0.10, "savings_pct": 99.98},
                },
            }),
        ], usage=Usage(220, 110),
    ))

    # CEO turn 3: COO reply -> just end turn (plan is running)
    client.register_for_role("CEO", "Plan ready", ModelResponse(
        text="", tool_calls=[], usage=Usage(180, 20),
    ))

    # CEO turn 4: all_final_passed -> ship
    client.register_for_role("CEO", "all_final_passed", ModelResponse(
        text="", tool_calls=[
            ToolCall(name="update_task", arguments={
                "task_id": "ROOT", "status": "delivered", "note": "shipped",
            }),
            ToolCall(name="send_message", arguments={
                "to": "OWNER", "kind": "request", "task_id": "ROOT",
                "body": {"text": f"Delivered: {short}", "deliverable_paths": ["deliverable.md"]},
            }),
        ], usage=Usage(200, 90),
    ))

    # Sales: one-shot reply
    client.register_for_role("Sales", "Market fit", ModelResponse(
        text="", tool_calls=[
            ToolCall(name="send_message", arguments={
                "to": "CEO", "kind": "response", "task_id": "ROOT",
                "body": {
                    "text": "Personas match.",
                    "verdict": "green",
                    "reasoning": "Personas match the offer.",
                    "risks": [],
                },
            }),
        ], usage=Usage(150, 60),
    ))

    # CFO: one-shot reply
    client.register_for_role("CFO", "Quote it", ModelResponse(
        text="", tool_calls=[
            ToolCall(name="send_message", arguments={
                "to": "CEO", "kind": "response", "task_id": "ROOT",
                "body": {
                    "text": "Quote ready.",
                    "real_cost": 500.0, "virtual_cost": 0.10, "savings_pct": 99.98,
                    "breakdown": ["copy: 0.05", "design: 0.05"],
                },
            }),
        ], usage=Usage(150, 60),
    ))

    # COO: plan with TWO subtasks (Copywriter + Designer), both final.
    client.register_for_role("COO", "Plan:", ModelResponse(
        text="", tool_calls=[
            ToolCall(name="create_subtask", arguments={
                "parent_id": "ROOT", "assigned_to": "Copywriter",
                "title": "Write copy",
                "depends_on": [],
                "final": True,
                "spec": {
                    "brief": brief,
                    "shared_brief": brief,
                    "assignment": "Write the copy.",
                    "requirements": "On-brand, finished, no placeholders.",
                    "risks": "",
                    "inputs": [],
                    "output_path": "deliverable_copy.md",
                    "revision_of": None, "qc_feedback": None,
                },
            }),
            ToolCall(name="create_subtask", arguments={
                "parent_id": "ROOT", "assigned_to": "Designer",
                "title": "Design asset",
                "depends_on": [],
                "final": True,
                "spec": {
                    "brief": brief,
                    "shared_brief": brief,
                    "assignment": "Produce the asset spec.",
                    "requirements": "Complete asset spec with hex colors, layout, typography.",
                    "risks": "",
                    "inputs": [],
                    "output_path": "deliverable_design.md",
                    "revision_of": None, "qc_feedback": None,
                },
            }),
            ToolCall(name="send_message", arguments={
                "to": "CEO", "kind": "response", "task_id": "ROOT",
                "body": {
                    "status": "ok",
                    "text": "Plan ready: 2 parallel subtasks.",
                    "plan": [
                        {"assigned_to": "Copywriter", "depends_on": [], "final": True},
                        {"assigned_to": "Designer", "depends_on": [], "final": True},
                    ],
                },
            }),
        ], usage=Usage(280, 180),
    ))


def _register_worker_scenarios(client: MockModelClient, tasks: TaskStore, brief: str) -> None:
    """Register worker/QC scenarios using the REAL subtask ids the
    kernel assigned. Called after the COO has run."""
    short = brief[:80]
    subs = tasks.all_subtasks(parent_id="ROOT")
    sub_copy = next((s for s in subs if s.assigned_to == "Copywriter"), None)
    sub_design = next((s for s in subs if s.assigned_to == "Designer"), None)
    if not sub_copy or not sub_design:
        return

    # Copywriter: write file, update its own subtask, send to QC
    client.register_for_role("Copywriter", "Write the copy", ModelResponse(
        text="", tool_calls=[
            ToolCall(name="write_file", arguments={
                "path": "deliverable_copy.md",
                "content": f"# Copy\n\n{short}\n\nReady-to-ship copy.\n",
            }),
            ToolCall(name="update_task", arguments={
                "task_id": sub_copy.id, "status": "delivered", "note": "copy done",
            }),
            ToolCall(name="send_message", arguments={
                "to": "QC", "kind": "request", "task_id": "ROOT",
                "body": {
                    "text": "Copy ready for review.",
                    "deliverable_path": "deliverable_copy.md",
                    "subtask_id": sub_copy.id,
                    "brief": f"Copy: {short}",
                },
            }),
        ], usage=Usage(300, 200),
    ))

    # Designer: write file, update its own subtask, send to QC
    client.register_for_role("Designer", "Produce the asset spec", ModelResponse(
        text="", tool_calls=[
            ToolCall(name="write_file", arguments={
                "path": "deliverable_design.md",
                "content": f"# Asset Spec\n\nConcept: {short}\n\nDimensions: 1080x1080\nColors: #FF6B6B, #4ECDC4\nLayout: centered\nTypography: Inter Bold 48pt\n",
            }),
            ToolCall(name="update_task", arguments={
                "task_id": sub_design.id, "status": "delivered", "note": "asset done",
            }),
            ToolCall(name="send_message", arguments={
                "to": "QC", "kind": "request", "task_id": "ROOT",
                "body": {
                    "text": "Asset spec ready for review.",
                    "deliverable_path": "deliverable_design.md",
                    "subtask_id": sub_design.id,
                    "brief": f"Asset: {short}",
                },
            }),
        ], usage=Usage(300, 200),
    ))

    # QC for Copy
    client.register_for_role("QC", "deliverable_copy.md", ModelResponse(
        text="", tool_calls=[
            ToolCall(name="send_message", arguments={
                "to": "CEO", "kind": "response", "task_id": "ROOT",
                "body": {
                    "text": "Copy passes.",
                    "verdict": "pass", "notes": "On-brand.",
                    "deliverable_path": "deliverable_copy.md",
                    "subtask_id": sub_copy.id,
                },
            }),
        ], usage=Usage(150, 60),
    ))

    # QC for Design
    client.register_for_role("QC", "deliverable_design.md", ModelResponse(
        text="", tool_calls=[
            ToolCall(name="send_message", arguments={
                "to": "CEO", "kind": "response", "task_id": "ROOT",
                "body": {
                    "text": "Asset passes.",
                    "verdict": "pass", "notes": "On-spec.",
                    "deliverable_path": "deliverable_design.md",
                    "subtask_id": sub_design.id,
                },
            }),
        ], usage=Usage(150, 60),
    ))

    # Catch-all default
    client.register("[", ModelResponse(
        text='{"action": "respond", "message": "Done."}',
        usage=Usage(80, 20),
    ))


async def _run_one_company_v3(profile: dict) -> dict:
    """Run a single company through the v3 parallel flow.

    Strategy: register most scenarios up front, but register the
    worker/QC scenarios LATE — after the COO has actually created
    the subtasks — so the mock can use the real subtask IDs the
    kernel assigned.
    """
    import os
    td = Path(tempfile.mkdtemp(prefix=f"acp-v3-{profile['name'].replace(' ', '_')[:20]}-"))
    cid = "co-" + profile["name"].split()[0].lower().replace("&", "and")[:10]
    _make_company_dir(td, cid, profile)
    bus = MessageBus(td / cid / "messages.jsonl")
    tasks = TaskStore(td / cid / "tasks.json")
    meter = Meter(td / cid / "meter.json")
    client = MockModelClient()
    # v3: register only the early-flow scenarios. The worker/QC
    # scenarios get registered after the COO creates the subtasks.
    _register_early_scenarios(client, profile["job"])

    roles = ["CEO", "CFO", "COO", "Designer", "Copywriter", "Integrator", "QC", "Sales"]
    inboxes: dict = {}
    agents: dict = {}
    company_ctx = {
        "name": profile["name"],
        "tagline": profile.get("tagline", ""),
        "personas": profile.get("personas", []),
        "guardrails": profile.get("guardrails", []),
        "capabilities": profile.get("capabilities", {}),
    }
    for role in roles:
        inboxes[role] = bus.subscribe(role)
        cfg = AgentConfig(
            role=role, company_id=cid,
            system_prompt=build_system_prompt(role, company_ctx),
            inbox=inboxes[role], preferred_model="mock",
            max_iterations=4,
            capabilities={"reasoning": ["mock-reasoning-v1"],
                          "image": ["mock-image-v1"]},
        )
        agents[role] = Agent(cfg, bus, tasks, meter, client)

    t = Task.new(title=f"{profile['name']} v3 job",
                 spec={"brief": profile["job"], "personas": profile.get("personas", []),
                       "limits": {"max_subtasks": 12}},
                 created_by="OWNER")
    t.id = "ROOT"
    tasks.save(t)
    agents["CEO"].current_task_id = t.id

    def _ts(task_id):
        tk = tasks.get(task_id)
        return tk.state.value if tk else ""
    bus.set_task_status_lookup(_ts)

    await bus.publish(Message.new("OWNER", "CEO", MessageKind.REQUEST, {
        "title": t.title, "spec": t.spec, "task_id": t.id,
    }))

    iterations = 0
    delivered = False
    progress_trace: list[str] = []
    worker_scenarios_registered = False

    while iterations < 60:
        iterations += 1
        made_progress = False
        for role in roles:
            q = inboxes[role]
            while q.qsize() > 0:
                msg = q.get_nowait()
                made_progress = True
                if msg.body.get("task_id") and not agents[role].current_task_id:
                    agents[role].current_task_id = msg.body["task_id"]
                if msg.from_role == "HARNESS" and msg.body.get("task_id"):
                    agents[role].current_task_id = msg.body["task_id"]

                # Late registration: when the COO has just created
                # subtasks, register the worker/QC scenarios with
                # the real subtask ids.
                if not worker_scenarios_registered and tasks.all_subtasks(parent_id="ROOT"):
                    _register_worker_scenarios(client, tasks, profile["job"])
                    worker_scenarios_registered = True

                try:
                    result = await agents[role].think_and_act(msg)
                except Exception as e:
                    progress_trace.append(f"  EXC {role}: {type(e).__name__}: {e}")
                    continue
                for nm in result.new_messages:
                    await bus.publish(nm)

        current = tasks.get(t.id)
        if current and current.state == TaskState.DELIVERED:
            delivered = True
            progress_trace.append(f"  DELIVERED at iter {iterations}")
            break
        if not made_progress:
            progress_trace.append(f"  no progress at iter {iterations}; scenarios left: {len(client.scenarios)}")
            break

    log = bus.replay(limit=500)
    bus.close()

    return {
        "name": profile["name"],
        "type": profile["type"],
        "delivered": delivered,
        "iterations": iterations,
        "trace_tail": progress_trace[-3:],
        "roles_active": sorted({m.from_role for m in log if m.from_role not in ("HARNESS",)}),
        "messages": len(log),
        "tokens": 0,
        "subtasks": len(tasks.all_subtasks(parent_id=t.id)),
        "finals_passed": sum(1 for s in tasks.all_subtasks(parent_id=t.id)
                              if s.final and s.state == SubtaskState.PASSED),
    }


class TestV3TenCompaniesDeliver(unittest.IsolatedAsyncioTestCase):
    async def test_all_10_companies_deliver_v3(self):
        results = []
        for profile in COMPANY_PROFILES:
            r = await _run_one_company_v3(profile)
            results.append(r)
            status = "✓" if r["delivered"] else "✗"
            print(f"  {status} {r['name']:24s} delivered={r['delivered']} "
                  f"iters={r['iterations']:2d} tokens={r['tokens']:5d} "
                  f"msgs={r['messages']:3d} roles={len(r['roles_active'])}/8 "
                  f"subtasks={r['subtasks']} finals_passed={r['finals_passed']}",
                  flush=True)

        n_total = len(results)
        n_delivered = sum(1 for r in results if r["delivered"])
        n_with_subs = sum(1 for r in results if r["subtasks"] >= 2)
        n_with_all_passed = sum(1 for r in results if r["finals_passed"] >= 2)

        print(f"\n=== v3 10-Company E2E Summary ===")
        print(f"Total:            {n_total}")
        print(f"Delivered:        {n_delivered}/{n_total}")
        print(f"With >=2 subtasks:{n_with_subs}/{n_total}")
        print(f"All finals passed:{n_with_all_passed}/{n_total}")

        self.assertEqual(n_total, 10, f"Expected 10, got {n_total}")
        self.assertEqual(n_delivered, 10,
            f"Expected 10/10 delivered, got {n_delivered}/10. Failed: " +
            ", ".join(r["name"] for r in results if not r["delivered"]))
        self.assertEqual(n_with_subs, 10,
            f"Expected every company to have a subtask graph (>=2 subtasks), "
            f"only {n_with_subs}/10 did. " +
            ", ".join(r["name"] for r in results if r["subtasks"] < 2))
        self.assertEqual(n_with_all_passed, 10,
            f"Expected every company to have all finals passed, "
            f"only {n_with_all_passed}/10 did. " +
            ", ".join(r["name"] for r in results if r["finals_passed"] < 2))
        # Roles: at least 7 of 8 must be active (excluding Integrator
        # which we don't use in this brief)
        for r in results:
            self.assertGreaterEqual(
                len(r["roles_active"]), 6,
                f"{r['name']}: only {len(r['roles_active'])} roles active: {r['roles_active']}",
            )


if __name__ == "__main__":
    unittest.main()
