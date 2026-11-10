"""v2.0 models for the bot-first rewrite.

Coexists with v0.8.19 schema during migration. v2.0 tables:
- bot (mirror + extension of v0.8.19 company)
- bot_model (mirror of v0.8.19 company_model)
- bot_capability (per-bot capability gates for plugins)
- thread (mirror of v0.8.19 task/job; adds parent_thread_id, kind)
- routine (new — cron + spawn-thread on trigger)
- plugin (new — internal + mcp)
- user_account (new — per-user prefs)
- message (mirror of v0.8.19 messages rows; now threaded)
- bot_event (lightweight event log; one row per activity tick,
  used by the dashboard's "active" indicator)

All v2.0 tables use prefix `bot_` or named with no prefix for the
new concepts so they coexist cleanly with v0.8.x names.

Boot-time population: on first launch, this module copies rows
from `company` → `bot` and `company_model` → `bot_model` (one-shot).
Subsequent reads/writes go to the v2.0 tables.

Backward compatibility:
- v0.8.19 endpoints (e.g. POST /api/companies) continue to work.
- v2.0 endpoints (POST /api/bots) start working after this module
  is loaded and the one-shot migration has run.
"""
from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path
from typing import Any

from sqlalchemy import (
    JSON, BigInteger, Boolean, Column, DateTime, Float, ForeignKey,
    Integer, LargeBinary, String, Text, create_engine,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, relationship, scoped_session, sessionmaker


def default_data_dir() -> Path:
    return Path(os.environ.get("AGENT_CORP_DATA", "/tmp/agent-corp-data/control-plane"))


class BotBase(DeclarativeBase):
    pass


# ---- User (singleton — God Mode, no auth) ----
class UserAccount(BotBase):
    __tablename__ = "user_account"
    id: Mapped[str] = mapped_column(String(64), primary_key=True, default="local")
    display_name: Mapped[str] = mapped_column(String(128), default="owner")
    # v2.0 user prefs
    thinking_tokens_budget_per_hour: Mapped[int | None] = mapped_column(Integer, nullable=True)
    force_thinking_everywhere: Mapped[bool] = mapped_column(Boolean, default=False)
    master_api_key_enc: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    accent_color: Mapped[str] = mapped_column(String(16), default="cyan")  # cyan | violet | amber | rose
    created_at: Mapped[float] = mapped_column(Float, default=lambda: datetime.now().timestamp())
    updated_at: Mapped[float] = mapped_column(Float, default=lambda: datetime.now().timestamp())


# ---- Customer (a paying customer of the platform) ----
#
# v2.1.31. Until now the control plane had exactly ONE identity: the
# operator's API key. A customer of the platform could not be
# represented at all, so every job in the database belonged to
# everybody -- GET /api/v2/threads returned every job of every company
# to anyone who could reach the API, and a job had no owner to point
# at.
#
# A Customer is that missing identity: a stable id, a name, and a
# credential of its OWN (the operator's key is not a customer
# credential, and a customer credential never grants the operator's
# powers).
#
# The credential is stored as a SHA-256 hash, never in plaintext: a
# copy of the database is not a copy of the customers' keys, and the
# plaintext key exists exactly once -- in the response that issues it.
#
# The customer's id is what a job carries in ``owner_user_id``, so
# ownership of a job is the SAME column the operator's rows already
# use ("local"). One column, two kinds of owner -- not a parallel
# concept.
class Customer(BotBase):
    __tablename__ = "customer"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    display_name: Mapped[str] = mapped_column(String(128), default="")
    # The hash of the customer's key. The key itself is never stored.
    api_key_hash: Mapped[str] = mapped_column(String(64), default="")
    # The first characters of the key, so an operator can tell two
    # customers apart without ever seeing a credential.
    api_key_prefix: Mapped[str] = mapped_column(String(16), default="")
    # active | revoked. A revoked customer keeps its rows (the jobs it
    # paid for are still its jobs) but its key stops working.
    status: Mapped[str] = mapped_column(String(16), default="active")
    created_at: Mapped[float] = mapped_column(Float, default=lambda: datetime.now().timestamp())
    updated_at: Mapped[float] = mapped_column(Float, default=lambda: datetime.now().timestamp())


# ---- Bot (renamed Company) ----
class Bot(BotBase):
    __tablename__ = "bot"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    owner_user_id: Mapped[str] = mapped_column(String(64), default="local")
    kind: Mapped[str] = mapped_column(String(32), default="worker")  # chief_of_staff | worker
    name: Mapped[str] = mapped_column(String(128))
    tagline: Mapped[str] = mapped_column(String(256), default="")
    # sector kept for back-compat with v0.8.19 (was type: "marketing_agency" etc.)
    sector: Mapped[str] = mapped_column(String(64), default="generalist")
    status: Mapped[str] = mapped_column(String(32), default="starting")
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    activated_at: Mapped[float | None] = mapped_column(Float, nullable=True)
    # Runtime fields
    volume_path: Mapped[str] = mapped_column(String(512), default="")
    network_alias: Mapped[str] = mapped_column(String(128), default="")
    container_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    container_port: Mapped[int] = mapped_column(Integer, default=7000)
    base_url: Mapped[str] = mapped_column(String(256), default="")
    process_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    last_heartbeat_at: Mapped[float | None] = mapped_column(Float, nullable=True)
    # Configuration
    system_prompt: Mapped[str | None] = mapped_column(Text, nullable=True)
    model_chain: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)  # [{"model_id","prefer","max_thinking_tokens"}]
    thinking_mode_override: Mapped[str] = mapped_column(String(16), default="auto")  # auto|always|off
    capabilities: Mapped[list[str]] = mapped_column(JSON, default=list)  # plugin ids
    guardrails: Mapped[list[str]] = mapped_column(JSON, default=list)
    persona: Mapped[str] = mapped_column(Text, default="")
    max_cost_usd_per_run: Mapped[float | None] = mapped_column(Float, nullable=True)
    # Spawn metadata
    replaced_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # Audit
    created_at: Mapped[float] = mapped_column(Float, default=lambda: datetime.now().timestamp())
    updated_at: Mapped[float] = mapped_column(Float, default=lambda: datetime.now().timestamp())

    models: Mapped[list["BotModel"]] = relationship(back_populates="bot", cascade="all, delete-orphan")
    credit: Mapped["BotCreditAccount | None"] = relationship(back_populates="bot", uselist=False, cascade="all, delete-orphan")


class BotModel(BotBase):
    __tablename__ = "bot_model"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    bot_id: Mapped[str] = mapped_column(ForeignKey("bot.id"))
    capability: Mapped[str] = mapped_column(String(32))  # reasoning, image, video, tts, embedding
    provider: Mapped[str] = mapped_column(String(64))
    model_id: Mapped[str] = mapped_column(String(128))
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    api_key_enc: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    bot: Mapped[Bot] = relationship(back_populates="models")


# ---- Connection (an operator-editable provider connection) ----
#
# v2.2.158. The kernel speaks exactly TWO provider shapes and it reads
# them from the environment: MINIMAX_API_KEY + MINIMAX_BASE_URL, and
# CUSTOM_API_KEY + CUSTOM_BASE_URL. Until now those values came from
# the deployment's environment, so an operator could not change a
# provider's key or endpoint from the product -- the only way was to
# edit a file outside the product and recreate the stack.
#
# A Connection is that value, stored where the operator can edit it.
# The key is encrypted at rest (api_key_enc, same as every other key
# in this product) and is never returned by any route.
class Connection(BotBase):
    """An operator-editable provider connection (v2.2.158)."""
    __tablename__ = "connection"
    # The provider name. It becomes an env var name, so it is a safe
    # identifier -- see app.connections.
    provider: Mapped[str] = mapped_column(String(64), primary_key=True)
    label: Mapped[str] = mapped_column(String(128), default="")
    kind: Mapped[str] = mapped_column(String(32), default="openai_compatible")
    base_url: Mapped[str] = mapped_column(String(256), default="")
    api_key_enc: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    probe_model: Mapped[str] = mapped_column(String(128), default="")
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[float] = mapped_column(Float, default=lambda: datetime.now().timestamp())
    updated_at: Mapped[float] = mapped_column(Float, default=lambda: datetime.now().timestamp())


class BotCreditAccount(BotBase):
    __tablename__ = "bot_credit_account"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    bot_id: Mapped[str] = mapped_column(ForeignKey("bot.id"), unique=True)
    starting_balance: Mapped[float] = mapped_column(Float, default=1_000_000.0)
    current_balance: Mapped[float] = mapped_column(Float, default=1_000_000.0)
    total_spent: Mapped[float] = mapped_column(Float, default=0.0)
    low_balance_pinged: Mapped[bool] = mapped_column(Boolean, default=False)
    # v2.0: track thinking-token spend separately for cost dashboards
    thinking_tokens_used: Mapped[int] = mapped_column(BigInteger, default=0)
    updated_at: Mapped[float] = mapped_column(Float, default=lambda: datetime.now().timestamp())
    bot: Mapped[Bot] = relationship(back_populates="credit")


# ---- Thread (renamed Job/Task) ----
class Thread(BotBase):
    __tablename__ = "thread"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    owner_user_id: Mapped[str] = mapped_column(String(64), default="local")
    parent_thread_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    title: Mapped[str] = mapped_column(String(256))
    kind: Mapped[str] = mapped_column(String(32), default="user_prompt")  # user_prompt | routine_run | webhook
    routine_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    assigned_bots: Mapped[list[str]] = mapped_column(JSON, default=list)
    # v2.2.145: "parked" is a state too -- a job waiting for the
    # provider's plan limit to reset, which the kernel resumes by
    # itself. It is NOT "awaiting_user": nobody has to answer anything.
    state: Mapped[str] = mapped_column(String(32), default="open")  # open | awaiting_user | awaiting_bot | parked | done | abandoned
    workspace_path: Mapped[str] = mapped_column(String(512), default="")
    # The actual brief / prompt body. Optional — when empty, the dispatcher
    # uses the title as the spec. The brief is the long-form description
    # of what the user wants done (markdown, attachments references, etc).
    brief: Mapped[str] = mapped_column(Text, default="")
    # v2.2.5: the exact file name the deliverable must be written to
    # (e.g. "flowsync-landing-page.md"). The dispatcher forwards it in
    # the job spec, and the kernel propagates it to the COO so the
    # worker writes THAT file instead of inventing its own name. Before
    # this, the spec field was read by nothing and every job shipped a
    # generically-named "deliverable.md".
    deliverable_filename: Mapped[str | None] = mapped_column(String(128), nullable=True)
    # v2.2.55: the DELIVERABLE CONTRACT for a job that is not a single
    # document -- a landing page, a web app, a game, a set of images.
    # It names the files the worker must write, the entry point, and the
    # archive format:
    #   {"required_files": ["index.html", "styles.css"],
    #    "entry": "index.html", "package_format": "zip"}
    # The kernel enforces it: every named file must exist, and the
    # entry point must actually load.
    deliverable_spec: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    # v2.2.276: THE QUALITY BAR -- the score this job's work has to reach.
    #
    # The customer asked for it in their own words: "the quality score of
    # a job should default to 0.90 and be changeable by the user before
    # the job is submitted. A (0.60 / 1.00) for a finished job should
    # only be acceptable if that is what is defined at the outset."
    #
    # So the bar is a PROMISE made before the work starts, and the
    # finished job is read against it. It is nullable on purpose: a row
    # that predates the bar has NOT made one, and the reader turns that
    # into the default rather than into a number the customer never
    # chose.
    quality_bar: Mapped[float | None] = mapped_column(Float, nullable=True)
    thinking_mode_override: Mapped[str] = mapped_column(String(32), default="inherit_from_bot")
    # If this Thread was created by running a Skill, store the Skill id
    # here so the Work page can surface "Run by skill: X" and so verifications
    # can be linked back.
    skill_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[float] = mapped_column(Float, default=lambda: datetime.now().timestamp())
    updated_at: Mapped[float] = mapped_column(Float, default=lambda: datetime.now().timestamp())
    # v2.1: the legacy /api/jobs task id this thread maps to. Set
    # when dispatch_thread_via_bot() forwards the thread to the
    # legacy runtime. Lets poll_thread() look up the exact legacy
    # task in tasks.json instead of guessing from title matching.
    # Empty string until the first dispatch lands.
    legacy_job_id: Mapped[str] = mapped_column(String(64), default="")
    # v2.1: kernel-side failure note (e.g. "task abandoned after
    # 3 barrier timeouts") that the v2 dashboard surfaces in the
    # thread detail. Set by poll_thread() when the legacy task
    # transitions to failed/delivered.
    brief_failure_reason: Mapped[str] = mapped_column(Text, default="")
    # v2.1.4: pin a thread so it stays at the top of the job list no
    # matter how old it is. The list is paged (20 at a time) and the
    # archive is a long tail, so without this a job you care about
    # would scroll out of reach.
    pinned: Mapped[bool] = mapped_column(Boolean, default=False)


# ---- Routine ----
class Routine(BotBase):
    __tablename__ = "routine"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    owner_user_id: Mapped[str] = mapped_column(String(64), default="local")
    # v2.1 schema: friendly fields matching the dashboard view. Legacy
    # `name`/`instruction` columns are still on the table as fallbacks
    # so older code paths that read them keep working.
    title: Mapped[str] = mapped_column(String(256), default="")
    brief: Mapped[str] = mapped_column(Text, default="")
    schedule: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    # Legacy columns (kept for back-compat with the runner)
    name: Mapped[str] = mapped_column(String(128), default="")
    schedule_kind: Mapped[str] = mapped_column(String(16), default="cron")
    schedule_expr: Mapped[str] = mapped_column(String(256), default="")
    instruction: Mapped[str] = mapped_column(Text, default="")
    assigned_bots: Mapped[list[str]] = mapped_column(JSON, default=list)
    last_run_at: Mapped[float | None] = mapped_column(Float, nullable=True)
    last_run_thread_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    last_n_runs: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)  # ring of last 20
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    next_run_at: Mapped[float | None] = mapped_column(Float, nullable=True)
    created_at: Mapped[float] = mapped_column(Float, default=lambda: datetime.now().timestamp())
    updated_at: Mapped[float] = mapped_column(Float, default=lambda: datetime.now().timestamp())


# ---- Skill (a reusable multi-step workflow) ----
#
# A Skill is a named, reviewable workflow: "draft the morning blog brief",
# "verify the release notes against the docs", "post the daily standup".
# Skills differ from Routines in three ways:
#
#   1. Skills are runnable on demand AND schedulable. A Routine binds a
#      schedule to one or more Skills.
#   2. Skills have explicit verification steps the Bot must complete
#      before declaring success. A Skill that produces output without
#      verification is half a Skill.
#   3. Skills can be shared across Bots (assigned_to) and across users
#      via the Template entity.
#
# The data model is deliberately a thin wrapper around JSON: each Skill
# owns a list of steps (instruction strings), a list of verifications
# (string predicates the Bot must satisfy), and a list of allowed tools
# (so a Skill can lock down what the Bot is allowed to invoke while
# executing it).
class Skill(BotBase):
    __tablename__ = "skill"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(128))
    description: Mapped[str] = mapped_column(Text, default="")
    outcome: Mapped[str] = mapped_column(Text, default="")  # the one-sentence definition of done
    steps: Mapped[list[str]] = mapped_column(JSON, default=list)  # ordered
    verifications: Mapped[list[str]] = mapped_column(JSON, default=list)  # must all be true
    allowed_tools: Mapped[list[str]] = mapped_column(JSON, default=list)  # empty = inherit from Bot
    requires_approval_for: Mapped[list[str]] = mapped_column(JSON, default=list)  # tool names that gate on user
    assigned_bots: Mapped[list[str]] = mapped_column(JSON, default=list)
    tags: Mapped[list[str]] = mapped_column(JSON, default=list)
    owner_user_id: Mapped[str] = mapped_column(String(64), default="local")
    created_at: Mapped[float] = mapped_column(Float, default=lambda: datetime.now().timestamp())
    updated_at: Mapped[float] = mapped_column(Float, default=lambda: datetime.now().timestamp())


# ---- Approval queue (user gates destructive actions) ----
#
# Bots do not run destructive actions without explicit user approval.
# When a Bot wants to do something in `requires_approval_for` (e.g.
# run_shell, write_file, send_email, post_publicly, mark_done_for_shipping),
# it pauses and creates an ApprovalRequest. The dashboard surfaces
# pending requests on the Work page and the user clicks Approve / Deny.
class ApprovalRequest(BotBase):
    __tablename__ = "approval_request"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    thread_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    bot_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    action: Mapped[str] = mapped_column(String(64))  # tool name e.g. "run_shell"
    summary: Mapped[str] = mapped_column(Text, default="")  # human-readable: "send email to alice@..."
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)  # args the Bot intended to send
    risk: Mapped[str] = mapped_column(String(16), default="medium")  # low | medium | high
    status: Mapped[str] = mapped_column(String(16), default="pending")  # pending | approved | denied | expired
    decided_at: Mapped[float | None] = mapped_column(Float, nullable=True)
    decided_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    expires_at: Mapped[float | None] = mapped_column(Float, nullable=True)
    created_at: Mapped[float] = mapped_column(Float, default=lambda: datetime.now().timestamp())


# ---- Plugin ----
class Plugin(BotBase):
    __tablename__ = "plugin"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    kind: Mapped[str] = mapped_column(String(16), default="internal")  # internal | mcp
    name: Mapped[str] = mapped_column(String(128))
    version: Mapped[str] = mapped_column(String(32), default="0.1.0")
    manifest: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    required_env: Mapped[list[str]] = mapped_column(JSON, default=list)
    env_enc: Mapped[dict[str, bytes]] = mapped_column(JSON, default=dict)  # env_var_name → encrypted
    enabled_by_bot: Mapped[dict[str, bool]] = mapped_column(JSON, default=dict)
    installed_at: Mapped[float] = mapped_column(Float, default=lambda: datetime.now().timestamp())
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    # --- live runtime state (mirrored from plugin_manager; used by the
    #     dashboard when the live process is down so we still show history)
    command: Mapped[str] = mapped_column(String(256), default="")  # what to spawn
    args_json: Mapped[list[str]] = mapped_column(JSON, default=list)  # argv
    cwd: Mapped[str] = mapped_column(String(256), default="")
    last_status: Mapped[str] = mapped_column(String(16), default="disabled")  # running | unhealthy | crashed | starting | disabled
    last_error: Mapped[str] = mapped_column(Text, default="")
    last_ping_at: Mapped[float] = mapped_column(Float, default=0.0)
    call_count: Mapped[int] = mapped_column(Integer, default=0)
    avg_latency_ms: Mapped[float] = mapped_column(Float, default=0.0)
    recent_calls: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)  # last 50
    cached_tools: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)


# ---- Bot event (lightweight activity tick for active indicators) ----
class BotEvent(BotBase):
    __tablename__ = "bot_event"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    bot_id: Mapped[str] = mapped_column(String(64))
    event: Mapped[str] = mapped_column(String(32))  # action: thinking | calling_tool | talking | idle
    task_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    note: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[float] = mapped_column(Float, default=lambda: datetime.now().timestamp())


# ---- engine helpers ----
_bot_engine = None
_bot_SessionLocal: sessionmaker | None = None


def get_bot_engine(data_dir: Path | None = None):
    """Singleton SQLAlchemy engine for the v2.0 models. Uses the
    same SQLite file as v0.8.19 (control-plane.sqlite) so data
    sits in the same place; the two bases share a connection
    pool via different sessions.

    v2.2.4: ``AGENT_CORP_BOT_DB`` overrides the DB path outright.
    The company subprocess runs with ``AGENT_CORP_DATA=/data/companies``
    (that is where the company volume lives), so the default resolution
    opened the empty stub ``/data/companies/control-plane.sqlite``
    instead of the real ``/data/control-plane.sqlite`` that holds the
    v2 Bot table. Every per-Bot setting (model chain, thinking mode,
    accent colour) was therefore invisible to the runtime, and the
    agents silently used the hardcoded "MiniMax-M3" instead of the
    configured MiniMax-M3.1-Flash primary.
    """
    global _bot_engine, _bot_SessionLocal
    explicit_db = os.environ.get("AGENT_CORP_BOT_DB")
    if explicit_db:
        wanted = Path(explicit_db)
    else:
        d = data_dir or default_data_dir()
        wanted = d / "control-plane.sqlite"
    if _bot_engine is not None:
        # Same rule as app.db.get_engine: a singleton that ignores its
        # argument hands back the wrong database. A different DB path
        # means a different database, so re-point the engine.
        existing = _bot_engine.url.database
        if existing and str(wanted) != str(existing):
            try:
                _bot_engine.dispose()
            except Exception:
                pass
            _bot_engine = None
            _bot_SessionLocal = None
    if _bot_engine is None:
        from app.db import get_engine as _get_v08_engine
        _get_v08_engine(data_dir)  # ensure base tables + light migrations are run
        db_path = wanted
        db_path.parent.mkdir(parents=True, exist_ok=True)
        _bot_engine = create_engine(
            f"sqlite:///{db_path}",
            echo=False,
            connect_args={"check_same_thread": False},
            pool_size=20,
            max_overflow=40,
        )
        from sqlalchemy import event
        @event.listens_for(_bot_engine, "connect")
        def _set_pragma(dbapi_conn, _):
            cur = dbapi_conn.cursor()
            cur.execute("PRAGMA journal_mode=WAL")
            cur.execute("PRAGMA foreign_keys=ON")
            cur.close()
        BotBase.metadata.create_all(_bot_engine)
        _apply_lightweight_migrations(_bot_engine)
        _bot_SessionLocal = sessionmaker(bind=_bot_engine, expire_on_commit=False)
    return _bot_engine


def _apply_lightweight_migrations(engine) -> None:
    """Add columns to existing SQLite tables that were declared in code
    after the table was created. SQLite ALTER TABLE is restricted to adding
    nullable columns with no default — which is exactly what we want.

    As of v2.1 this auto-discovers every column on every ORM class
    declared on BotBase and adds any missing one. We previously maintained
    a hand-written list and forgot `thread.brief` once; auto-discovery
    means we can never forget a column again.
    """
    from sqlalchemy import text as _sql_text
    import logging as _logging

    log = _logging.getLogger("agent-corp.migrate")
    added: list[tuple[str, str]] = []

    # Type map: SQLAlchemy Python type → SQLite-friendly ALTER ADD COLUMN
    # type. We bias toward the SQLite dialect so ALTER TABLE accepts the
    # statement. JSON columns store pickled dicts in this project, so
    # TEXT is the safe choice for new JSON columns (SQLite has no native
    # JSON type and SQLAlchemy's JSON type uses TEXT underneath anyway).
    type_for = {
            "VARCHAR": "VARCHAR(512)",
            "STRING": "VARCHAR(512)",
            "TEXT": "TEXT",
            "INTEGER": "INTEGER",
            "INT": "INTEGER",
            "FLOAT": "FLOAT",
            "BOOLEAN": "INTEGER",
            "JSON": "TEXT",
            "DATETIME": "TIMESTAMP",
    }

    with engine.begin() as conn:
        # Walk every ORM table declared on BotBase
        for table_name, table in BotBase.metadata.tables.items():
            try:
                info = conn.execute(_sql_text(f"PRAGMA table_info({table_name})")).fetchall()
            except Exception:
                continue
            existing = {row[1].lower() for row in info}
            for col in table.columns:
                if col.name.lower() in existing:
                    continue
                # Skip columns that aren't nullable AND have no server
                # default — SQLite ALTER TABLE cannot add them. The ORM
                # classes in this project use `default=...` for new
                # columns so they're always nullable-ish enough.
                if not col.nullable and col.default is None and col.server_default is None:
                    log.warning(
                        "migrations: cannot add non-nullable %s.%s without default; skipping",
                        table_name, col.name,
                    )
                    continue
                # Resolve the SQL type
                col_type = type(col.type).__name__.upper()
                sql_type = type_for.get(col_type, "TEXT")
                try:
                    conn.execute(_sql_text(
                        f"ALTER TABLE {table_name} ADD COLUMN {col.name} {sql_type}"
                    ))
                    added.append((table_name, col.name))
                except Exception as e:
                    log.warning(
                        "migrations: failed to add %s.%s (%s): %s",
                        table_name, col.name, sql_type, e,
                    )
        if added:
            log.info("migrations: added columns: %s", added)


def get_bot_session() -> Session:
    if _bot_SessionLocal is None:
        get_bot_engine()
    return _bot_SessionLocal()


def make_bot_session() -> Session:
    """Non-scoped session factory for background jobs."""
    if _bot_SessionLocal is None:
        get_bot_engine()
    return _bot_SessionLocal()
