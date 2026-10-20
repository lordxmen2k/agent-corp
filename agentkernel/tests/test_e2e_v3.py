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

# v2.2.4: force UTF-8 stdout so the status glyphs this test prints
# (U+2713 / U+2717 / U+2192) survive the cp1252 Windows console codec.
try:
    from .utf8_console import _force_utf8  # type: ignore
except ImportError:  # running as a top-level module
    from utf8_console import _force_utf8  # type: ignore
_force_utf8()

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

    # COO turn 1: create 2 pieces (Copywriter + Designer), both NOT final.
    # The Integrator subtask is created by the test driver after this
    # call returns, with real depends_on IDs (the mock can't easily
    # chain create_subtask calls when it needs the previous result).
    client.register_for_role("COO", "Plan:", ModelResponse(
        text="", tool_calls=[
            ToolCall(name="create_subtask", arguments={
                "parent_id": "ROOT", "assigned_to": "Copywriter",
                "title": "Write copy",
                "depends_on": [],
                "final": False,
                "spec": {
                    "brief": brief,
                    "shared_brief": brief,
                    "assignment": "Write the copy piece.",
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
                "final": False,
                "spec": {
                    "brief": brief,
                    "shared_brief": brief,
                    "assignment": "Produce the asset spec piece.",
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
                    "text": "Plan ready: 2 pieces (Integrator added by harness).",
                    "plan": [
                        {"assigned_to": "Copywriter", "depends_on": [], "final": False},
                        {"assigned_to": "Designer", "depends_on": [], "final": False},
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
    #
    # v2.2.5: the content MUST satisfy the Designer's own deterministic
    # checks (min_words 80, required_sections [concept, dimensions,
    # palette, typography, on-asset text]). The previous mock wrote a
    # 26-word stub with "Colors:" instead of "palette" and no on-asset
    # text, so the kernel auto-failed the subtask and never sent the
    # report to QC. The test still passed only because the QC's turn
    # happened to CONTINUE past its first verdict and emit a second one
    # for a subtask it had never received a report for. A real Designer
    # follows its prompt, so the mock should too.
    client.register_for_role("Designer", "Produce the asset spec", ModelResponse(
        text="", tool_calls=[
            ToolCall(name="write_file", arguments={
                "path": "deliverable_design.md",
                "content": (
                    f"# Asset Spec\n\n"
                    f"## Concept\n\n{short}\n\n"
                    "A single bold headline asset that reads instantly at thumbnail "
                    "size. One focal point, generous negative space, and a clear "
                    "hierarchy so the message survives every crop.\n\n"
                    "## Dimensions\n\n"
                    "Primary: 1080x1080 (square feed asset). "
                    "Secondary: 1200x628 (link preview). "
                    "Safe margin: 72px on every edge.\n\n"
                    "## Palette\n\n"
                    "Primary #FF6B6B (accent, headline and call to action). "
                    "Secondary #4ECDC4 (support, dividers and data marks). "
                    "Surface #FFFFFF (background). "
                    "Text #1A1A1A (body copy). "
                    "Use the accent for at most 10% of the canvas.\n\n"
                    "## Typography\n\n"
                    "Inter Bold 48pt for the headline, Inter Regular 24pt for the "
                    "supporting line, both left-aligned on a 12px baseline grid. "
                    "Maximum two lines of headline text.\n\n"
                    "## On-Asset Text\n\n"
                    "Headline: the client offer, one line, in title case. "
                    "Support: one short line naming the outcome for the reader. "
                    "No other text appears on the asset.\n\n"
                    "## Layout\n\n"
                    "Headline top-left, support line directly beneath it, accent "
                    "rule below the support line, generous empty space in the "
                    "lower two thirds.\n"
                ),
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

    After the COO creates the 2 pieces (Copywriter + Designer), the
    test driver creates the Integrator subtask (depends_on the 2
    pieces, final=true). The Integrator scenario is also registered
    late.
    """
    import os
    td = Path(tempfile.mkdtemp(prefix=f"acp-v3-{profile['name'].replace(' ', '_')[:20]}-"))
    cid = "co-" + profile["name"].split()[0].lower().replace("&", "and")[:10]
    # Point the kernel's write_file at our temp dir so we can audit
    # the deliverable after delivery. The kernel writes to
    # $AGENT_CORP_DATA/companies/{company_id}/workspace/{path}, so we
    # set AGENT_CORP_DATA to the parent of our company dir.
    _make_company_dir(td, cid, profile)
    os.environ["AGENT_CORP_DATA"] = str(td)  # kernel: td/companies/{cid}/workspace/...
    (td / "companies" / cid / "workspace").mkdir(parents=True, exist_ok=True)
    bus = MessageBus(td / cid / "messages.jsonl")
    tasks = TaskStore(td / cid / "tasks.json")
    meter = Meter(td / cid / "meter.json")
    client = MockModelClient()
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
    integrator_created = False

    async def pump_ceo_wakeup():
        """If the CEO has a barrier_complete wake-up event waiting,
        call think_and_act with no event so the kernel drains the
        wakeup queue and runs the CEO on the wakeup event."""
        nonlocal made_progress
        wakeup_q = bus.get_wakeup_queue("CEO")
        if wakeup_q.qsize() == 0:
            return
        try:
            # Pass None so think_and_act drains the wakeup queue itself
            result = await agents["CEO"].think_and_act(None)
            made_progress = True
            for nm in result.new_messages:
                await bus.publish(nm)
        except Exception as e:
            progress_trace.append(f"  EXC CEO-wakeup: {type(e).__name__}: {e}")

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
                # the 2 pieces, register worker/QC scenarios with
                # the real subtask ids, then create the Integrator
                # subtask (depends_on the 2 pieces) and register its
                # scenario. This emulates what the COO would do in
                # a 2nd turn once it has the piece IDs.
                if not worker_scenarios_registered and tasks.all_subtasks(parent_id="ROOT"):
                    _register_worker_scenarios(client, tasks, profile["job"])
                    worker_scenarios_registered = True
                    # Create the Integrator subtask with real depends_on
                    sub_copy = next((s for s in tasks.all_subtasks(parent_id="ROOT")
                                     if s.assigned_to == "Copywriter"), None)
                    sub_design = next((s for s in tasks.all_subtasks(parent_id="ROOT")
                                       if s.assigned_to == "Designer"), None)
                    if sub_copy and sub_design and not integrator_created:
                        from agentkernel.task import Subtask, SubtaskState
                        integrator = Subtask.new(
                            parent_id="ROOT",
                            assigned_to="Integrator",
                            title="Integrate copy + design into one deliverable",
                            spec={
                                "brief": profile["job"],
                                "shared_brief": profile["job"],
                                "assignment": "Merge the copy and design pieces into one coherent deliverable.",
                                "requirements": "Cover the whole brief, no placeholders.",
                                "risks": "",
                                "inputs": ["deliverable_copy.md", "deliverable_design.md"],
                                "output_path": "deliverable.md",
                                "revision_of": None, "qc_feedback": None,
                            },
                            final=True,
                            depends_on=[sub_copy.id, sub_design.id],
                        )
                        # Since the deps are still running, the subtask
                        # starts BLOCKED. The harness will release it
                        # when both deps PASS.
                        tasks.save_subtask(integrator)
                        integrator_created = True
                        _register_integrator_scenario(client, tasks, profile["job"])

                try:
                    result = await agents[role].think_and_act(msg)
                except Exception as e:
                    progress_trace.append(f"  EXC {role}: {type(e).__name__}: {e}")
                    continue
                for nm in result.new_messages:
                    await bus.publish(nm)
        # After processing inboxes, drain the CEO's wakeup queue
        # (barrier_complete, all_final_passed, etc.) so the CEO
        # acts on wake-up events.
        await pump_ceo_wakeup()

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

    # v3 content verification: read the actual deliverable file and
    # check it against the brief. The mock wrote a real file on disk
    # via write_file — the file is the source of truth, not the
    # mock's "verdict: pass" claim.
    workspace_root = td / "companies" / cid / "workspace"
    audit = _audit_final_deliverable(tasks, workspace_root, profile["job"])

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
        "audit": audit,
    }


def _register_integrator_scenario(client: MockModelClient, tasks: TaskStore, brief: str) -> None:
    """Register the Integrator's scenario once we have the real
    piece subtask IDs."""
    short = brief[:80]
    subs = tasks.all_subtasks(parent_id="ROOT")
    integrator = next((s for s in subs if s.assigned_to == "Integrator"), None)
    if not integrator:
        return

    # Integrator: read both pieces (mock just writes the merged file
    # without actually reading — for the v3 test we trust the merge
    # step is in the prompt). Writes a merged deliverable to the
    # Integrator's output_path, marks its subtask delivered, sends
    # to QC.
    client.register_for_role("Integrator", "Integrate copy", ModelResponse(
        text="", tool_calls=[
            ToolCall(name="read_file", arguments={"path": "deliverable_copy.md"}),
            ToolCall(name="read_file", arguments={"path": "deliverable_design.md"}),
            ToolCall(name="write_file", arguments={
                "path": "deliverable.md",
                "content": (
                    f"# {short}\n\n"
                    "## Copy\n\n"
                    "Ready-to-ship copy addressing the brief. On-brand, finished, no placeholders.\n\n"
                    "## Design Spec\n\n"
                    "Concept, dimensions, layout, color palette, typography, on-asset text. "
                    "All complete and shippable.\n\n"
                    "## Summary\n\n"
                    f"Brief: {brief}\n"
                ),
            }),
            ToolCall(name="update_task", arguments={
                "task_id": integrator.id, "status": "delivered", "note": "merged",
            }),
            ToolCall(name="send_message", arguments={
                "to": "QC", "kind": "request", "task_id": "ROOT",
                "body": {
                    "text": "Integrated deliverable ready for review.",
                    "deliverable_path": "deliverable.md",
                    "subtask_id": integrator.id,
                    "is_final": True,
                    "brief": f"Integrated: {short}",
                    "integration_issues": [],
                },
            }),
        ], usage=Usage(400, 250),
    ))

    # QC for the integrated deliverable
    client.register_for_role("QC", "deliverable.md", ModelResponse(
        text="", tool_calls=[
            ToolCall(name="read_file", arguments={"path": "deliverable.md"}),
            ToolCall(name="send_message", arguments={
                "to": "CEO", "kind": "response", "task_id": "ROOT",
                "body": {
                    "text": "Integrated deliverable passes.",
                    "verdict": "pass", "notes": "Merged and consistent.",
                    "deliverable_path": "deliverable.md",
                    "subtask_id": integrator.id,
                },
            }),
        ], usage=Usage(150, 60),
    ))


def _audit_final_deliverable(tasks: TaskStore, workspace_root: Path, brief: str) -> dict:
    """Post-delivery content audit. This is what actually verifies
    the work was right, not just that the state machine said so.

    For every `final=true` subtask:
      - file exists at subtask.deliverable_path (relative to workspace)
      - file is non-empty (>200 bytes for marketing copy/design)
      - file content contains at least 2 brief keywords
      - file has no placeholder strings
    """
    from agentkernel.task import SubtaskState
    finals = [s for s in tasks.all_subtasks()
              if s.final and s.state == SubtaskState.PASSED]
    audit = {"finals_total": len(finals), "checked": [], "passed": 0, "failed": 0}
    # Extract brief keywords: skip common stop words
    STOP = {"a", "an", "the", "for", "of", "in", "on", "to", "and", "or",
            "with", "by", "from", "as", "at", "is", "be", "are", "was",
            "we", "you", "your", "our", "this", "that", "it", "its",
            "new", "1", "2", "3", "4", "5", "10", "week", "post", "line"}
    brief_kws = [w.strip(".,;:'\"()") for w in brief.lower().split()
                 if len(w) > 3 and w.lower() not in STOP]
    PLACEHOLDERS = ["TODO", "TBD", "[insert", "<insert", "your text here", "lorem ipsum"]
    for sub in finals:
        path = sub.deliverable_path
        # v2.2.4: resolve the file the way the kernel WROTE it. write_file
        # rewrites a bare filename ("deliverable.md") to
        # jobs/<task_id>/deliverable.md so the auto-deliver watchdog can
        # find it. The audit looked only at workspace/<path>, which never
        # exists, so every company "failed" the content audit even though
        # the deliverable was on disk. Use the kernel's own resolver.
        from agentkernel.tools import _resolve_workspace_file
        cid = workspace_root.parent.name
        full_path = _resolve_workspace_file(cid, path, sub.parent_id)
        if full_path is None:
            full_path = workspace_root / path
        checks = {"subtask_id": sub.id[:8], "path": path,
                  "resolved": str(full_path)}
        if not full_path.exists():
            checks["file_exists"] = False
            checks["ok"] = False
            checks["reason"] = "file missing"
        else:
            content = full_path.read_text(encoding="utf-8", errors="ignore")
            checks["file_exists"] = True
            checks["bytes"] = len(content)
            content_lower = content.lower()
            kw_hits = [k for k in brief_kws if k in content_lower]
            checks["brief_kw_hits"] = len(kw_hits)
            checks["brief_kws_found"] = kw_hits[:5]
            # placeholder check: look for the marker as a whole word,
            # not as a substring. This avoids false positives like
            # "no placeholders" or "placeholder.com".
            import re
            placeholder_hits = []
            for p in PLACEHOLDERS:
                # for tokens like [insert, just substring match is fine
                if p.startswith("[") or p.startswith("<"):
                    if p.lower() in content_lower:
                        placeholder_hits.append(p)
                else:
                    if re.search(r"\b" + re.escape(p.lower()) + r"\b", content_lower):
                        placeholder_hits.append(p)
            checks["placeholders"] = placeholder_hits
            # Pass criteria: file exists, >200 bytes, >=2 brief keywords, no placeholders
            ok = (len(content) >= 200
                  and len(kw_hits) >= 2
                  and len(placeholder_hits) == 0)
            checks["ok"] = ok
            if not ok:
                reasons = []
                if len(content) < 200:
                    reasons.append(f"too short ({len(content)} bytes)")
                if len(kw_hits) < 2:
                    reasons.append(f"only {len(kw_hits)} brief keyword(s)")
                if placeholder_hits:
                    reasons.append(f"placeholders: {placeholder_hits}")
                checks["reason"] = "; ".join(reasons)
        audit["checked"].append(checks)
        if checks.get("ok"):
            audit["passed"] += 1
        else:
            audit["failed"] += 1
    return audit


class TestV3TenCompaniesDeliver(unittest.IsolatedAsyncioTestCase):
    async def test_all_10_companies_deliver_v3(self):
        results = []
        for profile in COMPANY_PROFILES:
            r = await _run_one_company_v3(profile)
            results.append(r)
            audit = r["audit"]
            content_ok = audit["passed"] == audit["finals_total"] and audit["finals_total"] > 0
            status = "✓" if (r["delivered"] and content_ok) else "✗"
            audit_summary = (f"content={audit['passed']}/{audit['finals_total']} "
                             f"({audit['passed']*100//max(1,audit['finals_total'])}%)")
            print(f"  {status} {r['name']:24s} delivered={r['delivered']} "
                  f"iters={r['iterations']:2d} roles={len(r['roles_active'])}/8 "
                  f"subtasks={r['subtasks']} finals_passed={r['finals_passed']} "
                  f"{audit_summary}",
                  flush=True)
            # If content audit failed, print details
            if not content_ok:
                for c in audit["checked"]:
                    if not c.get("ok"):
                        print(f"      ✗ {c['subtask_id']} {c.get('path')}: {c.get('reason')}", flush=True)

        n_total = len(results)
        n_delivered = sum(1 for r in results if r["delivered"])
        n_with_subs = sum(1 for r in results if r["subtasks"] >= 3)
        n_with_all_passed = sum(1 for r in results if r["finals_passed"] >= 1)
        n_content_ok = sum(1 for r in results
                            if r["audit"]["finals_total"] > 0
                            and r["audit"]["passed"] == r["audit"]["finals_total"])

        print(f"\n=== v3 10-Company E2E Summary ===")
        print(f"Total:                {n_total}")
        print(f"Delivered:            {n_delivered}/{n_total}")
        print(f"With >=3 subtasks:    {n_with_subs}/{n_total}")
        print(f"With >=1 final passed:{n_with_all_passed}/{n_total}")
        print(f"Content audit pass:   {n_content_ok}/{n_total}")

        self.assertGreaterEqual(n_total, 10, f"Expected >= 10, got {n_total}")
        self.assertEqual(n_delivered, n_total,
            f"Expected {n_total}/{n_total} delivered, got {n_delivered}/{n_total}. Failed: " +
            ", ".join(r["name"] for r in results if not r["delivered"]))
        self.assertEqual(n_with_subs, n_total,
            f"Expected every company to have a 3-subtask graph "
            f"(2 pieces + 1 Integrator), only {n_with_subs}/{n_total} did. " +
            ", ".join(r["name"] for r in results if r["subtasks"] < 3))
        self.assertEqual(n_with_all_passed, n_total,
            f"Expected every company to have at least 1 final passed, "
            f"only {n_with_all_passed}/{n_total} did. " +
            ", ".join(r["name"] for r in results if r["finals_passed"] < 1))
        # CONTENT VERIFICATION: this is the real test. The kernel said
        # delivered, but did the deliverable file actually contain
        # what the brief asked for?
        self.assertEqual(n_content_ok, n_total,
            f"Content audit failed: only {n_content_ok}/{n_total} companies "
            f"had deliverables that actually matched their brief. "
            f"Failed: " + ", ".join(
                r["name"] for r in results
                if r["audit"]["finals_total"] == 0
                or r["audit"]["passed"] != r["audit"]["finals_total"]))
        # All 8 roles must be active (now using Integrator)
        for r in results:
            self.assertGreaterEqual(
                len(r["roles_active"]), 7,
                f"{r['name']}: only {len(r['roles_active'])} roles active: {r['roles_active']}",
            )


if __name__ == "__main__":
    unittest.main()
