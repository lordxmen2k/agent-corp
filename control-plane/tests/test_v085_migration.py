"""Tests for v0.8.5 additive schema migrations.

The control plane's `get_engine()` runs `Base.metadata.create_all`
on every startup, which is idempotent for TABLES but NOT for new
COLUMNS on existing tables. So when v0.8.4 added `Company.base_url`,
users with v0.8.2 databases hit "no such column: company.base_url"
on every request (the user's exact bug — `sqlite3.OperationalError`
on every GET /api/companies/{id}).

The fix is `_run_light_migrations(engine)` in app.db, which runs
after create_all and ALTER TABLE adds the missing column if it
isn't there. This test pins that behavior so future code additions
that add columns to the Company table don't reintroduce the bug.

Skips cleanly in environments without sqlalchemy (sandbox). Runs
for real in the docker image.
"""
from __future__ import annotations

import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "agentkernel"))


def _require_sqlalchemy():
    try:
        import sqlalchemy  # noqa
    except ImportError as e:
        raise unittest.SkipTest(f"sqlalchemy not installed: {e}")


class TestV085Migration(unittest.TestCase):
    """Boot the engine against a SQLite DB that was created BEFORE
    v0.8.4 (no `base_url` column on `company`). Verify the migration
    adds the column."""

    def setUp(self):
        _require_sqlalchemy()
        self.tmp = Path(tempfile.mkdtemp(prefix="agent-corp-mig-test-"))
        self.db_path = self.tmp / "control-plane.sqlite"
        # Create a v0.8.2-era schema (no base_url column)
        con = sqlite3.connect(str(self.db_path))
        con.executescript("""
            CREATE TABLE user (
                id INTEGER PRIMARY KEY,
                display_name VARCHAR(128) DEFAULT 'owner',
                created_at FLOAT
            );
            CREATE TABLE company (
                id VARCHAR(64) PRIMARY KEY,
                name VARCHAR(128),
                tagline VARCHAR(256) DEFAULT '',
                type VARCHAR(64) DEFAULT 'marketing_agency',
                status VARCHAR(32) DEFAULT 'starting',
                volume_path VARCHAR(512),
                network_alias VARCHAR(128),
                container_id VARCHAR(128),
                container_port INTEGER DEFAULT 7000,
                personas JSON DEFAULT '[]',
                guardrails JSON DEFAULT '[]',
                created_at FLOAT,
                updated_at FLOAT
            );
            CREATE TABLE company_model (
                id INTEGER PRIMARY KEY,
                company_id VARCHAR(64) REFERENCES company(id),
                capability VARCHAR(32),
                provider VARCHAR(64),
                model_id VARCHAR(128),
                enabled BOOLEAN DEFAULT 1,
                api_key_enc BLOB
            );
            CREATE TABLE viability_report (
                id INTEGER PRIMARY KEY,
                company_id VARCHAR(64) REFERENCES company(id),
                report JSON,
                generated_at FLOAT
            );
            CREATE TABLE credit_account (
                id INTEGER PRIMARY KEY,
                company_id VARCHAR(64) UNIQUE REFERENCES company(id),
                starting_balance FLOAT DEFAULT 1000000.0,
                current_balance FLOAT DEFAULT 1000000.0,
                total_spent FLOAT DEFAULT 0.0,
                low_balance_pinged BOOLEAN DEFAULT 0,
                updated_at FLOAT
            );
            CREATE TABLE retired_job (
                id INTEGER PRIMARY KEY,
                company_id VARCHAR(64),
                title VARCHAR(256),
                artifacts JSON DEFAULT '[]',
                retired_at FLOAT
            );
            INSERT INTO user (id, display_name, created_at) VALUES (1, 'owner', 0.0);
        """)
        con.commit()
        con.close()
        # Force get_engine to use this DB
        os.environ["AGENT_CORP_DATA"] = str(self.tmp)

    def test_migration_adds_base_url_column(self):
        # Confirm the pre-migration schema has NO base_url column
        con = sqlite3.connect(str(self.db_path))
        cols_before = {row[1] for row in con.execute("PRAGMA table_info(company)").fetchall()}
        con.close()
        self.assertNotIn("base_url", cols_before,
                         "precondition: pre-v0.8.4 schema should lack base_url")

        # Boot the engine — should trigger the migration
        from app.db import get_engine
        eng = get_engine(self.tmp)
        # Migration is idempotent, so re-calling is safe
        from app.db import _run_light_migrations
        _run_light_migrations(eng)

        # Now the base_url column should exist
        con = sqlite3.connect(str(self.db_path))
        cols_after = {row[1] for row in con.execute("PRAGMA table_info(company)").fetchall()}
        con.close()
        self.assertIn("base_url", cols_after,
                      "v0.8.5 migration should add base_url column")

    def test_migration_idempotent(self):
        """Running the migration twice on a fresh DB should not raise."""
        from app.db import get_engine, _run_light_migrations
        eng = get_engine(self.tmp)
        _run_light_migrations(eng)  # 1st time
        # 2nd time should be a no-op (column already there)
        _run_light_migrations(eng)
        # Confirm still works
        con = sqlite3.connect(str(self.db_path))
        cols = {row[1] for row in con.execute("PRAGMA table_info(company)").fetchall()}
        con.close()
        self.assertIn("base_url", cols)

    def test_legacy_row_gets_empty_base_url(self):
        """Existing rows from before the migration should have
        base_url = '' (the default we set in the ALTER TABLE)."""
        # Insert a legacy row (no base_url)
        con = sqlite3.connect(str(self.db_path))
        con.execute(
            "INSERT INTO company (id, name, volume_path, network_alias, status) "
            "VALUES ('legacy01', 'Legacy Co', '/tmp/legacy', 'company-legacy01', 'running')"
        )
        con.commit()
        con.close()

        # Run the migration
        from app.db import get_engine, _run_light_migrations
        eng = get_engine(self.tmp)
        _run_light_migrations(eng)

        # The legacy row's base_url should now be '' (the default)
        con = sqlite3.connect(str(self.db_path))
        row = con.execute("SELECT base_url FROM company WHERE id = 'legacy01'").fetchone()
        con.close()
        self.assertEqual(row[0], '')


if __name__ == "__main__":
    unittest.main()
