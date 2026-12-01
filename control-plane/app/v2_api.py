"""v2.0 API endpoints for Bot-first rewrite.

Thin endpoints layered on top of bot_models.py. Coexists with v0.8.19
endpoints during migration. The dashboard talks to these; legacy
endpoints continue to return v0.8.x shapes for older clients.

Routes:
- GET  /api/v2/bots                  list all Bots
- GET  /api/v2/bots/active           Bots with recent activity (active indicator)
- POST /api/v2/bots                  create a Bot
- GET  /api/v2/bots/{bot_id}         fetch a Bot
- PATCH /api/v2/bots/{bot_id}        edit prompt / model chain / thinking override
- POST /api/v2/bots/{bot_id}/toggle  enable/disable
- DELETE /api/v2/bots/{bot_id}       delete a Bot

- GET  /api/v2/threads               list Threads
- POST /api/v2/threads               open a Thread (creates+spawns the Bots)
- GET  /api/v2/threads/{id}          fetch a Thread

- GET  /api/v2/customers             list the customers (operator only)
- POST /api/v2/customers             create a customer, issue its key
- GET  /api/v2/customers/me          who the caller is
- DELETE /api/v2/customers/{id}      revoke a customer's key
- POST /api/v2/customers/{id}/rotate-key  issue a new key

- GET  /api/v2/routines              list Routines
- POST /api/v2/routines              create a Routine (cron + thread spawn)
- PATCH /api/v2/routines/{id}        edit
- DELETE /api/v2/routines/{id}       delete
- POST /api/v2/routines/{id}/run-now trigger immediately

- GET  /api/v2/plugins               list installed Plugins
- POST /api/v2/plugins/install       install a Plugin (from manifest)
- DELETE /api/v2/plugins/{id}        uninstall

- GET  /api/v2/users/me              fetch the (singleton) user prefs
- PATCH /api/v2/users/me              update prefs

- GET  /api/v2/providers             which providers are LIVE here (keys present)

- POST /api/v2/events                record a Bot action tick (for active indicator)
"""
from __future__ import annotations

import logging
import os
import time
import uuid
from datetime import datetime
from typing import Any
from urllib.parse import quote as _url_quote

# v2.2.94: this module had NO logger, and ``release_thread`` used one
# (``log.warning(...)``) on the path where the thread's mirror update
# fails. That was a NameError, not a warning: the release had already
# SUCCEEDED against the company runtime, and then the bookkeeping
# failure turned the whole endpoint into a 500 -- telling the operator
# that the release failed when it did not.
log = logging.getLogger("agent-corp.v2")

# v2.2.276: THE QUALITY BAR -- the score a job's work has to reach.
#
# The customer asked for it in their own words: "the quality score of a
# job should default to 0.90 and be changeable by the user before the
# job is submitted. A (0.60 / 1.00) for a finished job should only be
# acceptable if that is what is defined at the outset."
#
# So the bar is a PROMISE made before the work starts. It defaults to
# 0.90, the customer may set it before the job is dispatched, and the
# finished job is read against it.
DEFAULT_QUALITY_BAR = 0.90


def _effective_quality_bar(value: Any) -> float:
    """The bar in force for a job: what the customer chose, or the default.

    An absent bar is NOT the same fact as a bar of 0.90 -- a job that
    predates the feature never made a promise -- but the customer reads
    one number, and the number is the bar the work is judged against.
    """
    try:
        if value is None:
            return DEFAULT_QUALITY_BAR
        bar = float(value)
    except (TypeError, ValueError):
        return DEFAULT_QUALITY_BAR
    if bar < 0.0:
        return 0.0
    if bar > 1.0:
        return 1.0
    return bar


def _read_quality_bar(value: Any) -> float | None:
    """The bar the customer chose, or None when they chose nothing.

    A value that is not a number is refused rather than guessed: a bar
    the customer did not intend is worse than no bar at all.
    """
    if value is None or value == "":
        return None
    try:
        bar = float(value)
    except (TypeError, ValueError):
        raise HTTPException(400, "quality_bar must be a number between 0 and 1")
    if bar < 0.0 or bar > 1.0:
        raise HTTPException(400, "quality_bar must be between 0 and 1")
    return bar

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response

from app import avatars
from app import catalog as catalog_mod
from app import connections as connections_mod
from app import tenancy
from app.bot_models import (
    Bot, BotCreditAccount, BotModel, BotEvent,
    Routine, Thread, Plugin, UserAccount,
    Skill, ApprovalRequest, Connection,
    get_bot_session, make_bot_session,
)

router = APIRouter(prefix="/api/v2", tags=["v2"])


# ============================================================
# Auth — the operator's view of the key, and of the mode
# ============================================================

@router.get("/auth/key")
def auth_key(request: Request):
    """The control plane's API key, for the operator. Owner-only.

    The dashboard has to be able to SHOW the operator the key of the
    product they are running -- a customer who wants to call the API
    needs it, and an operator who has lost it needs to get it back.
    So the product needs a way to hand it out, and that way has to be
    closed to everyone else.

    The owner credential IS the API key: it is the only credential
    this control plane has for privileged routes. The route checks it
    with the same constant-time comparison the middleware uses, so the
    key is never handed to a caller that could not already use the
    whole API.

    The MODE is reported either way, and the mode is not a secret:

    * a key configured -> ``{"key": "<the key>", "auth_required": true}``
    * no key configured -> ``{"key": "", "auth_required": false}``

    The second case is the product's open mode: with nothing
    configured the API behaves exactly as it always has, and there is
    no key to publish.
    """
    from app import auth as api_auth

    if not api_auth.owner_ok(request):
        raise HTTPException(
            401,
            "this route needs the owner credential: send the API key as "
            "X-API-Key, or as Authorization: Bearer <key>.")
    key = api_auth.configured_key()
    return {"key": key, "auth_required": bool(key)}


# ============================================================
# Customers — the identities a paying customer signs in with
# ============================================================
#
# v2.1.31. The control plane had ONE credential (the operator's API
# key) and ONE view of the work (everybody's jobs). A customer of the
# platform could not be represented at all.
#
# A customer is created here by the OPERATOR and gets a credential of
# its own. The credential is shown exactly once -- the control plane
# keeps only its hash, so there is no way to read it back, and the
# operator can rotate it if it leaks.
#
# The customer's jobs are its own: every thread route is scoped to
# the caller's customer (see app.tenancy). The operator keeps the
# whole view, because the operator is the one running the company.


@router.get("/customers/me")
def customer_me(request: Request = None):
    """Who the caller is.

    A customer uses this to check that its credential still works and
    to learn which customer it is. The operator gets the operator's
    own identity back.
    """
    principal = tenancy.resolve_principal(request)
    if principal.is_operator:
        return {"kind": "operator", "customer_id": None,
                "display_name": principal.display_name}
    return {"kind": "customer", "customer_id": principal.customer_id,
            "display_name": principal.display_name}


@router.get("/customers")
def list_customers(request: Request = None):
    """Every customer of this platform. Operator only.

    The list never carries a credential: a customer key is shown once,
    when it is issued, and the hash is not a credential either.
    """
    tenancy.require_operator(tenancy.resolve_principal(request))
    return {"customers": tenancy.list_customers()}


@router.post("/customers")
def create_customer(body: dict[str, Any], request: Request = None):
    """Create a customer and issue its key. Operator only.

    The response carries the key ONCE. It is not stored in plaintext,
    so it cannot be shown again -- rotate the key instead.
    """
    tenancy.require_operator(tenancy.resolve_principal(request))
    customer, api_key = tenancy.create_customer((body or {}).get("display_name"))
    out = dict(customer)
    out["api_key"] = api_key
    return out


@router.delete("/customers/{customer_id}")
def revoke_customer(customer_id: str, request: Request = None):
    """Revoke a customer's key. Operator only.

    The customer's jobs stay theirs -- they were paid for. What stops
    working is the credential.
    """
    tenancy.require_operator(tenancy.resolve_principal(request))
    return tenancy.revoke_customer(customer_id)


@router.post("/customers/{customer_id}/rotate-key")
def rotate_customer_key(customer_id: str, request: Request = None):
    """Issue a new key for a customer, and kill the old one. Operator only."""
    tenancy.require_operator(tenancy.resolve_principal(request))
    customer, api_key = tenancy.rotate_customer_key(customer_id)
    out = dict(customer)
    out["api_key"] = api_key
    return out


# ============================================================
# Providers -- which providers are LIVE in this deployment
# ============================================================
#
# WHY this exists
#
# A silent provider outage looks exactly like a broken agent. The
# operator submits a job, the job never answers, and nothing on screen
# says "MiniMax has no key here" -- because nothing ever showed it.
#
# The control plane ALREADY knows the whole provider surface: the
# catalog knows every model and its provider, and every company stores
# its own provider key (encrypted at rest). So this endpoint says it
# out loud, per provider:
#
#   * platform_key       -- the platform-level key, from the environment
#   * companies          -- how many companies are configured for it
#   * companies_with_key -- which of those companies have a key
#   * models             -- the catalog models they run
#
# What it does NOT say: any key, any prefix of a key, any length of a
# key. Presence is not a secret; a secret is a secret. So the route is
# NOT owner-only -- it reveals presence, which is what every /api route
# already reveals about the deployment -- but it sits behind the global
# API key like every other /api route.

# The env var the RUNTIME reads for each provider's platform key.
#
# This is the runtime's own map (``RealModelClient._key`` in
# ``agentkernel/agentkernel/model_client.py``) spelled out here, so the
# control plane can answer "is this provider live?" without importing
# the kernel. A provider that is not in this map has no platform key:
# it can only be used with a company-level key.
_PROVIDER_KEY_ENV = {
    "openai": "OPENAI_API_KEY",
    "anthropic": "ANTHROPIC_API_KEY",
    "google": "GOOGLE_API_KEY",
    "minimax": "MINIMAX_API_KEY",
    "custom": "CUSTOM_API_KEY",
}


def _catalog_providers() -> dict[str, dict[str, str]]:
    """The catalog as provider -> {model_id: capability}.

    The CATALOG is the source of truth for which providers exist and
    what their models are called -- not a hard-coded list of four,
    because the product can run more than four providers and the list
    will keep growing.

    A catalog that cannot be read is NOT a 500: it means "we cannot
    enumerate the providers", not "this deployment has no providers",
    so the endpoint answers with an empty provider list.
    """
    try:
        from app import catalog as catalog_mod

        index: dict[str, dict[str, str]] = {}
        for entry in catalog_mod.CATALOG:
            provider = str(entry.get("provider") or "").strip()
            model_id = str(entry.get("model_id") or "").strip()
            if not provider or not model_id:
                continue
            index.setdefault(provider, {})[model_id] = str(
                entry.get("capability") or "")
        return index
    except Exception:  # noqa: BLE001
        return {}


@router.get("/providers")
def list_providers():
    """The provider surface of THIS deployment.

    One entry per provider in the CATALOG, sorted by provider name.
    Each entry says whether the platform key for that provider is set
    in this process, how many companies are configured for it, which
    of those companies have a key, and which catalog models they run.

    The models listed are the ones the deployment actually RUNS: a
    catalog model that at least one company has ENABLED. A company
    counts towards ``companies`` as soon as it has a row for the
    provider -- configured is configured, whatever the model rows say.

    It NEVER raises. A database that cannot be read is a provider with
    no companies; a catalog that cannot be read is an empty provider
    list. An operator asking "is anything live here?" must get an
    ANSWER, not a 500.
    """
    catalog_index = _catalog_providers()
    # The companies' own rows, per provider. Read into plain values
    # inside the session: the rows are detached afterwards, and a
    # detached row asked for an expired attribute raises.
    rows_by_provider: dict[str, list[dict[str, Any]]] = {}
    try:
        from app.db import CompanyModel, make_session

        with make_session() as s:
            for row in s.query(CompanyModel).all():
                rows_by_provider.setdefault(
                    str(row.provider or ""), []).append({
                        "company_id": str(row.company_id or ""),
                        "model_id": str(row.model_id or ""),
                        "capability": str(row.capability or ""),
                        "enabled": bool(row.enabled),
                        "has_key": row.api_key_enc is not None,
                    })
    except Exception as e:  # noqa: BLE001
        log.warning("providers: could not read the company models: %s", e)

    providers: list[dict[str, Any]] = []
    for provider in sorted(catalog_index):
        env_var = _PROVIDER_KEY_ENV.get(provider)
        platform_key = (
            bool((os.environ.get(env_var) or "").strip()) if env_var else False)
        rows = rows_by_provider.get(provider, [])
        catalog_models = catalog_index[provider]

        company_ids = {r["company_id"] for r in rows if r["company_id"]}
        companies_with_key = sorted(
            {r["company_id"] for r in rows
             if r["company_id"] and r["has_key"]})

        models: list[dict[str, Any]] = []
        seen: set[str] = set()
        for r in sorted(rows, key=lambda x: x["model_id"]):
            model_id = r["model_id"]
            if not r["enabled"] or model_id in seen:
                continue
            if model_id not in catalog_models:
                # Not in the catalog: not a model this product offers.
                continue
            seen.add(model_id)
            models.append({
                "model_id": model_id,
                "capability": catalog_models[model_id] or r["capability"],
                # Listed means enabled by at least one company.
                "enabled": True,
            })

        providers.append({
            "provider": provider,
            "platform_key": platform_key,
            "companies": len(company_ids),
            "models": models,
            "companies_with_key": companies_with_key,
        })

    any_ready = any(p["platform_key"] or p["companies_with_key"]
                    for p in providers)
    return {"providers": providers, "any_provider_ready": any_ready}


def _content_type_for(path: Any) -> str:
    """The content type of a stored avatar, from its extension.

    The bytes were sniffed when they were stored, so the extension
    already means what it says.
    """
    ext = str(path).rsplit(".", 1)[-1].lower()
    return {
        "png": "image/png",
        "jpg": "image/jpeg",
        "jpeg": "image/jpeg",
        "gif": "image/gif",
        "webp": "image/webp",
    }.get(ext, "application/octet-stream")


def _gen_id() -> str:
    return uuid.uuid4().hex[:12]


# ============================================================
# Bots
# ============================================================

@router.get("/bots")
def list_bots():
    # full=True so the dashboard's Team view can render each Bot's
    # system prompt, capabilities, guardrails, and credit balance
    # without a second fetch per Bot.
    with get_bot_session() as s:
        bots = s.query(Bot).order_by(Bot.kind.desc(), Bot.name).all()
        return {"bots": [_bot_to_dict(b, full=True) for b in bots]}


@router.get("/bots/active")
def active_bots(within_seconds: int = 8):
    """Bots whose last event is within N seconds. Used by the
    dashboard's 'pulsate when active' indicator.

    Registered BEFORE /bots/{bot_id} so 'active' isn't matched as bot_id.
    """
    cutoff = datetime.now().timestamp() - within_seconds
    with get_bot_session() as s:
        bots = s.query(Bot).filter_by(enabled=True).all()
        last_event_by_bot = {}
        for ev in s.query(BotEvent).order_by(BotEvent.created_at.desc()).limit(500).all():
            if ev.bot_id not in last_event_by_bot:
                last_event_by_bot[ev.bot_id] = (ev.event, ev.created_at)
        out = []
        for b in bots:
            event, when = last_event_by_bot.get(b.id, (None, 0))
            active = bool(when and when >= cutoff)
            out.append({
                "id": b.id,
                "name": b.name,
                "kind": b.kind,
                "enabled": b.enabled,
                "status": b.status,
                "active": active,
                "last_event": event,
                "last_event_at": when,
                "last_heartbeat_at": b.last_heartbeat_at,
            })
        return {"bots": out}


@router.get("/bots/{bot_id}")
def get_bot(bot_id: str):
    with get_bot_session() as s:
        b = s.query(Bot).filter_by(id=bot_id).first()
        if not b:
            raise HTTPException(404, "bot not found")
        return _bot_to_dict(b, full=True)


@router.post("/bots")
def create_bot(body: dict[str, Any]):
    name = (body.get("name") or "").strip()
    if not name:
        raise HTTPException(400, "name is required")
    bot_id = _gen_id()
    with get_bot_session() as s:
        s.add(Bot(
            id=bot_id,
            owner_user_id=body.get("owner_user_id", "local"),
            kind=body.get("kind", "worker"),
            name=name,
            tagline=body.get("tagline", ""),
            sector=body.get("sector", "generalist"),
            status="starting",
            enabled=body.get("enabled", True),
            activated_at=datetime.now().timestamp(),
            volume_path=f"/data/users/local/bots/{bot_id}",
            network_alias=f"bot-{bot_id}",
            system_prompt=body.get("system_prompt"),
            model_chain=catalog_mod.stamp_chain_capabilities(
                body.get("model_chain") or [{"model_id": "claude-sonnet-4-6", "prefer": "auto"}]),
            thinking_mode_override=body.get("thinking_mode_override", "auto"),
            capabilities=body.get("capabilities") or [],
            guardrails=body.get("guardrails") or [],
            persona=body.get("persona", ""),
            created_at=datetime.now().timestamp(),
            updated_at=datetime.now().timestamp(),
        ))
        s.commit()
    return {"id": bot_id, "name": name}


@router.patch("/bots/{bot_id}")
def update_bot(bot_id: str, body: dict[str, Any]):
    with get_bot_session() as s:
        b = s.query(Bot).filter_by(id=bot_id).first()
        if not b:
            raise HTTPException(404, "bot not found")
        for field in ("name", "tagline", "sector", "kind", "system_prompt",
                      "thinking_mode_override", "persona",
                      "max_cost_usd_per_run"):
            if field in body:
                setattr(b, field, body[field])
        if "model_chain" in body:
            # v2.2.124. The chain travels to the company as it is written,
            # so the capability of each model travels with it. The company
            # learns that image-01 renders an image WITHOUT keeping a
            # second copy of the catalog.
            b.model_chain = catalog_mod.stamp_chain_capabilities(body["model_chain"])
        if "capabilities" in body:
            b.capabilities = body["capabilities"]
        if "guardrails" in body:
            b.guardrails = body["guardrails"]
        b.updated_at = datetime.now().timestamp()
        s.commit()
        return _bot_to_dict(b, full=True)


@router.post("/bots/{bot_id}/toggle")
def toggle_bot(bot_id: str, body: dict[str, Any] | None = None):
    with get_bot_session() as s:
        b = s.query(Bot).filter_by(id=bot_id).first()
        if not b:
            raise HTTPException(404, "bot not found")
        body = body or {}
        b.enabled = bool(body.get("enabled", not b.enabled))
        b.updated_at = datetime.now().timestamp()
        if b.enabled and not b.activated_at:
            b.activated_at = datetime.now().timestamp()
        s.commit()
        return {"id": bot_id, "enabled": b.enabled}


@router.delete("/bots/{bot_id}")
def delete_bot(bot_id: str):
    with get_bot_session() as s:
        b = s.query(Bot).filter_by(id=bot_id).first()
        if not b:
            raise HTTPException(404, "bot not found")
        # Soft delete — keeps the history of credit accounts / events.
        b.status = "deleted"
        b.enabled = False
        b.updated_at = datetime.now().timestamp()
        s.commit()
        return {"id": bot_id, "deleted": True}


@router.post("/bots/reseed-defaults")
def reseed_default_bot_pack():
    """Force-replace the 10 default Bots with the current DEFAULT_BOT_PACK.
    Idempotent: existing bots whose names match the pack are wiped and
    replaced. Other bots are untouched.
    """
    from app.migrate_to_v2 import run_reseed_defaults
    run_reseed_defaults()
    with get_bot_session() as s:
        bots = s.query(Bot).order_by(Bot.kind.desc(), Bot.name).all()
        return {"ok": True, "count": len(bots), "bots": [_bot_to_dict(b) for b in bots]}


def _bot_to_dict(b: Bot, full: bool = False) -> dict[str, Any]:
    out = {
        "id": b.id,
        "name": b.name,
        "tagline": b.tagline,
        "kind": b.kind,
        "sector": b.sector,
        "status": b.status,
        "enabled": b.enabled,
        "activated_at": b.activated_at,
        "last_heartbeat_at": b.last_heartbeat_at,
        "model_chain": b.model_chain or [],
        "thinking_mode_override": b.thinking_mode_override,
        "capabilities": b.capabilities or [],
        "guardrails": b.guardrails or [],
        "created_at": b.created_at,
        "updated_at": b.updated_at,
        "container_port": b.container_port,
        "base_url": b.base_url,
    }
    if full:
        out["system_prompt"] = b.system_prompt
        out["persona"] = b.persona
        out["max_cost_usd_per_run"] = b.max_cost_usd_per_run
        if b.credit:
            out["credit"] = {
                "starting": b.credit.starting_balance,
                "current": b.credit.current_balance,
                "spent": b.credit.total_spent,
                "thinking_tokens_used": b.credit.thinking_tokens_used,
            }
    return out


# ============================================================
# Backups
# ============================================================


@router.get("/backups")
def list_backups(request: Request = None):
    """Every snapshot of the customer's work on disk, newest first.

    The customer asked for the work to be saved somewhere it cannot
    die with the box, so the answer has to be READABLE: where the
    copies are, when they were taken, and how much they hold.
    """
    tenancy.require_operator(tenancy.resolve_principal(request))
    from app import backup as backup_mod
    return {
        "backups": backup_mod.list_snapshots(),
        "destinations": [str(p) for p in backup_mod.backup_destinations()],
    }


@router.post("/backups")
def take_backup(request: Request = None):
    """Take a snapshot NOW.

    The timer takes one every AGENT_CORP_BACKUP_INTERVAL_SECONDS; this
    is the operator saying "not now, now".
    """
    tenancy.require_operator(tenancy.resolve_principal(request))
    from app import backup as backup_mod
    return backup_mod.snapshot()


# The brief, written from the customer's own files
# ============================================================


@router.post("/brief/auto-write")
def auto_write_brief(body: dict[str, Any], request: Request = None):
    """Write the brief from the files the customer attached.

    The customer asked for it: "an auto-write feature, maybe as a
    toggle, that can write the brief from the actual files I send as
    attachments and self updates when more are added".

    The files travel as bytes, because a PDF is not text: the text is
    read on this side (app.pdf_text), where the reader lives, and the
    brief is written from what could be read.

    The answer carries what it was written from, so the customer can
    see which file said what -- and a failure is a sentence, not a
    blank brief.
    """
    from app import auto_brief
    return auto_brief.write_brief(
        instruction=str(body.get("instruction") or ""),
        sources=list(body.get("sources") or []),
        current_brief=str(body.get("current_brief") or ""),
    )


# Threads
# ============================================================

@router.get("/threads")
def list_threads(request: Request = None, limit: int = 0, offset: int = 0,
                 order: str = "newest", q: str = ""):
    """List Threads.

    The list is paged: ``limit``/``offset`` return one page, and the
    response carries ``total`` so the client can show "page 3 of 9".
    Pinned threads sort first, so pinning keeps a job at the top of
    page 1 no matter how old it is. ``limit=0`` means "everything" and
    is what the old clients expect.

    The list is SCOPED (v2.1.31): the operator sees every job, and a
    customer sees the jobs that customer owns. The count is the count
    of what the caller may see, not of what exists.

    v2.2.166. TWO THINGS THE CUSTOMER ASKED FOR.

    * ``order`` -- "newest" (the default) or "oldest". "Most recent"
      means most recently CREATED, and the customer wants to be able to
      see the other end of the list too. An order nobody recognises is
      a REFUSAL, not a silent fallback: a list that quietly sorts
      itself differently from what was asked for is the defect this
      whole rule exists to stop.
    * ``q`` -- a search. It matches the TITLE and the BRIEF, so "where
      is my Tico Coffee job" finds the job even when the title does not
      say Tico Coffee.

    The count in the response is the count of what MATCHES, so the
    client can say "3 of 351" and mean it.
    """
    want_order = (order or "newest").strip().lower()
    if want_order not in ("newest", "oldest"):
        raise HTTPException(
            400,
            "unknown order %r: the order is 'newest' or 'oldest'" % order,
        )
    principal = tenancy.resolve_principal(request)
    with get_bot_session() as s:
        from sqlalchemy import or_
        # v2.2.166. The query object is named ``query`` and not ``q``:
        # ``q`` is the SEARCH the customer typed, and a parameter that
        # shadows the query it is applied to is a bug waiting for a
        # Tuesday.
        query = tenancy.scope_threads(s.query(Thread), principal)
        # v2.2.166. The SEARCH. It matches the title and the brief,
        # because the customer remembers what they ASKED for, not what
        # they titled it.
        needle = (q or "").strip()
        if needle:
            like = f"%{needle}%"
            query = query.filter(or_(
                Thread.title.ilike(like),
                Thread.brief.ilike(like),
                Thread.id.ilike(like),
            ))
        total = query.count()
        # v2.2.164. NEWEST FIRST, BY CREATION.
        #
        # The list used to be ordered by `updated_at` -- the last time a
        # job was TOUCHED -- so a job that had just been created sank as
        # soon as an older job was worked on. The customer creates a job
        # and looks for it at the top of the list, and it was not there.
        #
        # Live proof on the deployed build: the newest job by creation sat
        # at position 3 of 232, because two older jobs had been updated
        # after it.
        #
        # This is the ORDER THE PAGINATION IS BUILT ON, so it has to be
        # the order the dashboard renders too -- otherwise page 1 holds
        # one set of jobs and the list shows another.
        #
        # v2.2.166. "oldest" is the same rule read from the other end.
        # PINNED STAYS FIRST in both: that is what pinning is FOR, and a
        # pinned job is the one the customer wants to keep in view.
        #
        # The TIE-BREAK is the same in both too: two jobs created in the
        # same second, the one that is MOVING goes first. A tie-break is
        # not a direction.
        #
        # v2.2.170. A NULL PIN IS NOT A PIN.
        #
        # `Thread.pinned.desc()` is `ORDER BY pinned DESC`, and SQLite
        # sorts NULL LAST in a DESC order -- so every legacy thread whose
        # `pinned` was never set (226 of the 353 on the live database)
        # was pushed to the BOTTOM of the list, below every job that had
        # been explicitly unpinned, whatever their creation dates.
        #
        # That broke the rule in two ways at once. The list was not
        # "PINNED FIRST, then NEWEST FIRST BY CREATION" -- there was a
        # hidden seam in the middle of it. And the API's order and the
        # DASHBOARD's order disagreed, because the API serialises
        # `pinned` as a bool (so NULL becomes False) and the dashboard
        # sorts on that bool. The two lists differed at 9 positions on
        # the live database -- which is the defect v2.2.164 was written
        # to kill, back again through a different door.
        #
        # The fix is ONE expression, and it is in the ONE place that
        # owns the order: COALESCE(pinned, 0). A thread that was never
        # pinned is unpinned, and it sorts with every other unpinned
        # thread, by creation.
        #
        # v2.2.332. THE NEWEST JOB IS ALWAYS ON TOP. THE PIN DOES NOT
        # OUTRANK RECENCY.
        #
        # The customer looked at the DEPLOYED list -- five jobs created
        # THIRTY DAYS EARLIER, all pinned, sitting at the top, and the
        # "1h and 2h" jobs buried underneath them -- and said:
        #
        #   "when it comes to the threads sorting the most recent jobs
        #    should always show on top so the 1h and 2h in order of date
        #    and time"
        #
        #   "its easier to sort them by date and time descending that
        #    would work also"
        #
        # So the order is BY DATE AND TIME, DESCENDING: `created_at` is
        # the PRIMARY key, and the pin is a TIE-BREAK between two jobs
        # created in the same second -- not a rule that puts a
        # thirty-day-old job above a one-hour-old one.
        #
        # This is still the ORDER THE PAGINATION IS BUILT ON, so it has
        # to be the order the dashboard renders too -- otherwise page 1
        # holds one set of jobs and the list shows another.
        from sqlalchemy import func
        pin = func.coalesce(Thread.pinned, 0)
        if want_order == "oldest":
            query = query.order_by(Thread.created_at.asc(), pin.desc(),
                                   Thread.updated_at.desc())
        else:
            query = query.order_by(Thread.created_at.desc(), pin.desc(),
                                   Thread.updated_at.desc())
        if limit and limit > 0:
            query = query.offset(max(0, offset)).limit(limit)
        threads = query.all()
        return {
            "threads": [_thread_to_dict(t) for t in threads],
            "total": total,
            "limit": limit,
            "offset": max(0, offset),
            "order": want_order,
            "query": needle,
        }


@router.get("/threads/{thread_id}")
def get_thread(thread_id: str, request: Request = None):
    with get_bot_session() as s:
        principal = tenancy.resolve_principal(request)
        t = tenancy.get_scoped_thread(s, thread_id, principal)
        return _thread_to_dict(t, full=True)


@router.patch("/threads/{thread_id}")
def patch_thread(thread_id: str, body: dict[str, Any], request: Request = None):
    """Edit a Thread's title, brief, assigned_bots, thinking_mode_override,
    state, or workspace_path. Used by the Work page to update state from
    the dashboard (e.g. "Done" button, edit brief, change assigned Bots).

    Scoped (v2.1.31): a customer may edit their own job and nobody
    else's. Somebody else's job is a 404, not a 403 -- the caller must
    not learn that it exists."""
    with get_bot_session() as s:
        principal = tenancy.resolve_principal(request)
        t = tenancy.get_scoped_thread(s, thread_id, principal)
        if "title" in body:
            t.title = (body.get("title") or "").strip() or t.title
        if "brief" in body:
            t.brief = body.get("brief") or ""
        if "assigned_bots" in body and isinstance(body["assigned_bots"], list):
            t.assigned_bots = body["assigned_bots"]
        if "thinking_mode_override" in body:
            t.thinking_mode_override = body["thinking_mode_override"]
        if "state" in body:
            t.state = body["state"]
        if "workspace_path" in body:
            t.workspace_path = body["workspace_path"]
        if "pinned" in body:
            t.pinned = bool(body["pinned"])
        # v2.2.276: the quality bar may be changed BEFORE the job is
        # dispatched -- it is a promise made at the outset, so once the
        # job is running the promise is the promise.
        if "quality_bar" in body:
            if (getattr(t, "legacy_job_id", "") or "").strip():
                raise HTTPException(
                    409,
                    "this job has already started, so its quality bar is "
                    "the one it was opened with")
            t.quality_bar = _read_quality_bar(body.get("quality_bar"))
        t.updated_at = datetime.now().timestamp()
        s.commit()
        return _thread_to_dict(t, full=True)


@router.delete("/threads/{thread_id}")
def delete_thread(thread_id: str, request: Request = None):
    """Soft-delete a Thread by marking it abandoned. The legacy job is
    left running (the supervisor will mark it abandoned once it stops
    heartbeating). Scoped (v2.1.31): a customer may close their own
    job and nobody else's."""
    with get_bot_session() as s:
        principal = tenancy.resolve_principal(request)
        t = tenancy.get_scoped_thread(s, thread_id, principal)
        t.state = "abandoned"
        t.updated_at = datetime.now().timestamp()
        s.commit()
        return {"id": thread_id, "state": "abandoned"}


@router.post("/threads")
def open_thread(body: dict[str, Any], request: Request = None):
    title = (body.get("title") or "").strip()
    if not title:
        raise HTTPException(400, "title is required")
    brief = (body.get("brief") or "").strip()
    assigned_bots = body.get("assigned_bots") or []
    if not assigned_bots:
        with get_bot_session() as s:
            chief = s.query(Bot).filter_by(kind="chief_of_staff", enabled=True).first()
            if chief:
                assigned_bots = [chief.id]
    thread_id = _gen_id()
    # v2.2.5: optional deliverable file name. Passed through to the job
    # spec so the kernel can pin the exact file the worker must write.
    deliverable_filename = (body.get("deliverable_filename") or "").strip() or None
    # v2.2.55: the deliverable CONTRACT for a job that is a set of files
    # rather than one document -- a landing page, a web app, a game, a
    # set of images. The kernel enforces it: every named file must
    # exist, and the entry point must load.
    deliverable_spec = body.get("deliverable_spec") or body.get("deliverable")
    if not isinstance(deliverable_spec, dict):
        deliverable_spec = None
    else:
        deliverable_spec = {str(k): v for k, v in deliverable_spec.items()
                            if v not in (None, "", [], {})}
    # v2.2.276: THE QUALITY BAR. The score this job's work has to reach.
    #
    # The customer asked for it in their own words: "the quality score of
    # a job should default to 0.90 and be changeable by the user before
    # the job is submitted. A (0.60 / 1.00) for a finished job should
    # only be acceptable if that is what is defined at the outset."
    #
    # So the bar is a PROMISE made before the work starts, it defaults to
    # 0.90, and the customer may set it here, before the job is
    # dispatched. It is stored as it was chosen -- an absent bar is not
    # the same fact as a bar of 0.90, and the reader tells them apart.
    quality_bar = _read_quality_bar(body.get("quality_bar"))
    # v2.1.31: the job's owner is the CALLER, not whatever the body
    # says. A customer cannot open a job in somebody else's name, and
    # the operator's own jobs keep the owner they always had.
    principal = tenancy.resolve_principal(request)
    parent_thread_id = body.get("parent_thread_id")
    with get_bot_session() as s:
        if parent_thread_id:
            # The parent has to be the caller's own job: a parent id
            # is another tenant's job id otherwise, and echoing it
            # back is a leak.
            tenancy.get_scoped_thread(s, str(parent_thread_id), principal)
        s.add(Thread(
            id=thread_id,
            owner_user_id=principal.owner_user_id,
            parent_thread_id=parent_thread_id,
            title=title,
            brief=brief,
            kind=body.get("kind", "user_prompt"),
            routine_id=body.get("routine_id"),
            assigned_bots=assigned_bots,
            state="open",
            workspace_path=f"/data/users/local/threads/{thread_id}",
            thinking_mode_override=body.get("thinking_mode_override", "inherit_from_bot"),
            deliverable_filename=deliverable_filename,
            deliverable_spec=deliverable_spec,
            quality_bar=quality_bar,
            created_at=datetime.now().timestamp(),
            updated_at=datetime.now().timestamp(),
        ))
        s.commit()
    return {
        "id": thread_id,
        "title": title,
        "brief": brief,
        "assigned_bots": assigned_bots,
        "owner_user_id": principal.owner_user_id,
        "deliverable_filename": deliverable_filename or "",
        "deliverable_spec": deliverable_spec or {},
        # v2.2.276: the bar as it was chosen, and the bar in force.
        "quality_bar": quality_bar,
        "effective_quality_bar": _effective_quality_bar(quality_bar),
    }


@router.post("/threads/{thread_id}/dispatch")
def dispatch_thread(thread_id: str, request: Request = None):
    """Route a v2 thread to a running legacy company runtime and
    forward the spec to its /api/jobs. The legacy_job_id is recorded
    on the thread via the assigned_bots: ['legacy:<company_id>'] marker.

    Scoped (v2.1.31): a customer may dispatch their own job, and
    nobody else's."""
    with get_bot_session() as s:
        principal = tenancy.resolve_principal(request)
        tenancy.get_scoped_thread(s, thread_id, principal)
    from app.thread_dispatch import dispatch_thread_via_bot
    return dispatch_thread_via_bot(thread_id)


@router.get("/threads/{thread_id}/live")
def thread_live_status(thread_id: str, request: Request = None):
    """Return the live state of the legacy job a thread is bound to.

    Scoped (v2.1.31): a customer sees the live state of their own
    jobs only."""
    with get_bot_session() as s:
        principal = tenancy.resolve_principal(request)
        tenancy.get_scoped_thread(s, thread_id, principal)
    from app.thread_dispatch import poll_thread
    return poll_thread(thread_id)


@router.get("/threads/{thread_id}/activity")
def thread_activity_status(thread_id: str, request: Request = None):
    """Return the live CREW and the live CONVERSATION for a thread.

    The thread detail used to show one opaque bot doing something. This
    returns every agent involved in the job -- the role, what it is
    doing right now, and the subtask it owns -- plus the inter-agent
    message flow, reconstructed from the legacy bus.

    The data is the bus itself (``messages.jsonl`` filtered by task id)
    and the task store. Nothing here is inferred from the thread state.

    Scoped (v2.1.31): the crew and the conversation of somebody else's
    job are not this caller's to read."""
    with get_bot_session() as s:
        principal = tenancy.resolve_principal(request)
        tenancy.get_scoped_thread(s, thread_id, principal)
    from app.thread_activity import thread_activity
    return thread_activity(thread_id)


@router.post("/threads/{thread_id}/release")
async def release_thread(thread_id: str, request: Request = None,
                         body: dict[str, Any] | None = None):
    """Release a job that is waiting for a human to sign it off.

    A job can end up in ``awaiting_user_approval`` -- the Report
    Writer's card requires a human to release the final report, and the
    quality-budget gate parks a job that needed too many kernel
    interventions. Until now, releasing one meant calling the company
    runtime's API by hand, which is not a thing an operator should have
    to know.

    This is the operator's explicit override, so it uses the same
    ``force=True`` transition the company's own release path uses.

    Scoped (v2.1.31): a customer may release their own job."""
    from app.db import Company, make_session
    from app.thread_activity import resolve_legacy_binding

    body = body or {}
    target_state = (body.get("state") or "delivered").strip()
    note = (body.get("note")
            or "released by the operator from the dashboard").strip()

    with get_bot_session() as s:
        principal = tenancy.resolve_principal(request)
        t = tenancy.get_scoped_thread(s, thread_id, principal)
        thread_state = t.state
        recorded = (getattr(t, "legacy_job_id", "") or "").strip()

    # v2.2.145: a job PARKED on the provider's plan limit is not
    # releasable.
    #
    # It is waiting for the provider's window to reset, and the kernel
    # resumes it by itself. Releasing it would ship whatever happened
    # to be in the job folder -- a job with no deliverable, signed off
    # as if it had one. The dashboard hides the button; this is the
    # same rule at the API, because an API is exactly where a
    # well-meaning script would reach for it.
    if (thread_state or "").strip() == "parked":
        raise HTTPException(
            409,
            "this job is parked on the provider's plan limit; it resumes "
            "by itself when the provider answers again",
        )

    legacy_id, task_id = resolve_legacy_binding(thread_id)
    task_id = task_id or recorded
    if not legacy_id or not task_id:
        raise HTTPException(409, "this thread has no legacy job to release")

    with make_session() as s:
        legacy = s.query(Company).filter_by(id=legacy_id).first()
        if not legacy:
            raise HTTPException(404, "company not found")
        base = (legacy.base_url
                or f"http://localhost:{legacy.container_port}").rstrip("/")

    import httpx
    url = f"{base}/api/tasks/{task_id}/state"
    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            r = await client.post(url, json={"state": target_state,
                                             "note": note})
    except Exception as e:
        raise HTTPException(502, f"company runtime unreachable: {e}")
    if r.status_code >= 400:
        raise HTTPException(r.status_code, r.text)

    # The thread mirrors the legacy task's state, so it has to follow.
    mapped = {"delivered": "done", "declined": "failed",
              "retired": "done", "failed": "failed"}.get(target_state)
    if mapped:
        try:
            with make_bot_session() as bs:
                row = bs.query(Thread).filter_by(id=thread_id).first()
                if row is not None:
                    row.state = mapped
                    row.updated_at = datetime.now().timestamp()
                    bs.commit()
        except Exception as e:  # noqa: BLE001
            log.warning("release_thread: could not update the thread state: %s", e)

    return {
        "thread_id": thread_id,
        "legacy_task_id": task_id,
        "from": thread_state,
        "to": target_state,
        "released": True,
    }


@router.get("/threads/{thread_id}/changes")
async def thread_changes(thread_id: str, request: Request = None):
    """The CHANGES area of a job: what the customer asked for, and
    every version of the deliverable.

    v2.2.78. A customer who has received a landing page and then says
    "the image is not centred" must not have to open a new job. The job
    is the unit of work; the change is a request against it.

    The decision of what happens to a request is in the KERNEL
    (``agentkernel.changes``), not here. This endpoint forwards to the
    company runtime and returns what the kernel decided.

    Scoped (v2.1.31): the versions of somebody else's job are not this
    caller's to read."""
    import httpx
    from app.db import Company, make_session
    from app.thread_activity import resolve_legacy_binding

    with get_bot_session() as s:
        principal = tenancy.resolve_principal(request)
        t = tenancy.get_scoped_thread(s, thread_id, principal)
        recorded = (getattr(t, "legacy_job_id", "") or "").strip()

    legacy_id, task_id = resolve_legacy_binding(thread_id)
    task_id = task_id or recorded
    if not legacy_id or not task_id:
        return {"changes": [], "versions": [],
                "note": "this thread has no job yet"}

    with make_session() as s:
        legacy = s.query(Company).filter_by(id=legacy_id).first()
        if not legacy:
            raise HTTPException(404, "company not found")
        base = (legacy.base_url
                or f"http://localhost:{legacy.container_port}").rstrip("/")

    try:
        async with httpx.AsyncClient(timeout=20.0) as client:
            r = await client.get(f"{base}/api/tasks/{task_id}/changes")
    except Exception as e:
        raise HTTPException(502, f"company runtime unreachable: {e}")
    if r.status_code >= 400:
        raise HTTPException(r.status_code, r.text)
    return r.json()


@router.post("/threads/{thread_id}/changes")
async def create_thread_change(thread_id: str, body: dict[str, Any],
                                request: Request = None):
    """Ask for a change (or ask a question) about a finished job.

    v2.2.78. The kernel decides what happens: a CHANGE re-opens the job
    and produces the next version of the deliverable (the version the
    customer already has stays downloadable); a QUESTION goes to the CEO
    and does not touch the deliverable.

    Scoped (v2.1.31): a customer may ask for a change to their own
    job, and nobody else's."""
    import httpx
    from app.db import Company, make_session
    from app.thread_activity import resolve_legacy_binding

    body = body or {}
    text = str(body.get("text") or "").strip()
    if not text:
        raise HTTPException(400, "describe what you want changed")
    kind = str(body.get("kind") or "change").strip().lower()
    if kind not in ("change", "question"):
        raise HTTPException(400, f"unknown kind: {kind}")

    with get_bot_session() as s:
        principal = tenancy.resolve_principal(request)
        t = tenancy.get_scoped_thread(s, thread_id, principal)
        recorded = (getattr(t, "legacy_job_id", "") or "").strip()

    legacy_id, task_id = resolve_legacy_binding(thread_id)
    task_id = task_id or recorded
    if not legacy_id or not task_id:
        raise HTTPException(409, "this thread has no job to change")

    with make_session() as s:
        legacy = s.query(Company).filter_by(id=legacy_id).first()
        if not legacy:
            raise HTTPException(404, "company not found")
        base = (legacy.base_url
                or f"http://localhost:{legacy.container_port}").rstrip("/")

    try:
        async with httpx.AsyncClient(timeout=60.0) as client:
            r = await client.post(f"{base}/api/tasks/{task_id}/changes", json={
                "text": text,
                "kind": kind,
                "requested_by": str(body.get("requested_by") or "OWNER"),
                "target": str(body.get("target") or ""),
            })
    except Exception as e:
        raise HTTPException(502, f"company runtime unreachable: {e}")
    if r.status_code >= 400:
        # The kernel's refusal is the answer: it says what went wrong.
        raise HTTPException(r.status_code, r.text)
    return r.json()


@router.get("/threads/{thread_id}/deliverable")
def thread_deliverable(thread_id: str, request: Request = None):
    """Return the latest deliverable file content for a thread.

    v2.1.3: even when the legacy orchestrator hasn't formally
    transitioned the task to DELIVERED (e.g. because Sales issued a
    Yellow verdict that needs OWNER approval but the CEO decided to
    proceed), the work product is often already on disk in the
    workspace/jobs/<task_id>/ directory. Surfacing it here lets the
    dashboard show the actual result without forcing the user to dig
    into the legacy file tree.

    Returns:
      - found: True if any deliverable file exists for this thread.
      - path: relative path under the legacy company workspace.
      - files: list of {name, bytes, content} dicts, newest first.
      - state: thread state as last reported by /live.

    Scoped (v2.1.31): the files somebody else paid for are not this
    caller's to download."""
    with make_bot_session() as s:
        principal = tenancy.resolve_principal(request)
        t = tenancy.get_scoped_thread(s, thread_id, principal)
        facts = _thread_facts(t)
    return _collect_thread_deliverables(facts)


# ============================================================
# Quality score — the eval rubric, on a live job
# ============================================================
#
# The rubric (``evals/rubric.py``) scores a deliverable against its
# brief. It has always been run over eval runs -- by
# ``evals/run_eval.py`` and, for a live run, by
# ``scripts/score_live_threads.py`` -- and the number never reached
# the product: the customer could see the file, not how good it was.
#
# This endpoint is the SAME instrument, on the SAME input:
#
#   * the deliverable is read by the SAME reader the product already
#     uses (``_collect_thread_deliverables``), so the score is about
#     the file the customer downloads;
#   * the brief is found the SAME way the live scorer finds it -- the
#     eval brief whose TITLE is the thread's title;
#   * the scoring itself is ``rubric.score()`` -- the module, not a
#     copy of it, so the score on the dashboard is the score CI would
#     give.
#
# A job the rubric cannot judge is not an error and not a zero: it is
# ``scored: false`` with a null score.

# The bands, from the rubric's own pass threshold (0.80) upwards.
# ONE mapping, used everywhere a score is turned into a label.
_SCORE_BANDS = (
    (0.90, "excellent"),
    (0.80, "good"),
    (0.60, "needs work"),
)
_SCORE_BAND_FLOOR = "poor"
_UNSCORED_BAND = "unscored"

# The rubric module, loaded once (it is a file, not a package).
_RUBRIC_MODULE = None


def _score_band(score: float | None) -> str:
    """The human label for a score."""
    if score is None:
        return _UNSCORED_BAND
    for floor, label in _SCORE_BANDS:
        if score >= floor:
            return label
    return _SCORE_BAND_FLOOR


def _evals_dir():
    """Where the eval set lives in this checkout.

    In the repo it is ``<repo>/evals``; in the container the deploy
    manifest puts it at ``/app/evals`` (the control plane is at
    ``/app/app``).
    """
    from pathlib import Path

    here = Path(__file__).resolve()
    for cand in (here.parents[2] / "evals", here.parents[1] / "evals",
                 Path("/app/evals")):
        try:
            if (cand / "rubric.py").is_file():
                return cand
        except OSError:
            continue
    return None


def _rubric():
    """The eval rubric (``evals/rubric.py``), loaded once.

    The MODULE, never a copy of it: a second copy of the rubric is a
    second opinion about what "good" means, and this project has
    already paid for that mistake once.
    """
    global _RUBRIC_MODULE
    if _RUBRIC_MODULE is not None:
        return _RUBRIC_MODULE
    import importlib.util
    import sys

    d = _evals_dir()
    if d is None:
        return None
    try:
        spec = importlib.util.spec_from_file_location(
            "agent_corp_eval_rubric", d / "rubric.py")
        if spec is None or spec.loader is None:
            return None
        mod = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = mod
        spec.loader.exec_module(mod)
    except Exception:  # noqa: BLE001
        return None
    _RUBRIC_MODULE = mod
    return mod


def _eval_brief_for(title: str):
    """The eval brief a thread is running, if it is running one.

    The live eval run opens a thread whose TITLE is the brief's title,
    and ``scripts/score_live_threads.py`` matches them that way. This
    is the same match, so a thread that is running an eval brief gets
    the brief's own criteria -- its required sections, its minimum
    word count, its banned phrases.

    ``None`` for a product job that is not an eval brief.
    """
    mod = _rubric()
    if mod is None or not (title or "").strip():
        return None
    try:
        briefs = mod.load_briefs()
    except Exception:  # noqa: BLE001
        return None
    want = str(title).strip()
    loose = None
    for brief in briefs:
        bt = str(brief.get("title") or "").strip()
        if bt == want:
            return brief
        if loose is None and bt.lower() == want.lower():
            loose = brief
    return loose


def _contract_list(value: Any) -> list[str]:
    """A contract's list of names, as a list.

    The kernel's own reader accepts a single string where a list is
    expected (``contains: "Shop the Roast"``), so this one does too.
    A string that was read as a list of characters would name every
    letter of the deliverable, and the rubric would ask for each of
    them.
    """
    if isinstance(value, str):
        return [value.strip()] if value.strip() else []
    if isinstance(value, (list, tuple)):
        return [str(v).strip() for v in value if str(v).strip()]
    return []


def _job_contract(facts: dict[str, Any],
                  deliverable: dict[str, Any]) -> dict[str, Any]:
    """The contract a product job is judged against.

    The kernel's own record wins: ``deliverable["manifest"]["contract"]``
    is what the kernel ENFORCED at ship time -- the files it required,
    the entry point it checked, the strings it looked for. A contract
    the customer declared when the thread was created (the thread
    row's ``deliverable_spec``) fills in whatever the manifest does
    not state, so a job shipped before the kernel recorded the
    contract is still judged against what it declared.

    A manifest written before that field existed simply has no
    ``contract`` key, and a manifest that is not a dict at all must not
    take the panel down: it is read as ``.get("contract") or {}`` and
    every value is checked before it is used.
    """
    contract: dict[str, Any] = {}
    spec = facts.get("deliverable_spec") or {}
    if isinstance(spec, str):
        # The kernel's own reader accepts a contract that was carried
        # as JSON text, so this one does too.
        import json

        try:
            spec = json.loads(spec)
        except Exception:  # noqa: BLE001
            spec = {}
    if isinstance(spec, dict):
        contract.update({k: v for k, v in spec.items()
                         if v not in (None, "", [], {})})
    manifest = deliverable.get("manifest") or {}
    if not isinstance(manifest, dict):
        manifest = {}
    from_kernel = manifest.get("contract") or {}
    if isinstance(from_kernel, dict):
        contract.update({k: v for k, v in from_kernel.items()
                         if v not in (None, "", [], {})})
    return contract


def _thread_brief(facts: dict[str, Any], contract: dict[str, Any]):
    """The rubric brief for a job that is not an eval brief.

    A product job carries its own contract: the set of files it was
    told to ship, the entry point among them, and the strings the
    deliverable has to contain. That contract is what the rubric's
    contract gate and its structure gate check, so it is the brief the
    rubric gets.

    ``output_path`` is the ENTRY -- the file the job was told to write
    -- because a landing page is a SET (index.html + styles.css +
    app.js): a scorer that judges the first file of a set judges the
    wrong file, and a deliverable that is right is reported as broken.

    The criteria the job does not state are not invented here: the
    rubric scores them as "the brief asked for nothing", which is what
    the rubric says when a brief says nothing.

    ``None`` when the job carries no contract at all: there is
    nothing to judge, and a score with no criteria behind it is a
    made-up number rather than a measurement.
    """
    entry = str(contract.get("entry") or "").strip()
    if not entry:
        entry = str(facts.get("deliverable_filename") or "").strip()
    required = _contract_list(contract.get("required_files"))
    contains = _contract_list(contract.get("contains"))
    if not entry and not required:
        return None
    rubric: dict[str, Any] = {}
    if required:
        rubric["required_files"] = required
    if contains:
        rubric["required_elements"] = contains
    return {
        "id": f"thread:{facts.get('id')}",
        "title": facts.get("title") or "",
        "output_path": entry or required[0],
        "rubric": rubric,
    }


def _thread_facts(t) -> dict[str, Any]:
    """The facts about a thread the deliverable reader and the scorer need."""
    return {
        "id": t.id,
        "title": t.title or "",
        "state": t.state,
        "assigned_bots": list(t.assigned_bots or []),
        "legacy_job_id": (getattr(t, "legacy_job_id", "") or "").strip(),
        "deliverable_filename": (getattr(t, "deliverable_filename", "") or "").strip(),
        "deliverable_spec": getattr(t, "deliverable_spec", None) or {},
    }


def _legacy_declared_files(legacy_id: str, task_id: str) -> list[str]:
    """The files the legacy job's contract names.

    v2.2.272. ONE reader: the kernel's brief reader
    (``agentkernel.brief.contract_for``), so the dashboard's file list
    and the archive always agree about what the customer asked for.

    Live proof -- the LumiGreet job (8d350c8a), 2026-10-29: ".env.example"
    and the two CI workflows are in the contract, and the file list did
    not have them because every hidden path was left out.
    """
    if not legacy_id or not task_id:
        return []
    try:
        from app.reviews import _kernel_brief
        with open(_resolve_legacy_file(legacy_id, "tasks.json")) as fh:
            stored = json.load(fh)
        tasks = stored.get("tasks") if isinstance(stored, dict) else stored
        for t in tasks or []:
            if str(t.get("id") or "") != str(task_id):
                continue
            contract = _kernel_brief().contract_for(t.get("spec") or {})
            return [str(n).strip() for n in
                    (contract.get("required_files") or []) if str(n).strip()]
    except Exception:  # noqa: BLE001
        return []
    return []


def _collect_thread_deliverables(facts: dict[str, Any]) -> dict[str, Any]:
    """The deliverable of a thread: its files, its package, its manifest.

    ONE reader. ``GET /threads/{id}/deliverable`` shows the files to
    the customer and ``GET /threads/{id}/score`` scores them, so the
    two can never disagree about what the job shipped.
    """
    import os

    from app.thread_dispatch import (
        _collect_workspace_deliverables, _package_summary,
        _resolve_legacy_file,
    )

    legacy_id = None
    for b in (facts.get("assigned_bots") or []):
        if isinstance(b, str) and b.startswith("legacy:"):
            legacy_id = b[len("legacy:"):]
            break
    state = facts.get("state")
    if not legacy_id:
        return {"found": False, "files": [], "state": state,
                "note": "no legacy job dispatched yet"}

    legacy_task_id = facts.get("legacy_job_id") or ""
    # The jobs folder of the job, under whichever data path the legacy
    # runtime wrote to. ``_resolve_legacy_file`` is the one resolver:
    # {data}/{id}/workspace/jobs/{task},
    # {data}/companies/{id}/workspace/jobs/{task}, and
    # {data}/companies/companies/{id}/workspace/jobs/{task}.
    jobs_dir = _resolve_legacy_file(legacy_id, f"workspace/jobs/{legacy_task_id}")
    if not jobs_dir or not os.path.isdir(jobs_dir):
        return {"found": False, "files": [], "state": state,
                "note": "no deliverable on disk yet"}

    # v2.2.272. The files the CONTRACT names are the deliverable, even
    # the ones whose names are hidden.
    files = _collect_workspace_deliverables(
        jobs_dir, declared=_legacy_declared_files(legacy_id,
                                                  legacy_task_id))
    package = None
    manifest: dict[str, Any] = {}
    package, manifest = _package_summary(files)
    return {
        "found": bool(files),
        "jobs_dir": jobs_dir,
        "files": files,
        "package": package,
        "manifest": manifest,
        "state": state,
        "legacy_task_id": legacy_task_id,
    }


def _kernel_excluded_names() -> frozenset[str]:
    """The names the KERNEL says are not part of the deliverable.

    v2.2.208. The kernel's packager has the rule
    (``agentkernel.package.EXCLUDED_NAMES``): the archive, its manifest
    and the kernel's own transcript of its own agents are not the
    customer's work.

    The live scorer had its own, narrower rule, so it measured the
    transcript as if it were the deliverable. Live proof: a job that had
    shipped NOTHING scored 0.850, band "good", because
    ``conversation.jsonl`` was the one file it judged and the five
    dimensions with nothing to check each gave away a perfect 1.0.

    So there is ONE rule now, and it is the kernel's.
    """
    try:
        from agentkernel.package import EXCLUDED_NAMES
        return frozenset(EXCLUDED_NAMES)
    except Exception:  # noqa: BLE001
        # The fallback is the kernel's own list. It is spelled out here
        # so a control plane without the kernel installed still refuses
        # to score the kernel's transcript as the customer's work.
        return frozenset({
            "MANIFEST.txt",
            "manifest.json",
            ".revisions",
            ".tmp",
            "conversation.jsonl",
        })


def _is_deliverable_file(entry: dict[str, Any]) -> bool:
    """Is this file part of the deliverable, or is it the kernel's packaging?

    The archive and its manifest are the kernel's sidecars, not the
    customer's files -- and neither is the kernel's own transcript. The
    list is the KERNEL's (``agentkernel.package.EXCLUDED_NAMES``), so
    the number on the dashboard is measured on the same files the
    customer would be handed.

    v2.2.208.
    """
    name = str(entry.get("name") or "")
    if not name:
        return False
    if name in _kernel_excluded_names():
        return False
    if name.endswith(".manifest.json"):
        return False
    if name.endswith((".zip", ".tar", ".tar.gz", ".tgz")):
        return False
    return True


def _unscored() -> dict[str, Any]:
    """The answer for a job the rubric cannot judge.

    Not an error and not a zero: a zero would say "this job is bad",
    and a job that has not shipped yet is not bad.
    """
    return {"score": None, "max_score": 1.0, "band": _UNSCORED_BAND,
            "criteria": [], "scored": False}


def _score_thread(facts: dict[str, Any],
                  deliverable: dict[str, Any]) -> dict[str, Any]:
    """Score a thread's deliverable with the eval rubric.

    The SAME instrument the eval harness uses (``evals/run_eval.py``)
    on the SAME input: the entry file of the deliverable, judged
    against the contract the kernel enforced.
    """
    mod = _rubric()
    if mod is None:
        return _unscored()

    files = [f for f in (deliverable.get("files") or [])
             if isinstance(f, dict) and _is_deliverable_file(f)]
    if not files:
        # Nothing shipped: there is no deliverable to judge.
        return _unscored()

    brief = (_eval_brief_for(facts.get("title") or "")
             or _thread_brief(facts, _job_contract(facts, deliverable)))
    if brief is None:
        # No brief the rubric can use: no criteria, so no measurement.
        return _unscored()

    from pathlib import Path

    contents: dict[str, str] = {}
    for entry in files:
        name = str(entry.get("name") or "")
        if name and name not in contents:
            contents[name] = str(entry.get("content") or "")

    # The ENTRY is the file the brief named, and it is the only file
    # that is scored on its own: a landing page is a SET, and scoring
    # some other file of the set is scoring the wrong file.
    #
    # When the entry is NOT there, the path handed to the rubric is
    # EMPTY, not the name of a file that was shipped instead. The
    # rubric's contract gate compares the path it is given with the
    # brief's output_path, so handing it the EXPECTED name would make
    # the gate pass on a job that shipped the wrong file; handing it
    # nothing is what makes it say "no deliverable file (expected
    # ...)", which is the truth about the job.
    fname = Path(str(brief.get("output_path") or "")).name
    content = ""
    path_used = ""
    if fname and fname in contents:
        content = contents[fname]
        path_used = fname

    # A SET deliverable is scored as a set: the contract gate asks
    # whether every declared file is there, so the scorer has to hold
    # them all. This is the live scorer's rule, and the map is keyed by
    # the DECLARED name -- the rubric asks "is the file the contract
    # named there?", not "is a file with that name somewhere?".
    required = (brief.get("rubric") or {}).get("required_files") or []
    files_arg = None
    if required:
        subset: dict[str, str] = {}
        for want in required:
            name = str(want).lstrip("./")
            bare = Path(name).name
            if bare and bare in contents:
                subset[name] = contents[bare]
        files_arg = subset or None

    try:
        result = mod.score(brief, content, path=path_used, files=files_arg)
    except Exception:  # noqa: BLE001
        return _unscored()

    scores = result.get("scores") or {}
    # The rubric says, per dimension, what it did NOT measure: a
    # criterion the brief said nothing about is a perfect 1.0 for no
    # reason, and the customer has to be able to tell a perfect
    # measurement from an empty one. The note is "" when there is
    # nothing to say.
    notes = result.get("notes") or {}
    criteria = [{"name": str(name),
                 "score": round(float(scores.get(name, 0.0)), 4),
                 "max": 1.0,
                 "note": str(notes.get(name) or "")}
                for name in mod.DIMENSIONS]
    total = round(float(result.get("total") or 0.0), 4)

    # v2.2.210. THE BAND IS THE VERDICT, NOT THE AVERAGE.
    #
    # The rubric calls the first four dimensions GATES: "the kernel does
    # not score these, it FAILS the subtask on them -- so the rubric
    # must not score them either. A deliverable that the QC would
    # reject cannot pass here."
    #
    # Live proof: the LumiGreet job shipped five of its six required
    # files and the dashboard read "0.850, good". The average was
    # right -- the contract gate was 0.0 and the other five dimensions
    # had nothing to measure, so they each gave away a perfect 1.0 --
    # but the job FAILED a gate, and a job that failed a gate has not
    # passed.
    #
    # So a failed gate makes the band "poor". The number still shows,
    # and the criteria still show WHICH gate failed, so nothing is
    # hidden and the customer can see exactly what to fix.
    failed_gates = [str(g) for g in (result.get("failed_gates") or [])]
    band = _SCORE_BAND_FLOOR if failed_gates else _score_band(total)
    return {"score": total, "max_score": 1.0, "band": band,
            "criteria": criteria, "scored": True}


@router.post("/threads/{thread_id}/resume")
def thread_resume(thread_id: str, request: Request = None):
    """Carry on with a job that stopped.

    The customer asked: "nothing may disappear". A job the kernel gave
    up on used to be a job nobody could pick back up: the resume was
    refused and the only advice was "re-submit the brief" -- the
    customer paying twice for work the company had already done.

    So this route tells the running company to carry on. The brief, the
    contract, the files already written and the reviewer's notes all
    stay exactly where they are; nothing is re-submitted and nothing is
    thrown away.

    v2.2.206 (the kernel) is what makes it possible: a job the kernel
    had abandoned is no longer abandoned once the customer asks for it
    to carry on.

    Scoped (v2.1.31): a customer resumes their own job only.
    """
    from app.thread_activity import resolve_legacy_binding

    with get_bot_session() as s:
        principal = tenancy.resolve_principal(request)
        tenancy.get_scoped_thread(s, thread_id, principal)

    legacy_id, task_id = resolve_legacy_binding(thread_id)
    if not legacy_id or not task_id:
        raise HTTPException(409, "this thread has no running job to resume")

    # v2.2.284. THE RESUME FOLLOWS THE CHAIN.
    #
    # The thread names the company it was dispatched to. If that company
    # was RECREATED, the thread still names a company that is not running
    # -- and the resume was posted into the dark ("the company could not
    # be reached"). So the resume follows the replacements to the company
    # that is live now: the job came with it (v2.2.282), so this is the
    # same work, not a new one.
    replaced_by = ""
    try:
        from app import adoption
        live_id = adoption.live_company_id(legacy_id)
        if live_id and live_id != legacy_id:
            replaced_by = legacy_id
            legacy_id = live_id
    except Exception as e:  # noqa: BLE001
        log.warning("resume: could not follow the replacement chain: %s", e)

    base = ""
    try:
        from app.db import Company, make_session
        with make_session() as s:
            legacy = s.query(Company).filter_by(id=legacy_id).first()
        if legacy is not None:
            base = (legacy.base_url
                    or f"http://localhost:{legacy.container_port}").rstrip("/")
    except Exception:  # noqa: BLE001
        base = ""
    if not base:
        raise HTTPException(409, "this job has no running company to resume")

    import httpx

    try:
        with httpx.Client(timeout=120.0) as client:
            r = client.post("%s/api/tasks/%s/resume" % (base, task_id))
    except Exception as e:  # noqa: BLE001
        raise HTTPException(
            502, "the company could not be reached: %s" % e)

    if r.status_code >= 400:
        raise HTTPException(
            r.status_code,
            "the job could not be resumed: %s" % str(r.text)[:400])
    try:
        out = r.json()
    except Exception:  # noqa: BLE001
        out = {"resumed": True}
    return {"thread_id": thread_id, "task_id": task_id, "resumed": True,
            "company_id": legacy_id,
            "company_replaced": replaced_by,
            "result": out}


@router.get("/threads/{thread_id}/reviews")
def thread_reviews(thread_id: str, request: Request = None):
    """The reviewer's verdicts on each file -- and what has to change.

    The customer asked: "do rejections come with explanations so they
    can be fixed?" The answer has to be ON THE JOB, not in a promise
    somewhere else, so the dashboard can show, for every file:

      * the reviewer's verdict (passed / rejected / under review);
      * the notes the reviewer left -- in the reviewer's own words;
      * that the work is still open, so it can be fixed.

    The notes come from the KERNEL'S reader (``agentkernel.paths``), the
    same one that tells a worker to redo a file. The customer is shown
    the notes the worker was given.

    Scoped (v2.1.31): a customer sees the reviews of their own jobs.
    """
    with get_bot_session() as s:
        principal = tenancy.resolve_principal(request)
        tenancy.get_scoped_thread(s, thread_id, principal)
    from app.reviews import thread_reviews as _reviews
    return _reviews(thread_id)


@router.get("/threads/{thread_id}/score")
def thread_score(thread_id: str, request: Request = None):
    """The quality score of a job's deliverable.

    The SAME rubric the eval uses (``evals/rubric.py``) -- the module,
    not a copy -- so the number on the dashboard is the number CI
    would give for the same file.

    A job with no deliverable yet, or one the rubric cannot judge, is
    ``scored: false`` with a null score: it is not an error, and it is
    not a zero.

    This route is NOT owner-only. It shows the quality of a job, and
    the dashboard shows it to whoever can see the job. It carries the
    API key like every other ``/api`` route when one is configured,
    and nothing more -- and it is SCOPED (v2.1.31): a customer is
    scored on their own jobs only.
    """
    with get_bot_session() as s:
        principal = tenancy.resolve_principal(request)
        t = tenancy.get_scoped_thread(s, thread_id, principal)
        facts = _thread_facts(t)
        bar = _effective_quality_bar(getattr(t, "quality_bar", None))
    deliverable = _collect_thread_deliverables(facts)
    result = _score_thread(facts, deliverable)
    # v2.2.276: the score is read AGAINST the bar the customer set, and
    # the answer says whether it met it. An unscored job has no verdict
    # -- "not scored yet" is not "below the bar".
    score = result.get("score")
    result["quality_bar"] = bar
    result["meets_bar"] = None if score is None else (float(score) >= bar)
    return result


def _thread_to_dict(t: Thread, full: bool = False) -> dict[str, Any]:
    out = {
        "id": t.id,
        "title": t.title,
        "kind": t.kind,
        "state": t.state,
        # v2.1.31: who the job belongs to. "local" is the operator;
        # anything else is a customer's id. The dashboard's type
        # already expected this field; the payload now carries it.
        "owner_user_id": getattr(t, "owner_user_id", "") or "",
        "assigned_bots": t.assigned_bots or [],
        "parent_thread_id": t.parent_thread_id,
        "routine_id": t.routine_id,
        "skill_id": getattr(t, "skill_id", None),
        "thinking_mode_override": t.thinking_mode_override,
        "created_at": t.created_at,
        "updated_at": t.updated_at,
        "legacy_job_id": getattr(t, "legacy_job_id", "") or "",
        "pinned": bool(getattr(t, "pinned", False)),
        # v2.2.276: the quality bar -- the bar as it was chosen (null when
        # the customer never chose one) and the bar in force (the default
        # when there was no choice). The reader shows the bar in force and
        # the customer sees that it is the one they set.
        "quality_bar": getattr(t, "quality_bar", None),
        "effective_quality_bar": _effective_quality_bar(
            getattr(t, "quality_bar", None)),
    }
    if full:
        out["workspace_path"] = t.workspace_path
        out["brief"] = t.brief or ""
        out["failure_reason"] = getattr(t, "brief_failure_reason", "") or ""
        # v2.2.55: the deliverable contract, so the dashboard can show
        # "3 files, entry index.html" instead of guessing.
        out["deliverable_spec"] = getattr(t, "deliverable_spec", None) or {}
        out["deliverable_filename"] = getattr(
            t, "deliverable_filename", "") or ""
    return out


# ============================================================
# Routines
# ============================================================

@router.get("/routines")
def list_routines():
    with get_bot_session() as s:
        rs = s.query(Routine).order_by(Routine.updated_at.desc()).all()
        return {"routines": [_routine_to_dict(r) for r in rs]}


@router.post("/routines")
def create_routine(body: dict[str, Any], request: Request = None):
    """Create a routine. Accepts the v2 schema (title, brief, schedule={...}).

    v2.1.31: the routine's owner is the CALLER, so the jobs it spawns
    belong to the customer who asked for them."""
    title = (body.get("title") or body.get("name") or "").strip()
    if not title:
        raise HTTPException(400, "title is required")
    brief = (body.get("brief") or body.get("instruction") or "").strip()
    schedule = body.get("schedule")
    if not schedule or not isinstance(schedule, dict):
        raise HTTPException(400, "schedule is required ({kind:'cron'|'interval', expr?, every_seconds?})")
    schedule_kind = schedule.get("kind", "cron")
    if schedule_kind not in ("cron", "interval"):
        raise HTTPException(400, "schedule.kind must be 'cron' or 'interval'")
    if schedule_kind == "cron" and not schedule.get("expr"):
        raise HTTPException(400, "schedule.expr is required for cron schedules")
    if schedule_kind == "interval" and not schedule.get("every_seconds"):
        raise HTTPException(400, "schedule.every_seconds is required for interval schedules")
    assigned_bots = body.get("assigned_bots") or []
    if not assigned_bots:
        raise HTTPException(400, "assigned_bots must include at least one Bot")
    # Resolve the expression we feed to the scheduler. The old shape
    # used a single string per kind; the new shape stores the full dict.
    # _compute_next_run takes (kind, expr) where expr is a cron string for
    # cron or the integer as a string for interval.
    if schedule_kind == "cron":
        scheduler_expr = schedule["expr"]
    else:
        scheduler_expr = str(int(schedule["every_seconds"]))
    next_run = _compute_next_run(schedule_kind, scheduler_expr)
    routine_id = _gen_id()
    now = datetime.now().timestamp()
    principal = tenancy.resolve_principal(request)
    with get_bot_session() as s:
        s.add(Routine(
            id=routine_id,
            owner_user_id=principal.owner_user_id,
            title=title,
            brief=brief,
            schedule=schedule,
            # Legacy columns (kept so the routine_runner keeps working)
            name=title,
            schedule_kind=schedule_kind,
            schedule_expr=scheduler_expr,
            instruction=brief,
            assigned_bots=assigned_bots,
            last_n_runs=[],
            enabled=body.get("enabled", True),
            next_run_at=next_run,
            created_at=now,
            updated_at=now,
        ))
        s.commit()
    return {"id": routine_id, "title": title, "next_run_at": next_run}


@router.post("/routines/{routine_id}/run-now")
def run_now(routine_id: str, request: Request = None):
    """Trigger a routine immediately, returning the spawned thread.

    v2.1.31: the job a customer triggers is THAT customer's job. The
    routine's own owner is the operator's ("local"), so the spawned
    thread is re-owned to the caller here -- otherwise a customer who
    ran a routine could not read the job they had just started."""
    from app.routine_runner import run_routine_now
    principal = tenancy.resolve_principal(request)
    result = run_routine_now(routine_id)
    if not principal.is_operator:
        thread_id = str(result.get("thread_id") or "")
        if thread_id:
            with get_bot_session() as s:
                row = s.query(Thread).filter_by(id=thread_id).first()
                if row is not None:
                    row.owner_user_id = principal.owner_user_id
                    row.updated_at = datetime.now().timestamp()
                    s.commit()
    return result


@router.patch("/routines/{routine_id}")
def update_routine(routine_id: str, body: dict[str, Any]):
    with get_bot_session() as s:
        r = s.query(Routine).filter_by(id=routine_id).first()
        if not r:
            raise HTTPException(404, "routine not found")
        # Map legacy aliases (name/instruction) onto the v2 shape (title/brief).
        if "title" in body:
            r.title = body["title"]
        elif "name" in body:
            r.title = body["name"]
        if "brief" in body:
            r.brief = body["brief"]
        elif "instruction" in body:
            r.brief = body["instruction"]
        if "schedule" in body and isinstance(body["schedule"], dict):
            r.schedule = body["schedule"]
        if "assigned_bots" in body:
            r.assigned_bots = body["assigned_bots"]
        if "enabled" in body:
            r.enabled = bool(body["enabled"])
        # Recompute next_run_at from the new schedule
        sk = (r.schedule or {}).get("kind", "cron")
        if sk == "cron":
            expr = (r.schedule or {}).get("expr", "")
        else:
            expr = str(int((r.schedule or {}).get("every_seconds", 3600)))
        r.next_run_at = _compute_next_run(sk, expr)
        r.updated_at = datetime.now().timestamp()
        s.commit()
        return _routine_to_dict(r)


@router.delete("/routines/{routine_id}")
def delete_routine(routine_id: str):
    with get_bot_session() as s:
        r = s.query(Routine).filter_by(id=routine_id).first()
        if not r:
            raise HTTPException(404, "routine not found")
        r.enabled = False
        r.updated_at = datetime.now().timestamp()
        s.commit()
        return {"id": routine_id, "deleted": True}


def _routine_to_dict(r: Routine) -> dict[str, Any]:
    # Build the schedule payload — prefer the v2.1 dict, fall back to
    # the legacy columns so older rows still render correctly.
    schedule = r.schedule or {}
    if not schedule:
        if r.schedule_kind == "cron":
            schedule = {"kind": "cron", "expr": r.schedule_expr}
        elif r.schedule_kind == "interval":
            try:
                schedule = {"kind": "interval", "every_seconds": int(r.schedule_expr)}
            except Exception:
                schedule = {"kind": "interval", "every_seconds": 3600}
    return {
        "id": r.id,
        # v2.1 schema
        "title": r.title or r.name or "",
        "brief": r.brief or r.instruction or "",
        "schedule": schedule,
        # legacy fields (kept for back-compat)
        "name": r.name or r.title or "",
        "schedule_kind": r.schedule_kind,
        "schedule_expr": r.schedule_expr,
        "instruction": r.instruction or r.brief or "",
        # shared
        "assigned_bots": r.assigned_bots or [],
        "last_run_at": r.last_run_at,
        "last_run_thread_id": r.last_run_thread_id,
        "last_n_runs": r.last_n_runs or [],
        "enabled": r.enabled,
        "next_run_at": r.next_run_at,
        "created_at": r.created_at,
        "updated_at": r.updated_at,
    }


def _compute_next_run(kind: str, expr: str) -> float | None:
    if not expr:
        return None
    try:
        if kind == "interval":
            n = _parse_interval_seconds(expr)
            return datetime.now().timestamp() + n if n else None
        try:
            from croniter import croniter
        except ImportError:
            return None
        return croniter(expr, datetime.now()).get_next(datetime).timestamp()
    except Exception:
        return None


def _parse_interval_seconds(expr: str) -> int:
    s = expr.strip().lower()
    if s.endswith("s"): return int(s[:-1] or "0")
    if s.endswith("m"): return int(s[:-1] or "0") * 60
    if s.endswith("h"): return int(s[:-1] or "0") * 3600
    if s.endswith("d"): return int(s[:-1] or "0") * 86400
    return int(s)


# ============================================================
# Plugins / Connections — real MCP stdio JSON-RPC 2.0 + built-in library
# ============================================================

from pathlib import Path as _Path
import base64
import hashlib

from app.plugin_manager import get_plugin_manager
from app.builtin_plugins import BUILTINS, list_builtins, invoke_builtin
from app.plugin_presets import list_presets, get_preset


# Lightweight obfuscation for env values at rest. Not a security boundary —
# the threat model is "casual disk inspection", not a determined attacker
# with the DB file. If you need real secret storage, swap this for the OS
# keychain or a KMS.
_SECRET_SALT = b"agent-corp-plugin-env-v1"

def _env_obfuscate(plain: str) -> bytes:
    h = hashlib.blake2b(_SECRET_SALT, digest_size=16).digest()
    pt = plain.encode("utf-8")
    ct = bytes(b ^ h[i % len(h)] for i, b in enumerate(pt))
    return base64.b64encode(ct)

def _env_deobfuscate(blob: bytes) -> str:
    try:
        ct = base64.b64decode(blob)
        h = hashlib.blake2b(_SECRET_SALT, digest_size=16).digest()
        pt = bytes(b ^ h[i % len(h)] for i, b in enumerate(ct))
        return pt.decode("utf-8")
    except Exception:
        return ""


def _pm():
    data_dir = _Path(os.environ.get("AGENT_CORP_DATA_DIR", "/data"))
    return get_plugin_manager(data_dir=data_dir)


@router.get("/plugins/presets")
def get_plugin_presets():
    """List available service presets (Notion, GitHub, Slack, ...)."""
    return {"presets": list_presets()}


@router.get("/plugins/library")
def get_plugin_library():
    """List built-in plugins (no subprocess, pure Python handlers)."""
    return {"library": list_builtins()}


@router.get("/plugins")
def list_plugins():
    """List installed plugins with live status."""
    pm = _pm()
    statuses = {s["plugin_id"]: s for s in pm.all_status()}
    out = []
    with get_bot_session() as s:
        ps = s.query(Plugin).order_by(Plugin.installed_at.desc()).all()
        for p in ps:
            d = _plugin_to_dict(p)
            # Built-in plugins are always "running" — no subprocess to check.
            # They're identified by the "__builtin__" sentinel command set
            # when installed via install-library. Legacy demo-* plugins with
            # empty command are NOT built-ins — they were never wired up.
            is_builtin = p.command == "__builtin__"
            if is_builtin:
                d["status"] = "running"
                d["alive"] = True
                d["initialized"] = True
                d["tools_count"] = len(p.cached_tools or [])
                d["tools"] = p.cached_tools or []
                d["last_error"] = p.last_error or ""
                d["last_ping_at"] = p.last_ping_at or 1.0
                d["call_count"] = p.call_count or 0
                d["avg_latency_ms"] = p.avg_latency_ms or 0.0
            else:
                live = statuses.get(p.id)
                if live:
                    d["status"] = live["status"]
                    d["alive"] = live["alive"]
                    d["initialized"] = live["initialized"]
                    d["tools_count"] = live["tools_count"]
                    d["tools"] = live.get("tools") or d.get("cached_tools") or []
                    d["last_error"] = live["last_error"] or d.get("last_error", "")
                    d["last_ping_at"] = live["last_ping_at"]
                    d["call_count"] = live["call_count"]
                    d["avg_latency_ms"] = live["avg_latency_ms"]
                else:
                    d["status"] = p.last_status or "disabled"
                    d["alive"] = False
                    d["initialized"] = False
                    d["tools_count"] = len(p.cached_tools or [])
                    d["tools"] = p.cached_tools or []
                    d["last_error"] = p.last_error or ""
                    d["last_ping_at"] = p.last_ping_at
                    d["call_count"] = p.call_count
                    d["avg_latency_ms"] = p.avg_latency_ms
            out.append(d)
    return {"plugins": out}


def _ensure_library_plugin(s, lib_id: str) -> Plugin:
    """Idempotent insert: return the existing Plugin row for ``library_id`` or
    create a new one. Each ``library_id`` is unique across the plugin table —
    callers may safely invoke install-library any number of times without
    duplicating rows. Previously this endpoint created a fresh row on every
    call, which over time produced 6 rows per builtin and bloating the
    /api/v2/plugins list with duplicates."""
    if lib_id not in BUILTINS:
        raise HTTPException(404, f"unknown built-in: {lib_id}")
    m = BUILTINS[lib_id]
    existing = (
        s.query(Plugin)
        .filter(Plugin.kind == "internal")
        .filter(Plugin.manifest["library_id"].as_string() == lib_id)
        .first()
    )
    if existing is not None:
        return existing
    p = Plugin(
        id=_gen_id(),
        kind="internal",
        name=m["name"],
        version=m["version"],
        manifest={"library_id": lib_id, "description": m["description"], "icon": m.get("icon")},
        required_env=m.get("required_env", []),
        env_enc={},
        enabled_by_bot={},
        installed_at=datetime.now().timestamp(),
        enabled=True,
        command="__builtin__",
        args_json=[],
        cached_tools=m["tools"],
        last_status="running",
    )
    s.add(p)
    return p


@router.post("/plugins/install-library")
def install_library_plugin(body: dict[str, Any]):
    """Install a built-in plugin (no subprocess, runs in-process). Idempotent —
    installing the same library_id twice returns the existing Plugin row."""
    lib_id = (body.get("library_id") or "").strip()
    if lib_id not in BUILTINS:
        raise HTTPException(404, f"unknown built-in: {lib_id}")
    pm = _pm()
    with get_bot_session() as s:
        p = _ensure_library_plugin(s, lib_id)
        # Register the manager config every time (cheap, idempotent).
        pm.register_config(p.id, {
            "command": "__builtin__",
            "args": [],
            "env": {},
            "kind": "internal",
            "name": p.name,
            "library_id": lib_id,
            "enabled": True,
            "enabled_by_bot": {},
        })
        s.commit()
    return {"id": p.id, "name": p.name, "kind": "internal"}


def _seed_builtin_library_plugins() -> dict[str, Any]:
    """Make sure every BUILTIN has a Plugin row in the DB. Backfills any
    builtin that was added in code but never auto-installed (e.g. the v2.1.6
    open-source utility library that lived in builtin_plugins.py but never
    appeared in /api/v2/plugins). Also collapses any duplicate rows that
    were created by previous un-idempotent installs, keeping the row that
    has been registered with the live plugin_manager (or the oldest one)."""
    from collections import Counter
    pm = _pm()
    summary = {"added": [], "deduped": [], "already_present": []}
    with get_bot_session() as s:
        # --- 1) collapse existing duplicates by library_id (keeping the
        # row the plugin_manager already knows about, falling back to the
        # oldest by installed_at) ---
        seen_lib: dict[str, Plugin] = {}
        rows = s.query(Plugin).filter(Plugin.kind == "internal").all()
        rows.sort(key=lambda p: (p.installed_at or 0.0, p.id))
        for p in rows:
            lib = (p.manifest or {}).get("library_id")
            if not lib:
                continue
            prev = seen_lib.get(lib)
            if prev is None:
                seen_lib[lib] = p
                continue
            # Prefer the one pm already knows; otherwise keep the oldest.
            keep, drop = (prev, p) if pm.get_config(prev.id) else (p, prev)
            other = p if keep is prev else prev
            seen_lib[lib] = keep
            try:
                pm.register_config(keep.id, {
                    "command": keep.command or "__builtin__",
                    "args": list(keep.args_json or []),
                    "env": {},
                    "kind": keep.kind or "internal",
                    "name": keep.name,
                    "library_id": lib,
                    "enabled": bool(keep.enabled),
                    "enabled_by_bot": dict(keep.enabled_by_bot or {}),
                })
                pm.remove_config(other.id)
            except Exception:
                pass
            s.delete(other)
            summary["deduped"].append({"library_id": lib, "removed": other.id, "kept": keep.id})

        s.commit()

        # --- 2) ensure every BUILTIN appears exactly once ---
        for lib_id, m in BUILTINS.items():
            existing = (
                s.query(Plugin)
                .filter(Plugin.kind == "internal")
                .filter(Plugin.manifest["library_id"].as_string() == lib_id)
                .first()
            )
            if existing is not None:
                # Already present — refresh cached_tools if code changed.
                if m["tools"] and existing.cached_tools != m["tools"]:
                    existing.cached_tools = m["tools"]
                    s.commit()
                pm.register_config(existing.id, {
                    "command": "__builtin__",
                    "args": [],
                    "env": {},
                    "kind": "internal",
                    "name": existing.name,
                    "library_id": lib_id,
                    "enabled": bool(existing.enabled),
                    "enabled_by_bot": dict(existing.enabled_by_bot or {}),
                })
                summary["already_present"].append({"library_id": lib_id, "plugin_id": existing.id})
                continue
            p = Plugin(
                id=_gen_id(),
                kind="internal",
                name=m["name"],
                version=m["version"],
                manifest={"library_id": lib_id, "description": m["description"], "icon": m.get("icon")},
                required_env=m.get("required_env", []),
                env_enc={},
                enabled_by_bot={},
                installed_at=datetime.now().timestamp(),
                enabled=True,
                command="__builtin__",
                args_json=[],
                cached_tools=m["tools"],
                last_status="running",
            )
            s.add(p)
            s.commit()
            pm.register_config(p.id, {
                "command": "__builtin__",
                "args": [],
                "env": {},
                "kind": "internal",
                "name": p.name,
                "library_id": lib_id,
                "enabled": True,
                "enabled_by_bot": {},
            })
            summary["added"].append({"library_id": lib_id, "plugin_id": p.id})
        s.commit()
    summary["counts"] = {
        "added": len(summary["added"]),
        "deduped": len(summary["deduped"]),
        "already_present": len(summary["already_present"]),
        "builtins_total": len(BUILTINS),
    }
    return summary


@router.post("/plugins/install-preset")
def install_preset_plugin(body: dict[str, Any]):
    """Install a service preset. The user supplies env values via the modal."""
    preset_id = (body.get("preset_id") or "").strip()
    preset = get_preset(preset_id)
    if not preset:
        raise HTTPException(404, f"unknown preset: {preset_id}")
    env_values = body.get("env") or {}
    env_clean = {}
    for spec in preset["env"]:
        key = spec["key"]
        val = (env_values.get(key) or "").strip()
        if not val:
            raise HTTPException(400, f"{key} is required for {preset['name']}")
        env_clean[key] = val
    plugin_id = _gen_id()
    env_enc = {k: _env_obfuscate(v) for k, v in env_clean.items()}
    pm = _pm()
    pm.register_config(plugin_id, {
        "command": preset["command"],
        "args": list(preset["args"]),
        "env": env_clean,
        "kind": "mcp",
        "name": preset["name"],
        "preset_id": preset_id,
        "enabled": True,
        "enabled_by_bot": {},
    })
    with get_bot_session() as s:
        s.add(Plugin(
            id=plugin_id,
            kind="mcp",
            name=preset["name"],
            version="0.1.0",
            manifest={"preset_id": preset_id, "description": preset["summary"], "icon": preset.get("icon")},
            required_env=[s["key"] for s in preset["env"]],
            env_enc=env_enc,
            enabled_by_bot={},
            installed_at=datetime.now().timestamp(),
            enabled=True,
            command=preset["command"],
            args_json=list(preset["args"]),
            last_status="starting",
        ))
        s.commit()
    return {"id": plugin_id, "name": preset["name"], "kind": "mcp"}


@router.post("/plugins/install-custom")
def install_custom_plugin(body: dict[str, Any]):
    """Install a custom MCP server — command + args + optional env."""
    name = (body.get("name") or "").strip()
    command = (body.get("command") or "").strip()
    if not name:
        raise HTTPException(400, "name is required")
    if not command:
        raise HTTPException(400, "command is required")
    args = body.get("args") or []
    if not isinstance(args, list):
        raise HTTPException(400, "args must be a list of strings")
    env_in = body.get("env") or {}
    env_clean = {str(k): str(v) for k, v in env_in.items() if v}
    plugin_id = _gen_id()
    env_enc = {k: _env_obfuscate(v) for k, v in env_clean.items()}
    pm = _pm()
    pm.register_config(plugin_id, {
        "command": command,
        "args": [str(a) for a in args],
        "env": env_clean,
        "kind": "mcp",
        "name": name,
        "enabled": True,
        "enabled_by_bot": {},
    })
    with get_bot_session() as s:
        s.add(Plugin(
            id=plugin_id,
            kind="mcp",
            name=name,
            version="0.1.0",
            manifest={"description": body.get("description", ""), "icon": body.get("icon", "🧩")},
            required_env=list(env_clean.keys()),
            env_enc=env_enc,
            enabled_by_bot={},
            installed_at=datetime.now().timestamp(),
            enabled=True,
            command=command,
            args_json=[str(a) for a in args],
            cwd=(body.get("cwd") or ""),
            last_status="starting",
        ))
        s.commit()
    return {"id": plugin_id, "name": name, "kind": "mcp"}


@router.patch("/plugins/{plugin_id}")
def update_plugin(plugin_id: str, body: dict[str, Any]):
    """Edit env values, enabled flag, or per-Bot enablement."""
    pm = _pm()
    cfg = pm.get_config(plugin_id)
    if not cfg:
        raise HTTPException(404, "plugin not found")
    # Env
    if "env" in body and isinstance(body["env"], dict):
        for k, v in body["env"].items():
            if v is None or v == "":
                cfg["env"].pop(k, None)
            else:
                cfg["env"][k] = str(v)
        pm.register_config(plugin_id, cfg)
        with get_bot_session() as s:
            p = s.query(Plugin).filter_by(id=plugin_id).first()
            if p:
                # re-obfuscate everything we still have
                env_enc = {k: _env_obfuscate(v) for k, v in cfg["env"].items()}
                p.env_enc = env_enc
                p.required_env = list(cfg["env"].keys())
                s.commit()
    if "enabled_by_bot" in body and isinstance(body["enabled_by_bot"], dict):
        cfg["enabled_by_bot"] = {str(k): bool(v) for k, v in body["enabled_by_bot"].items()}
        pm.register_config(plugin_id, cfg)
        with get_bot_session() as s:
            p = s.query(Plugin).filter_by(id=plugin_id).first()
            if p:
                p.enabled_by_bot = cfg["enabled_by_bot"]
                s.commit()
    if "enabled" in body:
        cfg["enabled"] = bool(body["enabled"])
        pm.register_config(plugin_id, cfg)
        with get_bot_session() as s:
            p = s.query(Plugin).filter_by(id=plugin_id).first()
            if p:
                p.enabled = cfg["enabled"]
                p.last_status = "disabled" if not cfg["enabled"] else p.last_status
                s.commit()
        if not cfg["enabled"]:
            pm.disable(plugin_id)
    return {"ok": True, "config": {k: v for k, v in cfg.items() if k != "env"}}


@router.post("/plugins/{plugin_id}/enable")
def enable_plugin(plugin_id: str):
    pm = _pm()
    res = pm.enable(plugin_id)
    _mirror_status_to_db(plugin_id, pm)
    return res


@router.post("/plugins/{plugin_id}/disable")
def disable_plugin(plugin_id: str):
    pm = _pm()
    res = pm.disable(plugin_id)
    _mirror_status_to_db(plugin_id, pm)
    return res


@router.post("/plugins/{plugin_id}/test")
def test_plugin(plugin_id: str):
    """Spawn the plugin and run tools/list — verifies the command + handshake."""
    pm = _pm()
    res = pm.test(plugin_id)
    _mirror_status_to_db(plugin_id, pm)
    return res


@router.get("/plugins/{plugin_id}/tools")
def get_plugin_tools(plugin_id: str):
    pm = _pm()
    tools = pm.list_tools(plugin_id)
    _mirror_status_to_db(plugin_id, pm)
    return {"tools": tools}


@router.post("/plugins/{plugin_id}/call")
def call_plugin_tool(plugin_id: str, body: dict[str, Any]):
    """Debug / dashboard: invoke a tool directly (admin use)."""
    pm = _pm()
    tool_name = (body.get("tool") or "").strip()
    if not tool_name:
        raise HTTPException(400, "tool is required")
    # Route built-ins to the in-process dispatcher
    cfg = pm.get_config(plugin_id)
    if cfg and cfg.get("command") == "__builtin__":
        lib_id = cfg.get("library_id")
        if not lib_id:
            raise HTTPException(400, "built-in plugin has no library_id")
        result = invoke_builtin(lib_id, tool_name, body.get("arguments") or {})
        return {"ok": True, "result": result}
    res = pm.call_tool(plugin_id, tool_name, body.get("arguments") or {})
    _mirror_status_to_db(plugin_id, pm)
    return res


@router.get("/plugins/{plugin_id}/logs")
def get_plugin_logs(plugin_id: str):
    pm = _pm()
    proc = pm._processes.get(plugin_id)  # noqa: SLF001 — internal access for logs
    if not proc:
        # fall back to DB
        with get_bot_session() as s:
            p = s.query(Plugin).filter_by(id=plugin_id).first()
            if not p:
                raise HTTPException(404, "plugin not found")
            return {"calls": p.recent_calls or [], "last_error": p.last_error, "status": p.last_status}
    return {
        "calls": proc.recent_calls,
        "last_error": proc.last_error,
        "status": proc.status_dict().get("status"),
    }


@router.delete("/plugins/{plugin_id}")
def uninstall_plugin(plugin_id: str):
    pm = _pm()
    pm.disable(plugin_id)
    pm.remove_config(plugin_id)
    with get_bot_session() as s:
        p = s.query(Plugin).filter_by(id=plugin_id).first()
        if not p:
            raise HTTPException(404, "plugin not found")
        s.delete(p)
        s.commit()
    return {"id": plugin_id, "deleted": True}


def _mirror_status_to_db(plugin_id: str, pm) -> None:
    """Copy live plugin_manager status into the DB row so the dashboard
    can read it back via /api/v2/plugins even if the process is down."""
    try:
        proc = pm._processes.get(plugin_id)  # noqa: SLF001
        with get_bot_session() as s:
            p = s.query(Plugin).filter_by(id=plugin_id).first()
            if not p:
                return
            if proc:
                p.last_status = proc.status_dict().get("status", p.last_status)
                p.last_error = proc.last_error or ""
                p.last_ping_at = proc.last_ping_at
                p.call_count = proc.call_count
                p.avg_latency_ms = proc.avg_latency_ms
                p.cached_tools = proc._tools  # noqa: SLF001
                p.recent_calls = proc.recent_calls
            s.commit()
    except Exception:
        pass


def _plugin_to_dict(p: Plugin) -> dict[str, Any]:
    return {
        "id": p.id,
        "kind": p.kind,
        "name": p.name,
        "version": p.version,
        "manifest": p.manifest or {},
        "required_env": p.required_env or [],
        "enabled_by_bot": p.enabled_by_bot or {},
        "installed_at": p.installed_at,
        "enabled": p.enabled,
        "command": p.command or "",
        "args": p.args_json or [],
        "cached_tools": p.cached_tools or [],
        "last_status": p.last_status,
        "last_error": p.last_error,
        "call_count": p.call_count,
        "avg_latency_ms": p.avg_latency_ms,
    }


# ============================================================
# User
# ============================================================

@router.get("/users/me")
def get_me():
    with get_bot_session() as s:
        u = s.query(UserAccount).filter_by(id="local").first()
        if not u:
            raise HTTPException(404, "user not found")
        return _user_to_dict(u)


@router.patch("/users/me")
def update_me(body: dict[str, Any]):
    with get_bot_session() as s:
        u = s.query(UserAccount).filter_by(id="local").first()
        if not u:
            raise HTTPException(404, "user not found")
        for f in ("display_name", "thinking_tokens_budget_per_hour",
                  "force_thinking_everywhere", "accent_color"):
            if f in body:
                setattr(u, f, body[f])
        # Master API key — encrypt with the project's keyring. Pass
        # {"master_api_key": "sk-..."} to set, {"master_api_key": null}
        # or {"master_api_key": ""} to clear.
        if "master_api_key" in body:
            val = body["master_api_key"]
            if val is None or val == "":
                u.master_api_key_enc = None
            else:
                u.master_api_key_enc = _encrypt_secret(str(val))
        u.updated_at = datetime.now().timestamp()
        s.commit()
        return _user_to_dict(u)


def _encrypt_secret(plain: str) -> bytes:
    """Encrypt a secret using the project's keyring (Fernet)."""
    from app import keys
    return keys.encrypt(plain)


def _user_to_dict(u: UserAccount) -> dict[str, Any]:
    return {
        "id": u.id,
        "display_name": u.display_name,
        "thinking_tokens_budget_per_hour": u.thinking_tokens_budget_per_hour,
        "force_thinking_everywhere": u.force_thinking_everywhere,
        "accent_color": u.accent_color,
        "master_api_key_set": bool(u.master_api_key_enc),
        "created_at": u.created_at,
        "updated_at": u.updated_at,
    }


# ============================================================
# Bot events (used by the dashboard's active indicator)
# ============================================================

@router.post("/events")
def post_event(body: dict[str, Any]):
    """A Bot calls this on every action. The dashboard uses last_event_at
    to drive the active-inactive state."""
    bot_id = body.get("bot_id")
    if not bot_id:
        raise HTTPException(400, "bot_id required")
    with get_bot_session() as s:
        s.add(BotEvent(
            bot_id=bot_id,
            event=body.get("event", "thinking"),
            task_id=body.get("task_id"),
            note=body.get("note", ""),
            created_at=datetime.now().timestamp(),
        ))
        b = s.query(Bot).filter_by(id=bot_id).first()
        if b:
            b.last_heartbeat_at = datetime.now().timestamp()
        s.commit()
    return {"ok": True}


# ============================================================
# Skills — reusable multi-step workflows a Bot can run on demand
# ============================================================

@router.get("/skills")
def list_skills(bot_id: str | None = None):
    """List all Skills. Pass ?bot_id=X to filter to Skills assigned to that Bot."""
    with get_bot_session() as s:
        q = s.query(Skill).order_by(Skill.updated_at.desc())
        if bot_id:
            # Match either the assigned_bots JSON list OR no specific assignment
            # (skills with empty assigned_bots are available to every Bot).
            all_skills = q.all()
            out = []
            for sk in all_skills:
                if not sk.assigned_bots or bot_id in sk.assigned_bots:
                    out.append(_skill_to_dict(sk))
            return {"skills": out}
        return {"skills": [_skill_to_dict(sk) for sk in q.all()]}


@router.post("/skills")
def create_skill(body: dict[str, Any]):
    name = (body.get("name") or "").strip()
    if not name:
        raise HTTPException(400, "name is required")
    skill_id = _gen_id()
    now = datetime.now().timestamp()
    with get_bot_session() as s:
        s.add(Skill(
            id=skill_id,
            name=name,
            description=(body.get("description") or "").strip(),
            outcome=(body.get("outcome") or "").strip(),
            steps=body.get("steps") or [],
            verifications=body.get("verifications") or [],
            allowed_tools=body.get("allowed_tools") or [],
            requires_approval_for=body.get("requires_approval_for") or [],
            assigned_bots=body.get("assigned_bots") or [],
            tags=body.get("tags") or [],
            owner_user_id="local",
            created_at=now,
            updated_at=now,
        ))
        s.commit()
    return {"id": skill_id, "name": name}


@router.get("/skills/{skill_id}")
def get_skill(skill_id: str):
    with get_bot_session() as s:
        sk = s.query(Skill).filter_by(id=skill_id).first()
        if not sk:
            raise HTTPException(404, "skill not found")
        return _skill_to_dict(sk)


@router.patch("/skills/{skill_id}")
def patch_skill(skill_id: str, body: dict[str, Any]):
    with get_bot_session() as s:
        sk = s.query(Skill).filter_by(id=skill_id).first()
        if not sk:
            raise HTTPException(404, "skill not found")
        for k in ("name", "description", "outcome"):
            if k in body:
                setattr(sk, k, (body.get(k) or "").strip())
        for k in ("steps", "verifications", "allowed_tools",
                  "requires_approval_for", "assigned_bots", "tags"):
            if k in body and isinstance(body[k], list):
                setattr(sk, k, body[k])
        sk.updated_at = datetime.now().timestamp()
        s.commit()
    return {"ok": True}


@router.delete("/skills/{skill_id}")
def delete_skill(skill_id: str):
    with get_bot_session() as s:
        sk = s.query(Skill).filter_by(id=skill_id).first()
        if not sk:
            raise HTTPException(404, "skill not found")
        s.delete(sk)
        s.commit()
    return {"deleted": skill_id}


@router.post("/skills/{skill_id}/run")
def run_skill(skill_id: str, request: Request = None,
              body: dict[str, Any] | None = None):
    """Execute a Skill: open a Thread with the Skill attached. The Bot will
    walk the steps, hit verifications, and pause for any required approvals.

    v2.1.31: the job belongs to the CALLER, so a customer who runs a
    skill can read the job it opened."""
    body = body or {}
    principal = tenancy.resolve_principal(request)
    with get_bot_session() as s:
        sk = s.query(Skill).filter_by(id=skill_id).first()
        if not sk:
            raise HTTPException(404, "skill not found")
        bots = body.get("assigned_bots") or sk.assigned_bots or []
        if not bots:
            # Fall back to the Chief of Staff so a freshly-defined skill
            # (no explicit assignment) still runs.
            cos = s.query(Bot).filter_by(kind="chief_of_staff", enabled=True).first()
            if cos:
                bots = [cos.id]
        if not bots:
            raise HTTPException(400, "no bots assigned to this skill")
        # Build a brief from the Skill's outcome + steps so the Bot knows
        # exactly what's being asked.
        steps_text = "\n".join(f"{i+1}. {st}" for i, st in enumerate(sk.steps)) if sk.steps else "(no steps)"
        verifications_text = "\n".join(f"  ✓ {v}" for v in sk.verifications) if sk.verifications else ""
        brief = (
            f"Run skill: {sk.name}\n\n"
            f"Outcome: {sk.outcome or '(unspecified)'}\n\n"
            f"Steps:\n{steps_text}\n\n"
            + (f"Before declaring done, verify:\n{verifications_text}\n" if verifications_text else "")
            + (f"\nThis skill requires explicit user approval for: {', '.join(sk.requires_approval_for)}"
               if sk.requires_approval_for else "")
        ).strip()
        # Pick the title from the user override, the Skill name, or the brief
        title = (body.get("title") or f"Run: {sk.name}").strip()
        t = Thread(
            id=_gen_id(),
            title=title,
            brief=brief,
            kind="user_prompt",
            state="open",
            assigned_bots=list(bots),
            thinking_mode_override="auto",
            skill_id=skill_id,
            owner_user_id=principal.owner_user_id,
            created_at=datetime.now().timestamp(),
            updated_at=datetime.now().timestamp(),
        )
        s.add(t)
        s.commit()
        thread_id = t.id
    return {"thread_id": thread_id, "skill_id": skill_id}


# ============================================================
# Approvals — user gates destructive actions
# ============================================================

@router.get("/approvals")
def list_approvals(request: Request = None, status: str | None = "pending",
                   thread_id: str | None = None):
    """The approval queue.

    Scoped (v2.1.31): an approval belongs to the job it gates, so a
    customer sees the approvals of their own jobs only. An approval
    with no job behind it is the operator's, and a customer does not
    see it."""
    principal = tenancy.resolve_principal(request)
    with get_bot_session() as s:
        q = s.query(ApprovalRequest).order_by(ApprovalRequest.created_at.desc())
        if status:
            q = q.filter(ApprovalRequest.status == status)
        if thread_id:
            q = q.filter(ApprovalRequest.thread_id == thread_id)
        rows = q.limit(100).all()
        if not principal.is_operator:
            mine = tenancy.visible_thread_ids(s, principal)
            rows = [a for a in rows
                    if a.thread_id and a.thread_id in mine]
        return {"approvals": [_approval_to_dict(a) for a in rows]}


def _scoped_approval(session, approval_id: str, principal) -> ApprovalRequest:
    """The approval, if the caller may act on it."""
    a = session.query(ApprovalRequest).filter_by(id=approval_id).first()
    if a is None:
        raise HTTPException(404, "approval not found")
    if not principal.is_operator:
        if not a.thread_id:
            raise HTTPException(404, "approval not found")
        mine = tenancy.visible_thread_ids(session, principal)
        if a.thread_id not in mine:
            # 404, not 403: the caller must not learn that somebody
            # else's job is waiting for a sign-off.
            raise HTTPException(404, "approval not found")
    return a


@router.post("/approvals/{id}/approve")
def approve_request(id: str, request: Request = None,
                    body: dict[str, Any] | None = None):
    body = body or {}
    principal = tenancy.resolve_principal(request)
    with get_bot_session() as s:
        a = _scoped_approval(s, id, principal)
        if a.status != "pending":
            raise HTTPException(409, f"approval already {a.status}")
        a.status = "approved"
        a.decided_at = datetime.now().timestamp()
        a.decided_by = body.get("decided_by", "local")
        s.commit()
        return _approval_to_dict(a)


@router.post("/approvals/{id}/deny")
def deny_request(id: str, request: Request = None,
                 body: dict[str, Any] | None = None):
    body = body or {}
    principal = tenancy.resolve_principal(request)
    with get_bot_session() as s:
        a = _scoped_approval(s, id, principal)
        if a.status != "pending":
            raise HTTPException(409, f"approval already {a.status}")
        a.status = "denied"
        a.decided_at = datetime.now().timestamp()
        a.decided_by = body.get("decided_by", "local")
        s.commit()
        return _approval_to_dict(a)


# ============================================================
# Avatars (custom portrait images)
# ============================================================

@router.get("/avatars")
def list_avatars() -> dict[str, Any]:
    """Every custom portrait, as a map of portrait key -> image URL.

    The client asks for the WHOLE map once and then resolves any bot
    or legacy crew role to its key with the alias map it already has.
    That is what keeps the team list, a thread's crew strip and the
    conversation feed showing the same picture without a request per
    portrait.
    """
    out: dict[str, str] = {}
    for key, filename, version in avatars.list_files():
        # The version query is what busts the browser cache when the
        # image is replaced, so an uploaded avatar appears at once. It is
        # a hash of the image's BYTES -- see ``avatars.version_for``.
        out[key] = f"/api/v2/avatars/{_url_quote(key)}/image?v={version}"
    return {"avatars": out}


@router.get("/avatars/{key}/image")
def get_avatar_image(key: str) -> Any:
    """The image bytes for a portrait key."""
    try:
        safe = avatars.safe_key(key)
    except ValueError:
        raise HTTPException(status_code=404, detail="no such portrait")
    for k, filename, _version in avatars.list_files():
        if k != safe:
            continue
        try:
            path = avatars.path_for(filename)
        except ValueError:
            raise HTTPException(status_code=404, detail="no such portrait")
        if not path.exists():
            continue
        content_type = _content_type_for(path)
        return Response(
            content=path.read_bytes(),
            media_type=content_type,
            headers={
                # The image is served from the dashboard's own origin,
                # so it must never be treated as anything but an image.
                "X-Content-Type-Options": "nosniff",
                "Content-Security-Policy": "default-src 'none'; sandbox",
                "Cache-Control": "public, max-age=31536000, immutable",
            },
        )
    raise HTTPException(status_code=404, detail="no such portrait")


@router.post("/avatars/{key}")
async def upload_avatar(key: str, request: Request) -> dict[str, Any]:
    """Upload a custom portrait for a bot or a legacy crew role.

    The body is the raw image bytes. The format is decided by the
    file's magic bytes, not by the content type the client claims, and
    SVG is refused: it is a scriptable document and this is the same
    origin as the dashboard.
    """
    try:
        safe = avatars.safe_key(key)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    body = await request.body()
    if len(body) > avatars.MAX_AVATAR_BYTES:
        raise HTTPException(
            status_code=413,
            detail=f"the image is larger than {avatars.MAX_AVATAR_BYTES} bytes",
        )
    try:
        filename, content_type = avatars.save_avatar(safe, body)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    # The SAME version the map hands out: a hash of the bytes that were
    # just saved. The upload response and the map must agree, or the
    # browser is told to cache one image and shown another.
    version = avatars.version_for(avatars.path_for(filename))
    return {
        "key": safe,
        "filename": filename,
        "content_type": content_type,
        "url": f"/api/v2/avatars/{_url_quote(safe)}/image?v={version}",
    }


@router.delete("/avatars/{key}")
def delete_avatar(key: str) -> dict[str, Any]:
    """Reset a portrait to the drawn one."""
    try:
        safe = avatars.safe_key(key)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    removed = avatars.delete_avatar(safe)
    return {"key": safe, "removed": removed}


# ============================================================
# Dictionary helpers for the new entities
# ============================================================

def _skill_to_dict(sk: Skill) -> dict[str, Any]:
    return {
        "id": sk.id,
        "name": sk.name,
        "description": sk.description or "",
        "outcome": sk.outcome or "",
        "steps": sk.steps or [],
        "verifications": sk.verifications or [],
        "allowed_tools": sk.allowed_tools or [],
        "requires_approval_for": sk.requires_approval_for or [],
        "assigned_bots": sk.assigned_bots or [],
        "tags": sk.tags or [],
        "created_at": sk.created_at,
        "updated_at": sk.updated_at,
    }


def _approval_to_dict(a: ApprovalRequest) -> dict[str, Any]:
    return {
        "id": a.id,
        "thread_id": a.thread_id,
        "bot_id": a.bot_id,
        "action": a.action,
        "summary": a.summary or "",
        "payload": a.payload or {},
        "risk": a.risk or "medium",
        "status": a.status,
        "decided_at": a.decided_at,
        "decided_by": a.decided_by,
        "expires_at": a.expires_at,
        "created_at": a.created_at,
    }

# ============================================================
# Connections (v2.2.158) -- the provider connection as an
# operator-editable fact
# ============================================================
#
# The kernel reads its two provider shapes from the environment, so
# until now the only place an operator could change a provider's key
# or endpoint was a file OUTSIDE the product. These routes make the
# connection editable from the product: the key is stored encrypted,
# it is never returned, and it reaches the company at spawn the same
# way the environment reaches it today.
#
# The rules -- what a connection may be, when it may be enabled, and
# where the key in force comes from -- live in app.connections. These
# routes are the product's voice for them.


def _stored_connection(provider: str) -> Connection | None:
    """The stored row for a provider, or None when there is none.

    A read-only look. The rules live in app.connections.
    """
    with get_bot_session() as s:
        return s.query(Connection).filter_by(provider=provider).first()


def _connection_or_404(provider: str) -> str:
    """The provider name, checked: a safe identifier, and a provider
    this control plane knows.

    An unusable name is a 400 (the request is wrong); a name that is
    fine but unknown is a 404 (there is nothing there).
    """
    try:
        name = connections_mod.validate_provider(provider)
    except connections_mod.InvalidConnection as e:
        raise HTTPException(status_code=400, detail=str(e))
    if not connections_mod.known(name):
        raise HTTPException(status_code=404, detail="no such connection")
    return name


@router.get("/connections")
def list_connections(request: Request = None):
    """Every provider connection this control plane knows.

    The two built-ins come first and are always there: they are the
    kernel's two wires, and the operator has to be able to see them on
    a deployment that has never touched them.

    A connection never carries a key. It carries ``key_present``,
    ``key_source`` and ``key_hint``, which is all an operator needs to
    tell "there is a key" from "there is a key and it is the one I
    set".
    """
    tenancy.require_operator(tenancy.resolve_principal(request))
    return {
        "connections": connections_mod.list_connections(),
        # The registry is applied when the next company starts. A
        # company that is already running keeps the environment it
        # started with.
        "apply": "next company start",
    }


@router.post("/connections")
def upsert_connection(body: dict[str, Any], request: Request = None):
    """Create a connection, or change the fields this call carries.

    The fields the call does NOT carry are left alone, so setting an
    endpoint never throws away the key that is already stored.
    """
    tenancy.require_operator(tenancy.resolve_principal(request))
    body = body or {}
    try:
        return connections_mod.upsert_connection(
            body.get("provider"),
            label=body.get("label"),
            kind=body.get("kind"),
            base_url=body.get("base_url"),
            key=body.get("key"),
            enabled=body.get("enabled"),
            probe_model=body.get("probe_model"),
        )
    except connections_mod.UnknownConnection:
        raise HTTPException(status_code=404, detail="no such connection")
    except connections_mod.InvalidConnection as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.patch("/connections/{provider}")
def patch_connection(provider: str, body: dict[str, Any], request: Request = None):
    """Change a connection's label, endpoint, state or probe model.

    The key is not part of a general edit: it is a credential, and it
    has its own route.
    """
    tenancy.require_operator(tenancy.resolve_principal(request))
    name = _connection_or_404(provider)
    body = body or {}
    try:
        return connections_mod.upsert_connection(
            name,
            label=body.get("label"),
            base_url=body.get("base_url"),
            enabled=body.get("enabled"),
            probe_model=body.get("probe_model"),
        )
    except connections_mod.UnknownConnection:
        raise HTTPException(status_code=404, detail="no such connection")
    except connections_mod.InvalidConnection as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.put("/connections/{provider}/key")
def put_connection_key(provider: str, body: dict[str, Any], request: Request = None):
    """Store the provider's key.

    The key is stored encrypted and is NOT echoed back. The response
    is the connection, and the connection carries a hint of the key,
    not the key.
    """
    tenancy.require_operator(tenancy.resolve_principal(request))
    name = _connection_or_404(provider)
    body = body or {}
    try:
        return connections_mod.set_key(name, body.get("key"))
    except connections_mod.InvalidConnection as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.delete("/connections/{provider}/key")
def delete_connection_key(provider: str, request: Request = None):
    """Forget the provider's stored key.

    The deployment's env key, if there is one, is still in force:
    clearing a stored key does not take the deployment's key away.
    """
    tenancy.require_operator(tenancy.resolve_principal(request))
    name = _connection_or_404(provider)
    return connections_mod.clear_key(name)


@router.delete("/connections/{provider}")
def delete_connection(provider: str, request: Request = None):
    """Forget a stored connection.

    A custom connection is gone. A built-in one goes back to its
    defaults: no stored key, the default endpoint, enabled again.
    """
    tenancy.require_operator(tenancy.resolve_principal(request))
    name = _connection_or_404(provider)
    connections_mod.delete_connection(name)
    return {"deleted": name}


def _probe_provider(base_url: str, key: str, probe_model: str) -> tuple[int | None, str, bool]:
    """One tiny real call to the provider.

    The key goes into the Authorization header and nowhere else: it is
    never logged and never returned. The answer is the provider's own
    status, its own message, and whether it ANSWERED at all.

    The third fact is the one v2.2.157 taught this product: a provider
    can accept a request and return NOTHING -- the model spent the
    whole output budget thinking and the answer was cut off before it
    started. The transport worked; the provider did not answer. An
    operator asking "does my key work?" must be told which of the two
    happened, so the probe reports both.

    The budget is 64 tokens rather than 8: a model that reasons before
    it answers needs room for the reasoning, or every test of a working
    key reports an empty answer.
    """
    import httpx

    url = f"{base_url.rstrip('/')}/chat/completions"
    try:
        response = httpx.post(
            url,
            headers={
                "Authorization": f"Bearer {key}",
                "Content-Type": "application/json",
            },
            json={
                "model": probe_model,
                "messages": [{"role": "user", "content": "Reply with the word: ok"}],
                "max_tokens": 64,
            },
            timeout=30.0,
        )
    except Exception as e:  # noqa: BLE001
        return None, f"the provider was not reachable: {type(e).__name__}", False
    return (response.status_code, _provider_message(response),
            _provider_answered(response))


def _provider_answered(response: Any) -> bool:
    """Did the provider actually ANSWER?

    An HTTP 200 is not an answer. The provider's first choice has to
    carry content or a tool call for the answer to exist -- and when it
    does not, the reason is the provider's own ``finish_reason``.
    """
    try:
        payload = response.json()
    except Exception:  # noqa: BLE001
        return False
    if not isinstance(payload, dict):
        return False
    choices = payload.get("choices")
    if not isinstance(choices, list) or not choices:
        return False
    first = choices[0]
    if not isinstance(first, dict):
        return False
    message = first.get("message")
    if isinstance(message, dict):
        if str(message.get("content") or "").strip():
            return True
        if message.get("tool_calls"):
            return True
    return False


def _provider_finish_reason(response: Any) -> str:
    """The provider's own reason for stopping, when it gives one."""
    try:
        payload = response.json()
    except Exception:  # noqa: BLE001
        return ""
    if not isinstance(payload, dict):
        return ""
    choices = payload.get("choices")
    if isinstance(choices, list) and choices and isinstance(choices[0], dict):
        return str(choices[0].get("finish_reason") or "")
    return ""


def _provider_message(response: Any) -> str:
    """What the provider said, in its own words, shortened.

    A provider that refuses has usually put the reason in the body; a
    provider that answers has put its answer in the first choice.
    Either way it is the provider's own text, and it is never longer
    than ~200 characters.
    """
    status = getattr(response, "status_code", None)
    text = ""
    payload: Any = None
    try:
        payload = response.json()
    except Exception:  # noqa: BLE001
        payload = None
    if isinstance(payload, dict):
        error = payload.get("error")
        if isinstance(error, dict):
            text = str(error.get("message") or "")
        elif isinstance(error, str):
            text = error
        if not text:
            choices = payload.get("choices")
            if isinstance(choices, list) and choices and isinstance(choices[0], dict):
                message = choices[0].get("message")
                if isinstance(message, dict):
                    text = str(message.get("content") or "")
                if not text:
                    # The provider answered with NOTHING. Say so in
                    # words, and name the provider's own reason for
                    # stopping -- a raw body dump is not an answer an
                    # operator can read.
                    reason = str(choices[0].get("finish_reason") or "")
                    text = ("the provider returned no content"
                            + (f" (finish_reason: {reason})" if reason else ""))
        if not text:
            text = str(payload.get("message") or payload.get("detail") or "")
    if not text:
        try:
            text = str(response.text or "")
        except Exception:  # noqa: BLE001
            text = ""
    text = " ".join(text.split())
    if len(text) > 200:
        text = text[:197] + "..."
    if not text:
        text = f"the provider answered with HTTP {status}"
    return text


@router.post("/connections/{provider}/test")
def test_connection(provider: str, request: Request = None):
    """Make ONE tiny real call to the provider and report what happened.

    The answer says whether the provider answered, what it said, and
    how long it took. The key is in neither the answer nor a log line.

    A connection that cannot be called -- no key, no endpoint, or no
    probe model -- is not called at all: the answer says what is
    missing.
    """
    tenancy.require_operator(tenancy.resolve_principal(request))
    name = _connection_or_404(provider)
    conn = connections_mod.get_connection(name)
    key = connections_mod.effective_key(name)
    base_url = conn["base_url"]
    probe_model = conn["probe_model"]

    row = _stored_connection(name)
    missing: list[str] = []
    if not key:
        missing.append("no API key")
    if not base_url:
        missing.append("no base URL")
    if not probe_model:
        # A built-in with no model of its own has none to offer; a
        # stored connection has one waiting to be named.
        missing.append("no probe model"
                       if row is None
                       else "no probe model (name one on this connection)")
    if missing:
        return {
            "ok": False,
            "answered": False,
            "status": None,
            "detail": "this connection cannot be tested: " + ", ".join(missing) + ".",
            "latency_ms": 0,
        }

    started = time.time()
    status, detail, answered = _probe_provider(base_url, key, probe_model)
    latency_ms = int((time.time() - started) * 1000)
    return {
        # ok is the TRANSPORT: the provider accepted the request.
        "ok": bool(status is not None and 200 <= status < 300),
        # answered is the OTHER fact: the provider actually said
        # something. A provider that accepts a request and returns
        # nothing has a working key and no answer -- v2.2.157.
        "answered": answered,
        "status": status,
        "detail": detail,
        "latency_ms": latency_ms,
    }
