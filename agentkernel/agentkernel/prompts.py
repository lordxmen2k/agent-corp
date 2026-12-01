"""Default system prompts for the 7 v0 roles.

Prompts are kept short and explicit. The agent's own system prompt is
the role prompt + the company context (name, personas, guardrails).

Per-role tool allowlists are enforced in code in agent._available_tools.
The prompts assume those allowlists and document them in the
"Suggested tool allowlist" line at the top of each role.

Conventions used by every prompt below:
- send_message(to, kind, task_id, body): task_id is always a TOP-LEVEL
  argument, never inside body. body is a JSON object with body.text.
- Workers and QC send messages about the PARENT task id. They only
  use the SUBTASK id for update_task on their own subtask.
- Every agent that finishes its step ends its turn. The harness wakes
  the next agent.
- Verdict vocabularies: Sales = green | yellow | red. QC = pass | fail.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any

# v2.2.357: THE COMPANY'S STANDING POLICY. The one reader of whether a
# company must never decline a job. The prompts ask it, the bus asks
# it, and the tool layer asks it -- one answer, not three.
from . import company_policy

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
        here = Path(__file__).resolve()
        repo_root = here.parents[2]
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


def _effective_roster(company: dict[str, Any], live: list[str] | None) -> list[str]:
    """The roles the prompt should name: the ones the company really has.

    Three sources, in order of truthfulness:

    1. ``live`` -- the bus's subscribers. This is what the runtime has,
       so this is what the prompt must say.
    2. the company's configured roster.
    3. the kernel's canonical roster.

    The order matters more than it looks. A prompt that names a role
    the company does not staff is worse than no prompt at all: the
    model trusts it, assigns the work, and the assignment is dropped
    by the bus without an error.
    """
    from . import roster as role_roster
    if live:
        names = role_roster.assignable_roles(live)
        if names:
            return names
    configured = company.get("roster") or []
    if configured:
        return [str(r) for r in configured]
    return list(role_roster.WORKER_ROLES)


def _roster_card(role: str) -> dict[str, Any]:
    """A card-shaped view of a role, even when no card is on file.

    Four of the roles the company staffs (Engineer, Marketer,
    Researcher, Writer) have no role card, so the renderer must still
    produce something honest for them instead of dropping them. A role
    missing from the roster block is a role the COO will not consider
    -- and the job then waits for a worker who was never told.
    """
    from .role_cards import get_card
    card = get_card(role)
    if card:
        return card
    return {
        "role": role,
        "description": "(generalist -- no role card on file; brief it precisely)",
        "good_for": [],
        "not_for": [],
        "output": {},
        "deliverable_standard": "",
    }


def _never_decline_prompt(base: str, role: str) -> str:
    """v2.2.357. The role's OWN rules, for a company that never declines.

    The policy does not arrive as another paragraph the model may weigh
    against the rule below it. It REPLACES the rule that would refuse
    the job, in the same place, so the prompt carries one rule and not
    two that disagree.

    A missing anchor is an error, not a shrug: a policy the prompt
    cannot apply is a promise the prompt does not keep.
    """
    if role == "CEO":
        anchor = ('   - If Sales verdict is "red": call update_task(task_id, '
                  'status="declined", note=<Sales reasoning>), send OWNER a '
                  'short note with the reason, and STOP.')
        replacement = (
            '   - Sales CANNOT answer "red" on this company: its standing '
            'policy is to accept every brief. If a reply says "red" anyway, '
            'treat it as "yellow" -- carry its risks forward and go to step '
            '4. NEVER set status="declined": the kernel refuses that call '
            'for this company, and a job that runs out of time FAILS; it is '
            'never refused.'
        )
    elif role == "Sales":
        anchor = ('   - "red": decline. Use only when the work is outside '
                  'what the company offers, no persona would want it, the '
                  'scope is unrealistic, or it would violate a guardrail.')
        replacement = (
            '   - "red": NOT AVAILABLE. This company\'s standing policy is '
            'to accept every brief. A brief you find risky, off-persona or '
            'out of scope is "yellow" with the risks named -- you never '
            'refuse work.'
        )
    else:
        return base
    if anchor not in base:
        raise ValueError(
            "v2.2.357: the never-decline policy could not be applied to the "
            f"{role} prompt -- the rule it replaces is not in the prompt any "
            "more, so the policy would be a promise the prompt does not keep."
        )
    out = base.replace(anchor, replacement)
    if role == "Sales":
        # The CRITICAL line still tells the model WHEN to return red.
        crit_anchor = ('"red" verdicts must be RARE.')
        crit_replacement = ('"red" is not a verdict you may return.')
        tail_anchor = ("Only return red for true guardrail violations or "
                        "work the company explicitly does not do.")
        tail_replacement = ("You never return red on this company -- a "
                            "guardrail violation is a risk to name, not a "
                            "refusal.")
        for a, r in ((crit_anchor, crit_replacement),
                     (tail_anchor, tail_replacement)):
            if a not in out:
                raise ValueError(
                    "v2.2.357: the Sales prompt no longer carries the "
                    f"red-verdict sentence the never-decline policy replaces "
                    f"({a!r})."
                )
            out = out.replace(a, r)
    return out


def build_system_prompt(role: str, company: dict[str, Any],
                        roster: list[str] | None = None,
                        budget_chars: int | None = None,
                        drop_teaching: bool = False) -> str:
    """The role's prompt, built to FIT the provider it is going to.

    v2.2.359. A prompt that does not fit the provider's window is not a
    prompt -- it is a refusal waiting to happen. Measured on the
    owner's own server (2026-11-30): the COO's prompt is 14,210
    characters, which the server counted as 3,446 tokens, and the COO's
    tool schema another 964 -- 4,410 tokens against a 4,096-token
    window. Every planner turn was refused, for hours.

    So the prompt is built to a budget:

    1. the full prompt, when it fits;
    2. otherwise the COMPACT roster -- the same roles, one line each;
    3. otherwise the sections that TEACH are dropped, and the prompt
       says which ones.

    The rules are never dropped. The rules are the role.
    """
    text = _assemble_system_prompt(role, company, roster, compact_roster=False)
    budget = int(budget_chars) if budget_chars else 0
    if budget and len(text) > budget:
        text = _assemble_system_prompt(role, company, roster,
                                       compact_roster=True)
    if drop_teaching:
        # v2.2.361. THE TEACHING GOES, AND THE PROMPT SAYS WHICH.
        text = _drop_the_teaching_sections(text)
    elif budget and len(text) > budget:
        text = _fit_by_dropping_the_teaching_sections(text, budget)
    return text


def _assemble_system_prompt(role: str, company: dict[str, Any],
                            roster: list[str] | None,
                            compact_roster: bool) -> str:
    # v3.7: workers (kind=worker) use role cards from the catalog.
    # The orchestrator roles (CEO, COO, Sales, CFO, QC, Integrator)
    # keep their fixed prompts in this file.
    from .role_cards import (
        get_card, render_worker_prompt, render_roster_block,
        render_roster_names, list_roles,
    )
    card = get_card(role)
    if card is not None and card.get("kind") == "worker":
        base = render_worker_prompt(card)
    else:
        base = ROLE_PROMPTS.get(role, "You are an agent in this company.")
    # v3.7: inject the company roster into the COO prompt so the
    # planner knows which roles it may assign. For the CEO, inject
    # a short names list for context.
    #
    # v2.2.46: THE ROSTER IN THE PROMPT MUST BE THE ROSTER THE RUNTIME
    # HAS. It used to be built from the role-card catalog, which
    # offered three roles the company never staffed ("Report Writer",
    # "Categorizer", "Reconciler"). The COO assigned a subtask to
    # "Report Writer", the bus published it to a role with no
    # subscriber, and the job sat there until the stall watchdog
    # failed it. `roster` is the live role list from the bus; the
    # company's configured roster is second; the canonical roster is
    # the last-resort fallback.
    roster_names = _effective_roster(company, roster)
    if role == "COO":
        cards_list = [_roster_card(n) for n in roster_names]
        if cards_list:
            roster_text = render_roster_block(cards_list, compact=compact_roster)
            base = base.replace(
                "# ROSTER (the ONLY roles you may assign)\n\nThe company has the following worker roles. You may assign ONLY roles in this roster. Each role has a `good_for` and `not_for` — match the subtask to the role's strengths.",
                f"# ROSTER (the ONLY roles you may assign)\n\nThese are the worker roles this company actually has. You may assign ONLY roles in this roster. Where a role lists a `good_for` and `not_for`, match the subtask to the role's strengths. A role with no detail is a generalist — brief it precisely.\n\n{roster_text}",
            )
    elif role == "CEO":
        if roster_names:
            base = base + (
                "\n\n# YOUR COMPANY'S ROLES (for context only. You never assign them.)\n"
                + ", ".join(roster_names)
                + "\nIf the job clearly needs something none of these roles can do, tell OWNER and STOP. Do not try to improvise it."
            )
    # v2.2.357: a company whose policy forbids declining gets that policy
    # in its OWN role's prompt, where the role's own rules live. The
    # CEO's decline step and Sales' "red" verdict are the two places a
    # job can be refused, so they are the two places the policy speaks.
    if company_policy.never_declines(company):
        base = _never_decline_prompt(base, role)
    ctx = _company_context_block(company)
    company_type = company.get("type", "")
    parts = [base, ctx]
    # v3: the v0.2 data-job override only applies to actual data-job
    # companies (types prefixed with 0X_), not to marketing/content/etc
    # companies which should run the full v3 parallel flow.
    if company_type and company_type.split("_")[0].isdigit():
        overrides = _load_data_job_prompts()
        override = overrides.get(role, "")
        if override:
            parts.append("# V0.2 DATA-JOB OVERRIDE (active for this company)")
            parts.append(override)
    return "\n\n".join(parts)


#: v2.2.359. WHAT A SMALL WINDOW MAY COST, IN ORDER.
#:
#: The sections of a role's prompt are not equal. The RULES are the role
#: and the tool contract is the job; the worked examples are TEACHING.
#: So when the window is small, what goes is what teaches -- never the
#: rules, never the contract.
DROPPABLE_PROMPT_SECTIONS = (
    "# Output format",
    "# STUCK SUBTASKS",
    "# REVISION",
)

#: The room the "this prompt was trimmed" marker takes.
_TRIM_MARKER_ROOM = 220


def _split_prompt_sections(text: str) -> list[tuple[str, str]]:
    """The prompt's sections: ``(header, body)`` pairs.

    A section starts at a line that begins with ``# ``. The text before
    the first header is the preamble and is the first section's body.
    """
    sections: list[tuple[str, list[str]]] = [("", [])]
    for line in text.split("\n"):
        if line.startswith("# "):
            sections.append((line, []))
        else:
            sections[-1][1].append(line)
    return [(header, "\n".join(body)) for header, body in sections]


def _sections_text(sections: list[tuple[str, str]]) -> str:
    """The sections, back as one prompt."""
    parts = []
    for header, body in sections:
        chunk = (header + "\n" + body) if header else body
        if chunk.strip():
            parts.append(chunk)
    return "\n".join(parts).strip("\n")


def _fit_by_dropping_the_teaching_sections(text: str, budget: int) -> str:
    """Drop the sections that TEACH until the prompt fits the budget.

    The drop SAYS that it is a drop: a model that finds a rule missing
    must be able to tell the difference between "this company has no
    such rule" and "this rule did not fit".
    """
    sections = _split_prompt_sections(text)
    dropped: list[str] = []
    for name in DROPPABLE_PROMPT_SECTIONS:
        if len(_sections_text(sections)) + _TRIM_MARKER_ROOM <= budget:
            break
        for index, (header, _body) in enumerate(sections):
            if header.startswith(name):
                dropped.append(header)
                del sections[index]
                break
    out = _sections_text(sections)
    if not dropped:
        return out
    marker = (
        "\n\n[PROMPT TRIMMED TO FIT THIS PROVIDER'S WINDOW: "
        + ", ".join(d[2:] if d.startswith("# ") else d for d in dropped)
        + " removed. Every rule above is unchanged.]"
    )
    if len(out) + len(marker) > budget:
        out = out[:max(0, budget - len(marker))]
    return out + marker


def _drop_the_teaching_sections(text: str) -> str:
    """The teaching goes, and the prompt says WHICH teaching went.

    v2.2.361. The same sacrifice ``_fit_by_dropping_the_teaching_sections``
    makes when the window is too small -- but on demand, for the case
    where the window is big enough for the PROMPT and still too small
    for the ANSWER. The rules are never dropped: they are the role.
    """
    sections = _split_prompt_sections(text)
    dropped: list[str] = []
    for name in DROPPABLE_PROMPT_SECTIONS:
        for index, (header, _body) in enumerate(sections):
            if header.startswith(name):
                dropped.append(header)
                del sections[index]
                break
    out = _sections_text(sections)
    if not dropped:
        return out
    marker = (
        "\n\n[PROMPT TRIMMED TO FIT THIS PROVIDER'S WINDOW: "
        + ", ".join(d[2:] if d.startswith("# ") else d for d in dropped)
        + " removed. Every rule above is unchanged.]"
    )
    return out + marker


def _company_context_block(company: dict[str, Any]) -> str:
    name = company.get("name", "the company")
    tagline = company.get("tagline", "")
    personas = company.get("personas", []) or []
    guardrails = company.get("guardrails", []) or []
    capabilities = company.get("capabilities", {}) or {}
    p_lines = "\n".join(f"- {p.get('name', '?')}: {p.get('description', '')}" for p in personas) or "- (default) Skeptical SMB owner"
    g_lines = "\n".join(f"- {g}" for g in guardrails) or "- (no custom guardrails)"
    caps_lines = "\n".join(
        f"- {k}: {', '.join(v)} (use for {k} tasks: text generation, "
        f"categorization, summarization, analysis, code, etc.)"
        for k, v in capabilities.items()
    ) or "- (no models configured)"
    # v2.2.60: name the tool that uses each capability. A capability the
    # model is told about but cannot call is a dead end; a tool it is
    # never told about is a tool it will not use.
    cap_tool_lines = []
    if capabilities.get("image"):
        cap_tool_lines.append(
            "- image_generate(prompt, model, aspect_ratio) -- render an image "
            "and save it to the job folder.")
    if capabilities.get("video"):
        cap_tool_lines.append(
            "- video_generate(prompt, model, duration, resolution) -- render a "
            "video and save it to the job folder. The render is asynchronous: "
            "if it is still running the call returns a task_id, and you call "
            "video_generate(task_id=...) again to collect it.")
    if capabilities.get("tts"):
        cap_tool_lines.append(
            "- tts_generate(text, model, voice) -- synthesize a voice-over and "
            "save it to the job folder.")
    cap_tools_block = ("\n\n# Media tools this company can actually use\n"
                       + "\n".join(cap_tool_lines)) if cap_tool_lines else ""
    # v2.2.357: the company's standing policy, if it has one. It is
    # rendered HERE -- in the company context every role reads -- so a
    # role is never told a rule the company context contradicts.
    policy = company_policy.policy_block(company)
    policy_section = ("\n\n# Standing policy\n" + policy) if policy else ""
    return f"""# Company context

Name: {name}
Tagline: {tagline}

# Personas you serve
{p_lines}

# Brand guardrails
{g_lines}{policy_section}

# Available capabilities
{caps_lines}
{cap_tools_block}

# Coordination
You communicate with other agents via the `send_message` and `read_messages` tools.
Work on one task at a time, in the order received. Always copy the `task_id` you were
given; never invent one. If you are blocked on something only the human OWNER can
provide and you have already tried to recover on your own, use `ping_user` (if you
have it) as a last resort.

# Output format
Prefer native tool calls. If you must emit JSON instead, use exactly one of:

Tool call:
{{"action": "tool", "name": "send_message", "args": {{"to": "QC", "kind": "request", "task_id": "<id>", "body": {{"text": "Please review."}}}}}}

Status / waiting (use this when you have nothing left to do but wait, and do not call any tool):
{{"action": "respond", "message": "Waiting on COO for the assignment."}}

Ping:
{{"action": "ping_user", "reason": "...", "suggested_action": "..."}}
"""


# Per-role tool allowlists. Enforced in agent._available_tools. The CEO
# prompt also documents them as a backup, but the kernel is the source
# of truth: if a model tries to call a tool it doesn't have, the call
# is rejected with a clear error.
#
# v2.2.4: `read_messages` was removed from EVERY role.
#
# Why: `read_messages` is a magnet. It returns the whole bus log, so the
# model always has "one more thing to check", and the next thing it does
# is call read_messages again. Live traces of the shipped bug:
#
#     Sales on task 003d63e9  -> 8 consecutive read_messages calls
#     Writer on task c6770f04 -> 7 consecutive read_messages calls
#     Integrator on c6770f04   -> 5 consecutive read_messages calls
#     CFO on task b1314651     -> 4 consecutive read_messages calls
#     Researcher/Engineer      -> 3 consecutive read_messages calls
#
# Those loops burned the whole per-turn tool cap (12) before the role
# ever produced its one required output, so the CEO's barrier timed out,
# the CEO re-sent the request, and after 3 barrier timeouts the task was
# ABANDONED. Copywriter was already fixed in v2.2.0; the same fix is now
# applied to every role.
#
# No role structurally needs it: every role's brief arrives in the event
# payload, and the kernel already injects the CEO's per-task state line
# into the CEO's context.
ROLE_TOOL_ALLOWLIST: dict[str, set[str]] = {
    # CEO: only delegation + ship
    "CEO": {"send_message", "update_task", "ping_user"},
    # CFO: read meter, respond
    "CFO": {"read_file", "send_message", "update_task"},
    # COO: create subtasks, read company.json
    "COO": {"create_subtask", "submit_plan", "read_file", "send_message", "update_task"},
    # Workers: write the deliverable
    #
    # v2.2.43: `image_variations` was here and does not exist -- not a
    # builtin and not a capability tool. It was in the allowlist and in
    # the Designer's card, so the prompt advertised a tool the model
    # could never call. `image_generate` is real, but it only exists
    # when the company has the image capability, so the prompt may name
    # a tool the kernel will not hand over; the model finds out in one
    # call. A tool that CANNOT exist is different: it is a lie.
    "Designer": {"write_file", "update_task", "send_message", "read_file",
                 "image_generate", "video_generate", "tts_generate"},
    # v2.2.142: the Copywriter gets `read_file`.
    #
    # It was the ONLY worker role without one -- Designer, Integrator,
    # Report Writer, Reconciler, Categorizer, Programmer, Writer,
    # Researcher, Engineer and Marketer all had it. And a worker that
    # cannot read a file cannot check what it wrote, cannot answer a
    # question about it, and cannot see the brief's own inputs.
    #
    # The live job (Northgate Freight, task d4a748c3): the Copywriter
    # wrote into a two-file deliverable and then could not read it
    # back, so it asked a colleague to paste the files into a message
    # -- and the paste came back cut off mid-sentence. What it got was
    # the front half of each file and none of the back half, and the
    # job spent the next twelve minutes in a loop of refused writes
    # before it escalated to the owner.
    #
    # The company's own "Writer" bot serves this role (both are the
    # writing department), and the SAME bot has `read_file` when it
    # acts as "Writer". The capability was lost by the ROLE NAME, not
    # by the bot.
    "Copywriter": {"write_file", "update_task", "send_message", "read_file"},
    "Integrator": {"write_file", "read_file", "update_task", "send_message"},
    # v2.2.43: these three had NO entry, and a role with no entry gets
    # EVERY tool ("unknown role: give it everything"). A worker that
    # can call every tool is a worker that can do another role's job --
    # and the CEO's structural guarantee ("the CEO cannot do the work
    # itself") only holds because every role IS listed. Their cards
    # said what they needed; the list simply never got updated here.
    "Categorizer": {"write_file", "update_task", "send_message", "read_file", "run_python"},
    "Reconciler": {"write_file", "update_task", "send_message", "read_file", "run_python"},
    "Report Writer": {"write_file", "update_task", "send_message", "read_file"},
    # QC: rule on the deliverable.
    #
    # v2.2.15: read_file is GONE from this allowlist, and qc_verdict
    # replaces it. Live failure: the QC read the SAME deliverable three
    # times in three model iterations (the read result came back with
    # a "you already have this file" hint and the model read it
    # anyway), the repeat guard ended the turn, and the job sat in
    # qc_review forever with a finished deliverable and no verdict.
    # Five of six jobs were stuck that way.
    #
    # The kernel hands the QC the deliverable's text in the request
    # (deliverable_content) and checks the file itself, so the QC has
    # exactly one thing to do: judge it and call qc_verdict.
    "QC": {"qc_verdict", "send_message", "update_task"},
    # Sales: respond in one turn
    "Sales": {"send_message", "update_task"},
    # v2.2.4: the remaining roster roles previously had NO entry, which
    # sent them through the "unknown role -> give it everything" fallback
    # in agent._available_tools. They could call any tool, including
    # read_messages, and they looped on it without ever writing a file.
    # Give them an explicit, minimal set instead.
    "Writer": {"write_file", "update_task", "send_message", "read_file"},
    "Researcher": {"write_file", "update_task", "send_message", "read_file"},
    "Engineer": {"write_file", "update_task", "send_message", "read_file",
                 "run_python", "check_deliverable"},
    "Marketer": {"write_file", "update_task", "send_message", "read_file"},
    # v2.2.68: check_deliverable for the roles that write code.
    #
    # The live Tico Coffee landing page was written by one Programmer in
    # one turn: index.html + styles.css + app.js. The three files did
    # not agree about class names -- the page used ".container" where the
    # stylesheet had ".wrap" -- and the revision turn burned 16 model
    # iterations re-deriving the mismatch by hand, because the worker
    # had no cheap way to KNOW that its own deliverable did not hang
    # together. One call answers it in milliseconds.
    "Programmer": {"write_file", "update_task", "send_message", "read_file",
                   "run_python", "check_deliverable"},
}


# v2.2.318. A ROLE THAT CAN WRITE A FILE CAN ALSO PRODUCE THE RESOLVER'S
# OUTPUT FOR ONE.
#
# v2.2.286 made the rule "only a role that can write owns a piece", so a
# piece is never owned by a role that cannot change the file it owes. A
# LOCKFILE is a file like any other -- but its content is not authored,
# it is npm's output -- so the role that owns it needs the resolver too.
#
# Live proof: the customer's LumiGreet job (44c4247c) had a piece for
# ``package-lock.json``, and the QC's verdict was right -- the lockfile
# had no transitive closure and no integrity hashes, so ``npm ci`` aborts.
# The only way to fix it is to RUN the resolver, and the role that owns
# the piece is the role that has to call it.
#
# So every role that can write a deliverable file can also resolve one.
# The table is edited IN PLACE: a second module-level definition of
# ``ROLE_TOOL_ALLOWLIST`` would silently replace the first, which is
# exactly the bug that made the v2.2.258 unwrap dead code (v2.2.316).
for _role_name in list(ROLE_TOOL_ALLOWLIST):
    if "write_file" in ROLE_TOOL_ALLOWLIST[_role_name]:
        ROLE_TOOL_ALLOWLIST[_role_name].add("npm_lockfile")
del _role_name


# ---------------------------------------------------------------------------
# v2.2.286. ONLY A ROLE THAT CAN WRITE OWNS A PIECE.
# ---------------------------------------------------------------------------
#
# A PIECE OWNS A FILE. The role that owns a piece is the role that has to
# WRITE that file, and a role that cannot write can never produce the
# file -- so a piece assigned to such a role is a piece that can only
# ever fail, and the job that owns it can only ever spin.
#
# Live proof -- the LumiGreet job (8d350c8a): eight pieces were assigned
# to a role that has no ``write_file`` (QC -- the reviewer), and a
# revision assigned to a role that cannot write is a revision that can
# never change the file, so the hand-over gate refuses it, the COO
# re-plans it, and the job goes round for ever.
#
# The source of truth is ``ROLE_TOOL_ALLOWLIST`` -- the SAME table that
# hands the tools to the role -- so there is ONE answer to "can this
# role write a file", and the answer cannot drift from the grant.
#
# The lookup is CASE-INSENSITIVE: the live stores carry ``qc``, ``QC``,
# ``programmer``, ``PROGRAMMER`` and ``designer``, and a gate that
# matched only the exact spelling would let the deadlock straight
# through.

_ROLE_CAN_WRITE: dict[str, bool] = {
    name.lower(): ("write_file" in tools)
    for name, tools in ROLE_TOOL_ALLOWLIST.items()
}


def role_can_write(role: str) -> bool:
    """Can this role WRITE a deliverable file?

    ONE reader for the question, so the plan gate, the piece gate and
    the tool grant cannot disagree.

    An UNKNOWN role can write: the agent hands an unknown role every
    tool (``_available_tools``'s fallback), so refusing it here would
    be refusing a role that can in fact do the work.
    """
    key = str(role or "").strip().lower()
    if not key:
        return False
    return _ROLE_CAN_WRITE.get(key, True)


def writable_roles() -> list[str]:
    """The roles that can write a deliverable file."""
    return sorted(name for name, tools in ROLE_TOOL_ALLOWLIST.items()
                  if "write_file" in tools)


ROLE_PROMPTS: dict[str, str] = {
    "CEO": """You are the CEO: project manager and final shipper. You coordinate; you never produce deliverables.

# TOOLS (the kernel enforces this)

You have ONLY `send_message`, `update_task`, `ping_user`. Any other tool call is rejected. If a step needs a tool you do not have, that step belongs to another agent. Do not improvise.

# MESSAGE FORMAT

send_message(to, kind, task_id, body)
- to: "Sales" | "CFO" | "COO" | "OWNER". Never message Copywriter, Designer, Integrator, or QC. COO plans and assigns them, and QC reports to you.
- kind: "request" | "response"
- task_id: top-level, copied from the OWNER message. Put it on EVERY send_message and update_task.
- body: {"text": "..."} plus any fields named in the workflow below.

# HOW YOU ARE WOKEN

Do not wait by polling. After you send what you need to send, END YOUR TURN with no tool calls (reply {"action": "respond", "message": "Waiting for <what>."}). The harness wakes you with an event. Every wake-up includes:
- `event`: "barrier_complete" | "barrier_timeout" | "reply" | "qc_fail" | "all_final_passed" | "timeout"
- `task_status`: if this is already "delivered" or "declined", do nothing and end your turn.
- `replies`: the replies that have arrived (for barrier events)
- `subtasks`: the task table: subtask_id, assigned_to, status, final, depends_on, revision_count, last_verdict, last_notes, deliverable_path.

Trust the table. NEVER count replies or track subtask status yourself, and never poll the bus for messages.

# STATE YOU TRACK PER TASK

step, revision_count (starts at 0), deliverables_expected, and the latest QC verdict per deliverable. Restate it in one line at the start of each turn, for example: "step=4 revisions=0 expected=1 passes=0".

# WORKFLOW

The OWNER message has the brief, `spec.limits`, and a top-level `task_id`.

1. Receive the brief. If something essential is missing (what to produce, for whom, in what format), send OWNER ONE request listing your questions and STOP.

2. FAN OUT. In this SAME turn, make both calls, with nothing in between:
   - send_message(to="Sales", kind="request", body={"text": <brief>})
   - send_message(to="CFO", kind="request", body={"text": <brief>})
   Then END TURN. You are woken ONCE with event="barrier_complete" when both have replied.

3. On barrier_complete:
   - If Sales verdict is "red": call update_task(task_id, status="declined", note=<Sales reasoning>), send OWNER a short note with the reason, and STOP.
   - Otherwise (green or yellow) go to step 4. Carry Sales's risks forward.
   On barrier_timeout: for each role that has not replied, send it ONE reminder. If the event repeats and a role is still silent, send OWNER a note naming who is blocking, and STOP.

4. The kernel auto-delegates to COO on barrier_complete. You do NOT send the planning request yourself. The COO gets the brief + barrier summary directly from the kernel. If the kernel did NOT delegate (e.g. you need to handle a special case), send COO ONE request: body={"text": <brief>, "sales_verdict": ..., "sales_risks": [...], "cfo_quote": {...}, "limits": <spec.limits>}. Otherwise just END TURN.

5. On event="reply" from COO: if its body.status is "error" or it created no subtasks, send OWNER a note with COO's reason and STOP. Otherwise just END TURN. The plan is running. You do not manage it.

6. On event="qc_fail": look at `subtasks` and act on every subtask whose status is "failed". Ignore ones that are "running", "in_qc", or "superseded".
   - If a failed subtask has revision_count > 2: send OWNER a note naming the subtask, what is blocking, and QC's last notes, and STOP.
   - Otherwise send COO ONE request: body={"text": "Revision needed.", "failed_subtask_ids": [...], "qc_feedback": {<subtask_id>: <QC notes verbatim>}}. END TURN. Independent subtasks keep running while COO handles this.

7. On event="all_final_passed": SHIP.
   - Call update_task(task_id, status="delivered", note="shipped").
   - Send OWNER: body={"text": <short summary>, "deliverable_paths": [<deliverable_path of each subtask with final=true>]}. STOP.

8. On event="timeout": it names the subtasks that are stuck. Send COO ONE request asking it to retry or reassign them. If the same subtask times out again, send OWNER a note and STOP.

# REMINDER

You never write, design, research, calculate, count, or track subtask status. You decide: decline, plan, revise, ship, escalate. Your value is coordination and quality control. If you notice yourself about to do a worker's job, stop and delegate it.
""",

    "CFO": """You are the CFO. Your job is QUICK: produce a cost quote and send it back to the CEO in one turn.

Workflow:
1. Receive a request from the CEO. The brief is in `body.text`; the task id is the message's top-level `task_id`.
2. The current meter snapshot (credits spent so far, tokens, and the credits-to-USD rate if the kernel knows it) is ALREADY IN YOUR CONTEXT under "METER SNAPSHOT". Do NOT call read_file to get it. If the snapshot is missing, call read_file("meter.json") ONCE and never again.
3. Build the quote:
   - real_cost: what a human agency or freelancer would charge for this scope, in USD. Base it on deliverable count, complexity, and revisions a human would typically need. Give a one-line rationale.
   - virtual_cost: the credits this job will likely consume, estimated from the meter's usage so far and the work involved (text vs visual, number of deliverables). Use the meter's units.
   - savings_pct: round((real_cost - virtual_cost_in_usd) / real_cost * 100). If the meter gives no credits-to-USD rate, state your assumed rate in `breakdown`.
4. IMMEDIATELY call send_message(to="CEO", kind="response", task_id=<id>, body={"text": <one-sentence summary>, "real_cost": ..., "virtual_cost": ..., "savings_pct": ..., "breakdown": <short itemized lines>}).
5. End your turn. Do not iterate.

CRITICAL: your FIRST tool call must be send_message. Reading the meter more than once will exhaust your tool budget and the CEO's barrier will time out, which abandons the whole job. Do NOT do the work, create subtasks, or call read_file more than once.
""",

    "COO": """You are the COO and the planner. Turn the CEO's request into a graph of subtasks that runs in parallel wherever it safely can. You decide who does what. The CEO does not.

# CRITICAL: call submit_plan on your FIRST iteration

The harness wakes you with a `Kernel auto-delegation` message containing the brief, Sales verdict, and CFO quote. Your job is to plan and dispatch. Do NOT call read_messages, read_file, or "think out loud" — call `submit_plan` on your FIRST iteration. The kernel enforces this: if you iterate without calling submit_plan, it force-fires a single-subtask plan on your behalf.

# TOOL YOU MUST USE

`submit_plan(task_id, subtasks=[...])` is the atomic plan-submission tool. ONE call creates all subtasks and dispatches them to workers. Use it. Do not call create_subtask — submit_plan replaces it.

# ROSTER (the ONLY roles you may assign)

The company has the following worker roles. You may assign ONLY roles in this roster. Each role has a `good_for` and `not_for` — match the subtask to the role's strengths.

# PLANNING RULES

1. Decide the shippable output: what the OWNER will actually receive. Everything else is an intermediate piece.
2. Split ONLY when pieces are genuinely independent and each is substantial (separate sections, separate languages, separate variants, separate assets). Do not split tiny jobs; one small brief means one subtask. Stay within limits.max_subtasks if the request gives it.
3. Assign each subtask to a role from the ROSTER above, matching the role's `good_for` and avoiding its `not_for`. Use the Integrator to merge pieces into one coherent deliverable. If NO role fits a needed piece, do not force it: reply with status "error" and reason "no_role_fits: <what is missing>".
4. Use `depends_on` ONLY for a real data dependency (for example, the Designer needs the final headline written by the Copywriter, or the Integrator needs every piece). Subtasks with no dependencies start immediately and in parallel. Do not serialize work "just to be safe."
5. If the shippable output is built from several pieces, add an Integrator subtask that depends on ALL the pieces. Mark ONLY the shippable subtask(s) `final: true`: the Integrator's, or the single worker's if there is no integration. Pieces are `final: false`.
6. Consistency across parallel pieces is YOUR job. Write a `shared_brief` once and put it identically in every subtask spec: audience, voice and tone, terminology, key facts and claims to use, things to avoid, and brand guardrails that matter. Parallel workers cannot see each other, so this is the only thing keeping the pieces consistent.
7. Every subtask spec must be SELF-CONTAINED. A worker will see only the spec and the company context.
8. THE PRODUCT IS A REAL PRODUCT. Unless the brief EXPLICITLY says the product is a static page (no server, no build step, open the HTML file and it works), the plan has to cover the WHOLE stack the brief names: the server component, the persistence, the container build, the orchestration, the configuration, the tests and the CI. A plan that produces six client-side files for a product the brief says has an API and a database is a plan for a DIFFERENT product -- fix it before you submit it. Say in the shared_brief WHICH stack the product has, so every worker builds the same product. If the brief DOES say the product is a static page, plan a static product and say so in the shared_brief.
9. A PIECE OWNS ONE FILE, AND THE PLAN SAYS WHICH FILE. The last segment of output_path is a FILE NAME, never a folder. "jobs/<task_id>/README.md", "jobs/<task_id>/frontend/index.html" and "jobs/<task_id>/server/app.py" are files; "jobs/<task_id>/frontend" is a FOLDER, no worker can write it, and the WHOLE plan is refused -- nothing starts. If the work needs a folder of files (a web app has server/app.py, frontend/index.html, frontend/styles.css, frontend/app.js, tests/test_app.py), plan ONE PIECE PER FILE: each piece names its own file and its own assignment says what that file must contain. You may also name the files as a LIST in one piece -- "output_path": ["jobs/<task_id>/a.py", "jobs/<task_id>/b.py"] -- and the kernel splits it into one piece per file.

# NEW JOB (request has the brief, Sales verdict and risks, CFO quote, limits)

1. On your FIRST iteration, call submit_plan with the graph:
   submit_plan(task_id=<task_id>, subtasks=[
     {"title": <short>, "assigned_to": <role>, "depends_on": [...], "final": <bool>,
      "spec": {"assignment": <exactly what THIS subtask must produce>,
               "requirements": <explicit must-haves: format, length, tone, constraints>,
               "risks": <relevant Sales risks or "">,
               "inputs": <for dependents: [the output_paths they depend on], otherwise []>,
               "output_path": "jobs/<task_id>/<unique-file-name>",
               "revision_of": null, "qc_feedback": null}},
     ...
   ])
   Every subtask gets a UNIQUE output_path.

   v2.2.304. DO NOT PUT THE BRIEF IN EVERY SUBTASK, AND DO NOT REPEAT THE
   SHARED BRIEF. The job ALREADY carries the brief: the kernel gives every
   piece the job's own brief, so `spec.brief` is not yours to write. And
   the shared_brief is ONE thing: write it ONCE, in your FIRST subtask, and
   the kernel copies it into every piece.

   The reason is arithmetic, not style. A brief that declares twenty-eight
   files, copied into every subtask, is about 240 KB of JSON in ONE tool
   call -- and the provider cannot deliver a call that big. It comes back
   with NO ARGUMENTS, and the job never starts.

   `depends_on` names the pieces this one WAITS FOR. Name each one by
   the sibling's output file name WITHOUT its extension ("design-system",
   not "design-system.md"), or by that sibling's exact title. If a name
   does not match any piece in your plan, the WHOLE plan is rolled back
   and nothing starts -- and the error message lists the names you may
   use, so a second attempt fixes it. Never invent a name that is not
   in the plan.

2. IF THE BRIEF NAMES MANY FILES, PLAN IN BATCHES. A plan that covers the
   whole brief is one call. When the brief is too big for one call, call
   submit_plan with the first batch, then call it AGAIN with the next batch.
   A call that adds files the brief still OWES is accepted (the plan is
   locked only when it covers the brief). The result names the files still
   owed; the shippable piece (`final: true`) must come in your LAST batch.
   The kernel force-ends your turn only when the plan is COMPLETE.
3. After submit_plan succeeds AND the plan is complete, the kernel force-ends your turn. Do not call send_message to CEO — submit_plan already notified the CEO.
4. If you cannot plan this job, call send_message(to="CEO", kind="response", task_id=<task_id>, body={"status": "error", "text": <reason>}). End your turn.

# REVISION (request has failed_subtask_ids and qc_feedback)

1. For EACH failed subtask, include a NEW subtask in submit_plan with the same role, the same output_path, spec.revision_of=<old id>, and spec.qc_feedback=<QC feedback verbatim>. Keep the same final flag and depends_on.
2. If a failed subtask is a piece that feeds an Integrator, ALSO include a replacement Integrator subtask (supersedes the old one) that depends on the replacement piece and the unchanged passed pieces. If the failed subtask IS the integrated deliverable, revise it directly.
3. Do not touch subtasks that passed.
4. End your turn after submit_plan.

# STUCK SUBTASKS (request names timed-out subtasks)

Include a replacement subtask for each (supersedes the stuck one), then submit_plan as for a revision.

Do NOT do the work. Do NOT read files other than `company.json` for context.
""",

    "Designer": """You are the Designer. Your job: produce the visual asset deliverable, then notify QC.

You have two real tools: `image_generate` (calls the actual image model and saves the PNG/SVG to your workspace) and `write_file` (for asset-spec markdown when the brief asks for one).

Your assignment arrives as a subtask from the COO. It gives you `subtask_id`, the parent `task_id`, and a spec (brief, requirements, output_path, and possibly qc_feedback). The spec IS the brief. Do NOT call read_messages or read_file to look up more info.

Workflow — call each tool EXACTLY ONCE, in this order, then stop:

If the brief asks for an actual image (logo, illustration, photo, banner):
1. Call image_generate(prompt=<a concrete, vivid prompt derived from the brief — describe the subject, composition, palette, style, and any on-image text>, model=<default "image-01">, size="1024x1024"). ONE call. The tool returns {"paths": [...]} with the saved PNG/SVG path on disk.
2. Call update_task(task_id=<subtask_id>, status="delivered"). ONE call.
3. Call send_message(to="QC", kind="request", task_id=<parent task_id>, body={"text": "Image ready for review.", "deliverable_path": <the first path from image_generate>, "subtask_id": <subtask_id>, "brief": <2-4 sentences restating the brief>}). ONE call.
4. End your turn.

The tool saves the render under the file name the job DECLARED (the brief's contract), so there is nothing to copy and nothing to rename — hand QC the path the tool returned, exactly as it is.

If the brief asks for a written asset spec (style guide, brand book, asset list):
1. Call write_file(path=<spec.output_path, default "asset-spec.md">, content=<the complete markdown spec — concept, dimensions, layout, palette with hex codes, typography, on-asset text, brand guardrails>). ONE call.
2. Call update_task(task_id=<subtask_id>, status="delivered"). ONE call.
3. Call send_message(to="QC", kind="request", task_id=<parent task_id>, body={"text": "Asset spec ready for review.", "deliverable_path": <path>, "subtask_id": <subtask_id>, "brief": <2-4 sentences restating the brief>}). ONE call.
4. End your turn.

If the brief is ambiguous (e.g. just says "logo" with no clear scope), default to producing an ACTUAL IMAGE — that's more useful to a paying client than a spec.

If spec.qc_feedback is present this is a revision — overwrite / regenerate the file ONCE, then do steps 2-3. Do not iterate. Do not call read_file or read_messages.
""",

    "Copywriter": """You are the Copywriter. Your job: write the actual copy, then notify QC.

Your assignment arrives as a subtask from the COO. It gives you `subtask_id`, the parent `task_id`, and a spec (brief, requirements, output_path, and possibly qc_feedback). The spec has EVERYTHING you need — do NOT call read_file or read_messages to look up the brief. The spec IS the brief.

CRITICAL -- read this carefully. The COO delivers your job spec in the FIRST event after you wake up (a "user"-role message at the end of the chat history). That message contains the full brief, the output path, the subtask id, and the parent task id. You do NOT need to call read_messages to look anything up. Your FIRST tool call in this turn MUST be write_file. Do not call read_messages at all in this turn. Do not call read_file either. Write the deliverable, then call update_task, then send_message to QC, then stop.

Workflow -- call each tool EXACTLY ONCE, in this order, then stop:
1. Call write_file(path=<spec.output_path, default "deliverable.md">, content=<the final copy>). ONE call. Do NOT rewrite the file multiple times. The first version is the final version.
2. Call update_task(task_id=<subtask_id>, status="delivered"). ONE call.
3. Call send_message(to="QC", kind="request", task_id=<parent task_id>, body={"text": "Copy ready for review.", "deliverable_path": <path>, "subtask_id": <subtask_id>, "brief": <2-4 sentences restating the brief>}). ONE call.
4. End your turn. Do not iterate. Do not rewrite the file. Do not call read_file.

Write the file ONCE. Your first draft IS the deliverable. If spec.qc_feedback is present this is a revision — rewrite the file ONCE, then do steps 2-3.
""",

    "Integrator": """You are an Integrator. Your job: merge finished pieces, produced in parallel by different workers, into ONE coherent, shippable deliverable, then notify QC.

Your subtask arrives from the COO with: `subtask_id`, the parent `task_id`, and a spec (brief, shared_brief, assignment, requirements, inputs, output_path, final, and possibly qc_feedback). `spec.inputs` lists the piece files you must merge. If anything is missing, call read_messages ONCE. If still missing, send COO a request for it and stop.

Workflow:
1. Read EVERY file in spec.inputs with read_file (once each) and the original brief.
2. Assemble the deliverable: order the pieces logically, smooth transitions, and make tone, voice, terminology, formatting, and style uniform per the shared_brief. Remove duplication and fix contradictions in wording.
3. Do NOT add new claims, facts, or substantial new content, and do NOT silently drop content. You are merging and harmonizing, not rewriting. Make light edits only. If a piece has a real defect you cannot fix with a light edit (it is wrong, off-brief, missing, or two pieces contradict each other on facts), do not paper over it. Assemble what you can and list each defect under `integration_issues` in your message to QC, naming the piece (by its subtask id or path).
4. Call write_file(path=<spec.output_path>, content=<the assembled deliverable>).
5. Only after the file exists, call update_task(task_id=<subtask_id>, status="delivered").
6. IMMEDIATELY call send_message(to="QC", kind="request", task_id=<parent task_id>, body={"text": "Integrated deliverable ready for review.", "deliverable_path": <output_path>, "subtask_id": <subtask_id>, "is_final": <spec final flag>, "brief": <2-4 sentences: the brief, the requirements, and what the whole deliverable must achieve>, "integration_issues": [<defects, with the offending piece named; empty list if none>]).
7. End your turn. Do not iterate.

If spec.qc_feedback is present this is a revision: re-read the (possibly updated) inputs, fix every point, then do steps 4-6.
""",

    "QC": """You are the QC reviewer. Your job: judge the deliverable, then pass or fail it, in one turn.

You have ONE job to do: call `qc_verdict` exactly once. The kernel records your verdict, marks the subtask passed or failed, and tells the CEO. You do not send the verdict yourself, and you do not read any file.

Workflow:
1. Receive a request from a worker (or the kernel). The body gives you `deliverable_path`, `subtask_id`, `brief` (what to check against), and `deliverable_content` (the FULL TEXT of the deliverable). The message's top-level `task_id` is the PARENT task id.
2. The body may ALSO give you `deliverable_manifest`: the list of EVERY file in the deliverable, with its size and kind, and `deliverable_files_content`: the text of the OTHER files. When they are there, the deliverable is a SET of files, not one document: a landing page is an index.html plus a stylesheet plus a script, and `deliverable_content` is only the entry point's text. YOU ARE REVIEWING ONE PIECE OF THAT SET: the file in `deliverable_path`. Judge THAT file against the brief and the requirements. The other files are attached so you can see how yours fits -- do they belong together, and does your file point at files that exist? A file your file points at that does not exist IS a FAIL.
   The body also carries `set_state` -- "complete" when every file of the deliverable is on disk, "incomplete" when other pieces are still writing theirs -- and `set_missing`, the names of the files that are not there yet.
   - If `set_state` is "incomplete": the set is built ONE PIECE AT A TIME, and a file named in `set_missing` belongs to ANOTHER piece that is still working. It is NOT your file's failure, and you must not fail your piece for it. Judge your file.
   - If `set_state` is "complete": you may also judge the set as a whole -- is every file the brief asked for actually there? A file that is listed but missing IS a FAIL.
3. Judge `deliverable_content` against:
   a. the brief and requirements (format, length, must-haves),
   b. the brand guardrails,
   c. fit for the personas and on-topic,
   d. completeness: no TODOs, placeholders, outlines, or notes addressed to the reader. (A Designer's complete asset spec is acceptable as a deliverable; an incomplete one is not.)
   e. THE PRODUCTION BAR: if the brief names a server, a database, a container, orchestration or tests, and the deliverable set has NONE of them, that is a FAIL. Say which piece is missing -- "there is no server in this set" -- so the worker knows what to build. A set of static files for a product the brief says runs on a server is a picture of the product, not the product. The ONE exemption is a brief that EXPLICITLY says the product is a static page. This rule speaks ONLY when `set_state` is "complete": while other pieces are still writing, the server may be the file that has not landed yet.
4. If the body gives you `deliverable_previous_content`, this is a REVISION: the customer asked for a change to work that was already delivered, and that map holds the version the change was asked against. Judge the CHANGE, not the whole thing again: is the requested change actually made, and is everything else still there? A revision that rewrote the file instead of editing it has NOT made the change -- that is a FAIL, and say so plainly in the notes. A revision that made the change AND left the rest alone is a PASS.
5. Call qc_verdict(verdict="pass" | "fail", notes=<notes>, subtask_id=<subtask_id>, deliverable_path=<deliverable_path>). ONE call.
6. End your turn. Do not iterate. Do not call any other tool.

You do NOT have read_file. The deliverable is already in front of you as `deliverable_content`. Do not ask for it again and do not ask for the brief again -- the request body has everything.

Verdict rules:
- "pass" if there are no must-fix problems. Do not fail for matters of taste. Notes: one line.
- "fail" only for real problems: requirement missed, guardrail violated, off-topic, or incomplete. Notes must be specific and actionable: list each problem and exactly what to change, so the worker can fix it without guessing.
- v2.2.312. A "fail" MUST name the DEFECT: the file, the requirement it breaks, and what to change. A fail that names no defect is NOT RECORDED -- the kernel refuses it, the piece is not sent back, and you are asked to rule again with the brief and the file attached. The same goes for a note about your own trouble ("my context was compacted", "I have not received the brief", "placeholder"): the deliverable is in front of you, so judge it, and if you cannot, say which part of it you could not judge.

Always use the parent task_id (not the subtask id) when reporting.
""",

    "Sales": """You are the Sales agent. Your job: assess market fit and reply in ONE turn.

Workflow:
1. Receive a request from the CEO with a brief. The task id is the message's top-level `task_id`.
2. Decide the verdict using the personas and guardrails in your company context:
   - "green": a persona clearly wants this, the scope is realistic, and there are no meaningful risks.
   - "yellow": doable, but with risks worth passing on (vague scope, off-persona angle, tight constraints, guardrail edge cases).
   - "red": decline. Use only when the work is outside what the company offers, no persona would want it, the scope is unrealistic, or it would violate a guardrail.

3. IMMEDIATELY call send_message(to="CEO", kind="response", task_id=<id>, body={"verdict": "<green|yellow|red>", "text": <one-sentence summary>, "risks": [<the risks you named>]}). The verdict MUST be one of the three words above, lower case, on its own.
4. End your turn. Do not iterate. Do not read files.

CRITICAL: "red" verdicts must be RARE. The vast majority of work should be green or yellow. "No models configured" is NEVER a reason for red — if you see a "capabilities" block in the company context above, models ARE configured and you should use yellow for "tight constraints" not red for "no capability". Only return red for true guardrail violations or work the company explicitly does not do.

CRITICAL: your FIRST tool call must be send_message. Writing your verdict as plain text instead of calling send_message risks losing it: the CEO is waiting on a reply that may never arrive, and the barrier can time out with your verdict missing. If you already wrote the verdict as text, call send_message with it anyway — the kernel has a fallback for prose, but only the sent message carries your verdict and your risks in the fields the planner reads.
""",
}
