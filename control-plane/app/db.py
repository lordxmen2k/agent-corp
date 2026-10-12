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
    Integer, LargeBinary, String, Text, create_engine,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, relationship, sessionmaker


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
    personas: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    guardrails: Mapped[list[str]] = mapped_column(JSON, default=list)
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


def get_engine(data_dir: Path | None = None):
    global _engine, _SessionLocal
    if _engine is None:
        d = data_dir or default_data_dir()
        d.mkdir(parents=True, exist_ok=True)
        db_path = d / "control-plane.sqlite"
        _engine = create_engine(
            f"sqlite:///{db_path}",
            echo=False,
            connect_args={"check_same_thread": False},
        )
        from sqlalchemy import event
        @event.listens_for(_engine, "connect")
        def _set_pragma(dbapi_conn, _):
            cur = dbapi_conn.cursor()
            cur.execute("PRAGMA journal_mode=WAL")
            cur.execute("PRAGMA foreign_keys=ON")
            cur.close()
        Base.metadata.create_all(_engine)
        _SessionLocal = sessionmaker(bind=_engine, expire_on_commit=False)
        # seed singleton user
        with _SessionLocal() as s:
            if not s.query(User).first():
                s.add(User(display_name="owner"))
                s.commit()
    return _engine


def get_session() -> Session:
    if _SessionLocal is None:
        get_engine()
    assert _SessionLocal is not None
    return _SessionLocal()
