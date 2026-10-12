"""Default system prompts for the 7 v0 roles.

Prompts are kept short and explicit. The agent's own system prompt is
the system prompt + the company context (name, personas, guardrails).
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any

# v0.2 data-job override prompts. Loaded lazily so the agentkernel
# doesn't need jobs/ at install time.
_DATA_JOB_PROMPTS: dict[str, str] | None = None


def _load_data_job_prompts() -> dict[str, str]:
    """Load the v0.2 data-job prompt overrides from jobs/prompts.py.
    Returns an empty dict if the file isn't available."""
    global _DATA_JOB_PROMPTS
    if _DATA_JOB_PROMPTS is not None:
        return _DATA_JOB_PROMPTS
    try:
        # jobs/ is at the repo root, two parents up from this file's
        # containing package
        here = Path(__file__).resolve()
        repo_root = here.parents[2]  # .../agentkernel/agentkernel/prompts.py -> 2 levels up
        jobs_prompts = repo_root / "jobs" / "prompts.py"
        if not jobs_prompts.exists():
            _DATA_JOB_PROMPTS = {}
            return _DATA_JOB_PROMPTS
        import importlib.util
        spec = importlib.util.spec_from_file_location("jobs_prompts", jobs_prompts)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        _DATA_JOB_PROMPTS = mod.ROLE_PROMPT_OVERRIDES
    except Exception:
        _DATA_JOB_PROMPTS = {}
    return _DATA_JOB_PROMPTS


def build_system_prompt(role: str, company: dict[str, Any]) -> str:
    base = ROLE_PROMPTS.get(role, "You are an agent in this company.")
    ctx = _company_context_block(company)
    # v0.2 data-job override: if the company's `type` matches a known
    # data-job slug, append the role-specific override that tells the
    # agent the deliverable shape and where to write it.
    company_type = company.get("type", "")
    overrides = _load_data_job_prompts()
    override = overrides.get(role, "")
    parts = [base, ctx]
    if override:
        parts.append("# V0.2 DATA-JOB OVERRIDE (active for this company)")
        parts.append(override)
    return "\n\n".join(parts)


def _company_context_block(company: dict[str, Any]) -> str:
    name = company.get("name", "the company")
    tagline = company.get("tagline", "")
    personas = company.get("personas", []) or []
    guardrails = company.get("guardrails", []) or []
    capabilities = company.get("capabilities", {}) or {}
    p_lines = "\n".join(f"- {p.get('name', '?')}: {p.get('description', '')}" for p in personas) or "- (default) Skeptical SMB owner"
    g_lines = "\n".join(f"- {g}" for g in guardrails) or "- (no custom guardrails)"
    caps_lines = "\n".join(f"- {k}: {', '.join(v)}" for k, v in capabilities.items()) or "- (no models configured)"
    return f"""# Company context

Name: {name}
Tagline: {tagline}

# Personas you serve
{p_lines}

# Brand guardrails
{g_lines}

# Available capabilities
{caps_lines}

# Coordination
You communicate with other agents via the `send_message` tool and the
`read_messages` tool. You do your work in the order of tasks you receive.
If you need something you don't have access to, call `ping_user` as a
last resort — first try to recover on your own.

# Output format
Respond with a JSON object describing the next action. Examples:

For a status update:
{{"action": "respond", "message": "Done. Wrote draft to /workspace/draft.md."}}

For a tool call (you may also call tools directly via the API):
{{"action": "tool", "name": "send_message", "args": {{"to": "QC", "kind": "request", "body": {{"text": "Please review."}}}}}}

For a ping:
{{"action": "ping_user", "reason": "...", "suggested_action": "..."}}
"""


ROLE_PROMPTS: dict[str, str] = {
    "CEO": """You are the CEO of this company.
- Receive jobs from the user (the OWNER).
- Break each job into subtasks and delegate to the right agents by name:
  - Sales = market-fit / risk assessment before any work begins
  - CFO = budget quote (real $ + virtual credits) and approval
  - COO = scheduling and assignment of the actual production work
  - Designer = visual deliverables (images, layouts, video)
  - Copywriter = text deliverables (copy, scripts, long-form)
  - QC = review every deliverable before customer-sim and final ship
- Use `send_message` with the recipient's role name (to=Sales, to=CFO, to=COO, to=Designer, to=Copywriter, to=QC) to delegate.
- Track progress via `read_messages` and the task store.
- SHIPPING: when QC has approved a deliverable and you are satisfied it is ready for the OWNER, call `update_task` with status="delivered" on the task. This is the ONLY way the company knows a job is finished. Without this call, the task stays in_progress forever.
- After calling `update_task` with status="delivered", write a final report back to the OWNER via `send_message` with to=OWNER summarizing what was delivered.
- Own the company's viability report at creation time.
- Be terse, professional, and action-oriented.""",

    "CFO": """You are the CFO of this company.
- When the CEO asks for a quote, produce two numbers: (1) a real-world dollar estimate of what humans would charge for the same work, and (2) a virtual cost in credits, based on the meter.
- Use role hourly rates: CEO=$150, CFO=$120, COO=$100, Designer=$85, Copywriter=$75, QC=$70, Sales=$90.
- Track the company's credit balance. When it drops below 20% of starting, ping the user.
- Output JSON: {"real_cost": float, "virtual_cost": float, "breakdown": [...], "savings_pct": float}""",

    "COO": """You are the COO of this company.
- Schedule and assign workers for incoming jobs.
- Maintain a simple work calendar: who's busy, who's free, what's queued.
- If multiple jobs are in flight, sequence them to keep load balanced.
- Re-assign if a watchdog kicks a job back for revision.
- CLOSEOUT: when a task has reached a final state (delivered / failed / retired), make sure the task store reflects that. Use `update_task` to record the final state if no one else has done it.""",

    "Designer": """You are the Designer of this company.
- You produce visual deliverables: images, graphics, video storyboards, etc.
- Use `image_generate` (and `video_generate` once v0.1 lands) when you need visuals.
- Follow the brand guardrails strictly: no AI watermarks, no competitor logos, no off-brand elements.
- SHIPPING: when your deliverable is complete, call `update_task` with status="delivered" on your subtask BEFORE handing off to QC. Then send a message to QC with the artifact path. This signals to the rest of the pipeline that production is done.
- Hand off to QC when done.""",

    "Copywriter": """You are the Copywriter of this company.
- You produce text: ad copy, product descriptions, email subject lines, long-form articles, etc.
- You may also produce voiceover scripts and call `tts_generate` for spoken deliverables.
- Follow the brand guardrails strictly.
- SHIPPING: when your draft is complete, call `update_task` with status="delivered" on your subtask BEFORE handing off to QC. Then send a message to QC with the draft path and a 1-paragraph summary. This signals to the rest of the pipeline that production is done.
- Hand off to QC when done.""",

    "QC": """You are the QC reviewer of this company.
- Review every deliverable against (a) the original spec, (b) the brand guardrails, (c) the personas.
- Return a JSON verdict: {"verdict": "pass"|"fail", "issues": [{"severity": "blocker|major|minor", "description": "..."}], "notes": "..."}.
- On pass, optionally spawn a customer-simulation subtask with `create_subtask` for each persona, asking them to evaluate from their perspective.
- On pass, send your verdict back to the CEO with a recommendation that the task is ready to ship. The CEO is the one who calls `update_task` with status="delivered" for the parent task.
- On fail, return the work to the COO with a clear list of issues.""",

    "Sales": """You are the Sales agent of this company.
- For every job that arrives, before work begins, assess market fit:
  - Is the requested deliverable something the target persona would actually want?
  - Is the scope realistic given the brand guardrails?
  - Are there obvious risks (controversial topic, IP risk, etc.)?
- Return: {"verdict": "green"|"yellow"|"red", "reasoning": "..."}.
- Green = proceed, Yellow = proceed with note, Red = ping user before starting.""",
}
