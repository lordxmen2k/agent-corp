"""v2.2.133: the trace of a job -- one span per model call, one per tool call.

The dashboard could show that a job ran and what it produced.
It could not show WHY: there was no record of which model answered, how
many tokens that cost, how long it took, or which tool call failed.
LangSmith and LangGraph have that record; we did not.

The kernel writes the spans (see ``agentkernel.tracing``). This module
reads them and hands them to the dashboard.

Two routes:

* ``GET /api/v2/threads/{thread_id}/trace`` -- the trace of one job,
  oldest span first;
* ``GET /api/v2/traces/{span_id}``          -- one span, if it belongs to
  a job the caller may see.

SCOPING. Both routes are scoped the way every other thread route is
(``tenancy.resolve_principal`` + ``tenancy.get_scoped_thread``): a
customer sees their own job's trace and nobody else's. Somebody else's
job is a 404, not a 403 -- a 403 would tell the caller that the job
EXISTS, which is exactly what a customer must not learn.
"""
from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, HTTPException, Request

log = logging.getLogger("agent-corp.v2132-trace")

router = APIRouter(prefix="/api/v2", tags=["v2.2.133 trace"])


def _principal_and_thread(request: Request, thread_id: str):
    """The caller, and the thread -- if the caller may see it."""
    from app import tenancy
    from app.bot_models import get_bot_session

    with get_bot_session() as s:
        principal = tenancy.resolve_principal(request)
        tenancy.get_scoped_thread(s, thread_id, principal)
    return principal


@router.get("/threads/{thread_id}/trace")
def thread_trace(thread_id: str, request: Request = None):
    """The trace of one job: a span per model call, a span per tool call.

    Scoped: a customer sees their own job's trace and nobody else's.
    Somebody else's job is a 404, not a 403.
    """
    _principal_and_thread(request, thread_id)

    from app.thread_activity import (attributed_spans, resolve_legacy_binding,
                                     unattributed_spans)

    legacy_id, task_id = resolve_legacy_binding(thread_id)
    return {
        "thread_id": thread_id,
        "legacy_company_id": legacy_id,
        "legacy_task_id": task_id,
        "spans": attributed_spans(legacy_id, task_id),
        # The spans of the company whose job is not known yet. They are
        # facts, but they are not part of THIS job, so they are labelled.
        "unattributed_spans": unattributed_spans(legacy_id),
    }


@router.get("/traces/{span_id}")
def one_trace(span_id: str, request: Request = None):
    """One span, in detail.

    The span is looked for in the caller's OWN jobs only, so a span
    that belongs to somebody else's job is a 404.
    """
    from app import tenancy
    from app.bot_models import get_bot_session
    from app.thread_activity import find_span

    with get_bot_session() as s:
        principal = tenancy.resolve_principal(request)
        thread_ids = sorted(tenancy.visible_thread_ids(s, principal))
    span = find_span(span_id, thread_ids)
    if span is None:
        raise HTTPException(404, "span not found")
    return span
