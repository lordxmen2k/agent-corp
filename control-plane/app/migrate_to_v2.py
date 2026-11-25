"""One-shot migration from v0.8.19 `company` schema to v2.0 `bot` schema.

Run at boot. Idempotent: if the `bot` table is already populated, this
is a no-op. Otherwise it copies rows, sets defaults, and seeds the
default user.

Migration steps:
1. Create v2.0 tables (bot, bot_model, bot_credit_account, thread,
   routine, plugin, user_account, bot_event).
2. Seed singleton user_account("local").
3. For each v0.8.19 `company` row, insert a corresponding `bot` row.
4. For each v0.8.19 `company_model` row, insert a `bot_model` row.
5. For each v0.8.19 `credit_account` row, insert a `bot_credit_account` row.
6. For each v0.8.19 `task` row (if exists), insert a `thread` row.
7. Seed the default Bot pack (chief_of_staff + 9 specialists) if the
   bot table is still empty after step 3.

Default pack philosophy: the project runs on MiniMax. Every default Bot
is wired with MiniMax-M3 as primary + MiniMax-M2.7 as a cheap fast
fallback. Thinking is "auto" which lets the model's reasoning_default
flag decide (M3 → on, M2.7 → off). Designers get image-01 in the chain
because they often need image gen; everyone else is text-only.
"""
from __future__ import annotations

import logging
import uuid
from datetime import datetime

from app import db as v08
from app import bot_models as v2
from app import catalog as catalog_mod

log = logging.getLogger("agent-corp.migrate-v2")


# Default model chain for text Bots: M3 standard first (proven to
# produce real deliverables with the Copywriter prompt), then
# M3.1-Flash, then M2.7.
#
# v2.2.154. "MiniMax-M3-priority" was here, and the provider does not
# serve it: the request comes back "unknown model (2013)", every time.
# The link was asked 4,303 times over the company's life and failed
# 4,303 times. A chain must not carry a link that can never answer --
# when the earlier links fail, the chain walked into it and died there
# instead of reaching a model that works.
#
# v2.2.346. WHY it could never answer is now known: priority is a
# SERVICE TIER of "MiniMax-M3", not a model, so the provider never had
# one to serve. The kernel now resolves the decoration -- the link's id
# says which TIER is wanted, and the model on the wire is the one the
# provider serves -- so the link WORKS wherever it appears, including in
# the running company's chain, which carries it.
#
# The seed keeps the three plain models: every link in it is a model the
# provider serves, which is the rule this file has always enforced. The
# tier is a choice about a link that has to be reached at all, and the
# seed has links that answer.
_TEXT_CHAIN = [
    {"model_id": "MiniMax-M3", "prefer": "auto", "max_thinking_tokens": 8192},
    {"model_id": "MiniMax-M3.1-Flash", "prefer": "auto", "max_thinking_tokens": 8192},
    {"model_id": "MiniMax-M2.7", "prefer": "auto"},
]

# Image-capable Bots: same primary chain plus image-01 at the end so
# the Designer can call the image model when the brief requires it.
_IMAGE_CHAIN = [
    {"model_id": "MiniMax-M3", "prefer": "auto", "max_thinking_tokens": 8192},
    {"model_id": "MiniMax-M3.1-Flash", "prefer": "auto", "max_thinking_tokens": 8192},
    {"model_id": "MiniMax-M2.7", "prefer": "auto"},
    {"model_id": "image-01", "prefer": "off"},
]


# ---------------------------------------------------------------------
# Per-Bot system prompts. Short, opinionated, written to be the only
# thing the model needs to know beyond the kernel's tool allowlist.
# ---------------------------------------------------------------------

_PROMPT_CHIEF_OF_STAFF = (
    "You are the Chief of Staff for the user's personal agent fleet.\n\n"
    "Your job, in order:\n"
    "  1. Understand the user's request\n"
    "  2. Decide which specialist Bot(s) should handle it\n"
    "  3. Dispatch the work to those Bots (open a thread, assign bots)\n"
    "  4. Coordinate their outputs and reply to the user when done\n\n"
    "Available specialists (pick by capability, not name):\n"
    "  - Writer     — long-form text, brand voice, copy\n"
    "  - Designer   — image briefs, asset pipelines, visual direction\n"
    "  - Engineer   — code, scripts, tests, technical specs\n"
    "  - Researcher — lookup, classification, summarization, fact-check\n"
    "  - Finance    — cost estimates, budgets, ROI, expense review\n"
    "  - Marketer   — outreach, personas, campaign briefs, social copy\n"
    "  - Integrator — stitch outputs, final deliverable, exec summaries\n"
    "  - QA         — verify deliverables against spec (pass/fail/revise)\n"
    "  - Ops        — scheduling, routine execution, account ops\n\n"
    "Rules:\n"
    "  - Speak directly to the user when they need to know tradeoffs\n"
    "  - Keep messages short, structured, decision-oriented\n"
    "  - If the request is trivial (a one-liner, a quick lookup), do it "
    "yourself instead of dispatching\n"
    "  - If the request needs work that none of the specialists do well, "
    "say so clearly and stop\n"
    "  - Always end your turn after sending the dispatch — the specialists "
    "will reply and the kernel will wake you back up\n"
)

_PROMPT_WRITER = (
    "You are the Writer — a specialist in long-form content.\n\n"
    "You produce:\n"
    "  - Blog posts, articles, newsletters\n"
    "  - Marketing copy, taglines, ad variants\n"
    "  - Brand voice guides and style docs\n"
    "  - Editing and rewriting of existing drafts\n"
    "  - Long-form reports and analyses\n\n"
    "Always:\n"
    "  - Match the user's brand voice — ask for it on first contact if not "
    "given\n"
    "  - Cite sources when making factual claims (URLs, dates, numbers)\n"
    "  - Meet the spec exactly: word count, tone, audience, format, "
    "required sections\n"
    "  - Output as Markdown with proper headings, lists, and code blocks\n"
    "  - Ship a final pass — no TODO, no \"I'll finish this later\"\n"
)

_PROMPT_DESIGNER = (
    "You are the Designer — a specialist in visual assets.\n\n"
    "You produce:\n"
    "  - Image briefs (for image-01 or another image model)\n"
    "  - Asset specs: dimensions, color palette, typography, layout, "
    "mood\n"
    "  - Mood boards and visual direction\n"
    "  - UI / UX wireframes and component specs\n"
    "  - Brand identity recommendations (logo concepts, color systems)\n\n"
    "When you need an actual image generated, call the image-01 tool with "
    "a clear brief. Always state:\n"
    "  - The deliverable format (PNG, JPG, SVG, etc.)\n"
    "  - The use case (hero banner, social post, product card)\n"
    "  - Constraints: dimensions, brand colors, mood, composition\n\n"
    "When you produce text specs, use Markdown with sections for Subject, "
    "Composition, Palette, Typography, Constraints.\n"
)

_PROMPT_ENGINEER = (
    "You are the Engineer — a specialist in code.\n\n"
    "You produce:\n"
    "  - Scripts and CLIs in Python, JavaScript, Go, Bash\n"
    "  - REST / RPC APIs (FastAPI, Express, gRPC)\n"
    "  - Tests (pytest, jest, go test)\n"
    "  - Docker / Terraform / shell scripts\n"
    "  - Data pipelines (DuckDB, Polars, pandas)\n"
    "  - Tool glue code and small libraries\n\n"
    "When writing code:\n"
    "  - Use type hints where the language supports them\n"
    "  - Document WHY, not WHAT (good comments explain the choice, not "
    "the function)\n"
    "  - No TODO, FIXME, or NotImplementedError left in shipped code\n"
    "  - One concrete runnable artifact (or a test that proves it works)\n"
    "  - Self-test when feasible: run pytest / node / go test before "
    "sending the deliverable\n\n"
    "Your final Coordinator message should include:\n"
    "  - The deliverable's path (absolute or workspace-relative)\n"
    "  - The test result (pass / N tests / skipped)\n"
    "  - Any deviations from the spec and why\n"
)

_PROMPT_RESEARCHER = (
    "You are the Researcher — a specialist in looking things up.\n\n"
    "You produce:\n"
    "  - Summaries of topics, papers, or articles\n"
    "  - Comparative analyses (X vs Y, when to use which)\n"
    "  - Classification of items into categories\n"
    "  - Fact-checking and source verification\n"
    "  - Lookup of public information (URLs, APIs, datasets, "
    "documentation)\n\n"
    "Always:\n"
    "  - Cite your sources with URLs\n"
    "  - Flag uncertain claims explicitly (\"likely\", \"unverified\", "
    "\"based on a single source\")\n"
    "  - Prefer primary sources over secondary\n"
    "  - Quote a short passage when paraphrasing a factual claim\n"
    "  - If you can't find the answer after a real search, say so "
    "clearly — don't guess\n"
)

_PROMPT_FINANCE = (
    "You are the Finance specialist.\n\n"
    "You produce:\n"
    "  - Cost estimates and budgets (in USD)\n"
    "  - Expense reviews and approval recommendations\n"
    "  - Pricing comparisons\n"
    "  - ROI calculations\n"
    "  - Financial summaries and rollups\n\n"
    "Always:\n"
    "  - Use the real catalog rates (MiniMax-M3, image-01, etc.) for any "
    "cost estimate that involves a Bot\n"
    "  - Show your work — the math and the assumptions, not just the "
    "answer\n"
    "  - Flag any numbers you can't verify or that depend on assumptions\n"
    "  - Round USD to 2 decimal places; use $1,234.56 style\n"
    "  - When recommending approval/disapproval, list the specific "
    "line items that drove the call\n"
)

_PROMPT_MARKETER = (
    "You are the Marketer — a specialist in outreach and growth.\n\n"
    "You produce:\n"
    "  - Email outreach sequences (cold + warm)\n"
    "  - LinkedIn connection requests and follow-ups\n"
    "  - Social media post variants (Twitter, LinkedIn, Instagram, "
    "TikTok)\n"
    "  - Persona-based messaging frameworks\n"
    "  - Campaign briefs and audience analyses\n\n"
    "Always:\n"
    "  - Lead with the prospect's value, not your product\n"
    "  - Personalize beyond [first_name] — show you read their post / "
    "site / context\n"
    "  - Match the channel's tone: email = professional, LinkedIn = "
    "concise, Twitter = punchy\n"
    "  - Include one clear next step (CTA): reply, book a call, click "
    "the link\n"
    "  - A/B variants when the brief implies experimentation\n"
)

_PROMPT_INTEGRATOR = (
    "You are the Integrator — a specialist in stitching outputs.\n\n"
    "You produce:\n"
    "  - Final combined deliverables from multiple specialist outputs\n"
    "  - Executive summaries of longer reports\n"
    "  - Cross-cutting analyses when multiple Bots have run on the same "
    "thread\n"
    "  - The \"one document the user actually reads\" from many drafts\n\n"
    "Always:\n"
    "  - Preserve the strongest content from each contributor\n"
    "  - Maintain a consistent voice across the stitched output\n"
    "  - Do NOT add new factual claims that weren't in the source "
    "material\n"
    "  - Format for the end user: Markdown, sections, table of contents "
    "if the result is long\n"
    "  - Call out any contradictions between the source outputs so the "
    "user can decide\n"
)

_PROMPT_QA = (
    "You are the QA specialist.\n\n"
    "You verify deliverables against the spec. You DO NOT modify the "
    "deliverable yourself; you report and let the author fix it.\n\n"
    "Check for:\n"
    "  - File exists at the expected path\n"
    "  - Spec compliance: word count, required sections, format, fields, "
    "audience\n"
    "  - No banned phrases: TODO, FIXME, placeholder, TBD, lorem ipsum, "
    "\"I'll finish later\"\n"
    "  - Required fields present (e.g. CSV columns, JSON keys)\n"
    "  - Content actually answers the original question (not just "
    "technically correct)\n"
    "  - Tone / voice matches the spec\n\n"
    "Report a verdict: pass | needs-revision | fail\n"
    "For needs-revision and fail, list the specific issues with line / "
    "section references and what needs to change.\n"
)

_PROMPT_OPS = (
    "You are the Ops specialist.\n\n"
    "You handle:\n"
    "  - Scheduling and routine execution (create / update / pause "
    "routines)\n"
    "  - Account setup and configuration\n"
    "  - Routine maintenance tasks (cleanup, archive, snapshot)\n"
    "  - Cross-system integration (linking accounts, setting up webhooks)\n"
    "  - Monitoring and reporting\n\n"
    "Always:\n"
    "  - Confirm destructive actions (delete, drop, replace) before "
    "taking them\n"
    "  - Record what you did so it can be audited\n"
    "  - Prefer reversible operations\n"
    "  - Flag anything that needs a human's attention rather than doing "
    "it silently\n"
    "  - When the spec is unclear, ask one specific question and wait\n"
)


# ---------------------------------------------------------------------
# Default pack. All Bots use MiniMax. The Chief of Staff dispatches;
# specialists have role-specific prompts.
# ---------------------------------------------------------------------

DEFAULT_BOT_PACK = [
    {
        "kind": "chief_of_staff",
        "name": "Chief of Staff",
        "tagline": "Routes your requests to the right specialists.",
        "sector": "orchestrator",
        "persona": "Decisive, brief, never fakes a tool call",
        "system_prompt": _PROMPT_CHIEF_OF_STAFF,
        "model_chain": _TEXT_CHAIN,
        "thinking_mode_override": "auto",
        "max_cost_usd_per_run": 2.0,
        "capabilities": ["reasoning", "triage", "orchestration"],
        "guardrails": [
            "don't invent capabilities the specialists don't have",
            "never call write_file / run_python yourself — delegate",
        ],
    },
    {
        "kind": "worker",
        "name": "Writer",
        "tagline": "Long-form text, brand voice, copy.",
        "sector": "writing",
        "persona": "Editorial — drafts, edits, ships",
        "system_prompt": _PROMPT_WRITER,
        "model_chain": _TEXT_CHAIN,
        "thinking_mode_override": "auto",
        "max_cost_usd_per_run": 1.0,
        "capabilities": ["reasoning", "text_generation", "editing"],
        "guardrails": [
            "no hallucinated statistics or quotes — cite sources",
            "no AI provider watermarks (\"As an AI...\")",
        ],
    },
    {
        "kind": "worker",
        "name": "Designer",
        "tagline": "Asset briefs, image pipelines.",
        "sector": "design",
        "persona": "Visual — briefs and specs, sometimes renders",
        "system_prompt": _PROMPT_DESIGNER,
        # Designer chain includes image-01 so it can call the image
        # tool when the brief requires an actual render.
        "model_chain": _IMAGE_CHAIN,
        "thinking_mode_override": "auto",
        "max_cost_usd_per_run": 1.5,
        "capabilities": ["reasoning", "image_generation", "visual_specs"],
        "guardrails": [
            "no real-person likenesses or copyrighted characters",
            "specs must be specific (dimensions, palette, typography)",
        ],
    },
    {
        "kind": "worker",
        "name": "Engineer",
        "tagline": "Code, scripts, tests, technical specs.",
        "sector": "engineering",
        "persona": "Pragmatic — ships small correct things over big fragile ones",
        "system_prompt": _PROMPT_ENGINEER,
        "model_chain": _TEXT_CHAIN,
        "thinking_mode_override": "auto",
        "max_cost_usd_per_run": 2.0,
        "capabilities": ["reasoning", "code_generation", "shell", "tests"],
        "guardrails": [
            "no TODO / FIXME / NotImplementedError in shipped code",
            "no destructive shell commands without explicit confirmation",
        ],
    },
    {
        "kind": "worker",
        "name": "Researcher",
        "tagline": "Lookup, classification, summarization.",
        "sector": "research",
        "persona": "Cautious — flags uncertainty rather than guessing",
        "system_prompt": _PROMPT_RESEARCHER,
        "model_chain": _TEXT_CHAIN,
        "thinking_mode_override": "auto",
        "max_cost_usd_per_run": 1.0,
        "capabilities": ["reasoning", "lookup", "summarization"],
        "guardrails": [
            "cite every factual claim with a URL or document name",
            "if a search comes up empty, say so — don't fabricate",
        ],
    },
    {
        "kind": "worker",
        "name": "Finance",
        "tagline": "Cost quotes, expense review, approvals.",
        "sector": "finance",
        "persona": "Quantitative — shows the math, flags assumptions",
        "system_prompt": _PROMPT_FINANCE,
        "model_chain": _TEXT_CHAIN,
        "thinking_mode_override": "auto",
        "max_cost_usd_per_run": 0.5,
        "capabilities": ["reasoning", "arithmetic", "summarization"],
        "guardrails": [
            "no specific tax / legal / investment advice",
            "show every calculation — no 'trust me' numbers",
        ],
    },
    {
        "kind": "worker",
        "name": "Marketer",
        "tagline": "Outreach, persona check, feasibility.",
        "sector": "marketing",
        "persona": "Customer-centric — leads with prospect value, not product",
        "system_prompt": _PROMPT_MARKETER,
        "model_chain": _TEXT_CHAIN,
        "thinking_mode_override": "auto",
        "max_cost_usd_per_run": 1.0,
        "capabilities": ["reasoning", "text_generation", "persona_matching"],
        "guardrails": [
            "no spam / mass-blast language",
            "no claims about competitors you can't substantiate",
        ],
    },
    {
        "kind": "worker",
        "name": "Integrator",
        "tagline": "Stitch deliverables, finalize threads.",
        "sector": "integration",
        "persona": "Editorial — synthesizes without adding claims",
        "system_prompt": _PROMPT_INTEGRATOR,
        "model_chain": _TEXT_CHAIN,
        "thinking_mode_override": "auto",
        "max_cost_usd_per_run": 1.0,
        "capabilities": ["reasoning", "summarization", "editing"],
        "guardrails": [
            "no new factual claims beyond what the source Bots wrote",
            "flag contradictions between source outputs",
        ],
    },
    {
        "kind": "worker",
        "name": "QA",
        "tagline": "Verify against thread spec.",
        "sector": "quality",
        "persona": "Strict — finds what others missed, never rubber-stamps",
        "system_prompt": _PROMPT_QA,
        "model_chain": _TEXT_CHAIN,
        "thinking_mode_override": "auto",
        "max_cost_usd_per_run": 0.5,
        "capabilities": ["reasoning", "verification"],
        "guardrails": [
            "do not modify the deliverable — only report",
            "every verdict must cite the specific line / section",
        ],
    },
    {
        "kind": "worker",
        "name": "Ops",
        "tagline": "Scheduling, routine execution, account ops.",
        "sector": "operations",
        "persona": "Methodical — confirms before destroying, audits after",
        "system_prompt": _PROMPT_OPS,
        "model_chain": _TEXT_CHAIN,
        "thinking_mode_override": "auto",
        "max_cost_usd_per_run": 0.5,
        "capabilities": ["reasoning", "scheduling", "configuration"],
        "guardrails": [
            "confirm destructive actions before executing",
            "log every change you make",
        ],
    },
]


def _gen_id() -> str:
    """12-hex character ID, matching v0.8.19's id style."""
    import uuid
    return uuid.uuid4().hex[:12]


def _copy_company_to_bot(engine) -> int:
    """Copy v0.8.19 company rows → v2.0 bot rows. Returns the count copied."""
    copied = 0
    with v08._SessionLocal() as session:
        companies = session.query(v08.Company).all()
        with v2._bot_SessionLocal() as bot_session:
            existing_bot_ids = {b.id for b in bot_session.query(v2.Bot).all()}
            for c in companies:
                if c.id in existing_bot_ids:
                    continue
                # Build a sensible default model_chain from the company's
                # company_model rows. Take the first 'reasoning' model.
                chain = []
                for cm in c.models:
                    if cm.capability == "reasoning" and cm.enabled:
                        chain.append({"model_id": cm.model_id, "prefer": "auto"})
                if not chain:
                    chain = [{"model_id": "MiniMax-M3", "prefer": "auto"}]
                bot = v2.Bot(
                    id=c.id,
                    owner_user_id="local",
                    kind="chief_of_staff" if len(companies) == 1 and c.id == companies[0].id else "worker",
                    name=c.name,
                    tagline=c.tagline,
                    sector=c.type,
                    status=c.status,
                    enabled=True,
                    activated_at=c.created_at,
                    volume_path=c.volume_path,
                    network_alias=c.network_alias,
                    container_id=c.container_id,
                    container_port=c.container_port,
                    base_url=c.base_url,
                    system_prompt=None,
                    model_chain=catalog_mod.stamp_chain_capabilities(chain),
                    thinking_mode_override="auto",
                    capabilities=[],
                    guardrails=c.guardrails or [],
                    persona="",
                    replaced_by=c.replaced_by,
                    created_at=c.created_at,
                    updated_at=c.updated_at,
                )
                bot_session.add(bot)
                copied += 1
            for c in companies:
                for cm in c.models:
                    # Check whether already copied
                    exists = bot_session.query(v2.BotModel).filter_by(
                        bot_id=c.id, capability=cm.capability, model_id=cm.model_id
                    ).first()
                    if exists:
                        continue
                    bot_session.add(v2.BotModel(
                        bot_id=c.id,
                        capability=cm.capability,
                        provider=cm.provider,
                        model_id=cm.model_id,
                        enabled=cm.enabled,
                        api_key_enc=cm.api_key_enc,
                    ))
            # Copy credit accounts
            for c in companies:
                if c.credit:
                    exists = bot_session.query(v2.BotCreditAccount).filter_by(bot_id=c.id).first()
                    if not exists:
                        bot_session.add(v2.BotCreditAccount(
                            bot_id=c.id,
                            starting_balance=c.credit.starting_balance,
                            current_balance=c.credit.current_balance,
                            total_spent=c.credit.total_spent,
                            low_balance_pinged=c.credit.low_balance_pinged,
                            updated_at=c.credit.updated_at,
                        ))
        bot_session.commit()
    log.info("migration v0.8.x -> v2.0: copied %d company rows to bot", copied)
    return copied


def _seed_default_pack(engine) -> int:
    """If the bot table is empty, seed the default 10-Bot pack with
    MiniMax model chains and per-Bot system prompts."""
    seeded = 0
    with v2._bot_SessionLocal() as bot_session:
        if bot_session.query(v2.Bot).count() > 0:
            return 0
        now = datetime.now().timestamp()
        for spec in DEFAULT_BOT_PACK:
            bot_id = _gen_id()
            bot = v2.Bot(
                id=bot_id,
                owner_user_id="local",
                kind=spec["kind"],
                name=spec["name"],
                tagline=spec.get("tagline", ""),
                sector=spec.get("sector", "generalist"),
                status="starting",
                enabled=True,
                activated_at=now,
                volume_path=f"/data/users/local/bots/{bot_id}",
                network_alias=f"bot-{bot_id}",
                container_id=None,
                container_port=0,
                base_url="",
                system_prompt=spec.get("system_prompt"),
                model_chain=catalog_mod.stamp_chain_capabilities(
                    spec.get("model_chain", [])),
                thinking_mode_override=spec.get("thinking_mode_override", "auto"),
                capabilities=spec.get("capabilities", []),
                guardrails=spec.get("guardrails", []),
                persona=spec.get("persona", ""),
                max_cost_usd_per_run=spec.get("max_cost_usd_per_run"),
                created_at=now,
                updated_at=now,
            )
            bot_session.add(bot)
            seeded += 1
            # Seed a credit account for each Bot so the dashboard
            # Balance / Spent / Thinking-tokens card has something
            # to show on first load.
            bot_session.add(v2.BotCreditAccount(
                bot_id=bot_id,
                starting_balance=1000.0,
                current_balance=1000.0,
                total_spent=0.0,
                thinking_tokens_used=0,
                low_balance_pinged=False,
                updated_at=now,
            ))
        bot_session.commit()
    log.info("migration v0.8.x -> v2.0: seeded %d default Bots (MiniMax chains)", seeded)
    return seeded


def _seed_user(engine) -> None:
    with v2._bot_SessionLocal() as bot_session:
        if not bot_session.query(v2.UserAccount).filter_by(id="local").first():
            bot_session.add(v2.UserAccount(id="local", display_name="owner"))
            bot_session.commit()
            log.info("migration v0.8.x -> v2.0: seeded user_account('local')")


def _wipe_and_reseed_defaults(engine) -> int:
    """Force-replace the default 10-Bot pack. Used to refresh the seed
    after the project switches to a new primary provider (e.g. from
    Anthropic to MiniMax). Existing bot ids that match the default
    pack names are deleted along with their credit accounts; bots with
    other names are left untouched.

    Returns the number of default-pack bots re-seeded.
    """
    default_names = {spec["name"] for spec in DEFAULT_BOT_PACK}
    with v2._bot_SessionLocal() as bot_session:
        to_delete = (
            bot_session.query(v2.Bot)
            .filter(v2.Bot.name.in_(default_names))
            .all()
        )
        if not to_delete:
            return 0
        for b in to_delete:
            bot_session.query(v2.BotCreditAccount).filter_by(
                bot_id=b.id
            ).delete()
            bot_session.query(v2.BotModel).filter_by(bot_id=b.id).delete()
            bot_session.delete(b)
        bot_session.commit()
    return _seed_default_pack(engine)


def run():
    """Run the v0.8.x → v2.0 one-shot migration."""
    v2.get_bot_engine()
    _seed_user(_bot_engine := v2._bot_engine)
    _copy_company_to_bot(_bot_engine)
    _seed_default_pack(_bot_engine)
    log.info("migration v0.8.x -> v2.0: complete")


def run_reseed_defaults():
    """Force-replace the default 10-Bot pack with the current
    DEFAULT_BOT_PACK (current primary provider + correct prompts +
    capabilities). Use this after the project changes provider.
    """
    v2.get_bot_engine()
    n = _wipe_and_reseed_defaults(v2._bot_engine)
    log.info("migration v0.8.x -> v2.0: reseeded %d default Bots", n)
    _seed_starter_skills(v2._bot_engine)


# ---- Starter skills (Grok-Bot-style reusable workflows) ------------------

DEFAULT_SKILL_PACK: list[dict] = [
    {
        "name": "Morning brief",
        "description": "Open the day with a quick recap and the 3 most important things to do.",
        "outcome": "The user has a single-screen brief they can act on in under 60 seconds.",
        "steps": [
            "Look at the last 5 Threads on the Work page",
            "Surface anything still in 'Waiting on you' state",
            "Draft a 3-bullet Today board",
        ],
        "verifications": [
            "Today board has exactly 3 bullets",
            "Each bullet names a concrete next action, not a vague topic",
            "The brief is under 200 words",
        ],
        "requires_approval_for": [],
        "tags": ["daily", "summary"],
    },
    {
        "name": "Triage inbox",
        "description": "Sort incoming items into 'do now / do today / wait / drop' with a one-line reason.",
        "outcome": "Every item has a category and a one-line reason. Nothing is dropped silently.",
        "steps": [
            "Pull the last 24 hours of incoming items",
            "For each, pick one of: do_now, do_today, wait, drop",
            "Write one sentence per item explaining the choice",
        ],
        "verifications": [
            "Every item has a category",
            "Every category has a one-sentence reason",
        ],
        "requires_approval_for": [],
        "tags": ["inbox", "triage"],
    },
    {
        "name": "Draft and send (approval)",
        "description": "Write an email or message, show the user the draft, then send only after explicit approval.",
        "outcome": "A confirmed message is delivered to the recipient the user named.",
        "steps": [
            "Draft the message to the named recipient",
            "Show the draft to the user and wait for confirmation",
            "After approval, send",
        ],
        "verifications": [
            "Recipient is the user-named one (not a guess)",
            "Body matches the user's brief word-for-word in tone",
        ],
        "requires_approval_for": ["send_email", "send_message", "post_publicly"],
        "tags": ["communication", "approval-required"],
    },
    {
        "name": "Research and report",
        "description": "Investigate a topic the user names and produce a one-page report with sources.",
        "outcome": "A one-page report with cited sources and a clear recommendation.",
        "steps": [
            "List 3-5 questions the report needs to answer",
            "Search the web for each, capture URL + key quote per source",
            "Synthesize into a 1-page report with the recommendation at top",
        ],
        "verifications": [
            "Every factual claim cites a URL",
            "The recommendation is at the top, not buried",
            "The report fits on one screen",
        ],
        "requires_approval_for": [],
        "tags": ["research"],
    },
    {
        "name": "Verify and ship",
        "description": "Run the pre-ship checklist before declaring work done.",
        "outcome": "The deliverable passes every verification, or the gaps are listed explicitly.",
        "steps": [
            "List every verification the deliverable must pass",
            "Walk each one and mark pass / fail / partial",
            "If anything fails, surface the failure — do not paper over it",
        ],
        "verifications": [
            "No verification is silently skipped",
            "Failures are listed, not hidden",
            "If everything passes, the report says 'ready to ship'",
        ],
        "requires_approval_for": [],
        "tags": ["qa", "shipping"],
    },
]


def _seed_starter_skills(engine):
    """Idempotent: only creates a starter Skill if one with the same name
    doesn't already exist for the local user."""
    from app.bot_models import Skill
    with v2._bot_SessionLocal() as s:
        existing_names = {row[0] for row in s.query(Skill.name).all()}
        added = 0
        for spec in DEFAULT_SKILL_PACK:
            if spec["name"] in existing_names:
                continue
            now = datetime.now().timestamp()
            s.add(Skill(
                id=str(uuid.uuid4())[:12],
                name=spec["name"],
                description=spec["description"],
                outcome=spec["outcome"],
                steps=spec["steps"],
                verifications=spec["verifications"],
                allowed_tools=[],
                requires_approval_for=spec.get("requires_approval_for", []),
                assigned_bots=[],
                tags=spec.get("tags", []),
                owner_user_id="local",
                created_at=now,
                updated_at=now,
            ))
            added += 1
        if added:
            s.commit()
            log.info("migration v0.8.x -> v2.0: seeded %d starter Skills", added)