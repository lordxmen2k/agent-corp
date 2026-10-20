"""Plugin library idempotency regression tests (v2.2.4).

Before this fix:
  * POST /api/v2/plugins/install-library could be called any number of times
    and would create a fresh Plugin row every time, leading to 6x duplicates
    of every builtin in /api/v2/plugins.
  * The 9 v2.1.6 open-source builtins (text_stats, hash_text, uuid_generate,
    url_parse, text_diff, color_utils, csv_parse, make_placeholder_image,
    md_to_html) defined in builtin_plugins.BUILTINS were never inserted into
    the plugin table at all and never appeared in /api/v2/plugins/library.

These tests pin both fixes:
  1. Calling /plugins/install-library with the same library_id N times returns
     the same plugin_id every time and does NOT create new rows.
  2. After the seeder runs, /api/v2/plugins contains exactly one row for every
     BUILTINS entry (no duplicates, no missing builtins).

Run:
    cd control-plane
    python -m unittest tests.test_plugin_idempotency -v
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

# Make sure the control-plane package is importable from this tests/ folder
ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _safe_import(name: str) -> bool:
    try:
        __import__(name)
        return True
    except Exception:
        return False


class _IsolatedDB:
    """Context manager: redirect AGENT_CORP_DATA to a temp dir so tests don't
    touch the real control-plane DB."""

    def __enter__(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._saved = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = self._tmp.name
        # Some paths read AGENT_CORP_DATA_DIR too.
        os.environ["AGENT_CORP_DATA_DIR"] = self._tmp.name
        return self._tmp.name

    def __exit__(self, *exc):
        if self._saved is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._saved
        os.environ.pop("AGENT_CORP_DATA_DIR", None)
        # Ignore rmtree errors — on Windows the SQLite file may still be
        # briefly held by a teardown thread; the OS reclaims it within seconds.
        try:
            self._tmp.cleanup()
        except Exception:
            pass


@unittest.skipUnless(
    _safe_import("fastapi") and _safe_import("sqlalchemy"),
    "fastapi/sqlalchemy not installed",
)
class TestBuiltinLibraryIdempotent(unittest.TestCase):
    """Ensure /plugins/install-library is idempotent and the seeder backfills
    every BUILTIN entry into the plugin table exactly once."""

    def setUp(self):
        # 1) isolated DB
        self._db_ctx = _IsolatedDB()
        self._db_dir = self._db_ctx.__enter__()
        # 2) build engine + create tables against the isolated DB
        from app.db import get_engine
        from app.bot_models import get_bot_session, Plugin
        self._get_engine = get_engine
        self._get_bot_session = get_bot_session
        engine = get_engine()
        # Import BotBase so create_all knows the schema.
        from app.bot_models import BotBase
        BotBase.metadata.create_all(engine)
        # 3) capture handles we'll reuse
        self._Plugin = Plugin

    def tearDown(self):
        # Dispose the engine / scoped-session so the temp sqlite file is
        # released on Windows (otherwise rmtree fails with WinError 32).
        try:
            import app.db as _db
            if _db._engine is not None:
                _db._engine.dispose()
        except Exception:
            pass
        try:
            from app.db import _ScopedSession
            if _ScopedSession is not None:
                _ScopedSession.remove()
        except Exception:
            pass
        # Reset cached singletons so the next test re-creates them.
        try:
            import app.db as _db
            _db._engine = None
            _db._SessionLocal = None
            _db._ScopedSession = None
        except Exception:
            pass
        self._db_ctx.__exit__(None, None, None)

    def _client(self):
        from fastapi.testclient import TestClient
        from app.main import app
        return TestClient(app)

    def _close_client(self, tc):
        # Drop any testclient + response + engine references so Windows
        # can release the SQLite file during tearDown's rmtree.
        try:
            tc.close()
        except Exception:
            pass

    def test_install_library_is_idempotent(self):
        """Calling install-library 5x for the same library_id returns the
        same plugin_id and the plugin table grows by exactly one row."""
        tc = self._client()
        try:
            body = {"library_id": "builtin.text_stats"}
            ids = []
            for _ in range(5):
                r = tc.post("/api/v2/plugins/install-library", json=body)
                self.assertEqual(r.status_code, 200, r.text)
                ids.append(r.json()["id"])
            self.assertEqual(
                len(set(ids)), 1,
                f"install-library was NOT idempotent; got ids={ids}",
            )

            with self._get_bot_session() as s:
                rows = (
                    s.query(self._Plugin)
                    .filter(self._Plugin.kind == "internal")
                    .all()
                )
                stats = [p for p in rows if (p.manifest or {}).get("library_id") == "builtin.text_stats"]
                self.assertEqual(
                    len(stats), 1,
                    f"expected 1 row for builtin.text_stats, got {len(stats)}",
                )
        finally:
            self._close_client(tc)

    def test_seeder_backfills_every_builtin_once(self):
        """Calling _seed_builtin_library_plugins() ends up with exactly one
        Plugin row per BUILTIN entry — including the 9 v2.1.6 open-source
        builtins that previously never reached the DB."""
        from app.builtin_plugins import BUILTINS
        from app.v2_api import _seed_builtin_library_plugins

        summary = _seed_builtin_library_plugins()
        counts = summary["counts"]
        self.assertEqual(counts["builtins_total"], len(BUILTINS))
        self.assertEqual(counts["added"] + counts["already_present"], len(BUILTINS))

        # No row should exist twice for the same library_id.
        with self._get_bot_session() as s:
            rows = s.query(self._Plugin).filter(self._Plugin.kind == "internal").all()
            lib_seen = {}
            for p in rows:
                lib = (p.manifest or {}).get("library_id")
                if lib:
                    self.assertNotIn(lib, lib_seen, f"duplicate library_id {lib} in DB")
                    lib_seen[lib] = p
            self.assertEqual(set(lib_seen.keys()), set(BUILTINS.keys()))

    def test_seeder_collapses_existing_duplicates(self):
        """Pre-seed duplicate rows by inserting them directly into the DB
        (bypassing the now-idempotent /install-library endpoint) and verify
        the seeder removes extras and keeps one row per builtin."""
        from app.builtin_plugins import BUILTINS
        from app.v2_api import _seed_builtin_library_plugins

        def _make_internal(lib_id: str, suffix: str) -> "self._Plugin":
            m = BUILTINS[lib_id]
            return self._Plugin(
                id=f"{lib_id}-{suffix}",
                kind="internal",
                name=m["name"],
                version=m["version"],
                manifest={"library_id": lib_id, "description": m["description"], "icon": m.get("icon")},
                required_env=m.get("required_env", []),
                env_enc={},
                enabled_by_bot={},
                installed_at=0.0,  # oldest possible so it's the one kept
                enabled=True,
                command="__builtin__",
                args_json=[],
                cached_tools=m["tools"],
                last_status="running",
            )

        # Plant 3 rows for builtin.text_stats and 2 rows for builtin.hash_text.
        with self._get_bot_session() as s:
            for suffix in ("a", "b", "c"):
                s.add(_make_internal("builtin.text_stats", suffix))
            for suffix in ("a", "b"):
                s.add(_make_internal("builtin.hash_text", suffix))
            s.commit()

        summary = _seed_builtin_library_plugins()
        deduped_libs = {d["library_id"] for d in summary["deduped"]}
        self.assertIn("builtin.text_stats", deduped_libs)
        self.assertIn("builtin.hash_text", deduped_libs)

        with self._get_bot_session() as s:
            rows = s.query(self._Plugin).filter(self._Plugin.kind == "internal").all()
            counts = {}
            for p in rows:
                lib = (p.manifest or {}).get("library_id")
                if lib:
                    counts[lib] = counts.get(lib, 0) + 1
            self.assertEqual(
                counts.get("builtin.text_stats", 0), 1,
                f"expected 1 row, got {counts.get('builtin.text_stats', 0)}",
            )
            self.assertEqual(
                counts.get("builtin.hash_text", 0), 1,
                f"expected 1 row, got {counts.get('builtin.hash_text', 0)}",
            )


def _safe_import(name: str) -> bool:
    try:
        __import__(name)
        return True
    except Exception:
        return False


if __name__ == "__main__":
    unittest.main()
