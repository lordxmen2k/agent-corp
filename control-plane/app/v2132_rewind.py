"""v2.2.133: the rewind -- a job's checkpoints, and going back to one.

The kernel checkpoints a job so a CRASHED run resumes
(``agentkernel/task_store.py``).  What it could not do until now is go
BACKWARDS: there was no way to say "put this job back the way it looked
before the QC verdict, and run it again with a different brief".

This module is the operator's side of that:

* ``GET  /api/v2/threads/{thread_id}/checkpoints`` -- the moments this
  job can be rewound to;
* ``POST /api/v2/threads/{thread_id}/rewind`` -- put it back and run it
  again, optionally with a new brief or a changed spec.

THE RULES (the kernel enforces them too -- see
``agentkernel/rewind.py``):

* the PRESENT state is never destroyed silently: it is checkpointed
  first, so the operator can rewind forward again;
* a rewind goes BACKWARDS: a checkpoint that is newer than the job's
  current state is refused (409);
* a job that is still in the live queue leaves it FIRST: the runtime
  retires the job it is running, and only then is the state restored;
* the restore is atomic: the job is never half restored.

SCOPING (the tenant rule, applied here too): a customer may see and
rewind their OWN job and nobody else's.  Somebody else's job is a 404,
not a 403 -- a 403 would tell the caller that the job exists.
"""
from __future__ import annotations

import json
import logging
import os
import sys
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Request

log = logging.getLogger("agent-corp.v2132-rewind")

router = APIRouter(prefix="/api/v2", tags=["v2.2.133"])


# ---------------------------------------------------------------------------
# the kernel's rewind module
# ---------------------------------------------------------------------------


def _rewind():
    """The kernel's rewind module, imported lazily.

    The kernel is a package the control plane depends on, but a control
    plane that cannot import it must still boot -- and must still
    REFUSE the rewind, rather than serve a route that cannot scope
    itself.
    """
    try:
        from agentkernel import rewind
        return rewind
    except Exception:  # noqa: BLE001
        pass
    try:
        root = Path(__file__).resolve().parents[2] / "agentkernel"
        if root.exists() and str(root) not in sys.path:
            sys.path.insert(0, str(root))
        from agentkernel import rewind
        return rewind
    except Exception:  # noqa: BLE001
        log.exception("the rewind module is unavailable")
        return None


def _need_rewind():
    mod = _rewind()
    if mod is None:
        raise HTTPException(503, "the rewind module is unavailable")
    return mod


# ---------------------------------------------------------------------------
# scoping
# ---------------------------------------------------------------------------


def _scoped_thread(thread_id: str, request: Request) -> dict[str, Any]:
    """The thread, if the caller may see it. 404 for somebody else's.

    The row is copied into a plain dict INSIDE the session: the fields
    are needed after the session closed, and a detached ORM row would
    fail on every attribute access.
    """
    from app import tenancy
    from app.bot_models import get_bot_session

    try:
        with get_bot_session() as s:
            principal = tenancy.resolve_principal(request)
            row = tenancy.get_scoped_thread(s, thread_id, principal)
            return {
                "id": row.id,
                "state": row.state,
                "title": row.title or "",
                "brief": row.brief or "",
                "assigned_bots": list(row.assigned_bots or []),
                "legacy_job_id": (getattr(row, "legacy_job_id", "")
                                  or "").strip(),
                "deliverable_filename": (getattr(row, "deliverable_filename", "")
                                         or "").strip(),
                "deliverable_spec": getattr(row, "deliverable_spec", None) or {},
                "owner_user_id": row.owner_user_id,
            }
    except HTTPException:
        raise
    except Exception:  # noqa: BLE001
        # The scoping machinery is unavailable: refuse rather than serve
        # an unscoped route.
        log.exception("could not scope the rewind of %s", str(thread_id)[:8])
        raise HTTPException(503, "cannot verify job ownership right now")


# ---------------------------------------------------------------------------
# the job behind the thread
# ---------------------------------------------------------------------------


def _job_of(thread: dict[str, Any]) -> tuple[str, str]:
    """The (company id, kernel task id) this thread runs as."""
    company_id = ""
    for b in thread.get("assigned_bots") or []:
        if isinstance(b, str) and b.startswith("legacy:"):
            company_id = b[len("legacy:"):]
            break
    return company_id, str(thread.get("legacy_job_id") or "").strip()


def _company_root(company_id: str) -> Path | None:
    """The company's volume on this disk."""
    mod = _need_rewind()
    base = os.environ.get("AGENT_CORP_DATA", "/data")
    return mod.find_company_root(base, company_id)


def _job_is_live(root: Path, job_id: str) -> bool:
    """Is the runtime still working on this job?

    Read from the company's own tasks.json -- the file the runtime
    writes -- so the answer is the runtime's answer, not a guess made
    by the control plane.
    """
    mod = _need_rewind()
    terminal = {s.value for s in mod.TaskState.terminal()}
    try:
        data = json.loads((root / "tasks.json").read_text(encoding="utf-8"))
    except Exception:
        return False
    for rec in data.get("tasks") or []:
        if isinstance(rec, dict) and rec.get("id") == job_id:
            return str(rec.get("state") or "") not in terminal
    return False


# ---------------------------------------------------------------------------
# the routes
# ---------------------------------------------------------------------------


@router.get("/threads/{thread_id}/checkpoints")
def list_checkpoints(thread_id: str, request: Request = None):
    """The checkpoints of a job: every moment it can be rewound to.

    A job that has no checkpoints yet has an empty list -- that is the
    truth, not an error.
    """
    thread = _scoped_thread(thread_id, request)
    company_id, job_id = _job_of(thread)
    if not job_id:
        return {
            "thread_id": thread_id,
            "company_id": company_id,
            "job_id": "",
            "checkpoints": [],
            "count": 0,
            "note": "this job was never dispatched to a runtime",
        }
    root = _company_root(company_id)
    if root is None:
        return {
            "thread_id": thread_id,
            "company_id": company_id,
            "job_id": job_id,
            "checkpoints": [],
            "count": 0,
            "note": f"the volume of company {company_id} is not on this disk",
        }
    mod = _need_rewind()
    store = mod.CheckpointStore(root / "checkpoints")
    checkpoints = store.list(job_id)
    return {
        "thread_id": thread_id,
        "company_id": company_id,
        "job_id": job_id,
        "checkpoints": [c.summary() for c in checkpoints],
        "count": len(checkpoints),
    }


@router.post("/threads/{thread_id}/rewind")
def rewind_thread(thread_id: str, body: dict[str, Any] | None = None,
                  request: Request = None):
    """Rewind a job to an earlier checkpoint and run it again.

    Body::

        {"checkpoint": "cp-000003",
         "input": "a new brief",          # or a changed spec (dict)
         "by": "operator",
         "rerun": true}

    ``input`` is optional: without it the job is put back exactly as it
    was and runs again on the same brief.

    The response says what happened: which checkpoint was restored,
    which checkpoint holds the state that was there BEFORE the rewind
    (the way back), and what the re-run did.
    """
    thread = _scoped_thread(thread_id, request)
    payload = body or {}
    checkpoint_id = str(payload.get("checkpoint")
                        or payload.get("checkpoint_id") or "").strip()
    if not checkpoint_id:
        raise HTTPException(400, "checkpoint is required")
    new_input = payload.get("input")
    if new_input is None:
        new_input = payload.get("brief")
    by = str(payload.get("by") or "operator").strip() or "operator"
    want_rerun = bool(payload.get("rerun", True))

    company_id, job_id = _job_of(thread)
    if not job_id:
        raise HTTPException(
            409, "this job was never dispatched to a runtime; there is "
                 "nothing to rewind")
    root = _company_root(company_id)
    if root is None:
        raise HTTPException(
            409, f"the volume of company {company_id} is not on this disk")
    mod = _need_rewind()

    store = mod.CheckpointStore(root / "checkpoints")
    target = store.get(job_id, checkpoint_id)
    if target is None:
        raise HTTPException(404, f"no checkpoint {checkpoint_id} for this job")

    tasks = mod.TaskStore(root / "tasks.json")
    if tasks.get(job_id) is None:
        raise HTTPException(404, "this job is not in the runtime's task store")

    # RULE: the job leaves the live queue FIRST. The runtime is writing
    # to it right now; restoring files under a running job is how a job
    # gets corrupted.
    stop: dict[str, Any] = {"attempted": False, "ok": True,
                             "detail": "the job was not running"}
    if _job_is_live(root, job_id):
        from app.thread_dispatch import _retire_legacy_job
        stop = _retire_legacy_job(company_id, job_id)
        if not stop.get("ok"):
            raise HTTPException(
                409, "the job is still running; stop it before rewinding it")

    result = mod.rewind_job(store, tasks, job_id, checkpoint_id,
                             new_input=new_input, by=by, live=False)
    if not result.ok:
        status = {"unknown_checkpoint": 404, "unknown_task": 404,
                  "not_a_rewind": 409, "job_is_live": 409}.get(result.error, 500)
        raise HTTPException(status, result.message or "the rewind failed")

    # The thread's brief IS the job's input, so a rewind with a new
    # brief changes the input the job runs on.
    brief = _new_brief(new_input)
    with _bot_session() as s:
        row = _thread_row(s, thread_id)
        if row is not None:
            if brief:
                row.brief = brief
            # The job is runnable again.
            row.state = "open"
            row.brief_failure_reason = ""
            row.updated_at = datetime.now().timestamp()
            s.commit()

    rerun: dict[str, Any] = {"attempted": False, "ok": False,
                              "detail": "the re-run was not asked for"}
    if want_rerun:
        rerun = _rerun(company_id, thread, brief)

    return {
        "thread_id": thread_id,
        "company_id": company_id,
        "job_id": job_id,
        "rewound": True,
        "restored_from": result.restored_from,
        # The way back: the state that was there BEFORE this rewind is
        # a checkpoint of its own.
        "pre_rewind_checkpoint": result.pre_rewind_checkpoint,
        "checkpoint": target.summary(),
        "task": result.task,
        "input": result.input,
        "runtime_stop": stop,
        "rerun": rerun,
    }


# ---------------------------------------------------------------------------
# the re-run
# ---------------------------------------------------------------------------


def _new_brief(new_input: Any) -> str:
    """The new brief, if the operator gave one."""
    if isinstance(new_input, str):
        return new_input.strip()
    if isinstance(new_input, dict):
        for key in ("brief", "text"):
            value = new_input.get(key)
            if value:
                return str(value).strip()
    return ""


def _job_spec(thread: dict[str, Any], brief: str) -> dict[str, Any]:
    """The job spec the runtime is asked to run.

    This mirrors ``thread_dispatch.dispatch_thread_via_bot``: the brief
    is the job's input and the deliverable contract travels with it.
    """
    spec: dict[str, Any] = {"text": brief or thread.get("title") or ""}
    if thread.get("deliverable_filename"):
        spec["deliverable_filename"] = thread["deliverable_filename"]
    deliverable_spec = thread.get("deliverable_spec")
    if isinstance(deliverable_spec, str):
        try:
            deliverable_spec = json.loads(deliverable_spec)
        except Exception:  # noqa: BLE001
            deliverable_spec = {}
    if isinstance(deliverable_spec, dict) and deliverable_spec:
        spec["deliverable_spec"] = deliverable_spec
    return spec


def _rerun(company_id: str, thread: dict[str, Any], brief: str) -> dict[str, Any]:
    """Run the job again, in the company whose state was restored.

    The re-run goes to the SAME company: the state the rewind restored
    lives in that company's volume, so a re-run anywhere else would
    leave the restored job behind.
    """
    from app.db import Company, make_session

    with make_session() as s:
        legacy = s.query(Company).filter(Company.id == company_id).first()
    if not legacy:
        return {"attempted": True, "ok": False,
                "detail": f"company {company_id} is not on file"}
    base = (legacy.base_url or
            f"http://localhost:{legacy.container_port}").rstrip("/")
    url = f"{base}/api/jobs"
    body = {
        "title": thread.get("title") or "",
        "spec": _job_spec(thread, brief),
        "submitted_by": "v2-rewind",
    }
    try:
        req = urllib.request.Request(
            url,
            data=json.dumps(body).encode(),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=15) as r:
            resp = json.load(r)
    except urllib.error.HTTPError as e:
        return {"attempted": True, "ok": False,
                "detail": f"HTTP {e.code}: {e.reason}"}
    except Exception as e:  # noqa: BLE001
        return {"attempted": True, "ok": False,
                "detail": f"{type(e).__name__}: {e}"}

    new_job_id = resp.get("task_id") or ""
    if new_job_id:
        with _bot_session() as s:
            row = _thread_row(s, thread["id"])
            if row is not None:
                try:
                    row.legacy_job_id = new_job_id  # type: ignore[attr-defined]
                except Exception:  # noqa: BLE001
                    pass
                row.state = "awaiting_bot"
                row.updated_at = datetime.now().timestamp()
                s.commit()
    return {
        "attempted": True,
        "ok": True,
        "task_id": new_job_id,
        "company_id": company_id,
        "deduped": bool(resp.get("deduped")),
        "detail": "the job was sent to the runtime again",
    }


# ---------------------------------------------------------------------------
# small helpers
# ---------------------------------------------------------------------------


def _bot_session():
    from app.bot_models import get_bot_session
    return get_bot_session()


def _thread_row(session, thread_id: str):
    from app.bot_models import Thread
    return session.query(Thread).filter_by(id=thread_id).first()
