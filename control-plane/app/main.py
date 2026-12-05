"""Control plane HTTP API.

Endpoints:
- GET  /api/health                       — liveness
- GET  /api/metrics                      — Prometheus metrics (v2.2.132)
- GET  /api/catalog                      — full model catalog
- GET  /api/catalog/{capability}         — catalog filtered
- GET  /api/companies                    — list all companies
- POST /api/companies                    — create a company (full onboarding)
- GET  /api/companies/{id}               — company detail
- DELETE /api/companies/{id}             — delete a company
- POST /api/companies/{id}/jobs          — submit a job
- POST /api/companies/{id}/jobs/{job_id}/retire — retire a job
- GET  /api/companies/{id}/log           — replay message log
- GET  /api/companies/{id}/meter         — credit burn snapshot + spend gate
- POST /api/v2/threads/{id}/cancel        — cancel a running job (v2.2.132)
- GET/PUT /api/v2/spend-gate[/{id}]       — the spend floor (v2.2.132)
- GET/PUT /api/v2/notify/config          — the webhook (v2.2.132)
- GET  /api/v2/notify/outbox             — what was dispatched (v2.2.132)
- WS   /api/companies/{id}/stream        — live avatar + log stream
- GET  /api/companies/{id}/quickstart    — get the Quick Start config
- POST /api/companies/{id}/recharge      — add credits
- GET  /                              — serve dashboard SPA
- GET  /assets/*                        — dashboard static assets
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import shutil
import sys
import time
import uuid
from datetime import datetime
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

# Make sure agentkernel is importable
_AGENTKERNEL_PATH = Path(__file__).resolve().parents[2] / "agentkernel"
if str(_AGENTKERNEL_PATH) not in sys.path:
    sys.path.insert(0, str(_AGENTKERNEL_PATH))

from app import catalog as catalog_mod
from app import adoption
from app import docker_ops
from app import keys
from app.db import (
    Company, CompanyModel, CreditAccount, RetiredJob, User, ViabilityReport,
    get_engine, get_session, make_session, session_scope,
)

log = logging.getLogger("agent-corp.control")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")


# ---- schemas ----

class CompanyModelIn(BaseModel):
    provider: str
    model_id: str
    capability: str
    api_key: str | None = None   # plaintext; encrypted before storage


class CompanyCreate(BaseModel):
    name: str
    tagline: str = ""
    type: str = "marketing_agency"
    personas: list[dict[str, Any]] = Field(default_factory=lambda: [
        {"name": "Skeptical SMB owner", "description": "Watches every dollar."}
    ])
    guardrails: list[str] = Field(default_factory=lambda: [
        "no competitor logos", "no AI provider watermarks", "factual claims must be sourced"
    ])
    roster: list[str] = Field(default_factory=list)
    # v2.2.357. THE COMPANY'S STANDING POLICY. True means this company
    # never puts a job in "declined": it accepts every brief it is given.
    never_decline: bool = False
    input_files: dict[str, str] = Field(default_factory=dict)
    models: list[CompanyModelIn] = Field(default_factory=list)
    quickstart: bool = False


class JobSubmit(BaseModel):
    title: str
    spec: dict[str, Any]


class RechargeIn(BaseModel):
    amount: float


# ---- app lifecycle ----

_SUPERVISOR_INTERVAL_SECONDS = 30

# v2.2.132: the notification outbox is drained on its own clock. It is
# short because a customer should hear about a shipped job quickly, and
# it is a separate task because the shipping path only WRITES the
# outbox -- the HTTP call must never be in the request path.
_NOTIFY_INTERVAL_SECONDS = 2.0


async def _notify_loop() -> None:
    """v2.2.132: send what is in the notification outbox.

    The outbox is written by the shipping path; this is what sends it.
    It runs in the background, so a webhook endpoint that hangs,
    refuses the connection or times out cannot stop a job from
    shipping -- it can only make the outbox grow, and the outbox is
    durable.
    """
    from app import notify

    await asyncio.sleep(_NOTIFY_INTERVAL_SECONDS)
    while True:
        try:
            await asyncio.to_thread(notify.flush)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            log.warning("notify loop error: %s", e)
        await asyncio.sleep(_NOTIFY_INTERVAL_SECONDS)


async def _supervisor_loop() -> None:
    """v0.8.18: periodic subprocess health check.

    The boot-time respawn in ``lifespan`` already handled the
    cold-start case (control-plane container just came up). After
    that, every 30 seconds we walk the company table and respawn
    any subprocess that died mid-flight (e.g. the company app
    crashed). Without this, the dashboard would silently break
    minutes after the last ``up`` and the user would have to
    restart the stack to recover.

    The loop is cancelled on lifespan shutdown. It logs but never
    raises — a single broken company must not bring down the whole
    control plane.
    """
    await asyncio.sleep(_SUPERVISOR_INTERVAL_SECONDS)
    while True:
        try:
            summary = await asyncio.to_thread(
                docker_ops.respawn_all_dead, make_session
            )
            if summary["respawned"]:
                log.warning(
                    "supervisor: respawned %d dead subprocess(es): %s",
                    len(summary["respawned"]), summary["respawned"],
                )
            # v2.0: routine scheduler tick. Walks enabled Routines; if
            # any are due, spawns a Thread. Cheap when nothing is due.
            try:
                from app.routine_runner import tick_routine_scheduler
                triggered = await asyncio.to_thread(tick_routine_scheduler)
                if triggered:
                    log.info("supervisor: triggered %d due routine(s)", triggered)
            except Exception as e:
                log.warning("supervisor: routine tick failed: %s", e)
            # v2.2.132: the spend gate sweep. A company that is over its
            # floor stops getting NEW work, and the work it already has
            # running is stopped too -- a gate that only stops new work
            # leaves the runaway running.
            try:
                from app import budget_gate
                summary = await asyncio.to_thread(budget_gate.enforce_all)
                if summary.get("blocked"):
                    log.warning(
                        "spend gate: %d company/companies over the floor: %s",
                        len(summary["blocked"]),
                        ", ".join(str(b.get("company_id"))
                                  for b in summary["blocked"]),
                    )
            except Exception as e:
                log.warning("supervisor: spend gate tick failed: %s", e)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            log.warning("supervisor loop error: %s", e)
        await asyncio.sleep(_SUPERVISOR_INTERVAL_SECONDS)


# v2.2.205: THE CUSTOMER'S WORK, ON A TIMER.
#
# The customer: "you need a separate data volume on a container that
# cant just die without being saved somewhere and survives anything".
#
# The volume protects the data from the CONTAINER dying. This protects
# it from the VOLUME dying: a copy lands on the volume, and a copy
# lands on the host's disk when one is mounted in (AGENT_CORP_BACKUP_DIR).
_BACKUP_INTERVAL_SECONDS = float(
    os.environ.get("AGENT_CORP_BACKUP_INTERVAL_SECONDS", "900"))


async def _backup_loop():
    """Take a snapshot of the customer's work, on a timer.

    One at boot -- a deployment that has just come up has not had a
    copy yet -- and then every interval. The snapshot itself is in a
    thread: it copies a database and tars the workspaces, and the event
    loop is where the requests are served.
    """
    from app import backup as backup_mod
    while True:
        try:
            summary = await asyncio.to_thread(backup_mod.snapshot)
            if summary.get("error"):
                log.warning("backup: %s", summary["error"])
            else:
                log.info("backup: snapshot %s written to %d place(s) "
                         "(%d threads)", summary.get("name"),
                         len(summary.get("copies") or []),
                         summary.get("threads") or 0)
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            log.warning("backup tick failed: %s", e)
        try:
            await asyncio.sleep(_BACKUP_INTERVAL_SECONDS)
        except asyncio.CancelledError:
            raise


@asynccontextmanager
async def lifespan(app: FastAPI):
    get_engine()
    log.info("control plane started")
    # v2.2.132: create the control-plane tables (the spend gate, the
    # notification outbox, the metric counters) before the first
    # request needs them.
    try:
        from app import budget_gate
        from app import metrics as metrics_mod
        from app import notify

        budget_gate.ensure_ready()
        notify.ensure_ready()
        metrics_mod.ensure_ready()
    except Exception as e:  # noqa: BLE001
        log.warning("could not create the control-plane tables: %s", e)
    # The MODE of the API, said out loud at boot. A key is never
    # logged -- only whether one is configured -- because a product
    # that is quietly open is a product nobody turns the key on for.
    try:
        from app import auth as api_auth

        if api_auth.auth_required():
            log.info("api auth: ON (a key is configured; every /api call "
                     "must carry it)")
        else:
            log.warning(
                "api auth: OFF -- the API is open. Set AGENT_CORP_API_KEY in "
                "config/secrets.env (mounted read-only at "
                "/etc/agent-corp/secrets.env) and restart the control plane "
                "to require a key.")
    except Exception as e:  # noqa: BLE001
        log.warning("could not report the api auth mode: %s", e)
    # v0.8.18: bring every dead company subprocess back. This is the
    # fix for "every company dies on the next up" — the subprocesses
    # are children of the control-plane container and were reaped when
    # it exited; without this loop they would stay dead forever.
    #
    # v2.2.283. THE JOBS STRANDED BY AN EARLIER RECREATE ARE ADOPTED
    # FIRST. A job whose company was replaced used to sit in the old
    # volume for ever: the company was gone (boot recovery skips a
    # superseded company), so the job could not be resumed and its files
    # could not be seen. The adoption copies those jobs into the live
    # company and re-points the threads — and it has to happen BEFORE
    # the companies start, so the live company boots with the adopted
    # jobs and the kernel's own boot recovery resumes them (a parked job
    # included).
    try:
        adopted = await asyncio.to_thread(adoption.adopt_stranded_jobs)
        if adopted.get("jobs") or adopted.get("threads"):
            log.warning(
                "adoption: %d job(s) and %d thread(s) adopted into the "
                "live company/companies", len(adopted.get("jobs") or []),
                adopted.get("threads") or 0)
    except Exception as e:
        log.error("adoption failed (non-fatal): %s", e)
    try:
        boot_summary = await asyncio.to_thread(
            docker_ops.respawn_all_dead, make_session
        )
        log.info(
            "supervisor boot: respawned=%d already_running=%d skipped=%d",
            len(boot_summary["respawned"]),
            len(boot_summary["already_running"]),
            len(boot_summary["skipped"]),
        )
        if boot_summary["skipped"]:
            log.warning(
                "supervisor boot: skipped companies: %s", boot_summary["skipped"]
            )
    except Exception as e:
        # Never let the supervisor block startup — log and proceed.
        log.error("supervisor boot failed: %s", e)

    supervisor_task = asyncio.create_task(_supervisor_loop())
    # v2.2.205: the snapshot loop.
    backup_task = asyncio.create_task(_backup_loop())
    # v2.2.132: the notification outbox flusher.
    notify_task = asyncio.create_task(_notify_loop())
    # v2 plugins: hydrate the plugin manager from DB and start enabled ones.
    # We do this in a thread so the async loop isn't blocked.
    try:
        await asyncio.to_thread(_seed_and_boot_plugins)
    except Exception as e:
        log.warning("plugin seed/boot failed: %s", e)
    try:
        yield
    finally:
        # Stop the periodic check first so it can't race with shutdown.
        supervisor_task.cancel()
        try:
            await supervisor_task
        except asyncio.CancelledError:
            pass
        except Exception as e:
            log.warning("supervisor shutdown error: %s", e)
        # v2.2.205: and the snapshot loop.
        backup_task.cancel()
        try:
            await backup_task
        except asyncio.CancelledError:
            pass
        except Exception as e:
            log.warning("backup loop shutdown error: %s", e)
        # v2.2.132: and the notification flusher.
        notify_task.cancel()
        try:
            await notify_task
        except asyncio.CancelledError:
            pass
        except Exception as e:
            log.warning("notify loop shutdown error: %s", e)
        # Shut down all plugin subprocesses
        try:
            from app.plugin_manager import get_plugin_manager
            get_plugin_manager().shutdown_all()
        except Exception as e:
            log.warning("plugin shutdown failed: %s", e)
        # Final cleanup: remove all scoped sessions
        from app.db import _ScopedSession
        if _ScopedSession is not None:
            _ScopedSession.remove()


def _seed_and_boot_plugins():
    """Seed the built-in plugin library (collapse duplicates, add missing
    BUILTIN rows) and then rehydrate plugin_manager.configs from the DB and
    start any plugin marked enabled=True. Runs synchronously during
    FastAPI lifespan."""
    from app.bot_models import get_bot_session, Plugin
    from app.plugin_manager import get_plugin_manager
    from app.builtin_plugins import BUILTINS
    from app.v2_api import _seed_builtin_library_plugins

    try:
        seed_summary = _seed_builtin_library_plugins()
        log.info(
            "builtin plugin seed: added=%d deduped=%d already=%d total=%d",
            seed_summary["counts"]["added"],
            seed_summary["counts"]["deduped"],
            seed_summary["counts"]["already_present"],
            seed_summary["counts"]["builtins_total"],
        )
    except Exception as e:
        log.warning("builtin plugin seed skipped: %s", e)

    _boot_plugins()


def _boot_plugins():
    """Rehydrate plugin_manager.configs from the DB rows and start any
    plugin marked enabled=True. Runs synchronously during FastAPI lifespan."""
    from app.bot_models import get_bot_session, Plugin
    from app.plugin_manager import get_plugin_manager
    from app.builtin_plugins import BUILTINS

    pm = get_plugin_manager()
    # Pre-register every installed plugin's config so the manager knows what
    # to spawn. The actual subprocess start is best-effort; if it fails,
    # the dashboard will show "crashed" and the user can retry.
    started = 0
    failed = []
    with get_bot_session() as s:
        ps = s.query(Plugin).all()
        for p in ps:
            # Resolve env from encrypted blob
            env_clean = {}
            for k, blob in (p.env_enc or {}).items():
                try:
                    import base64, hashlib
                    salt = hashlib.blake2b(b"agent-corp-plugin-env-v1", digest_size=16).digest()
                    ct = base64.b64decode(blob)
                    pt = bytes(b ^ salt[i % len(salt)] for i, b in enumerate(ct))
                    env_clean[k] = pt.decode("utf-8")
                except Exception:
                    pass
            cfg = {
                "command": p.command or "",
                "args": list(p.args_json or []),
                "env": env_clean,
                "kind": p.kind,
                "name": p.name,
                "enabled": p.enabled,
                "enabled_by_bot": dict(p.enabled_by_bot or {}),
            }
            manifest = p.manifest or {}
            if "library_id" in manifest:
                cfg["library_id"] = manifest["library_id"]
            if "preset_id" in manifest:
                cfg["preset_id"] = manifest["preset_id"]
            pm.register_config(p.id, cfg)
            if not p.enabled:
                continue
            if cfg["command"] == "__builtin__":
                # built-ins are always "running" — no subprocess needed
                p.last_status = "running"
                started += 1
                continue
            try:
                res = pm.enable(p.id)
                if res.get("ok"):
                    started += 1
                else:
                    failed.append((p.id, res.get("error", "unknown")))
            except Exception as e:
                failed.append((p.id, str(e)))
        s.commit()
    log.info("plugin boot: started=%d failed=%d", started, len(failed))
    for pid, err in failed:
        log.warning("plugin boot: %s failed: %s", pid, err)


app = FastAPI(title="Agent Corp Control Plane", version="0.1.0", lifespan=lifespan)


# --------------------------------------------------------------------------
# Secrets — load config/secrets.env (or /etc/agent-corp/secrets.env) before
# anything that might want to talk to MiniMax / Anthropic / etc.
#
# The secrets_loader module is small and lives in the agentkernel package
# next to model_client.py. We try to import it; if it isn't installed
# (e.g. someone is running main.py outside the Docker image), we fall
# back to a tiny inline implementation so the control plane still boots.
# --------------------------------------------------------------------------
try:
    from agentkernel.secrets_loader import load_secrets
    load_secrets()
except Exception as _secrets_err:
    import logging as _logging
    _logging.getLogger("agent-corp.main").warning(
        "secrets_loader unavailable, falling back to inline loader: %s", _secrets_err,
    )

    def load_secrets() -> int:  # type: ignore[no-redef]
        import os as _os
        from pathlib import Path as _P
        loaded = 0
        for p in [
            _P(_os.environ.get("AGENT_CORP_SECRETS_FILE", "/etc/agent-corp/secrets.env")),
            _P(_os.environ.get("AGENT_CORP_SECRETS_FILE", "")),
            _P.home() / ".agent-corp" / "secrets.env",
        ]:
            if not str(p) or not p.is_file():
                continue
            # v2.2.230. THE FILE MAY START WITH A BOM.
            #
            # Live proof -- the deployment's own ``config/secrets.env``
            # starts with a UTF-8 BOM, so the FIRST key's name came out
            # as "\ufeffMINIMAX_API_KEY" and the product said "there is
            # no key for minimax" while the key was in the file.
            # "utf-8-sig" strips the BOM when there is one.
            for raw in p.read_text(encoding="utf-8-sig").splitlines():
                line = raw.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, _, v = line.partition("=")
                k = k.strip()
                v = v.strip().strip('"').strip("'")
                if k and (k not in _os.environ or not _os.environ[k]):
                    _os.environ[k] = v
                    loaded += 1
            break
        return loaded

    load_secrets()


# --------------------------------------------------------------------------
# v2.0 API: bot-first rewrite — threads, routines, plugins, per-Bot thinking
# --------------------------------------------------------------------------
from app import v2_api, migrate_to_v2
app.include_router(v2_api.router)

# v2.2.132: the control-plane operations -- the spend gate, cancelling
# a running job, and the notification outbox. They live in their own
# module so this file stays about wiring.
from app import v2132_ops
app.include_router(v2132_ops.router)

# v2.2.133: the TRACE of a job -- one span per model call, one per tool
# call -- and the live text of the agent that is writing right now.
from app import v2132_trace
app.include_router(v2132_trace.router)

# v2.2.133: the typed interrupts -- a job that stops at a named point
# and waits for a human to answer, and the route that answers it.
from app import v2132_interrupt
app.include_router(v2132_interrupt.router)

# v2.2.133: the REWIND -- a job's checkpoints, and the route that puts
# the job back to one of them and runs it again.
from app import v2132_rewind
app.include_router(v2132_rewind.router)

# Run the v0.8.x → v2.0 one-shot migration on import. Idempotent.
migrate_to_v2.run()


@app.exception_handler(Exception)
async def _unhandled_exception_handler(request: Request, exc: Exception):
    """Log the full traceback so 500s are debuggable from the control-plane logs."""
    import traceback as _tb
    log.error("unhandled exception on %s %s: %s\n%s",
             request.method, request.url.path, exc, _tb.format_exc())
    # Return a JSON error so the dashboard can show it
    return JSONResponse(
        status_code=500,
        content={"error": "internal_server_error", "detail": str(exc), "path": str(request.url.path)},
    )


@app.middleware("http")
async def require_api_key(request, call_next):
    """v2.2.65: the API is behind a key when a key is configured.

    Every endpoint under ``/api`` was open, so anyone who could reach
    the control plane could read every company's jobs, start jobs,
    spend credits and read the deliverable files.

    The key is OPTIONAL: with nothing configured the API behaves
    exactly as it always has, which is what a laptop install needs and
    what every existing test expects. With a key configured, the
    request must carry it.
    """
    from app import auth as api_auth
    problem = api_auth.check(request)
    if problem:
        return JSONResponse(
            status_code=401,
            content={"error": "unauthorized", "detail": problem},
        )
    return await call_next(request)


@app.middleware("http")
async def close_session_per_request(request, call_next):
    """Remove the thread-local scoped session after every request so the
    connection returns to the pool. This is the canonical fix for the
    SQLAlchemy QueuePool exhaustion bug that hit v0.1.0 after ~5
    companies were created."""
    response = await call_next(request)
    from app.db import _ScopedSession
    if _ScopedSession is not None:
        _ScopedSession.remove()
    return response


# ---- catalog ----

@app.get("/api/health")
def health():
    """Liveness -- and the MODE the API is in.

    The health check stays open (an orchestrator probe cannot read
    the key), so it is also the place an operator can see whether the
    API is closed or open without having to guess from a 401. The
    MODE is not a secret; the key never appears in a log, an error
    message or a response body outside the owner-only key endpoint.
    """
    from app import auth as api_auth

    return {"status": "ok", "ts": time.time(),
            "auth_required": api_auth.auth_required()}


@app.get("/api/metrics")
def metrics_endpoint():
    """The Prometheus surface.

    v2.2.132. Counters for what happened (jobs dispatched, delivered,
    failed, cancelled, provider errors), gauges for the state of the
    world (credits spent, threads by state, the age of the oldest
    unfinished job, whether the spend gate is closed).

    It sits behind the global API key like every other ``/api`` route:
    the numbers are about the business, not about the process. The
    health check stays open -- a liveness probe must not need a
    credential -- and it stays cheap: this one reads the tables.
    """
    from fastapi.responses import Response

    from app import metrics as metrics_mod

    return Response(
        content=metrics_mod.render_prometheus(),
        media_type="text/plain; version=0.0.4; charset=utf-8",
    )


@app.get("/api/catalog")
def catalog(capability: str | None = None):
    items = catalog_mod.by_capability(capability) if capability else catalog_mod.CATALOG
    return {"models": items}


@app.get("/api/catalog/quickstart")
def quickstart():
    return {"models": catalog_mod.quick_start_preset()}


# ---- companies ----

def _company_base_url(c) -> str:
    """Return the URL the control plane uses to reach this company.

    Set at spawn time by docker_ops.spawn_company_container. Existing
    rows from before v0.8.4 have base_url="" — for those we fall back
    to localhost:{port} which works for subprocess-on-host dev. In
    docker mode the user should delete and recreate the company to
    pick up the v0.8.4 fix; that's a one-time cost."""
    if c.base_url:
        return c.base_url
    return f"http://localhost:{c.container_port}"


def _serialize_company(c: Company, detailed: bool = False) -> dict[str, Any]:
    out = {
        "id": c.id,
        "name": c.name,
        "tagline": c.tagline,
        "type": c.type,
        "status": c.status,
        "personas": c.personas or [],
        "guardrails": c.guardrails or [],
        # v2.2.357: the company's standing policy, for the switch.
        "never_decline": bool(c.never_decline),
        "created_at": c.created_at,
        "updated_at": c.updated_at,
        "container_id": c.container_id,
        "container_port": c.container_port,
        "network_alias": c.network_alias,
    }
    if c.credit:
        out["credits"] = {
            "starting": c.credit.starting_balance,
            "current": c.credit.current_balance,
            "spent": c.credit.total_spent,
        }
    # v0.8.4+: base_url is the URL the control plane uses to reach
    # this company. Legacy rows (created before v0.8.4) have base_url=""
    # which means the control plane falls back to localhost:{port} —
    # only valid in subprocess mode. In Docker mode those companies
    # need to be recreated so the spawn-backend base_url gets set.
    out["base_url"] = c.base_url or ""
    out["legacy_pre_v084"] = not c.base_url
    # v0.8.8: tombstone pointer. If status='superseded' the user
    # recreated this company; replaced_by is the new company's id.
    out["replaced_by"] = c.replaced_by or None
    if detailed:
        out["models"] = [
            {
                "provider": m.provider,
                "model_id": m.model_id,
                "capability": m.capability,
                "enabled": m.enabled,
                "has_key": m.api_key_enc is not None,
            }
            for m in (c.models or [])
        ]
        if c.viability:
            out["viability"] = c.viability.report
    return out


@app.get("/api/companies")
def list_companies():
    try:
        s = get_session()
        companies = s.query(Company).order_by(Company.created_at.desc()).all()
        return {"companies": [_serialize_company(c) for c in companies]}
    except Exception as e:
        import traceback as _tb
        log.error("list_companies failed: %s\n%s", e, _tb.format_exc())
        raise HTTPException(500, f"list_companies failed: {e}")


@app.post("/api/companies")
async def create_company(body: CompanyCreate):
    try:
        s = get_session()
        # 1. Validate / expand the model list
        models: list[CompanyModelIn]
        if body.quickstart:
            models = [CompanyModelIn(**m) for m in catalog_mod.quick_start_preset()]
        else:
            models = body.models
        if not models:
            raise HTTPException(400, "no models provided")
        # Each model must exist in the catalog
        for m in models:
            if catalog_mod.by_id(m.model_id) is None:
                raise HTTPException(400, f"unknown model: {m.model_id}")
        # 2. Allocate volume + id
        company_id = uuid.uuid4().hex[:12]
        data_root = Path(os.environ.get("AGENT_CORP_DATA", "/tmp/agent-corp-data/control-plane"))
        volume = docker_ops.create_volume(company_id, data_root)
        network_alias = f"company-{company_id}"
        # 3. Pick a free port for the company container
        port = docker_ops.find_free_port()
        # 4. Write the company config + providers.json (plaintext, on volume;
        #    the subprocess will load keys into env vars and not write them
        #    back to disk in plaintext)
        docker_ops.write_company_config(volume, {
            "id": company_id,
            "name": body.name,
            "tagline": body.tagline,
            "type": body.type,
            "personas": body.personas,
            "guardrails": body.guardrails,
            "roster": body.roster or [],
            # v2.2.357: the company's standing policy, written where the
            # kernel reads it.
            "policy": {"never_decline": bool(body.never_decline)},
            "capabilities": {  # populated for the agent kernel
                cap: [m.model_id for m in models if m.capability == cap]
                for cap in {m.capability for m in models}
            },
        })
        # v0.2: if there's a data/input.csv at the data root, copy it into
        # the company volume so the agents (CWD = volume) can read it.
        # The driver writes the CSV before calling POST /api/companies; this
        # block picks it up and stages it on the volume.
        shared_data = data_root / "data" / "input.csv"
        if shared_data.exists():
            # Stage in BOTH the volume root (so the CEO can read it via
            # `read_file("data/input.csv")` with cwd=volume) and the
            # workspace/ dir (so the Copywriter's read_file("data/input.csv")
            # also finds it under the AGENT_CORP_DATA/companies/.../workspace/
            # path that the read_file tool uses).
            (volume / "data").mkdir(parents=True, exist_ok=True)
            shutil.copy(shared_data, volume / "data" / "input.csv")
            (volume / "workspace" / "data").mkdir(parents=True, exist_ok=True)
            shutil.copy(shared_data, volume / "workspace" / "data" / "input.csv")
        # v0.8: per-company input files. The company profile can list
        # files to stage (e.g. Ledgerline's bank_feed.csv). Each entry
        # is {"<key>": "<relative-path-from-repo>"}. Resolved relative
        # to the repo root.
        if body.input_files:
            repo_root = Path(__file__).resolve().parents[2]
            (volume / "data").mkdir(parents=True, exist_ok=True)
            (volume / "workspace" / "data").mkdir(parents=True, exist_ok=True)
            for key, rel_path in body.input_files.items():
                src = repo_root / rel_path
                if not src.exists():
                    continue
                # Stage as data/<key>.csv (or whatever the basename is)
                dst_name = src.name
                shutil.copy(src, volume / "data" / dst_name)
                shutil.copy(src, volume / "workspace" / "data" / dst_name)
        shared_briefs = data_root / "briefs"
        if shared_briefs.exists():
            (volume / "briefs").mkdir(parents=True, exist_ok=True)
            (volume / "workspace" / "briefs").mkdir(parents=True, exist_ok=True)
            for f in shared_briefs.iterdir():
                shutil.copy(f, volume / "briefs" / f.name)
                shutil.copy(f, volume / "workspace" / "briefs" / f.name)
        providers = {m.provider: m.api_key for m in models if m.api_key}
        docker_ops.write_providers(volume, providers)
        # 5. Spawn the container
        info = docker_ops.spawn_company_container(
            company_id=company_id, volume=volume,
            network_alias=network_alias, port=port,
        )
        # 6. Persist to DB
        c = Company(
            id=company_id,
            name=body.name,
            tagline=body.tagline,
            type=body.type,
        status="running" if info.backend == "subprocess" else "starting",
        volume_path=str(volume),
        network_alias=network_alias,
        container_id=info.container_id,
        container_port=port,
        base_url=info.base_url,
        personas=body.personas,
        guardrails=body.guardrails,
        never_decline=bool(body.never_decline),
    )
        s.add(c)
        s.flush()
        for m in models:
            cm = CompanyModel(
                company_id=company_id,
                capability=m.capability,
                provider=m.provider,
                model_id=m.model_id,
                enabled=True,
                api_key_enc=keys.encrypt(m.api_key) if m.api_key else None,
            )
            s.add(cm)
        s.add(CreditAccount(company_id=company_id))
        s.commit()
        log.info("created company %s (%s) on port %s via %s",
                 company_id, body.name, port, info.backend)
        return _serialize_company(c, detailed=True)
    except HTTPException:
        raise
    except Exception as e:
        import traceback as _tb
        log.error("create_company failed: %s\n%s", e, _tb.format_exc())
        raise HTTPException(500, f"create_company failed: {type(e).__name__}: {e}")


@app.get("/api/companies/{company_id}")
def get_company(company_id: str):
    s = get_session()
    c = s.query(Company).filter_by(id=company_id).first()
    if not c:
        raise HTTPException(404, "company not found")
    return _serialize_company(c, detailed=True)


@app.patch("/api/companies/{company_id}")
def patch_company(company_id: str, body: dict[str, Any]):
    """v2.2.357. EDIT A COMPANY.

    The operator's switch for the company's standing policy, and the
    company's own facts -- its name, its scope and its guardrails, which
    are the facts the agents judge a brief against.

    The policy is written to BOTH places that hold it: the database row
    (what the operator sees) and the company's ``company.json`` (what
    the kernel reads at run time). If the two could disagree, the
    switch would be a lie.

    The kernel reads company.json LIVE, so the policy and the scope take
    effect on the company's next turn -- the running company does not
    have to be recreated to pick them up.
    """
    s = get_session()
    c = s.query(Company).filter_by(id=company_id).first()
    if not c:
        raise HTTPException(404, "company not found")
    changed: dict[str, Any] = {}
    if "never_decline" in body:
        changed["never_decline"] = bool(body["never_decline"])
        c.never_decline = changed["never_decline"]
    if "name" in body:
        name = str(body["name"] or "").strip()
        if not name:
            raise HTTPException(400, "name cannot be empty")
        changed["name"] = name
        c.name = name
    if "tagline" in body:
        changed["tagline"] = str(body["tagline"] or "")
        c.tagline = changed["tagline"]
    if "type" in body:
        ctype = str(body["type"] or "").strip()
        if not ctype:
            raise HTTPException(400, "type cannot be empty")
        changed["type"] = ctype
        c.type = ctype
    if "personas" in body:
        personas = body["personas"]
        if not isinstance(personas, list):
            raise HTTPException(400, "personas must be a list")
        changed["personas"] = personas
        c.personas = personas
    if "guardrails" in body:
        guardrails = body["guardrails"]
        if not isinstance(guardrails, list):
            raise HTTPException(400, "guardrails must be a list")
        changed["guardrails"] = [str(g) for g in guardrails]
        c.guardrails = changed["guardrails"]
    if not changed:
        raise HTTPException(400, "nothing to change")
    c.updated_at = datetime.now().timestamp()
    s.commit()
    # The company's own file: the kernel reads it at run time.
    try:
        docker_ops.patch_company_config(Path(c.volume_path), changed)
    except Exception as e:  # noqa: BLE001
        log.error("patch_company: could not write company.json: %s", e)
        raise HTTPException(500, f"could not write the company's config: {e}")
    log.info("patched company %s: %s", company_id, sorted(changed.keys()))
    return _serialize_company(c, detailed=True)


@app.delete("/api/companies/{company_id}")
def delete_company(company_id: str):
    s = get_session()
    c = s.query(Company).filter_by(id=company_id).first()
    if not c:
        raise HTTPException(404, "company not found")
    volume = Path(c.volume_path)
    docker_ops.delete_company_volume(volume)
    s.delete(c)
    s.commit()
    return {"deleted": company_id}


@app.post("/api/companies/{company_id}/recreate")
def recreate_company(company_id: str):
    """Replace a dead or legacy company with a fresh one that
    carries over the persona, guardrails, name, type, model
    configuration, API keys, credit balance, and conversation log.

    Use case: a company was created in subprocess mode (or before
    v0.8.4) and the original container is gone. The control plane
    is now in Docker mode and can't reach a host subprocess via
    localhost. The dashboard's "Recreate" button hits this endpoint
    so the user doesn't have to type a new company from scratch.

    The old row is kept as a tombstone (status='superseded',
    replaced_by=<new id>) so the dashboard can render a friendly
    "Replaced by <new>" link instead of a broken empty panel.
    The old volume is moved aside (not deleted) so the user can
    inspect it if they want.
    """
    s = get_session()
    old = s.query(Company).filter_by(id=company_id).first()
    if not old:
        raise HTTPException(404, "company not found")
    if old.status == "superseded":
        raise HTTPException(
            409,
            f"company already superseded by {old.replaced_by}",
        )

    # Snapshot the old company config so we can copy it to the new one.
    old_models = s.query(CompanyModel).filter_by(company_id=old.id).all()
    old_credit = s.query(CreditAccount).filter_by(company_id=old.id).first()
    old_volume = Path(old.volume_path)
    old_log_path = old_volume / "log.jsonl"  # where the company appends messages

    # 1. Stop the old container if it's still running. The delete_company_volume
    # helper does the right thing for both docker and subprocess.
    try:
        docker_ops.stop_company_container(old_volume)
    except Exception as e:
        log.warning("recreate: stop old container failed (non-fatal): %s", e)

    # 2. Allocate a new id, volume, and port. Reuse the same Docker spawn
    # backend the create flow uses so the new company gets a real base_url
    # recorded on its row.
    new_id = uuid.uuid4().hex[:12]
    data_root = Path(os.environ.get("AGENT_CORP_DATA", "/tmp/agent-corp-data/control-plane"))
    new_volume = docker_ops.create_volume(new_id, data_root)
    network_alias = f"company-{new_id}"
    port = docker_ops.find_free_port()

    # 3. Build the new company config from the old one's snapshot.
    new_company_config = {
        "id": new_id,
        "name": old.name,
        "tagline": old.tagline,
        "type": old.type,
        "personas": old.personas or [],
        "guardrails": old.guardrails or [],
        "roster": [],  # can't recover roster cleanly
        # v2.2.357: the standing policy comes with the company.
        "policy": {"never_decline": bool(old.never_decline)},
    }
    docker_ops.write_company_config(new_volume, new_company_config)

    # 4. Carry over the API keys. We have to decrypt them from the
    # old CompanyModel rows, then re-encrypt under the same Fernet
    # master key (which is loaded from disk, so this is a no-op on
    # the encryption side — the same plaintext maps to a different
    # ciphertext each call, but Fernet round-trips fine).
    from app import keys
    providers: dict[str, str] = {}
    new_model_inputs: list[CompanyModelIn] = []
    for m in old_models:
        api_key_plain = keys.decrypt(m.api_key_enc) if m.api_key_enc else None
        if api_key_plain:
            providers[m.provider] = api_key_plain
        new_model_inputs.append(CompanyModelIn(
            capability=m.capability,
            provider=m.provider,
            model_id=m.model_id,
            api_key=api_key_plain,
        ))
    docker_ops.write_providers(new_volume, providers)

    # 4b. v2.2.282. THE JOBS COME WITH THE COMPANY.
    #
    # "Recreate" used to carry over the CONVERSATION and nothing else:
    # the jobs (tasks.json, the workspace, the files the customer is
    # paying for) stayed in the old volume, and the old company was
    # marked superseded -- which boot recovery skips. The result was a
    # job nobody could finish and nobody could see.
    #
    # So the WORK comes with the company, and the threads that named the
    # old company are re-pointed at the new one. This happens BEFORE the
    # spawn, so the new company boots with the jobs already in its store
    # and the kernel's own boot recovery resumes them.
    #
    # And FIRST, the jobs stranded by an EARLIER recreate join this
    # company: they are the work of the companies this one replaced, and
    # a replacement that drops their jobs drops the customer's work.
    try:
        adoption.adopt_stranded_jobs()
    except Exception as e:  # noqa: BLE001
        log.warning("recreate: adopting the stranded jobs failed "
                    "(non-fatal): %s", e)
    try:
        # v2.2.284. ONE JOB, ONE HOME.
        #
        # Only the jobs whose home is the NEW company are carried over.
        # A job whose thread names another company is that company's
        # work -- copying it here is how one customer's job ended up in
        # two live company volumes, with neither company able to finish
        # it.
        #
        # The override is needed because the old company is marked
        # superseded AFTER this step, so the replacement chain does not
        # yet say who replaced it.
        only = adoption.jobs_homed_at(old_volume, new_id,
                                       override={old.id: new_id})
        carried = adoption.carry_over_jobs(old_volume, new_volume, only=only)
        repointed = adoption.repoint_threads(old.id, new_id)
        if carried["jobs"] or carried["tasks"] or repointed:
            log.warning(
                "recreate: %d job(s) and %d task(s) carried over from %s, "
                "%d thread(s) re-pointed",
                len(carried["jobs"]), len(carried["tasks"]), old.id, repointed)
    except Exception as e:  # noqa: BLE001
        log.warning("recreate: carrying the jobs over failed (non-fatal): %s", e)

    # 5. Spawn the new container. This goes through the SAME path as
    # create_company, so docker/subprocess is decided by the spawn
    # helper (Docker if /var/run/docker.sock is mounted, subprocess
    # otherwise). The base_url gets set correctly.
    info = docker_ops.spawn_company_container(
        company_id=new_id, volume=new_volume,
        network_alias=network_alias, port=port,
    )

    # 6. Persist the new Company row. Use the carried-over
    # metadata + the new container info.
    new = Company(
        id=new_id,
        name=old.name,
        tagline=old.tagline,
        type=old.type,
        status="starting",  # let the heartbeat flip to running
        volume_path=str(new_volume),
        network_alias=network_alias,
        container_id=info.container_id,
        container_port=port,
        base_url=info.base_url,
        personas=old.personas or [],
        guardrails=old.guardrails or [],
        never_decline=bool(old.never_decline),
    )
    s.add(new)
    s.flush()

    # 7. Copy the model rows so the dashboard can show the same model
    # roster. Use the decrypted plaintext keys so the user doesn't
    # have to re-enter them.
    for m_in in new_model_inputs:
        s.add(CompanyModel(
            company_id=new_id,
            capability=m_in.capability,
            provider=m_in.provider,
            model_id=m_in.model_id,
            enabled=True,
            api_key_enc=keys.encrypt(m_in.api_key) if m_in.api_key else None,
        ))

    # 8. Carry over the credit balance. Don't reset it — the user
    # earned (or spent) those credits on the old company.
    starting = old_credit.starting_balance if old_credit else 1_000_000.0
    current = old_credit.current_balance if old_credit else 1_000_000.0
    spent = old_credit.total_spent if old_credit else 0.0
    s.add(CreditAccount(
        company_id=new_id,
        starting_balance=starting,
        current_balance=current,
        total_spent=spent,
    ))

    # 9. Copy the conversation log from the old volume so the new
    # company has the same history. This is the part that makes
    # "recreate" feel like "fix the broken thing" instead of
    # "start over."
    if old_log_path.exists():
        try:
            new_log_path = new_volume / "log.jsonl"
            shutil.copy(old_log_path, new_log_path)
        except Exception as e:
            log.warning("recreate: copy log failed (non-fatal): %s", e)

    # 10. Mark the old company as superseded. Don't delete the row
    # so the user can still see it in the dashboard with a link
    # to the new one. The volume is left in place (renamed) so
    # they can poke at it if they want.
    old.status = "superseded"
    old.replaced_by = new_id
    old.updated_at = datetime.now().timestamp()

    s.commit()
    log.info(
        "recreated company %s (%s) -> %s on port %s via %s",
        old.id, old.name, new_id, port, info.backend,
    )
    return {
        "old_id": old.id,
        "new_id": new_id,
        "new_company": _serialize_company(new, detailed=True),
        "carried_over": {
            "personas": bool(old.personas),
            "guardrails": bool(old.guardrails),
            "models": len(new_model_inputs),
            "credit_balance": current,
            "log_lines": sum(1 for _ in open(old_log_path)) if old_log_path.exists() else 0,
        },
    }


@app.post("/api/companies/{company_id}/recharge")
def recharge(company_id: str, body: RechargeIn):
    s = get_session()
    ca = s.query(CreditAccount).filter_by(company_id=company_id).first()
    if not ca:
        raise HTTPException(404, "company not found")
    ca.current_balance += body.amount
    ca.starting_balance += body.amount
    ca.updated_at = time.time()
    ca.low_balance_pinged = False
    s.commit()
    return {"current_balance": ca.current_balance}


# ---- jobs ----

@app.post("/api/companies/{company_id}/jobs")
async def submit_job(company_id: str, body: JobSubmit, request: Request = None):
    s = get_session()
    c = s.query(Company).filter_by(id=company_id).first()
    if not c:
        raise HTTPException(404, "company not found")
    # v2.2.132: the SPEND GATE. A company that is at or below its floor
    # does not get more work, and the refusal says why. (The v2 thread
    # path is gated in thread_dispatch; this is the v0.8 job path.)
    from app import budget_gate

    budget_gate.enforce(company_id, session=s)

    # v2.2.392. EVERY JOB ALWAYS SHOWS.
    #
    # A job handed straight to a company had no v2 thread, and the
    # dashboard reads THREADS -- so the job was running, billing and
    # writing files while the interface could not show it. The
    # operator's rule, in their own words: "when creating any job it
    # should always show".
    #
    # So the thread is opened BEFORE the job is handed over, and the
    # job's id is bound to it the moment the company answers. That
    # order is the invariant: a job can never exist without a thread,
    # and a hand-over that fails leaves no thread behind (see
    # _abandon_job_thread) -- a thread with no job is the same lie in
    # the other direction.
    #
    # The binding mirrors thread_dispatch exactly: assigned_bots
    # carries the ONE ``legacy:<company_id>`` marker and legacy_job_id
    # names the job. The state is left at "open" for the poller to
    # move, exactly as a dispatched thread is.
    from app import tenancy
    from app.bot_models import Thread, get_bot_session
    from app.v2_api import _read_quality_bar

    thread_id = uuid.uuid4().hex[:12]
    _spec = dict(body.spec or {})
    try:
        _principal = tenancy.resolve_principal(request)
    except Exception:  # noqa: BLE001 -- an unauthenticated call still gets a thread
        _principal = None
    with get_bot_session() as bs:
        bs.add(Thread(
            id=thread_id,
            owner_user_id=(getattr(_principal, "owner_user_id", None)
                           or "local"),
            title=body.title,
            brief=str(_spec.get("text") or "").strip(),
            kind="user_prompt",
            assigned_bots=[f"legacy:{company_id}"],
            state="open",
            workspace_path=f"/data/users/local/threads/{thread_id}",
            thinking_mode_override="inherit_from_bot",
            quality_bar=_read_quality_bar(_spec.get("quality_bar")),
            created_at=datetime.now().timestamp(),
            updated_at=datetime.now().timestamp(),
        ))
        bs.commit()

    # Forward to the company container's HTTP API
    import httpx
    payload = {"title": body.title, "spec": body.spec, "submitted_by": "OWNER"}
    base = _company_base_url(c)
    url = f"{base}/api/jobs"
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            r = await client.post(url, json=payload)
    except Exception as e:
        # v2.2.392. No job was handed over, so no thread may stay.
        _abandon_job_thread(thread_id, f"the company was unreachable: {e}")
        # Legacy pre-v0.8.4 companies: base_url is "" so we fall
        # back to localhost:{port}, which is wrong in Docker mode.
        # Surface a clear hint instead of a raw 502. v0.8.8 added
        # the /recreate endpoint which carries over the persona +
        # guardrails + models + API keys + credits + log, so the
        # user can keep the same company identity instead of
        # starting from scratch.
        if not c.base_url:
            raise HTTPException(
                502,
                "company container unreachable: this company was created "
                "before v0.8.4 and has no base_url recorded. Click "
                "**Recreate** in the dashboard header (or POST "
                "/api/companies/{id}/recreate) to spawn a fresh "
                "container that carries over persona, guardrails, "
                "models, API keys, credits, and conversation log. "
                "The old company becomes a tombstone linked to the new one.",
            )
        raise HTTPException(502, f"company container unreachable: {e}")
    if r.status_code >= 400:
        # v2.2.392. The company refused the job, so there is no job to
        # show: the thread goes with it.
        _abandon_job_thread(thread_id, f"the company refused the job: {r.text}")
        raise HTTPException(r.status_code, r.text)
    # v2.2.132: the job was really handed to the runtime. Count it here,
    # where the answer came back.
    from app import metrics as metrics_mod

    metrics_mod.incr("agent_corp_jobs_dispatched_total", company_id=company_id)
    answer = r.json()
    # v2.2.392. THE BINDING. The job now exists, so the thread names it
    # -- and a job the company did not name cannot be shown, so its
    # thread is abandoned rather than left pointing at nothing.
    task_id = str((answer or {}).get("task_id") or "").strip()
    if not task_id:
        _abandon_job_thread(
            thread_id, "the company answered without a job id")
    else:
        with get_bot_session() as bs:
            row = bs.query(Thread).filter_by(id=thread_id).first()
            if row is not None:
                row.legacy_job_id = task_id
                row.updated_at = datetime.now().timestamp()
                bs.commit()
    out = dict(answer or {})
    out["thread_id"] = thread_id
    return out


def _abandon_job_thread(thread_id: str, reason: str) -> None:
    """Leave no thread behind for a job that never started.

    v2.2.392. The thread is opened BEFORE the job is handed to the
    company, so that a job can never exist without one. When the
    hand-over fails there is no job, so the thread must not stay
    either: a thread with no job is the same lie in the other
    direction, and the dashboard would show work nobody is doing.
    """
    if not thread_id:
        return
    try:
        from app.bot_models import Thread, get_bot_session
        with get_bot_session() as bs:
            row = bs.query(Thread).filter_by(id=thread_id).first()
            if row is not None:
                row.state = "abandoned"
                row.brief_failure_reason = str(reason)[:400]
                row.updated_at = datetime.now().timestamp()
                bs.commit()
    except Exception as e:  # noqa: BLE001 -- never mask the original failure
        log.warning("could not abandon thread %s: %s", thread_id, e)


@app.post("/api/companies/{company_id}/jobs/{job_id}/retire")
async def retire_job(company_id: str, job_id: str):
    s = get_session()
    c = s.query(Company).filter_by(id=company_id).first()
    if not c:
        raise HTTPException(404, "company not found")
    import httpx
    base = _company_base_url(c)
    url = f"{base}/api/jobs/{job_id}/retire"
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            r = await client.post(url)
    except Exception as e:
        raise HTTPException(502, f"company container unreachable: {e}")
    if r.status_code == 200:
        s.add(RetiredJob(company_id=company_id, title="(retired)", artifacts=[]))
        s.commit()
    return r.json() if r.status_code < 400 else {"error": r.text}


# v3.1: extend or override the deadline on a running job. The
# dashboard uses this for the "give it more time" button.
@app.post("/api/companies/{company_id}/jobs/{job_id}/deadline")
async def override_deadline(company_id: str, job_id: str, body: dict):
    s = get_session()
    c = s.query(Company).filter_by(id=company_id).first()
    if not c:
        raise HTTPException(404, "company not found")
    import httpx
    base = _company_base_url(c)
    url = f"{base}/api/jobs/{job_id}/deadline"
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            r = await client.post(url, json=body)
    except Exception as e:
        raise HTTPException(502, f"company container unreachable: {e}")
    return r.json() if r.status_code < 400 else {"error": r.text}


@app.get("/api/companies/{company_id}/jobs/{job_id}/deadline")
async def get_deadline(company_id: str, job_id: str):
    s = get_session()
    c = s.query(Company).filter_by(id=company_id).first()
    if not c:
        raise HTTPException(404, "company not found")
    import httpx
    base = _company_base_url(c)
    url = f"{base}/api/jobs/{job_id}/deadline"
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            r = await client.get(url)
    except Exception as e:
        raise HTTPException(502, f"company container unreachable: {e}")
    return r.json() if r.status_code < 400 else {"error": r.text}


@app.get("/api/companies/{company_id}/log")
def get_log(company_id: str, limit: int = 200):
    s = get_session()
    c = s.query(Company).filter_by(id=company_id).first()
    if not c:
        raise HTTPException(404, "company not found")
    log_path = Path(c.volume_path) / "messages.jsonl"
    if not log_path.exists():
        return {"messages": []}
    # v2.2.4: read the TAIL only. The legacy bus appends every message
    # to this file forever (1.59 GB on the long-running company), and
    # readlines() on it hung the request for ~19 s.
    # v2.2.62: read the retained generation too -- the ONE reader for
    # the message log lives in app.log_tail.
    from app.log_tail import read_log_generations
    lines = read_log_generations(log_path, max_lines=max(limit, 1),
                                 max_bytes=4_000_000)
    msgs = []
    for line in lines[-limit:]:
        line = line.strip()
        if not line:
            continue
        try:
            from agentkernel.message import Message, MessageKind
            m = Message.from_jsonl(line)
            msgs.append({
                "id": m.id,
                "timestamp": m.timestamp,
                "from_role": m.from_role,
                "to_role": m.to_role,
                "kind": m.kind.value,
                "body": m.body,
                "task_id": m.task_id,
            })
        except Exception:
            continue
    return {"messages": msgs}


@app.get("/api/companies/{company_id}/meter")
def get_meter(company_id: str):
    s = get_session()
    c = s.query(Company).filter_by(id=company_id).first()
    if not c:
        raise HTTPException(404, "company not found")
    ca = s.query(CreditAccount).filter_by(company_id=company_id).first()
    # v2.2.132: ONE reader for the burn. The spend gate reads the same
    # numbers through the same code, so the dashboard and the gate can
    # never disagree about what a company has spent.
    from app import budget_gate

    budget_gate.refresh_credit(company_id, session=s)
    meter_path = Path(c.volume_path) / "meter.json"
    snapshot = {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0, "credits": 0.0, "recent": []}
    if meter_path.exists():
        try:
            snapshot = json.loads(meter_path.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {
        "credit_account": {
            "starting": ca.starting_balance if ca else 0,
            "current": ca.current_balance if ca else 0,
            "spent": ca.total_spent if ca else 0,
        },
        "meter": snapshot,
        # v2.2.132: and the gate that now ENFORCES it. The meter was
        # just read, so the gate reads the account it was synced into.
        "spend_gate": budget_gate.evaluate(company_id, session=s, refresh=False),
    }


# ---- live WebSocket stream ----

@app.websocket("/api/companies/{company_id}/stream")
async def company_stream(websocket: WebSocket, company_id: str):
    s = get_session()
    c = s.query(Company).filter_by(id=company_id).first()
    if not c:
        await websocket.close(code=4404)
        return
    await websocket.accept()
    # Proxy: connect to the company container's WebSocket
    # v0.8.4: use c.base_url (set at spawn time by docker_ops). In
    # docker mode that's http://{network_alias}:{port} (works from
    # inside the control-plane container via the bridge network). In
    # subprocess mode that's http://localhost:{port} (works because
    # the subprocess shares the control-plane's host loopback). The
    # previous hardcoded localhost:{port} only worked when both the
    # control plane and the company were on the same host.
    import websockets
    base = _company_base_url(c)
    ws_base = "ws" + base[4:]  # http:// -> ws://
    target = f"{ws_base}/api/stream"
    try:
        async with websockets.connect(target, open_timeout=5.0) as upstream:
            # forward both directions
            async def forward_from_upstream():
                try:
                    async for msg in upstream:
                        await websocket.send_text(msg)
                except Exception:
                    pass
            async def forward_from_client():
                try:
                    while True:
                        data = await websocket.receive_text()
                        await upstream.send(data)
                except Exception:
                    pass
            await asyncio.gather(
                forward_from_upstream(),
                forward_from_client(),
            )
    except WebSocketDisconnect:
        pass
    except Exception as e:
        log.warning("ws proxy error: %s", e)
        await websocket.close()


# ---- HTTP proxy to company container ----
# v0.8.4: the dashboard used to call http://localhost:{container_port}
# directly from the browser. That works in subprocess mode (where the
# company is on the control plane's host loopback AND that loopback is
# shared with the browser's host — true in dev/sandbox) but BREAKS in
# docker mode (the company is on the bridge network, not the host's
# loopback) AND in subprocess-inside-docker mode (the company is on
# the control plane CONTAINER's loopback, not the user's host).
#
# Fix: the control plane now proxies all company-only endpoints
# (/api/companies/{id}/agents, /tasks, /pings, /config) to the
# company container via c.base_url. The browser only ever talks to
# /api/* on the dashboard nginx → control plane. The proxy is
# transparent — same request shape, same response.

import httpx

_COMPANY_PROXY_PATHS = ("agents", "tasks", "pings", "config", "quickstart", "meter", "stream-state", "deliverables")


@app.get("/api/companies/{company_id}/deliverables/raw")
async def proxy_company_deliverable_raw(company_id: str, request: Request):
    """Stream a deliverable file from the company container to the
    browser as a download. The control plane doesn't see the bytes
    until the company returns them — the company container is the
    source of truth for its workspace."""
    s = get_session()
    c = s.query(Company).filter_by(id=company_id).first()
    if not c:
        raise HTTPException(404, "company not found")
    import httpx
    base = _company_base_url(c)
    target = f"{base}/api/deliverables/raw"
    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            r = await client.get(target, params=request.query_params)
    except httpx.ConnectError as e:
        raise HTTPException(503, f"company container unreachable: {e}")
    if r.status_code >= 400:
        raise HTTPException(r.status_code, r.text)
    # Pass through the file bytes with the company container's filename.
    from fastapi.responses import Response
    fname = request.query_params.get("path", "deliverable").rsplit("/", 1)[-1]
    return Response(
        content=r.content,
        media_type=r.headers.get("content-type", "application/octet-stream"),
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )


@app.get("/api/companies/{company_id}/{path:path}")
async def proxy_company_get(company_id: str, path: str, request: Request):
    if path not in _COMPANY_PROXY_PATHS:
        raise HTTPException(404, f"unknown company endpoint: {path}")
    s = get_session()
    c = s.query(Company).filter_by(id=company_id).first()
    if not c:
        raise HTTPException(404, "company not found")
    base = _company_base_url(c)
    target = f"{base}/api/{path}"
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            r = await client.get(target, params=request.query_params)
        return JSONResponse(content=r.json(), status_code=r.status_code)
    except httpx.ConnectError as e:
        log.warning("company proxy GET %s: connection refused: %s", target, e)
        # Company not ready yet — return empty payload so the dashboard
        # doesn't error out, it just shows nothing for this company.
        # 503 so the caller can distinguish "not ready" from "really broken".
        if path in ("agents", "tasks", "pings"):
            return JSONResponse(content={"agents": [], "tasks": [], "pings": []}, status_code=200)
        if path == "stream-state":
            return JSONResponse(content={"state": "unknown"}, status_code=200)
        if path == "deliverables":
            return JSONResponse(content={"files": [], "count": 0, "path": "", "workspace": ""}, status_code=200)
        return JSONResponse(
            content={"error": "company_not_ready", "detail": str(e)},
            status_code=503,
        )
    except Exception as e:
        log.warning("company proxy GET %s failed: %s", target, e)
        return JSONResponse(
            content={"error": "company_proxy_failed", "detail": str(e)},
            status_code=502,
        )


# ---- dashboard SPA ----

_DASHBOARD_DIST = Path(__file__).resolve().parents[2] / "dashboard" / "dist"
_DASHBOARD_SRC = Path(__file__).resolve().parents[2] / "dashboard" / "src"


@app.get("/")
def index():
    # In dev (no build), serve a stub HTML so the user can curl /.
    # In prod, serve the built SPA index.html.
    if _DASHBOARD_DIST.exists():
        return FileResponse(_DASHBOARD_DIST / "index.html")
    return JSONResponse({
        "name": "Agent Corp Control Plane",
        "version": app.version,
        "ui": "dashboard not built yet — `cd dashboard && npm install && npm run build`",
        "endpoints": [
            "/api/health",
            "/api/catalog",
            "/api/catalog/quickstart",
            "/api/companies",
            "/api/companies/{id}",
            "/api/companies/{id}/jobs",
            "/api/companies/{id}/log",
            "/api/companies/{id}/meter",
            "/api/companies/{id}/stream (ws)",
        ],
    })


# ---- main ----

def run() -> None:
    import uvicorn
    port = int(os.environ.get("AGENT_CORP_PORT", "8080"))
    uvicorn.run("app.main:app", host="0.0.0.0", port=port, log_level="info")


if __name__ == "__main__":
    run()
