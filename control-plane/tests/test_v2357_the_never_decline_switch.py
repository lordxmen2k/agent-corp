"""v2.2.357. THE NEVER-DECLINE SWITCH.

The company's standing policy -- never decline a job -- is a FACT the
operator edits, not a line somebody hand-writes into a JSON file on a
volume. So the control plane owns the switch:

* ``PATCH /api/companies/{id}`` with ``{"never_decline": true}``;
* the policy is written to BOTH places that hold it -- the database row
  (what the operator sees) and the company's ``company.json`` (what the
  kernel reads at run time);
* the company's own facts -- its name, its scope, its guardrails -- are
  editable the same way, because those are the facts the agents judge a
  brief against;
* the write is a MERGE: a policy switch must not drop the personas.

If the two copies could disagree, the switch would be a lie -- so there
is a test that reads the file the control plane wrote with the KERNEL's
own reader and asks it the question the kernel asks.

They fail on the old tree: the route did not exist (404 where they
expect 200), the column did not exist, and the kernel had no reader for
the policy at all.
"""
from __future__ import annotations

import json
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "agentkernel"))
sys.path.insert(0, str(ROOT / "control-plane"))

CID = "northwind01"
AUTH_ENV_VARS = (
    "AGENT_CORP_API_KEY",
    "AGENT_CORP_API_KEY_FILE",
    "AGENT_CORP_SECRETS_FILE",
    "AGENT_CORP_SECRETS_HOST",
)

_APP = None


def _the_app():
    """The control plane's app, imported once.

    Imported HERE and not at the top of the file: its boot-time
    secrets loader exports whatever keys it finds into the environment,
    and the tests have to control the environment AFTER that loader has
    run.
    """
    global _APP
    if _APP is None:
        from app.main import app

        _APP = app
        for name in AUTH_ENV_VARS:
            os.environ.pop(name, None)
    return _APP


class _Case(unittest.TestCase):
    """The real control plane, on a throwaway database."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.data = Path(self.tmp.name)
        self._saved = {k: os.environ.get(k) for k in
                       ("AGENT_CORP_DATA", "AGENT_CORP_BOT_DB", *AUTH_ENV_VARS)}
        os.environ["AGENT_CORP_DATA"] = str(self.data)
        os.environ["AGENT_CORP_BOT_DB"] = str(self.data / "bot.sqlite")
        for name in AUTH_ENV_VARS:
            os.environ.pop(name, None)
        self._reset_engines()
        self.addCleanup(self._restore_env)
        self.addCleanup(self._reset_engines)
        self.addCleanup(self.tmp.cleanup)
        self.volume = self.data / "companies" / CID
        self.volume.mkdir(parents=True, exist_ok=True)
        (self.volume / "company.json").write_text(json.dumps({
            "id": CID,
            "name": "Northwind Studio",
            "tagline": "Small team, big clients, no filler.",
            "type": "design_studio",
            "personas": [{"name": "Independent brand studio",
                          "description": "Small team, big clients, no filler."}],
            "guardrails": ["no fabricated file paths or URLs",
                           "every claim cites a source or a step"],
            "roster": [],
        }, indent=2), encoding="utf-8")
        self._insert_company()

    def _restore_env(self) -> None:
        for key, value in self._saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    def _reset_engines(self) -> None:
        import app.bot_models as bm
        import app.db as db

        for mod in (bm, db):
            engine = getattr(mod, "_engine", None)
            if engine is not None:
                engine.dispose()
            for attr in ("_engine", "_bot_engine"):
                setattr(mod, attr, None)
            for attr in ("_SessionLocal", "_bot_SessionLocal"):
                setattr(mod, attr, None)
        db._ScopedSession = None

    def _insert_company(self) -> None:
        from app.db import Company, make_session

        s = make_session()
        s.add(Company(
            id=CID,
            name="Northwind Studio",
            tagline="Small team, big clients, no filler.",
            type="design_studio",
            status="running",
            volume_path=str(self.volume),
            network_alias=f"company-{CID}",
            container_port=7000,
            personas=[{"name": "Independent brand studio",
                       "description": "Small team, big clients, no filler."}],
            guardrails=["no fabricated file paths or URLs"],
        ))
        s.commit()

    def _client(self):
        from fastapi.testclient import TestClient

        return TestClient(_the_app())

    def _config_on_disk(self) -> dict:
        return json.loads((self.volume / "company.json").read_text(encoding="utf-8"))

    def _row(self):
        from app.db import Company, make_session

        s = make_session()
        return s.query(Company).filter_by(id=CID).first()


class TestTheSwitch(_Case):
    """PATCH /api/companies/{id} -- the operator's switch."""

    def test_the_switch_is_on_the_company(self) -> None:
        r = self._client().patch(f"/api/companies/{CID}",
                                 json={"never_decline": True})
        self.assertEqual(200, r.status_code, r.text[:300])
        self.assertTrue(r.json()["never_decline"])

    def test_the_policy_lands_in_the_companys_own_config(self) -> None:
        # The file is what the KERNEL reads. If the policy is not here,
        # the switch does nothing at all.
        r = self._client().patch(f"/api/companies/{CID}",
                                 json={"never_decline": True})
        self.assertEqual(200, r.status_code, r.text[:300])
        config = self._config_on_disk()
        self.assertTrue(config["policy"]["never_decline"])

    def test_the_policy_lands_in_the_database_too(self) -> None:
        r = self._client().patch(f"/api/companies/{CID}",
                                 json={"never_decline": True})
        self.assertEqual(200, r.status_code, r.text[:300])
        self.assertTrue(self._row().never_decline)

    def test_the_kernel_reads_the_policy_the_control_plane_wrote(self) -> None:
        # ONE reader, ONE answer: the kernel's own reader is asked the
        # question the kernel asks, about the file the control plane
        # just wrote.
        r = self._client().patch(f"/api/companies/{CID}",
                                 json={"never_decline": True})
        self.assertEqual(200, r.status_code, r.text[:300])
        try:
            from agentkernel import company_policy
        except Exception:  # noqa: BLE001
            self.fail("the kernel has no company_policy module: nothing "
                      "reads the policy the control plane wrote")
        os.environ["AGENT_CORP_DATA"] = str(self.data)
        self.assertTrue(company_policy.company_never_declines(CID))

    def test_the_switch_can_be_turned_off_again(self) -> None:
        self._client().patch(f"/api/companies/{CID}",
                             json={"never_decline": True})
        r = self._client().patch(f"/api/companies/{CID}",
                                 json={"never_decline": False})
        self.assertEqual(200, r.status_code, r.text[:300])
        self.assertFalse(self._config_on_disk()["policy"]["never_decline"])
        self.assertFalse(self._row().never_decline)

    def test_the_switch_does_not_drop_the_companys_own_facts(self) -> None:
        # A MERGE, not a rewrite: the personas, the guardrails and the
        # capabilities have to survive a policy change.
        self._client().patch(f"/api/companies/{CID}",
                             json={"never_decline": True})
        config = self._config_on_disk()
        self.assertTrue(config["personas"])
        self.assertTrue(config["guardrails"])
        self.assertEqual("Northwind Studio", config["name"])

    def test_the_companys_own_facts_are_editable_the_same_way(self) -> None:
        # The scope -- what the company builds -- is DATA, and the
        # operator edits it here, not in a file on a volume.
        r = self._client().patch(f"/api/companies/{CID}", json={
            "name": "Northwind Labs",
            "tagline": "We build software and apps.",
            "type": "software_studio",
            "personas": [{"name": "Founder",
                          "description": "Needs a working app, fast."}],
            "never_decline": True,
        })
        self.assertEqual(200, r.status_code, r.text[:300])
        config = self._config_on_disk()
        self.assertEqual("Northwind Labs", config["name"])
        self.assertEqual("software_studio", config["type"])
        self.assertTrue(config["policy"]["never_decline"])
        row = self._row()
        self.assertEqual("Northwind Labs", row.name)
        self.assertEqual("software_studio", row.type)

    def test_an_unknown_company_is_not_found(self) -> None:
        r = self._client().patch("/api/companies/nope",
                                 json={"never_decline": True})
        self.assertEqual(404, r.status_code)

    def test_an_empty_patch_is_refused(self) -> None:
        r = self._client().patch(f"/api/companies/{CID}", json={})
        self.assertEqual(400, r.status_code)


class TestTheMigration(unittest.TestCase):
    """The live database was made BEFORE this column existed."""

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="agent-corp-v2357-mig-"))
        self.db_path = self.tmp / "control-plane.sqlite"
        con = sqlite3.connect(str(self.db_path))
        con.executescript("""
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
                base_url VARCHAR(256) DEFAULT '',
                replaced_by VARCHAR(64) DEFAULT NULL,
                personas JSON DEFAULT '[]',
                guardrails JSON DEFAULT '[]',
                created_at FLOAT,
                updated_at FLOAT
            );
        """)
        con.commit()
        con.close()
        os.environ["AGENT_CORP_DATA"] = str(self.tmp)

    def test_the_migration_adds_the_policy_column(self) -> None:
        con = sqlite3.connect(str(self.db_path))
        before = {row[1] for row in
                  con.execute("PRAGMA table_info(company)").fetchall()}
        con.close()
        self.assertNotIn("never_decline", before,
                         "precondition: the old schema has no policy column")

        from app.db import get_engine, _run_light_migrations

        eng = get_engine(self.tmp)
        _run_light_migrations(eng)

        con = sqlite3.connect(str(self.db_path))
        after = {row[1] for row in
                 con.execute("PRAGMA table_info(company)").fetchall()}
        con.close()
        self.assertIn("never_decline", after,
                      "the migration must add the policy column")

    def test_the_migration_is_idempotent(self) -> None:
        from app.db import get_engine, _run_light_migrations

        eng = get_engine(self.tmp)
        _run_light_migrations(eng)
        _run_light_migrations(eng)
        con = sqlite3.connect(str(self.db_path))
        cols = {row[1] for row in
                con.execute("PRAGMA table_info(company)").fetchall()}
        con.close()
        self.assertIn("never_decline", cols)


if __name__ == "__main__":
    unittest.main()
