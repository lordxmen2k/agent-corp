"""v2.2.133: a job can stop and ask the human a TYPED question.

LangGraph's headline primitive is the interrupt: a typed pause in the
middle of a run, where the graph stops at a named point, asks a human
a question, waits for a typed answer, and resumes. agent-corp had
human-in-the-loop, but it was stage-shaped -- an approvals queue, a
simulated customer, a free-text ping. The kernel could ask "may I do
this?", but it could not park a job at a named point and take a
STRUCTURED answer back.

These are the two routes that make that possible:

* ``GET  /api/v2/threads/{thread_id}/interrupts``
      the interrupts this job is waiting on;
* ``POST /api/v2/threads/{thread_id}/interrupts/{interrupt_id}/answer``
      answer one, and the job resumes.

The rules live in the kernel (``agentkernel.interrupts``), not here:
the answer is VALIDATED against the type the kernel declared, it is
accepted EXACTLY ONCE, and it is never coerced. This module answers
those refusals honestly -- a wrong type is a 400 that says what was
expected, a second answer is a 409 -- and it reports what the kernel
decided.

SCOPED, like every other thread route: a customer may read and answer
the interrupts of their OWN job and nobody else's. Somebody else's job
is a 404, not a 403 -- a 403 would tell the caller that the job exists,
which is exactly the thing a customer must not learn.
"""
from __future__ import annotations

import json
import logging
import os
from typing import Any

from fastapi import APIRouter, HTTPException, Request

log = logging.getLogger("agent-corp.v2132-interrupt")

router = APIRouter(prefix="/api/v2", tags=["v2.2.133"])


# --------------------------------------------------------------------------
# the scoping and the binding
# --------------------------------------------------------------------------

def _scope(thread_id: str, request: Any):
    """The thread, if the caller may see it.

    The scope check comes FIRST: a caller must not be able to learn
    anything about a job they do not own, not even that it exists.
    """
    from app import tenancy
    from app.bot_models import get_bot_session

    try:
        with get_bot_session() as s:
            principal = tenancy.resolve_principal(request)
            thread = tenancy.get_scoped_thread(s, thread_id, principal)
    except HTTPException:
        raise
    except Exception:  # noqa: BLE001
        # The scoping machinery is unavailable: refuse rather than serve
        # an unscoped route. An interrupt that cannot be scoped must not
        # be answered.
        log.exception("could not scope the interrupts of %s", str(thread_id)[:8])
        raise HTTPException(503, "cannot verify job ownership right now")
    return thread, principal


def _binding(thread_id: str, thread: Any) -> tuple[str, str]:
    """(legacy_company_id, legacy_task_id) for this thread."""
    from app.thread_activity import resolve_legacy_binding

    recorded = (getattr(thread, "legacy_job_id", "") or "").strip()
    legacy_id, task_id = resolve_legacy_binding(thread_id)
    return legacy_id, (task_id or recorded)


def _store(legacy_id: str):
    """The interrupt store of the company that runs this job.

    The store is the SAME file the kernel writes (``interrupts.json``
    next to the task store), so the kernel and this plane read one
    record. The path is resolved by the one place that knows the data
    layout.
    """
    from agentkernel.interrupts import InterruptStore
    from app.thread_activity import _resolve_legacy_file

    path = _resolve_legacy_file(legacy_id, "interrupts.json")
    if not os.path.exists(path):
        return None
    return InterruptStore(path)


def _waiting_marker(legacy_id: str, task_id: str) -> dict[str, Any] | None:
    """The kernel's own marker that this job is waiting.

    The interrupt record is the truth about the QUESTION; the task's
    marker is the truth about the JOB ("this job is waiting for THAT
    question"). Reading it is read-only: the control plane never writes
    the task store, because the kernel holds it in memory and would
    overwrite the change.
    """
    from app.thread_activity import _resolve_legacy_file

    path = _resolve_legacy_file(legacy_id, "tasks.json")
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return None
    for t in data.get("tasks", []) or []:
        if str(t.get("id") or "") != str(task_id):
            continue
        spec = t.get("spec")
        if not isinstance(spec, dict):
            return None
        marker = spec.get("interrupt")
        return marker if isinstance(marker, dict) else None
    return None


def _who(principal: Any) -> str:
    """Who answered, for the record."""
    if getattr(principal, "is_operator", False):
        return "operator"
    return "customer:%s" % (getattr(principal, "customer_id", "") or "")


def _company_base(legacy_id: str) -> str:
    """The base url of the company runtime, or "" when it is gone."""
    from app.db import Company, make_session

    try:
        with make_session() as s:
            legacy = s.query(Company).filter_by(id=legacy_id).first()
    except Exception:  # noqa: BLE001
        log.exception("could not find company %s", str(legacy_id)[:8])
        return ""
    if legacy is None:
        return ""
    return (legacy.base_url
            or f"http://localhost:{legacy.container_port}").rstrip("/")


# --------------------------------------------------------------------------
# the routes
# --------------------------------------------------------------------------

@router.get("/threads/{thread_id}/interrupts")
def list_interrupts(thread_id: str, request: Request = None):
    """The interrupts this job is waiting on.

    ``interrupts`` are the OPEN ones -- the questions that need an
    answer. ``answered`` are the ones that already got one, so the
    operator can find out what the human decided long after the job
    shipped.
    """
    thread, _principal = _scope(thread_id, request)
    legacy_id, task_id = _binding(thread_id, thread)
    if not legacy_id or not task_id:
        return {"thread_id": thread_id, "interrupts": [], "count": 0,
                "note": "this thread has no job yet"}
    store = _store(legacy_id)
    if store is None:
        return {"thread_id": thread_id, "task_id": task_id,
                "interrupts": [], "count": 0,
                "note": "this job has not raised an interrupt"}
    open_now = store.open_for(task_id)
    return {
        "thread_id": thread_id,
        "task_id": task_id,
        "interrupts": [i.to_dict() for i in open_now],
        "count": len(open_now),
        "answered": [i.to_dict() for i in store.answered_for(task_id)],
        "waiting": _waiting_marker(legacy_id, task_id),
    }


@router.post("/threads/{thread_id}/interrupts/{interrupt_id}/answer")
async def answer_interrupt(thread_id: str, interrupt_id: str,
                            body: dict[str, Any], request: Request = None):
    """Answer an interrupt. The job resumes.

    The body is the TYPED value: ``{"value": ...}``. The kernel checks
    it against the type it declared, so ``{"value": "42"}`` for a
    number is refused (the string "42" is not the number 42), and
    ``{"value": "ship it"}`` for a closed set is refused unless it is
    one of the choices.

    Two refusals, and they are different:

    * a wrong type -> 400, and the interrupt stays OPEN;
    * a second answer -> 409. An interrupt is answered exactly once.

    The answer is recorded durably FIRST and the job is resumed after,
    so a runtime that is down does not lose the answer: the kernel
    picks it up on its next wake.
    """
    from agentkernel.interrupts import (InterruptAlreadyAnswered,
                                         InterruptError,
                                         InterruptTypeMismatch,
                                         answer_interrupt as _answer)

    thread, principal = _scope(thread_id, request)
    legacy_id, task_id = _binding(thread_id, thread)
    if not legacy_id or not task_id:
        raise HTTPException(409, "this thread has no job to answer")
    payload = body or {}
    if "value" not in payload:
        raise HTTPException(400, "the answer needs a 'value'")
    store = _store(legacy_id)
    if store is None:
        raise HTTPException(404, "interrupt not found")
    found = store.get(interrupt_id)
    if found is None or found.task_id != task_id:
        # Not this thread's interrupt: the caller must not learn that
        # it exists.
        raise HTTPException(404, "interrupt not found")

    by = _who(principal)
    try:
        answered = _answer(store, interrupt_id, payload["value"], by=by)
    except InterruptAlreadyAnswered as e:
        raise HTTPException(409, str(e))
    except InterruptTypeMismatch as e:
        raise HTTPException(400, str(e))
    except InterruptError as e:
        raise HTTPException(400, str(e))

    # The RESUME. The answer is durable; this tells the running company
    # to carry on with it. The runtime's question channel is the one
    # door into the company bus from outside, and it puts the answer in
    # front of the CEO that owns the job.
    resumed = False
    resume_note = ""
    base = _company_base(legacy_id)
    if not base:
        resume_note = "this job has no running company to resume"
    else:
        import httpx

        text = ("the human answered the question %r: %s"
                % (answered.key,
                   json.dumps(answered.answer, ensure_ascii=False)))
        try:
            async with httpx.AsyncClient(timeout=60.0) as client:
                r = await client.post(f"{base}/api/tasks/{task_id}/changes",
                                      json={
                                          "text": text,
                                          "kind": "question",
                                          "requested_by": by,
                                          "target": "",
                                      })
            if r.status_code >= 400:
                resume_note = ("the company runtime refused the resume: %s"
                               % str(r.text)[:400])
            else:
                resumed = True
        except Exception as e:  # noqa: BLE001
            # The answer IS recorded. The job picks it up when the
            # company is back; saying so is better than pretending the
            # answer was lost.
            resume_note = "the company runtime is unreachable: %s" % e
    return {
        "thread_id": thread_id,
        "task_id": task_id,
        "interrupt": answered.to_dict(),
        "answer": answered.answer,
        "answered_by": answered.answered_by,
        "resumed": resumed,
        "resume_note": resume_note,
    }
