"""Tests for v0.8.8 company /recreate endpoint.

The recreate endpoint replaces a dead or legacy company with a
fresh one that carries over persona, guardrails, models, API keys,
credit balance, and conversation log. The old row is marked
status='superseded' with replaced_by=<new id> so the dashboard
can render a friendly "Replaced by <new>" link.

These tests cover the endpoint logic at the service layer (without
docker) so they can run in the sandbox without docker/podman/anything.
"""

import sys
import os
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, MagicMock

# Make the control-plane package importable
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import create_engine
from app.db import Base, Company, CompanyModel, CreditAccount


class TestV088Recreate(unittest.TestCase):
    """Verify the /recreate endpoint logic."""

    def setUp(self):
        """Create a temp SQLite with a Company + CompanyModel + CreditAccount
        that mimics a legacy pre-v0.8.4 company. Mock docker_ops so the
        recreate endpoint can run without Docker."""
        self.tmp_db = tempfile.NamedTemporaryFile(suffix=".sqlite", delete=False)
        self.tmp_db.close()

        self.tmp_data_root = tempfile.mkdtemp(prefix="agent-corp-test-")
        self.tmp_volume_old = Path(self.tmp_data_root) / "co" / "oldco"
        self.tmp_volume_old.mkdir(parents=True, exist_ok=True)
        # Drop a fake log.jsonl in the old volume
        (self.tmp_volume_old / "log.jsonl").write_text(
            '{"ts": 1, "from": "OWNER", "to": "CEO"}\n'
            '{"ts": 2, "from": "CEO", "to": "CFO"}\n'
        )

        # Patch the env so the control plane picks up our temp data root
        os.environ["AGENT_CORP_DATA"] = self.tmp_data_root

        # Now import app.main AFTER patching env (it reads env at module load)
        # We do this lazily in each test since the imports are heavy

    def tearDown(self):
        # Windows will not delete a SQLite file while an engine still
        # holds it open, so dispose every engine this test may have
        # installed before removing the file.
        import app.db as dbmod
        for attr in ("_engine", "_SessionLocal", "_ScopedSession"):
            engine = getattr(dbmod, attr, None)
            if engine is not None and hasattr(engine, "dispose"):
                try:
                    engine.dispose()
                except Exception:
                    pass
        if os.path.exists(self.tmp_db.name):
            try:
                os.unlink(self.tmp_db.name)
            except OSError:
                pass
        import shutil
        if os.path.exists(self.tmp_data_root):
            shutil.rmtree(self.tmp_data_root, ignore_errors=True)

    def _make_legacy_company(self) -> str:
        """Insert a legacy pre-v0.8.4 company into the DB and return its id."""
        from app.db import _engine, _SessionLocal, _run_light_migrations
        from app import keys

        # Use a fresh engine bound to our temp db
        engine = create_engine(
            f"sqlite:///{self.tmp_db.name}",
            echo=False,
            connect_args={"check_same_thread": False},
        )
        Base.metadata.create_all(engine)
        # Mimic what the real boot does — apply light migrations
        from app import db as dbmod
        old_engine = dbmod._engine
        dbmod._engine = engine
        try:
            _run_light_migrations(engine)
            with engine.begin() as conn:
                conn.execute(dbmod.__import__("sqlalchemy").text(
                    "INSERT INTO company (id, name, tagline, type, status, "
                    "volume_path, network_alias, container_id, container_port, "
                    "base_url, personas, guardrails, replaced_by, created_at, updated_at) "
                    "VALUES ('oldco', 'Legacy Co', 'A legacy', 'marketing_agency', "
                    "'running', :vp, 'co-oldco', 'subprocess-99', 43739, '', "
                    "'[\"foo\"]', '[\"bar\"]', NULL, 0.0, 0.0)"
                ), {"vp": str(self.tmp_volume_old)})
                # Add a model with an encrypted API key
                enc = keys.encrypt("sk-test-1234")
                conn.execute(dbmod.__import__("sqlalchemy").text(
                    "INSERT INTO company_model (company_id, capability, provider, "
                    "model_id, enabled, api_key_enc) "
                    "VALUES ('oldco', 'reasoning', 'minimax', 'MiniMax-M3', 1, :enc)"
                ), {"enc": enc})
                conn.execute(dbmod.__import__("sqlalchemy").text(
                    "INSERT INTO credit_account (company_id, starting_balance, "
                    "current_balance, total_spent, low_balance_pinged, updated_at) "
                    "VALUES ('oldco', 1000000.0, 750000.0, 250000.0, 0, 0.0)"
                ))
        finally:
            dbmod._engine = old_engine
        return "oldco"

    def test_recreate_marks_old_as_superseded(self):
        """The old company must end up with status='superseded' and
        replaced_by pointing to the new id."""
        from fastapi.testclient import TestClient
        from app import db as dbmod
        from app import main as mainmod
        from app import docker_ops

        # Re-init the global engine against our temp db
        engine = create_engine(
            f"sqlite:///{self.tmp_db.name}",
            echo=False,
            connect_args={"check_same_thread": False},
        )
        Base.metadata.create_all(engine)
        dbmod._engine = engine
        dbmod._SessionLocal = dbmod.sessionmaker(bind=engine, expire_on_commit=False)
        dbmod._ScopedSession = dbmod.scoped_session(dbmod._SessionLocal)

        # Seed the legacy company
        from app import keys
        from app.db import _run_light_migrations
        _run_light_migrations(engine)
        from sqlalchemy import text
        with engine.begin() as conn:
            conn.execute(text(
                "INSERT INTO company (id, name, tagline, type, status, "
                "volume_path, network_alias, container_id, container_port, "
                "base_url, personas, guardrails, created_at, updated_at) "
                "VALUES ('oldco', 'Legacy Co', 'tagline', 'marketing_agency', "
                "'running', :vp, 'co-oldco', 'subprocess-99', 43739, '', "
                "'[\"foo\"]', '[\"bar\"]', 0.0, 0.0)"
            ), {"vp": str(self.tmp_volume_old)})
            enc = keys.encrypt("sk-test-1234")
            conn.execute(text(
                "INSERT INTO company_model (company_id, capability, provider, "
                "model_id, enabled, api_key_enc) "
                "VALUES ('oldco', 'reasoning', 'minimax', 'MiniMax-M3', 1, :enc)"
            ), {"enc": enc})
            conn.execute(text(
                "INSERT INTO credit_account (company_id, starting_balance, "
                "current_balance, total_spent, low_balance_pinged, updated_at) "
                "VALUES ('oldco', 1000000.0, 750000.0, 250000.0, 0, 0.0)"
            ))

        # Mock docker_ops so no real Docker is involved
        def fake_stop(volume):
            return True
        def fake_create_volume(cid, base_data_dir):
            new_vol = base_data_dir / "co" / cid
            new_vol.mkdir(parents=True, exist_ok=True)
            return new_vol
        def fake_find_free_port():
            return 7000
        def fake_write_company_config(volume, cfg):
            (volume / "config.json").write_text(json.dumps(cfg))
        def fake_write_providers(volume, providers):
            (volume / "providers.json").write_text(json.dumps(providers))
        def fake_spawn(company_id, volume, network_alias, port):
            from app.docker_ops import ContainerInfo
            return ContainerInfo(
                container_id=f"docker-{company_id}",
                network_alias=network_alias,
                port=port,
                backend="docker",
                base_url=f"http://{network_alias}:{port}",
            )

        with patch.object(docker_ops, "stop_company_container", fake_stop), \
             patch.object(docker_ops, "create_volume", fake_create_volume), \
             patch.object(docker_ops, "find_free_port", fake_find_free_port), \
             patch.object(docker_ops, "write_company_config", fake_write_company_config), \
             patch.object(docker_ops, "write_providers", fake_write_providers), \
             patch.object(docker_ops, "spawn_company_container", fake_spawn):
            client = TestClient(mainmod.app)
            r = client.post("/api/companies/oldco/recreate")

        self.assertEqual(r.status_code, 200, f"recreate failed: {r.text}")
        body = r.json()
        self.assertEqual(body["old_id"], "oldco")
        self.assertNotEqual(body["new_id"], "oldco")
        new_id = body["new_id"]
        self.assertTrue(len(new_id) == 12, f"new id wrong length: {new_id}")
        # Old company is now superseded
        with engine.begin() as conn:
            row = conn.execute(text(
                "SELECT status, replaced_by FROM company WHERE id = 'oldco'"
            )).first()
            self.assertEqual(row[0], "superseded")
            self.assertEqual(row[1], new_id)
        # New company exists with the carried-over metadata
        with engine.begin() as conn:
            nrow = conn.execute(text(
                "SELECT name, type, base_url, container_id FROM company WHERE id = :i"
            ), {"i": new_id}).first()
            self.assertEqual(nrow[0], "Legacy Co")
            self.assertEqual(nrow[1], "marketing_agency")
            self.assertTrue(nrow[2].startswith("http://"))
            self.assertTrue(nrow[3].startswith("docker-"))

    def test_recreate_carries_over_credit_balance(self):
        """Credit balance must carry over (not reset to 1M)."""
        from fastapi.testclient import TestClient
        from app import db as dbmod
        from app import main as mainmod
        from app import docker_ops
        from app.db import _run_light_migrations
        from app import keys
        from sqlalchemy import text

        engine = create_engine(
            f"sqlite:///{self.tmp_db.name}",
            echo=False,
            connect_args={"check_same_thread": False},
        )
        Base.metadata.create_all(engine)
        dbmod._engine = engine
        dbmod._SessionLocal = dbmod.sessionmaker(bind=engine, expire_on_commit=False)
        dbmod._ScopedSession = dbmod.scoped_session(dbmod._SessionLocal)
        _run_light_migrations(engine)
        with engine.begin() as conn:
            conn.execute(text(
                "INSERT INTO company (id, name, tagline, type, status, "
                "volume_path, network_alias, container_id, container_port, "
                "base_url, personas, guardrails, created_at, updated_at) "
                "VALUES ('oldco', 'X', 't', 'marketing_agency', 'running', "
                ":vp, 'co-x', 'subprocess-1', 43739, '', '[]', '[]', 0.0, 0.0)"
            ), {"vp": str(self.tmp_volume_old)})
            conn.execute(text(
                "INSERT INTO credit_account (company_id, starting_balance, "
                "current_balance, total_spent, low_balance_pinged, updated_at) "
                "VALUES ('oldco', 1000000.0, 250000.0, 750000.0, 0, 0.0)"
            ))

        def fake_stop(v): return True
        def fake_create_volume(cid, base):
            new_vol = base / "co" / cid; new_vol.mkdir(parents=True, exist_ok=True); return new_vol
        def fake_write_company_config(v, c): pass
        def fake_write_providers(v, p): pass
        def fake_find_free_port(): return 7000
        def fake_spawn(company_id, volume, network_alias, port):
            from app.docker_ops import ContainerInfo
            return ContainerInfo(container_id=f"d-{company_id}", network_alias=network_alias, port=port, backend="docker", base_url=f"http://{network_alias}:{port}")

        with patch.object(docker_ops, "stop_company_container", fake_stop), \
             patch.object(docker_ops, "create_volume", fake_create_volume), \
             patch.object(docker_ops, "find_free_port", fake_find_free_port), \
             patch.object(docker_ops, "write_company_config", fake_write_company_config), \
             patch.object(docker_ops, "write_providers", fake_write_providers), \
             patch.object(docker_ops, "spawn_company_container", fake_spawn):
            client = TestClient(mainmod.app)
            r = client.post("/api/companies/oldco/recreate")
        self.assertEqual(r.status_code, 200, r.text)
        new_id = r.json()["new_id"]
        with engine.begin() as conn:
            cred = conn.execute(text(
                "SELECT current_balance, total_spent FROM credit_account WHERE company_id = :i"
            ), {"i": new_id}).first()
            self.assertEqual(cred[0], 250000.0, f"current_balance not carried over: {cred[0]}")
            self.assertEqual(cred[1], 750000.0, f"total_spent not carried over: {cred[1]}")


if __name__ == "__main__":
    unittest.main()
