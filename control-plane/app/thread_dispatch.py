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

from app import budget_gate, metrics, notify
from app.bot_models import Bot, Thread, get_bot_session, make_bot_session
from app.db import Company, CreditAccount, make_session
from app.log_tail import read_log_generations, read_tail_lines

log = logging.getLogger("agent-corp.thread-dispatch")


def _read_tail_lines(path: str | os.PathLike[str], max_lines: int = 500,
                     max_bytes: int = 2_000_000) -> list[str]:
    """Return the last ``max_lines`` lines of a (possibly huge) text file
    without reading the whole thing.

    v2.2.4: the legacy bus appends every message to ``messages.jsonl``
    forever. On the long-running company that file reached 1.59 GB, and
    ``poll_thread``'s ``f.readlines()`` took ~19 s per call — then
    started timing out entirely. Because the v2 dashboard polls /live
    for several threads at once, those hung requests used up the
    browser's 6-connection budget for the origin and every other API
    call queued behind them, so the dashboard rendered "Loading…"
    forever.

    Only the tail is ever needed (the last message and the most recent
    task_event), so seek to the end and read the last ``max_bytes``.

    v2.2.62: the implementation lives in ``app.log_tail`` -- this was
    the third copy of it and the copies had already drifted.
    """
    return read_tail_lines(path, max_lines=max_lines, max_bytes=max_bytes)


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
    s.flush()
    # v2.2.132: the spend gate needs a measured balance for this
    # company as well. A company without a credit account has no
    # balance, and the gate would have nothing to enforce on it.
    s.add(CreditAccount(
        company_id=company_id,
        starting_balance=1_000_000.0,
        current_balance=1_000_000.0,
        total_spent=0.0,
    ))
    s.commit()
    s.refresh(new_row)
    log.info("auto-bootstrapped legacy company %s (%s) at %s",
             company_id, new_row.name, new_row.base_url)
    return new_row


def _is_port_alive(port: int | None) -> bool:
    """1.5s TCP probe. Returns True if a connection succeeds."""
    if not port:
        return False
    import socket
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.settimeout(1.5)
        try:
            s.connect(("127.0.0.1", int(port)))
            return True
        finally:
            s.close()
    except Exception:
        return False


def _all_over_the_floor(s: Any, companies: list[Company]) -> bool:
    """True when EVERY company this deployment knows about is over its
    spend floor.

    It exists so a dead deployment cannot walk around the gate: the
    dispatch path bootstraps a fresh company when no runtime is alive,
    and a fresh company comes with a full balance. If that were allowed
    while every company is out of credits, "press retry" would be a
    gate bypass.
    """
    if not companies:
        return False
    for c in companies:
        decision = budget_gate.evaluate(c.id, session=s)
        if not decision["blocked"]:
            return False
    return True


def _stripped_pick_legacy_company(s: Any, sector: str | None) -> Company | None:
    """Find a healthy legacy company for a thread dispatch. Prefers
    running status AND a responsive port, falls back to a sector match.

    The DB status column is stale-able (the subprocess died but the row
    still says 'running'). We probe the port to make sure we'll actually
    be able to POST /api/jobs — otherwise the user gets a 502 Bad
    Gateway and we end up auto-bootstrapping more dead companies.

    v2.2.132: a company that is over its SPEND FLOOR is not a
    candidate. New work does not go to a company that cannot pay for
    it, and when every live company is over its floor the dispatch is
    REFUSED (402) with the reason -- not quietly served by a fresh
    company with a full balance.
    """
    # Pass 1: only consider companies whose subprocess is actually alive.
    candidates: list[Company] = []
    blocked: list[tuple[Company, dict]] = []
    every = s.query(Company).all()
    for c in every:
        if c.status not in ("running", "starting"):
            continue
        if not _is_port_alive(c.container_port):
            log.warning(
                "dispatch: company %s (%s) status=%s but port %s refuses — skipping",
                c.id, c.name, c.status, c.container_port,
            )
            continue
        decision = budget_gate.evaluate(c.id, session=s)
        if decision["blocked"]:
            blocked.append((c, decision))
            log.warning(
                "dispatch: company %s (%s) is over its spend floor — "
                "not dispatching to it: %s",
                c.id, c.name, decision["reason"],
            )
            continue
        candidates.append(c)
    if candidates:
        preferred_names = SECTOR_LEGACY.get((sector or "generalist").lower(), [])
        for name in preferred_names:
            for c in candidates:
                if c.name.lower().startswith(name.lower()[:20]):
                    return c
        return candidates[0]
    if blocked:
        # Every LIVE company is over its floor. Stop the work they are
        # already doing, and refuse the new work with the reason.
        for c, decision in blocked:
            try:
                budget_gate.stop_in_flight(c.id, decision["reason"])
            except Exception as e:  # noqa: BLE001
                log.warning("dispatch: could not stop the in-flight jobs of "
                            "%s: %s", c.id, e)
        reasons = "; ".join(d["reason"] for _, d in blocked)
        raise HTTPException(402, f"the spend gate is closed: {reasons}")
    # Pass 2: no live subprocess anywhere — bootstrap a default and wait.
    #
    # v2.2.132: but NOT when every company the operator still has alive
    # is over its floor -- see _all_over_the_floor. A company that was
    # stopped on purpose is not one of them: it is not coming back, and
    # it is not the gate's business.
    alive = [c for c in every if c.status in ("running", "starting")]
    if _all_over_the_floor(s, alive):
        reasons = []
        for c in alive:
            reasons.append(budget_gate.evaluate(c.id, session=s)["reason"])
        raise HTTPException(
            402,
            "the spend gate is closed for every company: " + "; ".join(reasons),
        )
    legacy = _bootstrap_default_legacy_company(s)
    if legacy is None:
        return None
    import time as _t
    deadline = _t.time() + 4.0
    while _t.time() < deadline:
        if _is_port_alive(legacy.container_port):
            log.info(
                "dispatch: bootstrapped company %s is now listening on port %s",
                legacy.id, legacy.container_port,
            )
            return legacy
        _t.sleep(0.25)
    log.warning(
        "dispatch: bootstrapped company %s port %s never came up in 4s",
        legacy.id, legacy.container_port,
    )
    return None


def _the_company_the_customer_named(s: Any, named_company_id: str,
                                    sector: str | None) -> Company | None:
    """The company the customer named, or the one the product picks.

    v2.2.371. A thread that names a company MEANS it. The name is
    honoured, or the dispatch is REFUSED with the reason.

    The rule this exists for: doing the work in a DIFFERENT company
    than the one that was asked for is the one thing a selector must
    never do. The work would land in the wrong volume, under the wrong
    company's keys, and the customer would be told nothing. So a named
    company that cannot take the work is REFUSED, with the reason, and
    the customer picks another one.

    The gates are the ones the automatic pick already uses: the company
    must be alive, its port must answer, and it must be over its spend
    floor.
    """
    if not named_company_id:
        return _stripped_pick_legacy_company(s, sector)
    company = s.query(Company).filter(Company.id == named_company_id).first()
    if company is None:
        raise HTTPException(
            409, "the company you selected is not on file")
    if company.status not in ("running", "starting"):
        raise HTTPException(
            409, f"the company you selected ({company.name}) is not running")
    if not _is_port_alive(company.container_port):
        raise HTTPException(
            409, f"the company you selected ({company.name}) is not answering")
    decision = budget_gate.evaluate(company.id, session=s)
    if decision["blocked"]:
        raise HTTPException(
            402,
            f"the company you selected ({company.name}) cannot take this "
            f"work: {decision['reason']}")
    return company


def dispatch_thread_via_bot(thread_id: str) -> dict:
    """Forward a v2 thread to the chosen legacy company's runtime."""
    with make_bot_session() as s:
        t = s.query(Thread).filter_by(id=thread_id).first()
        if not t:
            raise HTTPException(404, "thread not found")
        # v2.2.132: a FINISHED job is not dispatched again. This is what
        # makes CANCEL stick: without it, a cancelled thread could be
        # dispatched a second time and the job would keep running.
        if t.state in budget_gate.TERMINAL_THREAD_STATES:
            raise HTTPException(
                409,
                f"thread {thread_id} is {t.state}; a finished job is not "
                "dispatched again",
            )
        # Pick the chief_of_staff Bot, or the first assigned Bot.
        assigned = [str(a or "") for a in (t.assigned_bots or [])]
        # v2.2.371. THE COMPANY THE CUSTOMER NAMED.
        #
        # A thread can name the company that must do the work with the
        # marker "legacy:<company_id>". This module already WROTE that
        # marker (the thread records the company that ran the job), and
        # the dashboard, the spend gate and the pollers all READ it --
        # but the dispatcher never did. So the company was chosen by a
        # name-prefix rule over the sector, and the customer's choice
        # was a decoration on the thread.
        named_company_id = ""
        for entry in assigned:
            if entry.startswith("legacy:"):
                named_company_id = entry[len("legacy:"):].strip()
                break
        # The BOT is a different thing from the COMPANY, so the marker
        # is not a bot: the sector comes from the first real bot.
        bot_entries = [e for e in assigned if not e.startswith("legacy:")]
        if bot_entries:
            bot = s.query(Bot).filter_by(id=bot_entries[0]).first()
        else:
            bot = s.query(Bot).filter_by(kind="chief_of_staff", enabled=True).first()
        bot_sector = bot.sector if bot else "generalist"

    with make_session() as s:
        legacy = _the_company_the_customer_named(s, named_company_id, bot_sector)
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
        job_spec: dict[str, Any] = {"text": spec}
        # v2.2.5: carry the required deliverable file name into the job
        # spec. The kernel propagates it to the COO so the worker writes
        # that exact file. Previously the field existed on the spec but
        # was read by nothing, so every job shipped "deliverable.md".
        deliverable_filename = (
            getattr(t, "deliverable_filename", "") or ""
        ).strip()
        if deliverable_filename:
            job_spec["deliverable_filename"] = deliverable_filename
        # v2.2.55: carry the deliverable CONTRACT into the job spec, so
        # the kernel knows the deliverable is a SET of files (a landing
        # page, a web app, a game) and not one document, and can enforce
        # which files must be there and whether the thing loads.
        deliverable_spec = getattr(t, "deliverable_spec", None) or {}
        if isinstance(deliverable_spec, str):
            try:
                deliverable_spec = json.loads(deliverable_spec)
            except Exception:
                deliverable_spec = {}
        if isinstance(deliverable_spec, dict) and deliverable_spec:
            job_spec["deliverable_spec"] = deliverable_spec
        # v2.2.276: carry the QUALITY BAR into the job spec, so the bar
        # the customer set travels with the work instead of living only
        # in the dashboard. The kernel puts it in the brief the CEO and
        # the reviewer read, and the job's README states it.
        quality_bar = getattr(t, "quality_bar", None)
        if quality_bar is not None:
            try:
                job_spec["quality_bar"] = float(quality_bar)
            except (TypeError, ValueError):
                pass
        body["spec"] = job_spec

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
        # ONE marker, always: this thread's company. A thread that
        # already named a company keeps THAT name -- the name is now
        # the instruction, not only the record.
        bots = [str(b or "") for b in (t.assigned_bots or [])
                if not str(b or "").startswith("legacy:")]
        t.assigned_bots = bots + [f"legacy:{legacy.id}"]
        # v2.1: persist legacy_job_id on the row so poll_thread
        # can look up the exact task instead of guessing via title.
        # _apply_lightweight_migrations adds the column on first boot.
        try:
            t.legacy_job_id = legacy_job_id  # type: ignore[attr-defined]
        except (AttributeError, Exception):
            pass
        s.commit()

    # v2.2.132: the dispatch HAPPENED -- the runtime took the job. This
    # is the one place that counts it, so the counter cannot drift from
    # the jobs that really ran.
    metrics.incr("agent_corp_jobs_dispatched_total", company_id=legacy.id)

    return {
        "thread_id": thread_id,
        "legacy_company_id": legacy.id,
        "legacy_company_name": legacy.name,
        "legacy_job_id": legacy_job_id,
        "dispatched_at": datetime.now().timestamp(),
    }


def _resolve_legacy_file(legacy_id: str, name: str) -> str:
    """Resolve the on-disk path of a legacy company's file. The
    control-plane container has the data volume bind-mounted at
    /data; depending on which AGENT_CORP_DATA the legacy subprocess
    was started with, files may live at:

        /data/{legacy_id}/{name}
        /data/companies/{legacy_id}/{name}
        /data/companies/companies/{legacy_id}/{name}

    We pick the first one that actually exists. This replaces the
    prior hard-coded `/data/companies/{id}/...` path which was
    silently returning FileNotFoundError for nested layouts.
    """
    import os
    base = os.environ.get("AGENT_CORP_DATA", "/data")
    candidates = [
        f"{base}/{legacy_id}/{name}",
        f"{base}/companies/{legacy_id}/{name}",
        f"{base}/companies/companies/{legacy_id}/{name}",
    ]
    for p in candidates:
        if os.path.exists(p):
            return p
    # Default to the most-likely path so the caller's FileNotFoundError
    # message points at a real location.
    return candidates[-1]


def _guess_content_type(path: str) -> str:
    """Map file extension to a Content-Type. The frontend uses this to
    decide whether to render an <img> preview vs a <pre> text block, and
    the browser uses it (via Content-Disposition: attachment) to pick a
    reasonable filename hint.
    """
    import os
    ext = os.path.splitext(path)[1].lower()
    if ext in {".png"}:
        return "image/png"
    if ext in {".jpg", ".jpeg"}:
        return "image/jpeg"
    if ext in {".gif"}:
        return "image/gif"
    if ext in {".webp"}:
        return "image/webp"
    if ext in {".svg"}:
        return "image/svg+xml"
    if ext in {".pdf"}:
        return "application/pdf"
    if ext in {".md", ".markdown"}:
        return "text/markdown"
    if ext in {".txt"}:
        return "text/plain"
    if ext in {".json"}:
        return "application/json"
    if ext in {".csv"}:
        return "text/csv"
    if ext in {".html", ".htm"}:
        return "text/html"
    if ext in {".py", ".js", ".ts", ".tsx", ".jsx"}:
        return "text/plain"
    return "application/octet-stream"


def _package_summary(files: list[dict[str, Any]]) -> tuple[dict | None, dict]:
    """The archive and the manifest, from a listing of deliverable files.

    v2.2.55. The customer gets the deliverable two ways: every file
    listed and individually downloadable, and ONE archive to download
    instead. The individual files are the contract, so they are never
    withheld -- a corrupt archive costs a click, not the work.

    One reader, so the two endpoints that show a deliverable cannot
    disagree about which file is the package.
    """
    package = None
    manifest: dict[str, Any] = {}
    for entry in files or []:
        name = str(entry.get("name") or "")
        if name.endswith(".manifest.json"):
            try:
                manifest = json.loads(str(entry.get("content") or "{}"))
            except Exception:
                manifest = {}
            continue
        if name.endswith((".zip", ".tar", ".tar.gz", ".tgz")):
            if package is None or int(entry.get("bytes") or 0) > int(
                    package.get("bytes") or 0):
                package = {
                    "name": name,
                    "path": entry.get("path"),
                    "bytes": entry.get("bytes"),
                }
    return package, manifest


def _collect_workspace_deliverables(jobs_dir: str,
                                     declared: Any = ()) -> list[dict[str, Any]]:
    """List files inside a legacy task's jobs/<task_id> directory,
    newest first, with content inlined as a UTF-8 string. Used by the
    dashboard to surface actual deliverables even when the legacy
    orchestrator hasn't formally transitioned the task to DELIVERED.

    v2.2.272. THE FILE LIST IS THE DELIVERABLE.

    Live proof -- the LumiGreet job (8d350c8a), 2026-10-29. The list
    held 8,507 files, and 8,331 of them came from ``node_modules`` --
    the customer's file list was the dependency tree. And the three
    files the contract named with a HIDDEN name (".env.example",
    ".github/workflows/ci.yml", ".github/workflows/deploy.yml") were not
    in it at all, because the collector left out every hidden path.

    So the collector follows the KERNEL's rules: the kernel's own names
    are not the deliverable (``agentkernel.package.EXCLUDED_NAMES``), and
    a file the CONTRACT names is the deliverable whatever its name
    looks like.

    v2.2.55: this RECURSES now. It used to walk one level, on the
    assumption that a worker writes one file at the top of the job
    folder -- true for a document, false for everything else. A landing
    page is index.html + styles.css + app.js, and an app has a folder
    tree, so a one-level walk showed the customer ONE file of a
    seventeen-file deliverable.
    """
    import os
    out: list[dict[str, Any]] = []
    if not os.path.isdir(jobs_dir):
        return out
    # v2.2.272. The kernel's rule, read from the kernel.
    try:
        from agentkernel.package import EXCLUDED_NAMES
        excluded = {str(e) for e in EXCLUDED_NAMES}
    except Exception:  # noqa: BLE001
        excluded = {"MANIFEST.txt", "manifest.json", ".revisions", ".tmp",
                    "conversation.jsonl", "node_modules"}
    declared_paths = {str(d).replace("\\", "/").strip("/")
                      for d in (declared or ()) if str(d or "").strip()}
    declared_dirs = {p.split("/")[0] for p in declared_paths
                     if "/" in p}
    # Recurse, newest first so the dashboard can show the latest
    # deliverable at the top.
    entries: list[tuple[str, float]] = []
    try:
        for root, dirs, names in os.walk(jobs_dir):
            # The kernel's own sidecars are not deliverables.
            #
            # v2.2.61: this line used to say `dirs[:] = ...` while the
            # loop variable was `_dirs`. That raised NameError on the
            # FIRST directory, the `except Exception` below swallowed it,
            # and the collector returned an EMPTY LIST -- so every job in
            # the product showed "no deliverables" while its files sat
            # on disk. A working feature (the customer's file list)
            # was broken by a change that was supposed to widen it.
            #
            # So: the walk must not be able to fail quietly. A collector
            # that returns "nothing" on an error is indistinguishable
            # from "not delivered yet", and that is exactly the
            # difference between a bug and a mystery.
            # v2.2.272. The kernel's own names are not the deliverable
            # ("node_modules" is the dependency tree), and a hidden
            # DIRECTORY is kept when a declared file lives under it
            # (".github/workflows/ci.yml").
            dirs[:] = [d for d in dirs
                       if d not in excluded
                       and (not d.startswith(".") or d in declared_dirs)]
            for n in names:
                full = os.path.join(root, n)
                rel = os.path.relpath(full, jobs_dir).replace(os.sep, "/")
                # A DECLARED file is the deliverable whatever its name
                # looks like (".env.example").
                if n.startswith(".") and rel not in declared_paths:
                    continue
                if rel in excluded or rel.split("/")[0] in excluded:
                    continue
                try:
                    entries.append((full, os.path.getmtime(full)))
                except OSError:
                    continue
        entries.sort(key=lambda kv: kv[1], reverse=True)
    except Exception:
        log.exception("could not list the deliverables in %s", jobs_dir)
        raise
    for full_path, mtime in entries:
        if not os.path.isfile(full_path):
            continue
        size = os.path.getsize(full_path)
        name = os.path.basename(full_path)
        # Read text safely; fall back to a placeholder for binary files.
        content = ""
        if size <= 256 * 1024:  # 256 KiB cap per file, plenty for prose
            try:
                with open(full_path, "r", encoding="utf-8") as f:
                    content = f.read()
            except Exception:
                try:
                    with open(full_path, "rb") as f:
                        content = f"<binary: {size} bytes>"
                except Exception:
                    content = ""
        else:
            content = f"<file too large to inline: {size} bytes>"
        out.append({
            "name": name,
            "path": full_path,
            "bytes": size,
            "modified_at": mtime,
            "content": content,
            "content_type": _guess_content_type(full_path),
        })
    return out


def poll_thread(thread_id: str) -> dict:
    """Look up the live legacy job bound to this thread and return
    its current state.

    v2.1: now reads BOTH messages.jsonl and tasks.json so the
    dashboard reflects the actual legacy task state (e.g. failed)
    instead of staying stuck on the latest in-flight task_event.
    Without this fix, a legacy task that ends in `state=failed`
    (because the CEO gave up after the COO crashed) was invisible
    on the v2 dashboard — the user saw "WORKING ON IT" forever
    even though the runtime had already escalated.
    """
    # Find the legacy job by walking assigned_bots → `legacy:company_id`.
    with make_bot_session() as s:
        t = s.query(Thread).filter_by(id=thread_id).first()
        if not t:
            raise HTTPException(404, "thread not found")
        # v2.2.132: a CANCELLED job is TERMINAL. The runtime's retired
        # task reads back as `retired`, and the state map below turns
        # `retired` into "done" -- so without this a cancelled job would
        # look like it shipped. That is limbo with a happy face.
        cancelled = (t.state == "cancelled")
        title = t.title or ""
        legacy_job_id = (getattr(t, "legacy_job_id", "") or "").strip()
        legacy_id = None
        for b in (t.assigned_bots or []):
            if isinstance(b, str) and b.startswith("legacy:"):
                legacy_id = b[len("legacy:"):]
                break

    if not legacy_id:
        return {"thread_id": thread_id, "state": t.state, "live": False,
                "note": "no legacy job dispatched yet"}

    with make_session() as s:
        legacy = s.query(Company).filter(Company.id == legacy_id).first()
        if not legacy:
            return {"thread_id": thread_id, "state": "lost", "live": False}

    tasks_path = _resolve_legacy_file(legacy_id, "tasks.json")
    msg_path = _resolve_legacy_file(legacy_id, "messages.jsonl")

    # --- 1) Read tasks.json for actual terminal state. ---
    legacy_task_state = None
    legacy_task_id = None
    legacy_task_note = None
    # v2.1.3: also pick up the Jobs/<task_id>/ directory so we can
    # surface the actual deliverable file content alongside the
    # state. The legacy state machine often lags behind disk writes
    # (Sales Yellow verdict block + slow CEO update_task(delivered)
    # means tasks.json can stay at sales_review for minutes after the
    # Copywriter has already written the final answer).
    deliverable_files: list[dict[str, Any]] = []
    jobs_dir = None
    candidate_ids = [legacy_task_id or "", getattr(t, "legacy_job_id", "") or ""]
    candidate_ids = [c for c in candidate_ids if c]
    if not candidate_ids:
        candidate_ids = [""]
    import os as _os
    base_data = _os.environ.get("AGENT_CORP_DATA", "/data")
    for jid in candidate_ids:
        for prefix in (
            f"{base_data}/companies",
            f"{base_data}/companies/companies",
        ):
            p = f"{prefix}/{legacy_id}/workspace/jobs/{jid}"
            if _os.path.isdir(p):
                jobs_dir = p
                break
        if jobs_dir:
            break
    if jobs_dir:
        deliverable_files = _collect_workspace_deliverables(jobs_dir)
    try:
        with open(tasks_path) as f:
            tk = json.load(f)
        # v2.1: prefer the exact legacy_job_id recorded at dispatch
        # time. Fall back to title/brief matching for threads whose
        # legacy_job_id is empty (e.g. a thread dispatched before
        # the column existed) — those are legacy installations.
        target_job_id = (getattr(t, "legacy_job_id", "") or "").strip()
        chosen = None
        for task in (tk.get("tasks") or []):
            if task.get("id") == target_job_id:
                chosen = task
                break
        if chosen is None:
            candidates = []
            brief = (getattr(t, "brief", "") or "").strip()
            title = (t.title or "").strip()
            for task in (tk.get("tasks") or []):
                if task.get("created_by") != "v2-bridge":
                    continue
                spec = task.get("spec") or {}
                spec_text = (spec.get("text") or "").strip() if isinstance(spec, dict) else str(spec)
                if brief and brief[:60] in spec_text:
                    candidates.append(task)
                elif title and title in spec_text:
                    candidates.append(task)
            if candidates:
                chosen = candidates[-1]
        if chosen is not None:
            legacy_task_state = chosen.get("state")
            legacy_task_id = chosen.get("id")
            notes = chosen.get("notes") or []
            if notes:
                last = notes[-1]
                legacy_task_note = last.get("text") if isinstance(last, dict) else str(last)
    except FileNotFoundError:
        pass

    # --- 2) Read messages.jsonl for last-message context. ---
    # v2.2.4: read the TAIL only. The legacy bus appends every message
    # to messages.jsonl forever; on the long-running company it reached
    # 1.59 GB. `f.readlines()` on that file took ~19 s per call and
    # then started timing out entirely. The v2 dashboard polls /live
    # for up to 6 threads at once, so 6 hung requests consumed the
    # browser's 6-connection budget for the whole origin and every
    # other API call (bots, threads, users/me) queued behind them —
    # the dashboard showed "Loading…" forever with no data.
    #
    # We only ever need the tail: the last message, and the most recent
    # task_event. Seek to the end and read the last ~2 MB.
    last_msg = None
    messages_count = 0
    lines: list[str] = []
    try:
        # v2.2.62: the retained generation is read too. Right after a
        # rotation the live file can be EMPTY, and this code derives
        # the user-facing state from the last message -- so a rotation
        # boundary could make a running job look like it never started.
        lines = read_log_generations(msg_path, max_lines=500,
                                     max_bytes=2_000_000)
        messages_count = len(lines)
        if lines:
            try:
                last_msg = json.loads(lines[-1])
            except Exception:
                last_msg = None
    except FileNotFoundError:
        pass

    # --- 3) Determine the user-facing state. ---
    # Priority: legacy task terminal state (failed/delivered/declined)
    # > most recent in-flight task_event > thread.state default.
    state = t.state
    derived_from = "thread.state"
    v2_map = {
        "failed": "failed",
        "delivered": "done",
        "declined": "failed",
        "retired": "done",
        # v2.1.5: a task PARKED for a human is a state the operator has
        # to act on. Without this the state fell through to the
        # "in-flight" branch and the dashboard showed "Working on it"
        # for a job that was actually waiting for the operator -- and
        # the release button never appeared.
        "awaiting_user_approval": "awaiting_user",
        # v2.2.145: a job PARKED on the provider's plan limit is not
        # waiting for the customer -- it is waiting for the provider's
        # window to reset, and the kernel resumes it by itself. It gets
        # its own state so the dashboard does not tell the customer it
        # has a question they can answer.
        "parked": "parked",
    }
    if cancelled:
        # Terminal. Nothing below may move it.
        derived_from = "cancelled"
    elif legacy_task_state in v2_map:
        state = v2_map[legacy_task_state]
        derived_from = "legacy_task_state"
    else:
        # v2.2.281. THE JOB'S OWN STATE IS THE TRUTH ABOUT THE PHASE.
        #
        # The event tail says where the job WAS; the job's own state says
        # where it IS. They drift apart, because a phase change does not
        # always publish an event -- a hand-over to the reviewer changes
        # the phase in code, not through the model's update_task call --
        # and then the tail keeps the OLDER news and the row follows it.
        #
        # Live proof -- the Drip Dash job (49fcbc7e, thread
        # a35bf3f0cf6b), 2026-11-11. The QC rejected a piece, so the job
        # moved to "failed" and published a task_event with to="failed".
        # The COO re-planned the piece and the job moved on to
        # "qc_review" -- with no event. The thread row therefore said
        # "working:failed" for a job that was working, and the customer
        # asked the only question a customer asks: "the job says failed
        # -- why doesn't it work?".
        #
        # The row is also never corrected afterwards: the state was
        # written when the piece failed, and nothing moved it when the
        # piece passed.
        #
        # So the phase comes from the JOB. The event tail is the
        # fallback for a job whose own state cannot be read.
        #
        # The in-flight state is the plain "working" (v2.2.265): the
        # dashboard says "Working on it" for every phase, and the phase
        # itself is reported next to it as ``legacy_task_state``. One
        # name for one thing -- and the state can no longer carry a
        # stale "failed" from a failure the job has moved on from.
        _phase = (legacy_task_state or "").strip()
        if _phase:
            state = "working"
            derived_from = "legacy_task_state"
        elif lines:
            # The job's own state cannot be read: the event tail is all
            # there is, and it still says the job is in flight.
            for line in reversed(lines):
                try:
                    m = json.loads(line)
                except Exception:
                    continue
                if m.get("kind") == "task_event":
                    body = m.get("body", {})
                    if isinstance(body, dict):
                        recent_to = body.get("to")
                        if recent_to:
                            state = "working"
                            derived_from = "task_event"
                            break
        # v2.2.265. A JOB THAT IS NOT WAITING FOR THE PROVIDER IS NOT
        # "PARKED".
        #
        # "parked" means one thing: the job is waiting for the provider's
        # plan window to reset, and the kernel resumes it by itself (the
        # v2.2.145 rule, and the v2.2.252 rule that the provider's wait
        # is not the job's time).
        #
        # The thread's state COLUMN is where that parked state was
        # written, and it stayed there. The job carried on -- the kernel
        # ran it, the workers wrote the files, the QC ruled on them --
        # and the dashboard kept saying "parked" because there was no
        # task_event to derive a fresher state from.
        #
        # Live proof -- the LumiGreet job (8d350c8a), 2026-10-29: the
        # thread read "parked" while the job had 21 pieces RUNNING, 30 of
        # 30 contract files on disk, and the QC working through them.
        #
        # So: when the legacy job is NOT parked, the thread is not
        # parked either. The job's own state is the truth.
        if state == "parked" and (legacy_task_state or "").strip() != "parked":
            state = "working"
            derived_from = "legacy_task_state"

    # v2.1: keep the v2 Thread row in sync. The dashboard reads
    # `state` from the row, so we need to write the actual state
    # back rather than relying on the transient /live response.
    #
    # v2.2.132: a CANCELLED job is terminal, so its row is not
    # rewritten from a retired runtime task. And a state CHANGE is an
    # EVENT: it is counted, and the customer is told.
    if not cancelled and t.state != state:
        try:
            with make_bot_session() as bs:
                row = bs.query(Thread).filter_by(id=thread_id).first()
                if row is not None:
                    row.state = state
                    bs.commit()
                    t.state = state  # refresh in-memory row
            _record_transition(
                thread_id=thread_id,
                state=state,
                company_id=legacy_id or "",
                job_id=(legacy_task_id or legacy_job_id or ""),
                note=legacy_task_note,
                title=title,
                deliverable_files=deliverable_files,
            )
        except Exception as e:  # noqa: BLE001
            log.warning("poll_thread: failed to update thread.state: %s", e)

    return {
        "thread_id": thread_id,
        "legacy_company_id": legacy_id,
        # v2.2.371. The NAME of the company doing the work. The id was
        # here, and an id is not a thing a person reads: the job record
        # has to say WHICH company is doing the job.
        "legacy_company_name": (legacy.name if legacy else ""),
        "legacy_task_id": legacy_task_id,
        "legacy_task_state": legacy_task_state,
        "live": True,
        "state": state,
        "derived_from": derived_from,
        "failure_reason": legacy_task_note,
        "last_message": last_msg,
        "messages_count": messages_count,
        # v2.1.3: also surface any deliverable files that the workers
        # wrote to the workspace, even if the legacy orchestrator
        # hasn't formally transitioned the task to DELIVERED. The
        # dashboard renders these in the thread detail so the user
        # sees real output instead of an endless "Working on it".
        "deliverables": deliverable_files,
    "package": _package_summary(deliverable_files)[0],
    "manifest": _package_summary(deliverable_files)[1],
    }


# --------------------------------------------------------------------------
# v2.2.132: counting what happened, and telling the customer
# --------------------------------------------------------------------------

def _record_transition(thread_id: str, state: str, company_id: str,
                       job_id: str, note: str | None, title: str,
                       deliverable_files: list[dict[str, Any]]) -> None:
    """A job changed state: count it, and tell the customer.

    This is the ONE place a job is counted as delivered or failed, and
    the ONE place a ship/fail notification is raised. It runs on the
    TRANSITION, so a dashboard left open on a finished job counts it
    once and tells the customer once.

    Neither the counter nor the notification can take the poll down:
    both are written to be failure-proof, because a metric that is
    worth less than the job it measures is not worth having.
    """
    if state not in ("done", "failed"):
        return
    if state == "done":
        metrics.incr("agent_corp_jobs_delivered_total", company_id=company_id)
        event = "job.delivered"
    else:
        metrics.incr("agent_corp_jobs_failed_total", company_id=company_id)
        event = "job.failed"
        # A provider failure is not a structured event anywhere: the
        # runtime's own words are what we have, and they are read in
        # one place (metrics.classify_provider_error).
        provider = metrics.classify_provider_error(note)
        if provider:
            metrics.incr("agent_corp_provider_errors_total",
                         provider=provider, company_id=company_id)
    payload = {
        "thread_id": thread_id,
        "title": title,
        "state": state,
        "company_id": company_id,
        "job_id": job_id,
        "reason": note or "",
        "deliverables": [str(entry.get("name"))
                         for entry in (deliverable_files or [])
                         if isinstance(entry, dict) and entry.get("name")],
    }
    notify.enqueue(event, payload, company_id=company_id,
                   thread_id=thread_id, job_id=job_id)


# --------------------------------------------------------------------------
# v2.2.132: cancelling a job that is running
# --------------------------------------------------------------------------

def _retire_legacy_job(company_id: str, job_id: str) -> dict[str, Any]:
    """Retire a running job in the company runtime.

    Retiring is the runtime's own way of saying "this job is over": it
    moves the task to the terminal ``retired`` state, and it works on a
    task that is still running (the store retires with force). It is
    the one real way to stop work that has already started.
    """
    from app.db import Company, make_session

    with make_session() as s:
        legacy = s.query(Company).filter(Company.id == company_id).first()
    if not legacy:
        return {"attempted": False, "ok": False,
                "detail": f"company {company_id} is not on file"}
    base = (legacy.base_url or
            f"http://localhost:{legacy.container_port}").rstrip("/")
    url = f"{base}/api/jobs/{job_id}/retire"
    try:
        req = urllib.request.Request(url, data=b"", method="POST")
        with urllib.request.urlopen(req, timeout=10) as r:
            code = int(getattr(r, "status", 200) or 200)
            return {"attempted": True, "ok": 200 <= code < 300,
                    "detail": f"HTTP {code}", "url": url}
    except urllib.error.HTTPError as e:
        return {"attempted": True, "ok": False,
                "detail": f"HTTP {e.code}: {e.reason}", "url": url}
    except Exception as e:  # noqa: BLE001
        return {"attempted": True, "ok": False,
                "detail": f"{type(e).__name__}: {e}", "url": url}


def cancel_thread(thread_id: str, reason: str = "",
                  by: str = "operator") -> dict[str, Any]:
    """CANCEL a job that is running.

    The job moves to the terminal state ``cancelled`` and the company
    runtime retires the job it was running, so the work stops instead
    of finishing in the background. The thread's row is terminal, the
    poll cannot rewrite it (a retired runtime task reads back as
    ``retired``, which the state map turns into "done"), and a
    dispatch is refused for a finished job -- so a cancelled job cannot
    come back to life.

    A job that already shipped, failed or was abandoned is refused with
    409: cancelling a finished job is not a thing, and saying so is
    better than pretending it happened.
    """
    from app.bot_models import Thread, make_bot_session

    with make_bot_session() as s:
        t = s.query(Thread).filter_by(id=thread_id).first()
        if not t:
            raise HTTPException(404, "thread not found")
        state = t.state
        title = t.title or ""
        legacy_id = None
        for b in (t.assigned_bots or []):
            if isinstance(b, str) and b.startswith("legacy:"):
                legacy_id = b[len("legacy:"):]
                break
        job_id = (getattr(t, "legacy_job_id", "") or "").strip()

    note = (reason or "").strip() or f"cancelled by {by}"

    if state == "cancelled":
        # Cancelling twice is not an error -- it is the same answer.
        return {"thread_id": thread_id, "state": "cancelled", "title": title,
                "reason": note, "by": by, "already_cancelled": True,
                "legacy_company_id": legacy_id, "legacy_job_id": job_id,
                "runtime_stop": {"attempted": False, "ok": False,
                                 "detail": "the job was already cancelled"}}
    if state in budget_gate.TERMINAL_THREAD_STATES:
        raise HTTPException(
            409,
            f"thread {thread_id} already finished ({state}); there is "
            "nothing to cancel",
        )

    # Stop the runtime's job FIRST. The state must not say "cancelled"
    # while the work is still running.
    if legacy_id and job_id:
        stop = _retire_legacy_job(legacy_id, job_id)
    else:
        stop = {"attempted": False, "ok": False,
                "detail": "this job was never dispatched to a runtime"}

    with make_bot_session() as s:
        row = s.query(Thread).filter_by(id=thread_id).first()
        if row is not None:
            row.state = "cancelled"
            row.brief_failure_reason = note
            row.updated_at = datetime.now().timestamp()
            s.commit()

    metrics.incr("agent_corp_jobs_cancelled_total", company_id=legacy_id or "")

    return {
        "thread_id": thread_id,
        "state": "cancelled",
        "title": title,
        "reason": note,
        "by": by,
        "legacy_company_id": legacy_id,
        "legacy_job_id": job_id,
        "runtime_stop": stop,
    }
