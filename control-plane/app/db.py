"""SQLAlchemy models for the control plane.

Single SQLite database, WAL mode. The schema covers:
- user (singleton — God Mode, no auth)
- company (id, name, tagline, type, status, volume_path, network_alias)
- company_model (link table: which models each company has access to)
- company_persona (link table: personas the customer sim will use)
- credit_account (per-company balance, used to track burn)
- viability_report (CEO-generated structured output at company creation)
- job_ledger (mirror of retired jobs for the cross-company log)
"""
from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path
from typing import Any

from sqlalchemy import (
    JSON, BigInteger, Boolean, Column, DateTime, Float, ForeignKey,
    Integer, LargeBinary, String, Text, create_engine, text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, relationship, scoped_session, sessionmaker


def default_data_dir() -> Path:
    return Path(os.environ.get("AGENT_CORP_DATA", "/tmp/agent-corp-data/control-plane"))


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "user"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    display_name: Mapped[str] = mapped_column(String(128), default="owner")
    created_at: Mapped[float] = mapped_column(Float, default=lambda: datetime.now().timestamp())


class Company(Base):
    __tablename__ = "company"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(128))
    tagline: Mapped[str] = mapped_column(String(256), default="")
    type: Mapped[str] = mapped_column(String(64), default="marketing_agency")
    status: Mapped[str] = mapped_column(String(32), default="starting")  # starting, running, paused, stopped, deleted
    volume_path: Mapped[str] = mapped_column(String(512))
    network_alias: Mapped[str] = mapped_column(String(128))
    container_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    container_port: Mapped[int] = mapped_column(Integer, default=7000)
    # v0.8.4: the URL the control plane uses to reach this company.
    # - docker mode: f"http://{network_alias}:{container_port}"
    # - subprocess mode: f"http://localhost:{container_port}"
    # Set at spawn time by docker_ops.spawn_company_container. Used by
    # the WebSocket proxy and the HTTP proxy in app.main so the dashboard
    # (and the control plane itself) never have to guess how to reach
    # the company from the host or from inside a container.
    base_url: Mapped[str] = mapped_column(String(256), default="")
    # v0.8.8: when this company has been replaced by a recreated
    # one (status='superseded'), this points to the new company's
    # id. The dashboard uses it to show "Replaced by <new>" instead
    # of a broken empty panel.
    replaced_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    personas: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    guardrails: Mapped[list[str]] = mapped_column(JSON, default=list)
    # v2.2.357. THE COMPANY'S STANDING POLICY. True means this company
    # never puts a job in "declined": it accepts every brief it is given.
    #
    # This column is the CONTROL PLANE's copy. The kernel reads the same
    # fact from the company's own company.json, so PATCH keeps the two in
    # step -- one company, one set of facts, no second copy to drift.
    never_decline: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("0"))
    created_at: Mapped[float] = mapped_column(Float, default=lambda: datetime.now().timestamp())
    updated_at: Mapped[float] = mapped_column(Float, default=lambda: datetime.now().timestamp())

    models: Mapped[list["CompanyModel"]] = relationship(back_populates="company", cascade="all, delete-orphan")
    viability: Mapped["ViabilityReport | None"] = relationship(back_populates="company", uselist=False, cascade="all, delete-orphan")
    credit: Mapped["CreditAccount | None"] = relationship(back_populates="company", uselist=False, cascade="all, delete-orphan")


class CompanyModel(Base):
    __tablename__ = "company_model"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    company_id: Mapped[str] = mapped_column(ForeignKey("company.id"))
    capability: Mapped[str] = mapped_column(String(32))    # reasoning, image, video, tts, embedding
    provider: Mapped[str] = mapped_column(String(64))
    model_id: Mapped[str] = mapped_column(String(128))
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    api_key_enc: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)  # Fernet-encrypted

    company: Mapped[Company] = relationship(back_populates="models")


class ViabilityReport(Base):
    __tablename__ = "viability_report"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    company_id: Mapped[str] = mapped_column(ForeignKey("company.id"))
    report: Mapped[dict[str, Any]] = mapped_column(JSON)
    generated_at: Mapped[float] = mapped_column(Float, default=lambda: datetime.now().timestamp())

    company: Mapped[Company] = relationship(back_populates="viability")


class CreditAccount(Base):
    __tablename__ = "credit_account"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    company_id: Mapped[str] = mapped_column(ForeignKey("company.id"), unique=True)
    starting_balance: Mapped[float] = mapped_column(Float, default=1_000_000.0)
    current_balance: Mapped[float] = mapped_column(Float, default=1_000_000.0)
    total_spent: Mapped[float] = mapped_column(Float, default=0.0)
    low_balance_pinged: Mapped[bool] = mapped_column(Boolean, default=False)
    updated_at: Mapped[float] = mapped_column(Float, default=lambda: datetime.now().timestamp())

    company: Mapped[Company] = relationship(back_populates="credit")


class RetiredJob(Base):
    """Mirror of retired jobs from company containers, kept in the
    control-plane DB so they show up in the cross-company log even if
    the company container is later deleted."""
    __tablename__ = "retired_job"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    company_id: Mapped[str] = mapped_column(String(64))
    title: Mapped[str] = mapped_column(String(256))
    artifacts: Mapped[list[str]] = mapped_column(JSON, default=list)
    retired_at: Mapped[float] = mapped_column(Float, default=lambda: datetime.now().timestamp())


# ---- engine helpers ----

_engine = None
_SessionLocal: sessionmaker | None = None
_ScopedSession: scoped_session | None = None


def _sqlite_columns(conn, table_name: str) -> set[str]:
    """Return the set of column names for `table_name` in the
    connected SQLite database. Used by _run_light_migrations to
    detect schema drift and add missing columns without
    requiring the user to drop their data."""
    cur = conn.execute(
        __import__("sqlalchemy").text(f"PRAGMA table_info({table_name})")
    )
    return {row[1] for row in cur.fetchall()}


def _run_light_migrations(_engine) -> None:
    """Idempotent in-place column adds for SQLite. Only handles
    additive schema changes (new columns with defaults). Anything
    more complex (renames, type changes) is out of scope — for
    those, do a manual migration.

    This runs after `Base.metadata.create_all` so the table exists
    but BEFORE the first request hits the DB. It logs what it
    changes so the user can see the migration in the boot logs.

    v0.8.4 → v0.8.5: add `company.base_url` (was added to the
    SQLAlchemy model in v0.8.4 but create_all doesn't add columns
    to existing tables, so users with v0.8.2 databases hit
    "no such column: company.base_url" on every request).
    v0.8.6 → v0.8.7: row-level backfill of company.base_url for
    legacy rows. Pre-v0.8.4 companies were spawned in Docker mode
    but their `base_url` was never recorded (the field didn't
    exist). They fall back to localhost:{container_port} which
    only works in subprocess mode — silently breaks in Docker mode
    with "connection refused" on every proxy request. The backfill
    detects the spawn backend from container_id and sets the
    correct URL.
    """
    import logging as _log
    migrate_log = _log.getLogger("agent-corp.migrate")
    with _engine.begin() as conn:
        # company.base_url
        try:
            cols = _sqlite_columns(conn, "company")
        except Exception:
            # Table doesn't exist yet — create_all will handle it
            return
        if "base_url" not in cols:
            conn.execute(
                __import__("sqlalchemy").text(
                    "ALTER TABLE company ADD COLUMN base_url VARCHAR(256) DEFAULT ''"
                )
            )
            migrate_log.info(
                "migration v0.8.5: added company.base_url column"
            )

        # v0.8.8: company.replaced_by (nullable). Points to a new
        # company id when this one was superseded via /recreate.
        if "replaced_by" not in cols:
            conn.execute(
                __import__("sqlalchemy").text(
                    "ALTER TABLE company ADD COLUMN replaced_by VARCHAR(64) DEFAULT NULL"
                )
            )
            migrate_log.info(
                "migration v0.8.8: added company.replaced_by column"
            )

        # v0.8.7: row-level backfill of base_url for legacy rows.
        # Skip if base_url is already populated. If base_url is ""
        # and the spawn backend was Docker (container_id doesn't
        # start with "subprocess-"), reconstruct the network alias
        # URL: http://agent-corp-company-{id}:{container_port}.
        # If the spawn backend was subprocess, keep base_url=""
        # because the localhost fallback in _company_base_url is
        # correct for that case.
        rows = conn.execute(
            __import__("sqlalchemy").text(
                "SELECT id, container_port, container_id, base_url "
                "FROM company WHERE base_url = '' OR base_url IS NULL"
            )
        ).fetchall()
        for row in rows:
            cid, cport, ccid, _ = row
            if not cport or not ccid:
                continue
            if str(ccid).startswith("subprocess-"):
                # Subprocess mode: localhost fallback is correct.
                continue
            # Docker mode: set the network alias URL.
            new_url = f"http://agent-corp-company-{cid}:{cport}"
            conn.execute(
                __import__("sqlalchemy").text(
                    "UPDATE company SET base_url = :u WHERE id = :i"
                ),
                {"u": new_url, "i": cid},
            )
            migrate_log.info(
                "migration v0.8.7: backfilled base_url for company %s -> %s",
                cid, new_url,
            )

        # v2.2.357: company.never_decline. The company's standing
        # policy. Without the column the API accepts the policy and
        # drops it on the floor, and every request that reads the
        # company row fails with "no such column".
        if cols and "never_decline" not in cols:
            conn.execute(
                __import__("sqlalchemy").text(
                    "ALTER TABLE company ADD COLUMN never_decline BOOLEAN DEFAULT 0"
                )
            )
            migrate_log.info(
                "migration v2.2.357: added company.never_decline column"
            )

        # v2.1.4: thread.pinned. The job list is paged (20 at a time)
        # with the rest in an archive, so a job the user cares about
        # would otherwise scroll out of reach. Additive column, same
        # shape as the other light migrations.
        try:
            thread_cols = _sqlite_columns(conn, "thread")
        except Exception:
            thread_cols = set()
        if thread_cols and "pinned" not in thread_cols:
            conn.execute(
                __import__("sqlalchemy").text(
                    "ALTER TABLE thread ADD COLUMN pinned BOOLEAN DEFAULT 0"
                )
            )
            migrate_log.info(
                "migration v2.1.4: added thread.pinned column"
            )

        # v2.2.55: thread.deliverable_spec. A job that is not a single
        # document -- a landing page, a web app, a game -- carries the
        # contract that says which files it is made of. Without the
        # column the API accepts the contract and drops it on the floor.
        if thread_cols and "deliverable_spec" not in thread_cols:
            conn.execute(
                __import__("sqlalchemy").text(
                    "ALTER TABLE thread ADD COLUMN deliverable_spec JSON"
                )
            )
            migrate_log.info(
                "migration v2.2.55: added thread.deliverable_spec column"
            )


def get_engine(data_dir: Path | None = None):
    global _engine, _SessionLocal, _ScopedSession
    d = data_dir or default_data_dir()
    db_path = d / "control-plane.sqlite"
    if _engine is not None:
        # A singleton that silently IGNORES its argument is a bug.
        #
        # get_engine(tmp) used to hand back the engine for a DIFFERENT
        # database whenever one already existed. The caller would then
        # read and write the wrong file, and the control-plane test
        # suite failed in a way that looked like a migration bug: the
        # v0.8.5 test created a pre-migration schema, called
        # get_engine(tmp), and the migration ran against somebody
        # else's database.
        #
        # So: a different data dir means a different database. Re-point
        # the engine instead of lying about which one it is.
        existing = _engine.url.database
        if existing and str(db_path) != str(existing):
            try:
                _engine.dispose()
            except Exception:
                pass
            _engine = None
            _SessionLocal = None
            _ScopedSession = None
    if _engine is None:
        d.mkdir(parents=True, exist_ok=True)
        _engine = create_engine(
            f"sqlite:///{db_path}",
            echo=False,
            connect_args={"check_same_thread": False},
            pool_size=20,
            max_overflow=40,
        )
        from sqlalchemy import event
        @event.listens_for(_engine, "connect")
        def _set_pragma(dbapi_conn, _):
            cur = dbapi_conn.cursor()
            cur.execute("PRAGMA journal_mode=WAL")
            cur.execute("PRAGMA foreign_keys=ON")
            cur.close()
        Base.metadata.create_all(_engine)
        # v0.8.5: additive migrations. create_all is idempotent for
        # TABLES but not for new COLUMNS on existing tables. This is
        # the second time the user has hit a missing column bug
        # (v0.8.4: base_url on existing data; future: anything new
        # we add to a Company column). Run the migration step here
        # so the user doesn't have to drop their data.
        _run_light_migrations(_engine)
        _SessionLocal = sessionmaker(bind=_engine, expire_on_commit=False)
        # scoped_session: one session per thread. FastAPI runs sync endpoints
        # in a thread pool, so this naturally limits the number of sessions
        # to the size of the thread pool (default 40). Endpoints that don't
        # explicitly close the session will at least have it scoped per-thread,
        # and the connection is released back to the pool when the thread is
        # reused.
        _ScopedSession = scoped_session(_SessionLocal)
        # seed singleton user
        with _SessionLocal() as s:
            if not s.query(User).first():
                s.add(User(display_name="owner"))
                s.commit()
    return _engine


def get_session() -> Session:
    """Return a thread-scoped session. Each thread (FastAPI sync worker)
    gets its own session, which is released when the thread is reused
    for another request. This is the right pattern for the FastAPI
    sync-endpoint model and prevents the connection-pool leak that
    blew up the v0.1.0 control plane after ~5 companies.
    """
    if _ScopedSession is None:
        get_engine()
    assert _ScopedSession is not None
    return _ScopedSession()


def make_session() -> Session:
    """Return a fresh, NON-thread-scoped Session.

    v0.8.18: the subprocess supervisor calls this from a background
    thread that has no scoped-session context, and it needs explicit
    ``close()`` semantics (not "release back to the thread-local pool")
    so connections don't accumulate while the supervisor walks the
    company table. Endpoints that want the thread-scoped pattern should
    keep using ``get_session()`` — this factory is only for background
    work that outlives a single request.
    """
    if _SessionLocal is None:
        get_engine()
    assert _SessionLocal is not None
    return _SessionLocal()


from contextlib import contextmanager

@contextmanager
def session_scope():
    """Context manager that yields a session and guarantees it is closed.
    Use this in every endpoint to avoid the connection-pool leak that
    blew up the v0.1.0 control plane after ~5 companies.
    """
    s = get_session()
    try:
        yield s
    finally:
        s.close()


# FastAPI dependency: yields a session that is closed at the end of the
# request, regardless of whether the endpoint succeeded or raised. This is
# the canonical way to get a request-scoped session in FastAPI and is the
# fix for the connection-pool leak.
def db_session():
    s = get_session()
    try:
        yield s
    finally:
        s.close()
