"""The SPEND GATE -- credits were measured, and now they are ENFORCED.

v2.2.132. Before this, the control plane knew exactly how much a
company had spent: ``GET /api/companies/{id}/meter`` reads
``<volume>/meter.json`` and lazily syncs the burn into the
``credit_account`` row. And then it did NOTHING with the number. A job
that ran away kept running -- the meter went up, the dashboard went up,
and the money kept going out. A meter is a report, not a brake.

This module is the brake.

THE RULE
--------
A company whose credit balance is at or below its floor does not get
NEW work. The floor is a credit amount (not a percentage), it is
per company, and it defaults to zero: with nothing configured, a
company that has spent its balance stops getting work, which is the
only floor that is safe by default. ``AGENT_CORP_SPEND_FLOOR`` sets
the default floor for every company that has no policy of its own.

THE PLACES IT IS ENFORCED
-------------------------
1. ``thread_dispatch.dispatch_thread_via_bot`` -- a v2 job is not
   handed to a company runtime that is over its floor.
2. ``main.submit_job`` -- the v0.8 job path, same rule.
3. ``enforce_company`` -- the in-flight sweep: a gate that only stops
   NEW work leaves the runaway running, and the runaway is the
   expensive one.

IN FLIGHT WORK
--------------
``stop_in_flight`` retires the running job in the company runtime (the
one real way to stop a job that is already running) and moves the
thread to the terminal ``cancelled`` state. A job stopped by the gate
is not a failed job and it is not an abandoned job: it was CANCELLED,
and the reason it was cancelled is recorded on the thread.

WHAT THIS MODULE NEVER DOES
----------------------------
It never invents a balance. A company with no credit account has no
measured balance, so the decision says ``balance: null`` and says why,
instead of pretending the balance is zero.
"""
from __future__ import annotations

import json
import logging
import os
import time
from pathlib import Path
from typing import Any

from sqlalchemy import Boolean, Float, String, Text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

log = logging.getLogger("agent-corp.budget-gate")

# The floor is a CREDIT amount. ``AGENT_CORP_SPEND_FLOOR`` sets the
# default floor for every company without a policy of its own.
FLOOR_ENV_VAR = "AGENT_CORP_SPEND_FLOOR"

# A job in one of these states is FINISHED. A finished job is not
# dispatched, not cancelled, and not counted as unfinished.
TERMINAL_THREAD_STATES = ("done", "failed", "abandoned", "cancelled")


class GateBase(DeclarativeBase):
    pass


class SpendPolicy(GateBase):
    """The per-company spend floor.

    Its own table (not a column on ``credit_account``) so the gate can
    be changed without touching the balance it reads, and so the
    policy survives a balance reset.
    """

    __tablename__ = "spend_policy"
    company_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    floor: Mapped[float] = mapped_column(Float, default=0.0)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    reason: Mapped[str] = mapped_column(Text, default="")
    blocked_at: Mapped[float | None] = mapped_column(Float, nullable=True)
    updated_at: Mapped[float] = mapped_column(Float, default=lambda: time.time())


_ENGINE_ID: int | None = None


def _ensure_tables(bind) -> None:
    """Create the gate's table the first time it is used.

    The bind can be the engine or a connection, so the table is
    created on the SAME database the caller's session is on -- a gate
    that reads a table it never created is a gate that crashes.
    """
    global _ENGINE_ID
    engine_id = id(bind)
    if _ENGINE_ID != engine_id:
        GateBase.metadata.create_all(bind)
        _ENGINE_ID = engine_id


def _session():
    """A session on the control-plane database, with the gate's own
    table created the first time it is used."""
    from app.db import get_engine, make_session

    engine = get_engine()
    _ensure_tables(engine)
    return make_session()


def ensure_ready() -> None:
    """Create the gate's table.

    Called at boot, before any transaction is open, so that the first
    request never has to create a table while it is holding one.
    """
    from app.db import get_engine

    _ensure_tables(get_engine())


def default_floor() -> float:
    """The floor a company uses when it has no policy of its own."""
    raw = (os.environ.get(FLOOR_ENV_VAR) or "").strip()
    if not raw:
        return 0.0
    try:
        return float(raw)
    except ValueError:
        log.warning("spend gate: %s=%r is not a number; using 0",
                    FLOOR_ENV_VAR, raw)
        return 0.0


def policy(company_id: str, session=None) -> dict[str, Any]:
    """The policy for one company (never None -- a company without a
    policy gets the default floor)."""
    own = session is None
    s = session or _session()
    try:
        _ensure_tables(s.connection())
        row = s.query(SpendPolicy).filter_by(company_id=company_id).first()
        if row is None:
            return {
                "company_id": company_id,
                "floor": default_floor(),
                "enabled": True,
                "reason": "",
                "blocked_at": None,
                "updated_at": None,
                "source": "default",
            }
        return {
            "company_id": company_id,
            "floor": float(row.floor),
            "enabled": bool(row.enabled),
            "reason": row.reason or "",
            "blocked_at": row.blocked_at,
            "updated_at": row.updated_at,
            "source": "policy",
        }
    finally:
        if own:
            s.close()


def set_policy(company_id: str, floor: float | None = None,
               enabled: bool | None = None, reason: str | None = None,
               session=None) -> dict[str, Any]:
    """Set (or change) the spend floor for one company."""
    own = session is None
    s = session or _session()
    try:
        _ensure_tables(s.connection())
        row = s.query(SpendPolicy).filter_by(company_id=company_id).first()
        if row is None:
            row = SpendPolicy(company_id=company_id)
            s.add(row)
        if floor is not None:
            row.floor = float(floor)
        if enabled is not None:
            row.enabled = bool(enabled)
        if reason is not None:
            row.reason = str(reason)
        row.updated_at = time.time()
        s.commit()
    finally:
        if own:
            s.close()
    return policy(company_id)


def refresh_credit(company_id: str, session=None,
                   sync: bool = True) -> dict[str, Any]:
    """Read the REAL burn from the company's meter and sync it into
    the credit account.

    This is the same lazy sync the meter endpoint does -- one reader,
    so the gate and the dashboard can never disagree about what a
    company has spent. It reports what it found; it never invents a
    number it did not read.

    ``sync=False`` skips the meter read and reports the account as it
    stands, which is what a caller wants when the meter has already
    been read in this request.
    """
    from app.db import Company, CreditAccount

    own = session is None
    s = session or _session()
    try:
        _ensure_tables(s.connection())
        company = s.query(Company).filter_by(id=company_id).first()
        account = s.query(CreditAccount).filter_by(company_id=company_id).first()

        snapshot: dict[str, Any] = {}
        metered: float | None = None
        if sync and company is not None and company.volume_path:
            meter_path = Path(company.volume_path) / "meter.json"
            if meter_path.exists():
                try:
                    loaded = json.loads(meter_path.read_text(encoding="utf-8"))
                    if isinstance(loaded, dict):
                        snapshot = loaded
                except Exception as e:  # noqa: BLE001
                    log.warning("spend gate: meter.json of %s is unreadable: %s",
                                company_id, e)
            raw = snapshot.get("credits")
            if raw is not None:
                try:
                    metered = float(raw)
                except (TypeError, ValueError):
                    metered = None

        if account is not None and metered is not None:
            if abs(float(account.total_spent) - metered) > 0.0001:
                account.total_spent = metered
                account.current_balance = max(
                    0.0, float(account.starting_balance) - metered)
                account.updated_at = time.time()
                s.commit()

        return {
            "company_id": company_id,
            "starting": float(account.starting_balance) if account else None,
            "current": float(account.current_balance) if account else None,
            "spent": float(account.total_spent) if account else None,
            "meter_credits": metered,
            "has_account": account is not None,
            "source": ("meter" if metered is not None
                       else ("credit_account" if account else "none")),
        }
    finally:
        if own:
            s.close()


def evaluate(company_id: str, session=None, refresh: bool = True) -> dict[str, Any]:
    """The gate decision for one company.

    ``blocked`` is True when the company is at or below its floor. The
    reason says which number was compared with which floor, so an
    operator can see WHY the gate is closed without reading the code.
    """
    pol = policy(company_id, session=session)
    credit = refresh_credit(company_id, session=session, sync=refresh)
    balance = credit["current"]
    floor = float(pol["floor"])
    blocked = False
    reason = ""
    if not pol["enabled"]:
        reason = f"the spend gate is disabled for company {company_id}"
    elif balance is None:
        reason = (f"company {company_id} has no credit account on file, "
                  "so there is no measured balance to enforce")
    elif balance <= floor:
        blocked = True
        reason = (f"company {company_id} is at or below its spend floor: "
                  f"balance {balance:g} <= floor {floor:g}")
        if pol["reason"]:
            reason = f"{reason} ({pol['reason']})"
    return {
        "company_id": company_id,
        "allowed": not blocked,
        "blocked": blocked,
        "reason": reason,
        "balance": balance,
        "floor": floor,
        "spent": credit["spent"],
        "starting": credit["starting"],
        "enabled": bool(pol["enabled"]),
        "source": credit["source"],
        "checked_at": time.time(),
    }


def enforce(company_id: str, session=None) -> dict[str, Any]:
    """Raise when the company is over its floor.

    This is the ONE place that refuses new work, so every caller
    refuses for the same reason and says the same thing.
    """
    from fastapi import HTTPException

    decision = evaluate(company_id, session=session)
    if decision["blocked"]:
        raise HTTPException(402, decision["reason"])
    return decision


def stop_in_flight(company_id: str, reason: str, session=None) -> dict[str, Any]:
    """Stop the jobs this company is ALREADY running.

    A gate that only stops new work leaves the runaway running, and the
    runaway is the expensive one. So the gate also cancels what is in
    flight: the runtime's job is retired (the one real way to stop a
    running job) and the thread moves to the terminal ``cancelled``
    state with the reason recorded.
    """
    from app.bot_models import Thread, make_bot_session
    from app.thread_dispatch import cancel_thread

    candidates: list[tuple[str, str]] = []
    try:
        with make_bot_session() as bs:
            for row in bs.query(Thread).all():
                if row.state in TERMINAL_THREAD_STATES:
                    continue
                bound = any(
                    isinstance(b, str) and b == f"legacy:{company_id}"
                    for b in (row.assigned_bots or [])
                )
                if bound:
                    candidates.append((row.id, row.state))
    except Exception as e:  # noqa: BLE001
        log.warning("spend gate: could not read the threads of %s: %s",
                    company_id, e)
        return {"company_id": company_id, "stopped": [], "errors": [
            {"error": f"could not read the threads: {e}"}]}

    stopped: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    for thread_id, state in candidates:
        try:
            result = cancel_thread(thread_id, reason=reason, by="spend_gate")
            stopped.append({"thread_id": thread_id, "from": state,
                            "state": result.get("state")})
        except Exception as e:  # noqa: BLE001
            errors.append({"thread_id": thread_id, "error": str(e)})
    return {"company_id": company_id, "stopped": stopped, "errors": errors}


def enforce_company(company_id: str, session=None,
                    stop: bool = True) -> dict[str, Any]:
    """Evaluate the gate and, when it is closed, stop the work in flight."""
    decision = evaluate(company_id, session=session)
    if decision["blocked"] and stop:
        decision["in_flight"] = stop_in_flight(
            company_id, decision["reason"], session=session)
    return decision


def enforce_all() -> dict[str, Any]:
    """The periodic sweep: every company, gated.

    Returns a summary of what was closed and what it stopped. It never
    raises -- a gate that takes the control plane down is worse than a
    gate that does not run.
    """
    from app.db import Company, make_session

    summary: dict[str, Any] = {"checked": 0, "blocked": [], "stopped": []}
    try:
        with make_session() as s:
            ids = [c.id for c in s.query(Company).all()]
    except Exception as e:  # noqa: BLE001
        log.warning("spend gate: could not read the companies: %s", e)
        return summary
    for company_id in ids:
        try:
            decision = enforce_company(company_id)
        except Exception as e:  # noqa: BLE001
            log.warning("spend gate: %s could not be evaluated: %s",
                        company_id, e)
            continue
        summary["checked"] += 1
        if decision.get("blocked"):
            summary["blocked"].append({"company_id": company_id,
                                       "reason": decision.get("reason")})
            stopped = (decision.get("in_flight") or {}).get("stopped") or []
            summary["stopped"].extend(stopped)
    return summary
