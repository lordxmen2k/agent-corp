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

- POST /api/v2/events                record a Bot action tick (for active indicator)
"""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from fastapi import APIRouter, HTTPException

from app.bot_models import (
    Bot, BotCreditAccount, BotModel, BotEvent,
    Routine, Thread, Plugin, UserAccount,
    get_bot_session, make_bot_session,
)

router = APIRouter(prefix="/api/v2", tags=["v2"])


def _gen_id() -> str:
    return uuid.uuid4().hex[:12]


# ============================================================
# Bots
# ============================================================

@router.get("/bots")
def list_bots():
    with get_bot_session() as s:
        bots = s.query(Bot).order_by(Bot.kind.desc(), Bot.name).all()
        return {"bots": [_bot_to_dict(b) for b in bots]}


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
            model_chain=body.get("model_chain") or [{"model_id": "claude-sonnet-4-6", "prefer": "auto"}],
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
            b.model_chain = body["model_chain"]
        if "capabilities" in body:
            b.capabilities = body["capabilities"]
        if "guardrails" in body:
            b.guardrails = body["guardrails"]
        b.updated_at = datetime.now().timestamp()
        s.commit()
        return _bot_to_dict(b, full=True)


@router.post("/bots/{bot_id}/toggle")
def toggle_bot(bot_id: str, body: dict[str, Any]):
    with get_bot_session() as s:
        b = s.query(Bot).filter_by(id=bot_id).first()
        if not b:
            raise HTTPException(404, "bot not found")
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
        b.status = "deleted"
        b.enabled = False
        b.updated_at = datetime.now().timestamp()
        s.commit()
        return {"id": bot_id, "deleted": True}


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
# Threads
# ============================================================

@router.get("/threads")
def list_threads():
    with get_bot_session() as s:
        threads = s.query(Thread).order_by(Thread.updated_at.desc()).all()
        return {"threads": [_thread_to_dict(t) for t in threads]}


@router.get("/threads/{thread_id}")
def get_thread(thread_id: str):
    with get_bot_session() as s:
        t = s.query(Thread).filter_by(id=thread_id).first()
        if not t:
            raise HTTPException(404, "thread not found")
        return _thread_to_dict(t, full=True)


@router.post("/threads")
def open_thread(body: dict[str, Any]):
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
    with get_bot_session() as s:
        s.add(Thread(
            id=thread_id,
            owner_user_id=body.get("owner_user_id", "local"),
            parent_thread_id=body.get("parent_thread_id"),
            title=title,
            brief=brief,
            kind=body.get("kind", "user_prompt"),
            routine_id=body.get("routine_id"),
            assigned_bots=assigned_bots,
            state="open",
            workspace_path=f"/data/users/local/threads/{thread_id}",
            thinking_mode_override=body.get("thinking_mode_override", "inherit_from_bot"),
            created_at=datetime.now().timestamp(),
            updated_at=datetime.now().timestamp(),
        ))
        s.commit()
    return {
        "id": thread_id,
        "title": title,
        "brief": brief,
        "assigned_bots": assigned_bots,
    }


@router.post("/threads/{thread_id}/dispatch")
def dispatch_thread(thread_id: str):
    """Route a v2 thread to a running legacy company runtime and
    forward the spec to its /api/jobs. The legacy_job_id is recorded
    on the thread via the assigned_bots: ['legacy:<company_id>'] marker."""
    from app.thread_dispatch import dispatch_thread_via_bot
    return dispatch_thread_via_bot(thread_id)


@router.get("/threads/{thread_id}/live")
def thread_live_status(thread_id: str):
    """Return the live state of the legacy job a thread is bound to."""
    from app.thread_dispatch import poll_thread
    return poll_thread(thread_id)


def _thread_to_dict(t: Thread, full: bool = False) -> dict[str, Any]:
    out = {
        "id": t.id,
        "title": t.title,
        "kind": t.kind,
        "state": t.state,
        "assigned_bots": t.assigned_bots or [],
        "parent_thread_id": t.parent_thread_id,
        "routine_id": t.routine_id,
        "thinking_mode_override": t.thinking_mode_override,
        "created_at": t.created_at,
        "updated_at": t.updated_at,
    }
    if full:
        out["workspace_path"] = t.workspace_path
    return out


# ============================================================
# Routines
# ============================================================

@router.get("/routines")
def list_routines():
    with get_bot_session() as s:
        rs = s.query(Routine).order_by(Routine.name).all()
        return {"routines": [_routine_to_dict(r) for r in rs]}


@router.post("/routines")
def create_routine(body: dict[str, Any]):
    name = (body.get("name") or "").strip()
    if not name:
        raise HTTPException(400, "name is required")
    schedule_expr = (body.get("schedule_expr") or "").strip()
    if not schedule_expr:
        raise HTTPException(400, "schedule_expr is required (cron expr or seconds)")
    routine_id = _gen_id()
    schedule_kind = body.get("schedule_kind", "cron")
    next_run = _compute_next_run(schedule_kind, schedule_expr)
    with get_bot_session() as s:
        s.add(Routine(
            id=routine_id,
            owner_user_id=body.get("owner_user_id", "local"),
            name=name,
            schedule_kind=schedule_kind,
            schedule_expr=schedule_expr,
            instruction=body.get("instruction", ""),
            assigned_bots=body.get("assigned_bots") or [],
            last_n_runs=[],
            enabled=body.get("enabled", True),
            next_run_at=next_run,
            created_at=datetime.now().timestamp(),
            updated_at=datetime.now().timestamp(),
        ))
        s.commit()
    return {"id": routine_id, "name": name, "next_run_at": next_run}


@router.post("/routines/{routine_id}/run-now")
def run_now(routine_id: str):
    """Trigger a routine immediately, returning the spawned thread."""
    from app.routine_runner import run_routine_now
    return run_routine_now(routine_id)


@router.patch("/routines/{routine_id}")
def update_routine(routine_id: str, body: dict[str, Any]):
    with get_bot_session() as s:
        r = s.query(Routine).filter_by(id=routine_id).first()
        if not r:
            raise HTTPException(404, "routine not found")
        for f in ("name", "schedule_kind", "schedule_expr", "instruction"):
            if f in body:
                setattr(r, f, body[f])
        if "assigned_bots" in body:
            r.assigned_bots = body["assigned_bots"]
        if "enabled" in body:
            r.enabled = bool(body["enabled"])
        r.next_run_at = _compute_next_run(r.schedule_kind, r.schedule_expr)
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
    return {
        "id": r.id,
        "name": r.name,
        "schedule_kind": r.schedule_kind,
        "schedule_expr": r.schedule_expr,
        "instruction": r.instruction,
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
# Plugins
# ============================================================

@router.get("/plugins")
def list_plugins():
    with get_bot_session() as s:
        ps = s.query(Plugin).order_by(Plugin.installed_at.desc()).all()
        return {"plugins": [_plugin_to_dict(p) for p in ps]}


@router.post("/plugins/install")
def install_plugin(body: dict[str, Any]):
    name = (body.get("name") or "").strip()
    if not name:
        raise HTTPException(400, "name is required")
    plugin_id = _gen_id()
    with get_bot_session() as s:
        s.add(Plugin(
            id=plugin_id,
            kind=body.get("kind", "internal"),
            name=name,
            version=body.get("version", "0.1.0"),
            manifest=body.get("manifest") or {},
            required_env=body.get("required_env") or [],
            env_enc={},
            enabled_by_bot={},
            installed_at=datetime.now().timestamp(),
            enabled=True,
        ))
        s.commit()
    return {"id": plugin_id, "name": name}


@router.delete("/plugins/{plugin_id}")
def uninstall_plugin(plugin_id: str):
    with get_bot_session() as s:
        p = s.query(Plugin).filter_by(id=plugin_id).first()
        if not p:
            raise HTTPException(404, "plugin not found")
        p.enabled = False
        s.commit()
        return {"id": plugin_id, "deleted": True}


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
        u.updated_at = datetime.now().timestamp()
        s.commit()
        return _user_to_dict(u)


def _user_to_dict(u: UserAccount) -> dict[str, Any]:
    return {
        "id": u.id,
        "display_name": u.display_name,
        "thinking_tokens_budget_per_hour": u.thinking_tokens_budget_per_hour,
        "force_thinking_everywhere": u.force_thinking_everywhere,
        "accent_color": u.accent_color,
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
