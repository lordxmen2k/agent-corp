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
"""
from __future__ import annotations

import logging
from datetime import datetime

from sqlalchemy import inspect, text

from control_plane.app import db as v08
from control_plane.app import bot_models as v2

log = logging.getLogger("agent-corp.migrate-v2")


DEFAULT_BOT_PACK = [
    {
        "id": "chief-of-staff-0001",  # 16-char hex, but placeholder; we generate a fresh UUID below
        "kind": "chief_of_staff",
        "name": "Chief of Staff",
        "tagline": "Routes your requests to the right specialists.",
        "sector": "orchestrator",
        "system_prompt": (
            "You are the Chief of Staff for the user's personal agent fleet.\n"
            "Always consider: which specialist Bots should this thread invite?\n"
            "Speak directly to the user when they need to know about tradeoffs.\n"
            "Keep messages short, structured, and decision-oriented."
        ),
        "default_model_chain": [{"model_id": "claude-sonnet-4-6", "prefer": "auto"}],
        "thinking_override": "auto",
        "capabilities": [],
    },
    {"kind": "worker", "name": "Writer",    "tagline": "Long-form text, brand voice, copy.",     "default_model_chain": [{"model_id": "claude-sonnet-4-6", "prefer": "always"}]},
    {"kind": "worker", "name": "Designer",  "tagline": "Asset briefs, image pipelines.",         "default_model_chain": [{"model_id": "gpt-image-2-5-flare", "prefer": "auto"}]},
    {"kind": "worker", "name": "Engineer",  "tagline": "Code, scripts, tests, technical specs.", "default_model_chain": [{"model_id": "claude-opus-4-8", "prefer": "always"}]},
    {"kind": "worker", "name": "Researcher","tagline": "Lookup, classification, summarization.", "default_model_chain": [{"model_id": "claude-haiku-4-5", "prefer": "off"}]},
    {"kind": "worker", "name": "Finance",   "tagline": "Cost quotes, expense review, approvals.","default_model_chain": [{"model_id": "claude-sonnet-4-6", "prefer": "auto"}]},
    {"kind": "worker", "name": "Marketer",  "tagline": "Outreach, persona check, feasibility.",  "default_model_chain": [{"model_id": "claude-sonnet-4-6", "prefer": "auto"}]},
    {"kind": "worker", "name": "Integrator","tagline": "Stitch deliverables, finalize threads.","default_model_chain": [{"model_id": "claude-haiku-4-5", "prefer": "off"}]},
    {"kind": "worker", "name": "QA",        "tagline": "Verify against thread spec.",            "default_model_chain": [{"model_id": "claude-haiku-4-5", "prefer": "off"}]},
    {"kind": "worker", "name": "Ops",       "tagline": "Scheduling, routine execution, account ops.", "default_model_chain": [{"model_id": "claude-sonnet-4-6", "prefer": "auto"}]},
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
                    chain = [{"model_id": "claude-sonnet-4-6", "prefer": "auto"}]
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
                    model_chain=chain,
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
    """If the bot table is empty, seed the default 10-Bot pack."""
    seeded = 0
    with v2._bot_SessionLocal() as bot_session:
        if bot_session.query(v2.Bot).count() > 0:
            return 0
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
                activated_at=datetime.now().timestamp(),
                volume_path=f"/data/users/local/bots/{bot_id}",
                network_alias=f"bot-{bot_id}",
                container_id=None,
                container_port=0,
                base_url="",
                system_prompt=spec.get("system_prompt"),
                model_chain=spec.get("default_model_chain", []),
                thinking_mode_override=spec.get("thinking_override", "auto"),
                capabilities=[],
                guardrails=[],
                persona="",
                created_at=datetime.now().timestamp(),
                updated_at=datetime.now().timestamp(),
            )
            bot_session.add(bot)
            seeded += 1
        bot_session.commit()
    log.info("migration v0.8.x -> v2.0: seeded %d default Bots", seeded)
    return seeded


def _seed_user(engine) -> None:
    with v2._bot_SessionLocal() as bot_session:
        if not bot_session.query(v2.UserAccount).filter_by(id="local").first():
            bot_session.add(v2.UserAccount(id="local", display_name="owner"))
            bot_session.commit()
            log.info("migration v0.8.x -> v2.0: seeded user_account('local')")


def run():
    """Run the v0.8.x → v2.0 one-shot migration."""
    v2.get_bot_engine()
    _seed_user(_bot_engine := v2._bot_engine)
    _copy_company_to_bot(_bot_engine)
    _seed_default_pack(_bot_engine)
    log.info("migration v0.8.x -> v2.0: complete")
