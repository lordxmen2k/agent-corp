"""Metrics: what actually happened, in a form a scraper can read.

v2.2.132. The control plane had a liveness probe and nothing else.
``GET /api/health`` said "ok". It could not say how many jobs shipped,
how many failed, how much was spent, how many threads were stuck, how
old the oldest unfinished job was, or whether a provider was throwing.
An operator found out about a broken deployment by looking at a
dashboard, and a Prometheus scrape had nothing to scrape.

Everything here counts REAL events:

* the counters are incremented where the event actually happens (a
  dispatch that returned a job id, a thread that changed state, a
  cancel that retired a job), and they are stored in the database, so
  they do not reset when the process restarts;
* the gauges are read from the tables at scrape time -- the spend from
  ``credit_account``, the thread states from ``thread`` -- so they are
  the state of the world, not a remembered number;
* a metric that cannot be read is reported as absent, never as zero.
  A zero would be a claim ("nothing happened") and a claim nobody
  measured is a lie.
"""
from __future__ import annotations

import json
import logging
import time
from typing import Any

from sqlalchemy import Float, String
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

log = logging.getLogger("agent-corp.metrics")


class MetricBase(DeclarativeBase):
    pass


class MetricCounter(MetricBase):
    """A durable counter.

    Keyed by (name, labels): the labels are a canonical JSON string so
    the same label set always produces the same key.
    """

    __tablename__ = "metric_counter"
    name: Mapped[str] = mapped_column(String(128), primary_key=True)
    labels: Mapped[str] = mapped_column(String(1024), primary_key=True,
                                         default="{}")
    value: Mapped[float] = mapped_column(Float, default=0.0)
    updated_at: Mapped[float] = mapped_column(Float, default=lambda: time.time())


# The metrics this control plane publishes, with the help text that
# says what each one counts.
METRIC_HELP: dict[str, tuple[str, str]] = {
    "agent_corp_jobs_dispatched_total": (
        "counter", "Jobs dispatched to a company runtime."),
    "agent_corp_jobs_delivered_total": (
        "counter", "Jobs that reached a delivered state."),
    "agent_corp_jobs_failed_total": (
        "counter", "Jobs that reached a failed state."),
    "agent_corp_jobs_cancelled_total": (
        "counter", "Jobs cancelled before they shipped."),
    "agent_corp_provider_errors_total": (
        "counter", "Failures whose reason named a provider problem."),
    "agent_corp_notifications_sent_total": (
        "counter", "Notifications delivered to the webhook endpoint."),
    "agent_corp_notifications_failed_total": (
        "counter", "Notification delivery attempts that failed."),
    "agent_corp_spend_credits": (
        "gauge", "Credits spent, in total."),
    "agent_corp_spend_credits_by_company": (
        "gauge", "Credits spent, per company."),
    "agent_corp_threads": (
        "gauge", "Threads by state."),
    "agent_corp_oldest_unfinished_job_age_seconds": (
        "gauge", "Age of the oldest job that has not finished."),
    "agent_corp_notifications_pending": (
        "gauge", "Notifications waiting in the outbox."),
    "agent_corp_spend_gate_blocked": (
        "gauge", "Whether the spend gate is closed for a company."),
}

# The states a job can be in that mean it is not running any more.
TERMINAL_THREAD_STATES = ("done", "failed", "abandoned", "cancelled")

# The runtime's own words. A provider failure is not a structured event
# anywhere in this codebase: the kernel turns a provider failure into a
# model response ("model call exception: ...", "minimax API key missing
# or invalid for ...") and that text ends up in the task's notes. So
# the control plane reads the runtime's words and counts the ones that
# name a provider problem. The rule is in ONE place, and a note that
# does not match it is not counted -- a job that failed because the
# worker gave up is not a provider error.
_PROVIDER_ERROR_PATTERNS = (
    "api key",
    "model call exception",
    "model chain exhausted",
    "rate limit",
    "too many requests",
    "quota",
    "insufficient credit",
    "provider error",
    "unauthorized",
    "forbidden",
)

_PROVIDER_NAMES = ("minimax", "openai", "anthropic", "google", "custom")


def classify_provider_error(text: Any) -> str | None:
    """The provider a failure names, or None when it names none.

    Returns the provider name when the text names a provider PROBLEM
    ("minimax API key missing or invalid" -> "minimax"), "unknown" when
    it names a provider problem without naming the provider, and None
    when the text is not about a provider at all.
    """
    if not text:
        return None
    low = str(text).lower()
    if not any(pattern in low for pattern in _PROVIDER_ERROR_PATTERNS):
        return None
    for provider in _PROVIDER_NAMES:
        if provider in low:
            return provider
    return "unknown"


_ENGINE_ID: int | None = None


def _ensure_tables(bind) -> None:
    global _ENGINE_ID
    engine_id = id(bind)
    if _ENGINE_ID != engine_id:
        MetricBase.metadata.create_all(bind)
        _ENGINE_ID = engine_id


def _session():
    from app.db import get_engine, make_session

    engine = get_engine()
    _ensure_tables(engine)
    return make_session()


def ensure_ready() -> None:
    """Create the counter table at boot, before any transaction is open."""
    from app.db import get_engine

    _ensure_tables(get_engine())


def _label_key(labels: dict[str, Any]) -> str:
    clean = {str(k): ("" if v is None else str(v)) for k, v in (labels or {}).items()}
    return json.dumps(clean, sort_keys=True, separators=(",", ":"))


def incr(name: str, value: float = 1.0, **labels: Any) -> None:
    """Count one event. Never raises.

    A counter that cannot be written is a counter that is missing, and
    a missing counter is logged -- it is never silently counted as a
    success.
    """
    try:
        key = _label_key(labels)
        with _session() as s:
            row = (s.query(MetricCounter)
                   .filter(MetricCounter.name == name,
                           MetricCounter.labels == key)
                   .first())
            if row is None:
                row = MetricCounter(name=name, labels=key, value=0.0,
                                    updated_at=time.time())
                s.add(row)
            row.value = float(row.value or 0.0) + float(value)
            row.updated_at = time.time()
            s.commit()
    except Exception as e:  # noqa: BLE001
        log.warning("metrics: could not increment %s: %s", name, e)


def counters() -> list[dict[str, Any]]:
    """Every counter, as a list of {name, labels, value}."""
    out: list[dict[str, Any]] = []
    try:
        with _session() as s:
            for row in s.query(MetricCounter).all():
                try:
                    labels = json.loads(row.labels or "{}")
                except Exception:  # noqa: BLE001
                    labels = {}
                out.append({
                    "name": row.name,
                    "labels": labels if isinstance(labels, dict) else {},
                    "value": float(row.value or 0.0),
                    "updated_at": row.updated_at,
                })
    except Exception as e:  # noqa: BLE001
        log.warning("metrics: could not read the counters: %s", e)
    out.sort(key=lambda c: (c["name"], json.dumps(c["labels"], sort_keys=True)))
    return out


def spend() -> dict[str, Any]:
    """The real spend: the sum of what every company has burned."""
    from app.db import CreditAccount, make_session

    result: dict[str, Any] = {"total": 0.0, "by_company": {}, "companies": 0}
    try:
        with make_session() as s:
            for row in s.query(CreditAccount).all():
                spent = float(row.total_spent or 0.0)
                result["total"] += spent
                result["by_company"][str(row.company_id)] = spent
                result["companies"] += 1
    except Exception as e:  # noqa: BLE001
        log.warning("metrics: could not read the spend: %s", e)
        result["error"] = str(e)
    return result


def threads() -> dict[str, Any]:
    """The threads: how many are in each state, and how old the oldest
    unfinished one is."""
    from app.bot_models import Thread, make_bot_session

    result: dict[str, Any] = {"by_state": {}, "total": 0,
                              "oldest_unfinished_age_seconds": None}
    try:
        with make_bot_session() as s:
            rows = s.query(Thread).all()
            by_state: dict[str, int] = {}
            oldest = None
            now = time.time()
            for row in rows:
                state = str(row.state or "unknown")
                by_state[state] = by_state.get(state, 0) + 1
                if state in TERMINAL_THREAD_STATES:
                    continue
                created = float(row.created_at or now)
                if oldest is None or created < oldest:
                    oldest = created
            result["by_state"] = by_state
            result["total"] = len(rows)
            if oldest is not None:
                result["oldest_unfinished_age_seconds"] = max(0.0, now - oldest)
    except Exception as e:  # noqa: BLE001
        log.warning("metrics: could not read the threads: %s", e)
        result["error"] = str(e)
    return result


def spend_gate() -> dict[str, Any]:
    """Which companies are over their floor."""
    from app import budget_gate
    from app.db import Company, make_session

    out: dict[str, Any] = {}
    try:
        with make_session() as s:
            ids = [c.id for c in s.query(Company).all()]
    except Exception as e:  # noqa: BLE001
        log.warning("metrics: could not read the companies: %s", e)
        return out
    for company_id in ids:
        try:
            decision = budget_gate.evaluate(company_id)
        except Exception as e:  # noqa: BLE001
            log.warning("metrics: could not evaluate the gate of %s: %s",
                        company_id, e)
            continue
        out[company_id] = decision
    return out


def snapshot() -> dict[str, Any]:
    """Everything the metrics endpoint publishes, as data."""
    from app import notify

    gates = spend_gate()
    return {
        "counters": counters(),
        "spend": spend(),
        "threads": threads(),
        "notifications_pending": notify.pending_count(),
        "spend_gate": gates,
        "collected_at": time.time(),
    }


def _escape(value: str) -> str:
    return (str(value).replace("\\", "\\\\")
            .replace('"', '\\"')
            .replace("\n", "\\n"))


def _render_labels(labels: dict[str, Any]) -> str:
    if not labels:
        return ""
    parts = [f'{k}="{_escape(labels[k])}"'
             for k in sorted(labels) if labels[k] != ""]
    if not parts:
        return ""
    return "{" + ",".join(parts) + "}"


def render_prometheus() -> str:
    """The Prometheus text exposition format (version 0.0.4)."""
    lines: list[str] = []
    data = snapshot()

    def emit(name: str, kind: str, help_text: str, samples: list[str]) -> None:
        if not samples:
            return
        lines.append(f"# HELP {name} {help_text}")
        lines.append(f"# TYPE {name} {kind}")
        lines.extend(samples)

    # -- counters ------------------------------------------------------
    grouped: dict[str, list[dict[str, Any]]] = {}
    for counter in data["counters"]:
        grouped.setdefault(counter["name"], []).append(counter)
    for name, rows in sorted(grouped.items()):
        kind, help_text = METRIC_HELP.get(name, ("counter", name))
        samples = [f"{name}{_render_labels(r['labels'])} {r['value']:g}"
                   for r in rows]
        emit(name, kind, help_text, samples)

    # -- spend ---------------------------------------------------------
    spend_data = data["spend"]
    samples = []
    per_company = []
    if "error" not in spend_data:
        samples.append(f"agent_corp_spend_credits {spend_data['total']:g}")
        for company_id, spent in sorted(spend_data["by_company"].items()):
            per_company.append(
                f'agent_corp_spend_credits_by_company{{company_id="{_escape(company_id)}"}} {spent:g}')
    emit("agent_corp_spend_credits", "gauge",
         METRIC_HELP["agent_corp_spend_credits"][1], samples)
    emit("agent_corp_spend_credits_by_company", "gauge",
         METRIC_HELP["agent_corp_spend_credits_by_company"][1], per_company)

    # -- threads -------------------------------------------------------
    thread_data = data["threads"]
    samples = []
    if "error" not in thread_data:
        for state, count in sorted(thread_data["by_state"].items()):
            samples.append(
                f'agent_corp_threads{{state="{_escape(state)}"}} {count:d}')
    emit("agent_corp_threads", "gauge",
         METRIC_HELP["agent_corp_threads"][1], samples)

    # -- the oldest unfinished job -------------------------------------
    age = thread_data.get("oldest_unfinished_age_seconds")
    samples = ([f"agent_corp_oldest_unfinished_job_age_seconds {age:g}"]
               if age is not None else [])
    emit("agent_corp_oldest_unfinished_job_age_seconds", "gauge",
         METRIC_HELP["agent_corp_oldest_unfinished_job_age_seconds"][1], samples)

    # -- notifications -------------------------------------------------
    emit("agent_corp_notifications_pending", "gauge",
         METRIC_HELP["agent_corp_notifications_pending"][1],
         [f"agent_corp_notifications_pending {data['notifications_pending']:d}"])

    # -- the spend gate ------------------------------------------------
    samples = []
    for company_id, decision in sorted(data["spend_gate"].items()):
        blocked = 1 if decision.get("blocked") else 0
        samples.append(
            f'agent_corp_spend_gate_blocked{{company_id="{_escape(company_id)}"}} {blocked:d}')
    emit("agent_corp_spend_gate_blocked", "gauge",
         METRIC_HELP["agent_corp_spend_gate_blocked"][1], samples)

    return "\n".join(lines) + "\n"
