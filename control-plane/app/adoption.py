"""A JOB FOLLOWS ITS COMPANY. (v2.2.282)

Live proof -- the customer's own job.

The customer's LumiGreet job (``8d350c8a``) was dispatched on 2026-11-10
to the company ``cd08aa95e7e7``. That company was then RECREATED (the
box went down; the stack came back; the company was replaced), which
gave the job a new sibling company and left the job itself in the old
volume. The old company was marked ``superseded`` -- and boot recovery
skips superseded companies -- so:

* the job could not be resumed (the company it belonged to was not
  running);
* its files could not be seen by anybody (the dashboard reads the LIVE
  company's volume);
* and nothing said so: the job simply sat there, parked, forever.

The recreate carried over the CONVERSATION and nothing else. The jobs --
``tasks.json``, the workspace, the files already written -- stayed in the
old volume. So the customer had work that no living company could see
and no living company could finish.

Two things fix that, and they are the same rule:

1. **A RECREATED COMPANY INHERITS ITS JOBS.** The recreate copies the
   jobs into the new volume BEFORE the new company starts, so the new
   company boots with the work already in its store and the kernel's own
   boot recovery resumes it.

2. **THE JOBS STRANDED BY AN EARLIER RECREATE ARE ADOPTED.** The jobs
   that an EARLIER recreate left behind are adopted at boot: they are
   copied into the live company and the threads that named the old
   company are re-pointed at the live one.

And the resume follows the chain: a thread whose company was replaced
resumes against the company that replaced it, not against a company
that is gone.

Every rule here is IDEMPOTENT. The adoption runs at every boot, so it
must be safe to run again: a job that is already in the live volume is
not copied again, and a record that is already there is not
overwritten (the live company may have moved the job on, and the newer
record wins).

ONE TRAP, and it cost the first release of this fix: the company
database has a THREAD-SCOPED session (``db.get_session()``). Closing it
detaches every object the CALLER is holding -- and the recreate's
"mark the old company superseded" write was silently lost, because the
row it was writing had been detached by a helper that closed the
caller's session. So this module uses ``db.make_session()``: a fresh
session of its own, which it closes without touching anybody else's.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
from pathlib import Path
from typing import Any

log = logging.getLogger("agent-corp.adoption")

#: The task stores a company keeps. The JOBS are the task and the pieces.
TASK_STORES = (("tasks.json", "tasks"), ("subtasks.json", "subtasks"))


# ---------------------------------------------------------------------------
# The work
# ---------------------------------------------------------------------------

def carry_over_jobs(old_volume: Path, new_volume: Path) -> dict[str, list[str]]:
    """Copy the JOBS of one company volume into another.

    A job is the folder under ``workspace/jobs/<task_id>``: the files the
    customer is paying for, the conversation of that job, and the
    revisions. A job that is already in the new volume is NOT copied
    again -- the new company may have moved it on, and a copy would
    overwrite work with work.

    Returns a summary of what was carried::

        {"jobs": [...], "tasks": [...], "subtasks": [...]}
    """
    summary: dict[str, list[str]] = {"jobs": [], "tasks": [], "subtasks": []}
    try:
        old_volume = Path(old_volume)
        new_volume = Path(new_volume)
    except Exception:  # noqa: BLE001
        return summary

    old_jobs = old_volume / "workspace" / "jobs"
    new_jobs = new_volume / "workspace" / "jobs"
    if old_jobs.is_dir():
        try:
            new_jobs.mkdir(parents=True, exist_ok=True)
        except Exception as exc:  # noqa: BLE001
            log.warning("adoption: could not create %s: %s", new_jobs, exc)
            return summary
        try:
            names = sorted(os.listdir(old_jobs))
        except Exception as exc:  # noqa: BLE001
            log.warning("adoption: could not read %s: %s", old_jobs, exc)
            names = []
        for job_id in names:
            src = old_jobs / job_id
            dst = new_jobs / job_id
            if not src.is_dir() or dst.exists():
                continue
            try:
                shutil.copytree(src, dst)
                summary["jobs"].append(job_id)
                log.info("adoption: carried the job %s over", job_id)
            except Exception as exc:  # noqa: BLE001
                log.warning("adoption: could not carry the job %s: %s",
                            job_id, exc)

    for filename, key in TASK_STORES:
        added = _merge_task_store(old_volume / filename,
                                  new_volume / filename, key)
        summary[key] = added
    return summary


def _merge_task_store(src: Path, dst: Path, key: str) -> list[str]:
    """Merge the records of one task store into another.

    A record that is already in the destination is NOT overwritten: the
    live company may have moved the job on, and the newer record wins.
    """
    if not src.exists():
        return []
    try:
        old = json.loads(src.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        log.warning("adoption: could not read %s: %s", src, exc)
        return []
    if not isinstance(old, dict):
        return []
    try:
        new = (json.loads(dst.read_text(encoding="utf-8"))
               if dst.exists() else {})
    except Exception:  # noqa: BLE001
        new = {}
    if not isinstance(new, dict):
        new = {}
    old_records = old.get(key) or []
    new_records = list(new.get(key) or [])
    known = {str(r.get("id") or "") for r in new_records
             if isinstance(r, dict)}
    added: list[str] = []
    for rec in old_records:
        if not isinstance(rec, dict):
            continue
        rid = str(rec.get("id") or "")
        if not rid or rid in known:
            continue
        new_records.append(rec)
        known.add(rid)
        added.append(rid)
    if not added:
        return []
    new[key] = new_records
    try:
        dst.parent.mkdir(parents=True, exist_ok=True)
        tmp = dst.with_suffix(dst.suffix + ".adopting")
        tmp.write_text(json.dumps(new, indent=2), encoding="utf-8")
        os.replace(tmp, dst)
    except Exception as exc:  # noqa: BLE001
        log.warning("adoption: could not write %s: %s", dst, exc)
        return []
    log.info("adoption: carried %d %s record(s) over", len(added), key)
    return added


# ---------------------------------------------------------------------------
# The threads
# ---------------------------------------------------------------------------

def repoint_threads(old_company_id: str, new_company_id: str) -> int:
    """The threads that named the old company now name the new one.

    A thread's company is recorded in ``assigned_bots`` as
    ``legacy:<company_id>``. A thread that still names a company that was
    REPLACED is a thread the dashboard reads from a company that is not
    running -- so the customer sees a job that cannot move.
    """
    if not old_company_id or not new_company_id:
        return 0
    try:
        from app.bot_models import Thread, get_bot_session
    except Exception as exc:  # noqa: BLE001
        log.warning("adoption: could not import the bot models: %s", exc)
        return 0
    marker = "legacy:" + old_company_id
    moved = 0
    try:
        with get_bot_session() as s:
            for t in s.query(Thread).all():
                bots = list(getattr(t, "assigned_bots", None) or [])
                if marker not in bots:
                    continue
                t.assigned_bots = ["legacy:" + new_company_id
                                   if b == marker else b for b in bots]
                moved += 1
            if moved:
                s.commit()
    except Exception as exc:  # noqa: BLE001
        log.warning("adoption: could not re-point the threads: %s", exc)
        return 0
    if moved:
        log.info("adoption: %d thread(s) now name the company %s",
                 moved, new_company_id)
    return moved


# ---------------------------------------------------------------------------
# The chain
# ---------------------------------------------------------------------------

def live_company_id(company_id: str) -> str:
    """The LIVE company behind a company id, following the replacements.

    A company that was RECREATED is marked ``superseded`` and names the
    company that replaced it in ``replaced_by``. The replacement may
    itself have been replaced (that happened twice on the customer's
    box: the Docker outage, then the recreate), so the chain is walked
    to its end -- with a guard, because a cycle must not hang a boot.
    """
    current = str(company_id or "").strip()
    if not current:
        return ""
    try:
        from app.db import Company, make_session
    except Exception as exc:  # noqa: BLE001
        log.warning("adoption: could not import the company model: %s", exc)
        return current
    seen: set[str] = set()
    try:
        with make_session() as s:
            while current and current not in seen:
                seen.add(current)
                row = s.query(Company).filter_by(id=current).first()
                if row is None:
                    break
                if str(row.status or "") != "superseded":
                    break
                nxt = str(row.replaced_by or "").strip()
                if not nxt or nxt == current:
                    break
                current = nxt
    except Exception as exc:  # noqa: BLE001
        log.warning("adoption: could not walk the replacement chain: %s", exc)
    return current


def _volume_of(company_id: str) -> Path | None:
    try:
        from app.db import Company, make_session
    except Exception:  # noqa: BLE001
        return None
    try:
        with make_session() as s:
            row = s.query(Company).filter_by(id=company_id).first()
            if row is None or not row.volume_path:
                return None
            return Path(row.volume_path)
    except Exception as exc:  # noqa: BLE001
        log.warning("adoption: could not read the volume of %s: %s",
                    company_id, exc)
        return None


def adopt_stranded_jobs() -> dict[str, Any]:
    """Adopt the jobs of every SUPERSEDED company into its live replacement.

    This is the REPAIR for the jobs an earlier recreate left behind. It
    runs at boot, BEFORE the companies are (re)started, so the live
    company boots with the adopted jobs in its store and the kernel's
    own boot recovery resumes them -- parked jobs included.

    Idempotent: a job that is already in the live volume is not copied
    again, and a record that is already there is not overwritten.
    """
    summary: dict[str, Any] = {"jobs": [], "tasks": [], "subtasks": [],
                               "threads": 0, "companies": []}
    try:
        from app.db import Company, make_session
    except Exception as exc:  # noqa: BLE001
        log.warning("adoption: could not import the company model: %s", exc)
        return summary
    try:
        with make_session() as s:
            old_ids = [r.id for r in s.query(Company).all()
                       if str(r.status or "") == "superseded"]
    except Exception as exc:  # noqa: BLE001
        log.warning("adoption: could not read the companies: %s", exc)
        return summary

    for old_id in old_ids:
        live_id = live_company_id(old_id)
        if not live_id or live_id == old_id:
            continue
        old_volume = _volume_of(old_id)
        live_volume = _volume_of(live_id)
        if not old_volume or not live_volume:
            continue
        if not old_volume.is_dir():
            continue
        carried = carry_over_jobs(old_volume, live_volume)
        moved = repoint_threads(old_id, live_id)
        if carried["jobs"] or carried["tasks"] or moved:
            summary["companies"].append(old_id)
            summary["jobs"].extend(carried["jobs"])
            summary["tasks"].extend(carried["tasks"])
            summary["subtasks"].extend(carried["subtasks"])
            summary["threads"] += moved
            log.warning(
                "adoption: the company %s was replaced by %s -- %d job(s), "
                "%d task(s) and %d thread(s) carried over",
                old_id, live_id, len(carried["jobs"]), len(carried["tasks"]),
                moved)
    return summary
