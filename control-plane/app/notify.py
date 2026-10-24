"""Outbound notifications: the customer finds out that the job shipped.

v2.2.132. There was no outbound notification of any kind. Nothing told
a customer a job was ready, so "did my job finish?" was answered by
looking at a screen, and a job that failed in the middle of the night
was found out about in the morning.

This is a DURABLE OUTBOX.

AT LEAST ONCE
-------------
A notification is written to the database BEFORE anything is sent. The
row is committed, and only then does the flusher try to reach the
endpoint. So:

* a crash between the commit and the send leaves the row pending, and
  the next flush sends it -- the notification is not lost;
* a crash after the send and before the row is marked leaves the row
  pending, and it is sent AGAIN -- so the receiver can see the same
  delivery twice.

That is at-least-once, and every delivery carries a ``delivery_id``
(the outbox row id) plus the ``X-Agent-Corp-Delivery`` header, so a
receiver can de-duplicate. It is never at-most-once: a delivery that
was never made is not a delivery.

A send that fails is not dropped either. The row keeps its place in the
queue, the attempt is counted, the error is recorded, and the next
attempt is scheduled with a capped backoff -- so an endpoint that is
down for an hour still gets the notification.

NEVER BLOCKING
--------------
The shipping path only WRITES a row. The HTTP call happens in a
background flusher, so a webhook endpoint that hangs, refuses the
connection or times out cannot stop a job from shipping, and cannot
stop the dashboard from working. The worst a broken endpoint can do is
grow the outbox, which is exactly what an outbox is for.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import time
import urllib.error
import urllib.request
import uuid
from typing import Any

from sqlalchemy import (
    Boolean, Float, Integer, JSON, String, Text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

log = logging.getLogger("agent-corp.notify")

# Where the webhook lives when nothing was configured through the API.
WEBHOOK_ENV_VAR = "AGENT_CORP_WEBHOOK_URL"

# The backoff between attempts, capped: a broken endpoint is retried
# for ever, but not in a tight loop.
BACKOFF_BASE_SECONDS = 2.0
BACKOFF_MAX_SECONDS = 300.0


class NotifyBase(DeclarativeBase):
    pass


class NotifyConfig(NotifyBase):
    """The webhook configuration. One row (id=1)."""

    __tablename__ = "notify_config"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    url: Mapped[str] = mapped_column(String(512), default="")
    secret: Mapped[str] = mapped_column(Text, default="")
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    updated_at: Mapped[float] = mapped_column(Float, default=lambda: time.time())


class NotificationOutbox(NotifyBase):
    """One notification, durably, until it has been delivered."""

    __tablename__ = "notification_outbox"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    event: Mapped[str] = mapped_column(String(64), default="")
    company_id: Mapped[str] = mapped_column(String(64), default="")
    thread_id: Mapped[str] = mapped_column(String(64), default="")
    job_id: Mapped[str] = mapped_column(String(64), default="")
    endpoint: Mapped[str] = mapped_column(String(512), default="")
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(16), default="pending")
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    last_error: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[float] = mapped_column(Float, default=lambda: time.time())
    updated_at: Mapped[float] = mapped_column(Float, default=lambda: time.time())
    delivered_at: Mapped[float | None] = mapped_column(Float, nullable=True)
    next_attempt_at: Mapped[float] = mapped_column(Float, default=lambda: time.time())


_ENGINE_ID: int | None = None


def _ensure_tables(bind) -> None:
    global _ENGINE_ID
    engine_id = id(bind)
    if _ENGINE_ID != engine_id:
        NotifyBase.metadata.create_all(bind)
        _ENGINE_ID = engine_id


def _session():
    from app.db import get_engine, make_session

    engine = get_engine()
    _ensure_tables(engine)
    return make_session()


def ensure_ready() -> None:
    """Create the outbox tables at boot, before any transaction is open."""
    from app.db import get_engine

    _ensure_tables(get_engine())


def config(session=None) -> dict[str, Any]:
    """The webhook configuration: where to send, and whether to send."""
    own = session is None
    s = session or _session()
    try:
        _ensure_tables(s.connection())
        row = s.query(NotifyConfig).filter_by(id=1).first()
        env_url = (os.environ.get(WEBHOOK_ENV_VAR) or "").strip()
        if row is None:
            return {
                "url": env_url,
                "enabled": True,
                "secret_set": False,
                "updated_at": None,
                "source": "environment" if env_url else "unset",
            }
        return {
            "url": (row.url or env_url),
            "enabled": bool(row.enabled),
            "secret_set": bool(row.secret),
            "updated_at": row.updated_at,
            "source": "config",
        }
    finally:
        if own:
            s.close()


def set_config(url: str | None = None, enabled: bool | None = None,
               secret: str | None = None, session=None) -> dict[str, Any]:
    """Configure the webhook endpoint.

    The secret is a signing key: the flusher sends
    ``X-Agent-Corp-Signature`` = hex HMAC-SHA256 of the body, so the
    receiver can tell the delivery is really from this control plane.
    The secret is never returned.
    """
    own = session is None
    s = session or _session()
    try:
        _ensure_tables(s.connection())
        row = s.query(NotifyConfig).filter_by(id=1).first()
        if row is None:
            row = NotifyConfig(id=1, url="", secret="", enabled=True)
            s.add(row)
        if url is not None:
            row.url = str(url).strip()
        if enabled is not None:
            row.enabled = bool(enabled)
        if secret is not None:
            row.secret = str(secret)
        row.updated_at = time.time()
        s.commit()
    finally:
        if own:
            s.close()
    return config()


def _endpoint(session=None) -> str:
    cfg = config(session=session)
    if not cfg.get("enabled"):
        return ""
    return str(cfg.get("url") or "").strip()


def enqueue(event: str, payload: dict[str, Any], company_id: str = "",
            thread_id: str = "", job_id: str = "") -> str | None:
    """Record a notification in the outbox. Returns its delivery id.

    It NEVER raises. A notification that cannot be recorded must not
    take the shipping path down with it -- the failure is logged and
    the job still ships.
    """
    try:
        delivery_id = uuid.uuid4().hex
        with _session() as s:
            body = {
                "event": event,
                "delivery_id": delivery_id,
                "occurred_at": time.time(),
                "data": payload or {},
            }
            s.add(NotificationOutbox(
                id=delivery_id,
                event=event,
                company_id=company_id or "",
                thread_id=thread_id or "",
                job_id=job_id or "",
                endpoint=_endpoint(session=s),
                payload=body,
                status="pending",
                attempts=0,
                last_error="",
                created_at=time.time(),
                updated_at=time.time(),
                delivered_at=None,
                next_attempt_at=time.time(),
            ))
            s.commit()
        return delivery_id
    except Exception as e:  # noqa: BLE001
        log.warning("notify: could not enqueue %s: %s", event, e)
        return None


def _backoff(attempts: int) -> float:
    return min(BACKOFF_MAX_SECONDS, BACKOFF_BASE_SECONDS * (2 ** max(0, attempts - 1)))


def _post(url: str, body: dict[str, Any], timeout: float,
          secret: str = "") -> tuple[bool, str]:
    """POST the notification. Returns (delivered, detail). Never raises."""
    try:
        data = json.dumps(body).encode("utf-8")
        headers = {
            "Content-Type": "application/json",
            "X-Agent-Corp-Event": str(body.get("event") or ""),
            "X-Agent-Corp-Delivery": str(body.get("delivery_id") or ""),
        }
        if secret:
            headers["X-Agent-Corp-Signature"] = hmac.new(
                secret.encode("utf-8"), data, hashlib.sha256).hexdigest()
        req = urllib.request.Request(url, data=data, headers=headers,
                                     method="POST")
        with urllib.request.urlopen(req, timeout=timeout) as r:
            code = int(getattr(r, "status", 200) or 200)
            if 200 <= code < 300:
                return True, f"HTTP {code}"
            return False, f"HTTP {code}"
    except urllib.error.HTTPError as e:
        return False, f"HTTP {e.code}: {e.reason}"
    except Exception as e:  # noqa: BLE001
        return False, f"{type(e).__name__}: {e}"


def flush(limit: int = 25, timeout: float = 5.0) -> dict[str, Any]:
    """Send what is due. Never raises.

    A delivery that fails stays in the queue with the error recorded,
    so nothing is lost: the next flush tries again.
    """
    from app import metrics as metrics_mod

    result = {"sent": 0, "failed": 0, "skipped": 0}
    try:
        with _session() as s:
            now = time.time()
            rows = (s.query(NotificationOutbox)
                    .filter(NotificationOutbox.status == "pending",
                            NotificationOutbox.next_attempt_at <= now)
                    .order_by(NotificationOutbox.created_at.asc())
                    .limit(max(1, int(limit)))
                    .all())
            secret_row = s.query(NotifyConfig).filter_by(id=1).first()
            secret = (secret_row.secret if secret_row else "") or ""
            # The endpoint is CONFIGURATION, not part of the message: a
            # notification that was queued before the webhook was set
            # up still goes out once it is.
            current_url = _endpoint(session=s)
            for row in rows:
                if not row.endpoint and current_url:
                    row.endpoint = current_url
                if not row.endpoint:
                    # Nowhere to send it yet. It stays in the queue: when
                    # an endpoint is configured, the notification is sent.
                    row.next_attempt_at = time.time() + 60.0
                    row.updated_at = time.time()
                    result["skipped"] += 1
                    continue
                delivered, detail = _post(row.endpoint, row.payload or {},
                                          timeout=timeout, secret=secret)
                row.attempts = int(row.attempts or 0) + 1
                row.updated_at = time.time()
                if delivered:
                    row.status = "sent"
                    row.delivered_at = time.time()
                    row.last_error = ""
                    result["sent"] += 1
                else:
                    row.last_error = str(detail)[:2000]
                    row.next_attempt_at = time.time() + _backoff(row.attempts)
                    result["failed"] += 1
            s.commit()
    except Exception as e:  # noqa: BLE001
        log.warning("notify: the flush failed: %s", e)
        return result
    if result["sent"]:
        metrics_mod.incr("agent_corp_notifications_sent_total",
                         float(result["sent"]))
    if result["failed"]:
        metrics_mod.incr("agent_corp_notifications_failed_total",
                         float(result["failed"]))
    return result


def outbox(limit: int = 50, status: str | None = None) -> list[dict[str, Any]]:
    """What is in the outbox -- what was dispatched, and what is still
    waiting. The payload is included: it is the notification."""
    rows: list[dict[str, Any]] = []
    try:
        with _session() as s:
            q = s.query(NotificationOutbox)
            if status:
                q = q.filter(NotificationOutbox.status == status)
            for row in (q.order_by(NotificationOutbox.created_at.desc())
                        .limit(max(1, int(limit))).all()):
                rows.append({
                    "id": row.id,
                    "event": row.event,
                    "company_id": row.company_id,
                    "thread_id": row.thread_id,
                    "job_id": row.job_id,
                    "endpoint": row.endpoint,
                    "payload": row.payload,
                    "status": row.status,
                    "attempts": int(row.attempts or 0),
                    "last_error": row.last_error,
                    "created_at": row.created_at,
                    "updated_at": row.updated_at,
                    "delivered_at": row.delivered_at,
                    "next_attempt_at": row.next_attempt_at,
                })
    except Exception as e:  # noqa: BLE001
        log.warning("notify: could not read the outbox: %s", e)
    return rows


def pending_count() -> int:
    """How many notifications are still waiting to go out."""
    try:
        with _session() as s:
            return int(s.query(NotificationOutbox)
                       .filter(NotificationOutbox.status == "pending")
                       .count())
    except Exception as e:  # noqa: BLE001
        log.warning("notify: could not count the outbox: %s", e)
        return 0
