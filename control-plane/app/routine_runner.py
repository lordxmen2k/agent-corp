"""Routine runner: spawns a Thread when a Routine fires.

Triggered manually via POST /api/v2/routines/{id}/run-now.
Periodic trigger comes from the routine_scheduler background tick.

Spawning a routine does:
1. Allocate a fresh Thread
2. Pre-populate the Thread's first message with the routine's instruction
3. Hand off to the Bots assigned to the thread (chief_of_stass by default)
4. Append the run to the Routine's last_n_runs ring buffer
"""
from __future__ import annotations

import json
import logging
import uuid
from datetime import datetime

from control_plane.app.bot_models import (
    Routine, Thread, Bot,
    get_bot_session, make_bot_session,
)

log = logging.getLogger("agent-corp.routine-runner")


def _gen_id() -> str:
    return uuid.uuid4().hex[:12]


def _add_run_to_history(routine: Routine, thread_id: str, status: str) -> None:
    """Push a run entry to the routine's last_n_runs ring (max 20)."""
    history = list(routine.last_n_runs or [])
    history.insert(0, {
        "thread_id": thread_id,
        "started_at": datetime.now().timestamp(),
        "status": status,  # started | completed | failed
    })
    routine.last_n_runs = history[:20]
    routine.last_run_at = datetime.now().timestamp()
    routine.last_run_thread_id = thread_id


def run_routine_now(routine_id: str) -> dict:
    """Manually trigger a routine. Returns the spawned thread."""
    with make_bot_session() as s:
        r = s.query(Routine).filter_by(id=routine_id).first()
        if not r:
            from fastapi import HTTPException
            raise HTTPException(404, "routine not found")
        thread_id = _gen_id()
        s.add(Thread(
            id=thread_id,
            owner_user_id=r.owner_user_id,
            parent_thread_id=None,
            title=f"[Routine] {r.name}",
            kind="routine_run",
            routine_id=routine_id,
            assigned_bots=r.assigned_bots or [],
            state="open",
            workspace_path=f"/data/users/local/threads/{thread_id}",
            thinking_mode_override="inherit_from_bot",
            created_at=datetime.now().timestamp(),
            updated_at=datetime.now().timestamp(),
        ))
        _add_run_to_history(r, thread_id, "started")
        s.commit()
    return {"thread_id": thread_id, "routine_id": routine_id}


def tick_routine_scheduler() -> int:
    """Walk all enabled routines; if any are due, fire them.
    Called from the supervisor tick every 30 seconds."""
    from control_plane.app.bot_models import get_bot_session
    triggered = 0
    now = datetime.now().timestamp()
    with make_bot_session() as s:
        rs = s.query(Routine).filter_by(enabled=True).all()
        for r in rs:
            if r.next_run_at is None:
                # Lazily compute next_run_at if missing
                r.next_run_at = _recompute_next(r)
                continue
            if r.next_run_at <= now:
                # Fire it
                thread_id = _gen_id()
                s.add(Thread(
                    id=thread_id,
                    owner_user_id=r.owner_user_id,
                    title=f"[Routine] {r.name}",
                    kind="routine_run",
                    routine_id=r.id,
                    assigned_bots=r.assigned_bots or [],
                    state="open",
                    workspace_path=f"/data/users/local/threads/{thread_id}",
                    thinking_mode_override="inherit_from_bot",
                    created_at=now,
                    updated_at=now,
                ))
                _add_run_to_history(r, thread_id, "started")
                r.next_run_at = _recompute_next(r)
                triggered += 1
        s.commit()
    if triggered:
        log.info("routine_scheduler: fired %d routines", triggered)
    return triggered


def _recompute_next(r: Routine) -> float | None:
    """Same logic as v2_api._compute_next_run; duplicated here so the
    scheduler doesn't need FastAPI imports at boot."""
    expr = r.schedule_expr
    if not expr:
        return None
    try:
        if r.schedule_kind == "interval":
            s = expr.strip().lower()
            n = 0
            if s.endswith("s"): n = int(s[:-1] or "0")
            elif s.endswith("m"): n = int(s[:-1] or "0") * 60
            elif s.endswith("h"): n = int(s[:-1] or "0") * 3600
            elif s.endswith("d"): n = int(s[:-1] or "0") * 86400
            else: n = int(s)
            return datetime.now().timestamp() + n if n else None
        try:
            from croniter import croniter
        except ImportError:
            return None
        return croniter(expr, datetime.now()).get_next(datetime).timestamp()
    except Exception:
        return None
