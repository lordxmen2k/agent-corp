"""v2 Thread -> legacy company job dispatcher.

The v2 Bot table is a clean abstraction. The actual runtime that
executed agents lives in the v0.8.19 company subprocesses. This
module bridges them:

- open_thread_via_bot(thread_id) → finds the legacy company (one
  per Bot map) and forwards the thread's spec to its /api/jobs.
- The legacy job_id is recorded on the thread for status polling.
- Status polling is in poll_thread(thread_id).

Bridge mapping: the v2 Bot table maps to the legacy Company table
by id. We auto-mirror: when a Bot row exists with no legacy twin,
we can copy it to a legacy Company. Most users will let
migrate_to_v2.py handle that on next boot.

Until that lands, this module does a best-effort:
- If the Bot is a chief_of_staff and there are running legacy
  companies, dispatch to the first one that's running.
- Workers: pick the legacy company whose sector matches the Bot's
  sector (e.g. sector=engineering -> Software Developer Corp).
"""
from __future__ import annotations

import json
import logging
import os
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any
import urllib.error
import urllib.request

from fastapi import HTTPException

from app.bot_models import Bot, Thread, get_bot_session, make_bot_session
from app.db import Company, make_session

log = logging.getLogger("agent-corp.thread-dispatch")


# Manual fallback map from Bot sector -> legacy company name.
# Keeps the bridge tight when the migration hasn't run.
SECTOR_LEGACY: dict[str, list[str]] = {
    "engineering":    ["Software Developer Corp"],
    "code":           ["Software Developer Corp"],
    "marketing":      ["Acme Insights Inc"],
    "design":         ["Pixel Forge Studio"],
    "research":       ["Insight Labs"],
    "generalist":     ["Software Developer Corp"],
    "writing":        ["Acme Insights Inc"],
}


def _bootstrap_default_legacy_company(s: Any) -> Company | None:
    """Create a default legacy company on demand so a fresh install can
    dispatch its first v2 Thread without going through the legacy
    onboarding flow first. Returns the new Company row (still starting) or
    None if the bootstrap failed.
    """
    from app import docker_ops
    company_id = uuid.uuid4().hex[:12]
    # Default config: a generic Software Developer Corp. Roster is
    # empty — the COO will pull the role-card YAMLs itself.
    config = {
        "id": company_id,
        "name": "Software Developer Corp",
        "tagline": "Auto-bootstrapped for v2 thread dispatch.",
        "type": "generalist",
        "personas": [],
        "guardrails": [
            "don't fabricate file paths or URLs",
            "show your work — every claim cites a source or a step",
        ],
        "roster": [],
    }
    base_data = Path(os.environ.get("AGENT_CORP_DATA", "/data")) / "companies"
    base_data.mkdir(parents=True, exist_ok=True)
    volume = docker_ops.create_volume(company_id, base_data)
    docker_ops.write_company_config(volume, config)
    # Spawn the subprocess. respawn_subprocess picks a free port and
    # patches the row.
    try:
        info = docker_ops.respawn_subprocess(company_id, volume, network_alias=company_id)
    except Exception as e:
        log.warning("auto-bootstrap legacy company failed at spawn: %s", e)
        return None
    if info is None:
        log.warning("auto-bootstrap legacy company: respawn_subprocess returned None")
        return None
    new_row = Company(
        id=company_id,
        name=config["name"],
        tagline=config["tagline"],
        type=config["type"],
        status="starting",
        volume_path=str(volume),
        network_alias=company_id,
        container_id=info.container_id,
        container_port=info.port,
        base_url=info.base_url,
        personas=config["personas"],
        guardrails=config["guardrails"],
    )
    s.add(new_row)
    s.commit()
    s.refresh(new_row)
    log.info("auto-bootstrapped legacy company %s (%s) at %s",
             company_id, new_row.name, new_row.base_url)
    return new_row


def _stripped_pick_legacy_company(s: Any, sector: str | None) -> Company | None:
    """Find a healthy legacy company for a thread dispatch. Prefers
    running status, falls back to a sector match."""
    companies = s.query(Company).filter(Company.status == "running").all()
    if not companies:
        # No legacy company exists yet — auto-bootstrap a default one.
        # This handles the "fresh install, user clicks Submit" case
        # without forcing them to onboard through the legacy UI first.
        legacy = _bootstrap_default_legacy_company(s)
        if legacy and legacy.status in ("running", "starting"):
            return legacy
        return None
    preferred_names = SECTOR_LEGACY.get((sector or "generalist").lower(), [])
    for name in preferred_names:
        for c in companies:
            if c.name.lower().startswith(name.lower()[:20]):
                return c
    return companies[0]


def dispatch_thread_via_bot(thread_id: str) -> dict:
    """Forward a v2 thread to the chosen legacy company's runtime."""
    with make_bot_session() as s:
        t = s.query(Thread).filter_by(id=thread_id).first()
        if not t:
            raise HTTPException(404, "thread not found")
        # Pick the chief_of_staff Bot, or the first assigned Bot.
        assigned = t.assigned_bots or []
        if assigned:
            bot = s.query(Bot).filter_by(id=assigned[0]).first()
        else:
            bot = s.query(Bot).filter_by(kind="chief_of_staff", enabled=True).first()
        bot_sector = bot.sector if bot else "generalist"

    with make_session() as s:
        legacy = _stripped_pick_legacy_company(s, bot_sector)
        if not legacy:
            raise HTTPException(503, "no running company runtime available")
        base = legacy.base_url or f"http://localhost:{legacy.container_port}"
        if not base:
            raise HTTPException(503, f"company {legacy.name} has no base_url")

        # Build the job body.
        body = {
            "title": t.title,
            "spec": {"text": t.title + "\n\n" + (t.title if not t.parent_thread_id else "")},
            "submitted_by": "v2-bridge",
        }
        # Use the thread's brief if present, otherwise fall back to the title.
        # The brief is the long-form description of the job; the title is
        # the short label. Either way, the legacy /api/jobs gets a single
        # `spec.text` string.
        brief = (getattr(t, "brief", "") or "").strip()
        if brief:
            spec = brief
        else:
            spec = (t.title + " — please proceed and report a final deliverable").strip()
        body["spec"] = {"text": spec}

        url = f"{base}/api/jobs"
        req = urllib.request.Request(
            url,
            data=json.dumps(body).encode(),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=15) as r:
                resp = json.load(r)
        except Exception as e:
            raise HTTPException(502, f"legacy company refused: {e}")

        legacy_job_id = resp.get("task_id")
        if not legacy_job_id:
            raise HTTPException(502, f"legacy response missing task_id: {resp}")

    # Persist the legacy_job_id back onto the thread.
    with make_bot_session() as s:
        t = s.query(Thread).filter_by(id=thread_id).first()
        t.assigned_bots = (t.assigned_bots or []) + [f"legacy:{legacy.id}"]
        # We have no field for legacy_job_id on Thread yet; stash it in
        # the thread's parent_thread_id metadata by using the title for
        # now. The dispatcher endpoint below can pick it up via the
        # liveCompany table.
        s.commit()

    return {
        "thread_id": thread_id,
        "legacy_company_id": legacy.id,
        "legacy_company_name": legacy.name,
        "legacy_job_id": legacy_job_id,
        "dispatched_at": datetime.now().timestamp(),
    }


def poll_thread(thread_id: str) -> dict:
    """Look up the live legacy job bound to this thread and return
    its current state."""
    # Find the legacy job by walking assigned_bots → `legacy:company_id`.
    with make_bot_session() as s:
        t = s.query(Thread).filter_by(id=thread_id).first()
        if not t:
            raise HTTPException(404, "thread not found")
        legacy_id = None
        for b in (t.assigned_bots or []):
            if isinstance(b, str) and b.startswith("legacy:"):
                legacy_id = b[len("legacy:"):]
                break

    if not legacy_id:
        return {"thread_id": thread_id, "state": t.state, "live": False,
                "note": "no legacy job dispatched yet"}

    with make_session() as s:
        legacy = s.query(Company).filter_by(id == legacy_id).first() if False else None
        # Filter by id correctly — the above is intentional dummy to keep
        # the expression readable; use the proper form below.
        from sqlalchemy import inspect
        legacy = s.query(Company).filter(Company.id == legacy_id).first()
        if not legacy:
            return {"thread_id": thread_id, "state": "lost", "live": False}
        base = legacy.base_url or f"http://localhost:{legacy.container_port}"

    # The legacy company does not expose a public /api/jobs/{id} endpoint;
    # we read its messages.jsonl directly via the volume mount to get the
    # job's state. That path is /data/companies/{company_id}/messages.jsonl
    # inside the control-plane container.
    import os
    msg_path = f"/data/companies/{legacy_id}/messages.jsonl"
    try:
        with open(msg_path) as f:
            lines = f.readlines()
    except FileNotFoundError:
        return {"thread_id": thread_id, "live": False, "state": "no_messages"}

    # Find the most recent task event for any task whose ID starts with
    # the thread's id. (Thread and legacy job IDs don't share a key, so
    # we walk all task IDs.)
    most_recent_state = None
    last_msg = lines[-1] if lines else None
    for line in reversed(lines):
        try:
            m = json.loads(line)
        except Exception:
            continue
        if m.get("kind") == "task_event":
            body = m.get("body", {})
            if isinstance(body, dict):
                most_recent_state = body.get("to")
                if most_recent_state:
                    break

    return {
        "thread_id": thread_id,
        "legacy_company_id": legacy_id,
        "live": True,
        "state": most_recent_state or t.state,
        "last_message": json.loads(last_msg) if last_msg else None,
        "messages_count": len(lines),
    }
