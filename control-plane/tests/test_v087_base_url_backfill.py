"""Tests for v0.8.7 base_url row-level backfill.

Pre-v0.8.4 companies were created in Docker mode but the `base_url`
column didn't exist yet, so the v0.8.5 migration added the column
with DEFAULT ''. Those companies now have `base_url = ""` which
makes `_company_base_url()` fall back to `localhost:{container_port}`
— only valid in subprocess mode. In Docker mode the control plane
tries to reach the sibling container via host loopback, gets
"connection refused" on every proxy request, and silently returns
200 OK with empty payloads (so the dashboard "works" but every
panel is empty).

The v0.8.7 backfill reconstructs the right URL:
- subprocess mode (container_id starts with "subprocess-"): leave
  base_url="" (the localhost fallback is correct for that case)
- docker mode: set base_url = "http://agent-corp-company-{id}:{port}"

These tests pin both branches so future code doesn't regress to
the localhost assumption for Docker-spawned companies.
"""

import sys
import os
import tempfile
import unittest
from pathlib import Path

# Make the control-plane package importable
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import create_engine, text
from app.db import _run_light_migrations, get_session, Company, Base


class TestV087Backfill(unittest.TestCase):
    """Verify the v0.8.7 row-level base_url backfill."""

    def setUp(self):
        """Create a fresh SQLite database with a v0.8.5-era schema
        (base_url column exists, but is empty for legacy rows)."""
        self.tmp = tempfile.NamedTemporaryFile(suffix=".sqlite", delete=False)
        self.tmp.close()
        self.engine = create_engine(f"sqlite:///{self.tmp.name}")
        # Create the table with base_url column (this is what users
        # had AFTER the v0.8.5 migration ran)
        Base.metadata.create_all(self.engine)
        # Insert legacy rows: 2 docker-spawned, 1 subprocess-spawned
        #
        # created_at / updated_at are included because the model
        # declares them NOT NULL (SQLAlchemy 2.0 infers that from a
        # non-Optional Mapped[float]). The rows are simulating a
        # v0.8.5-era database, and a v0.8.5-era database DID have those
        # columns populated -- omitting them was a bug in this fixture,
        # not a property of legacy data.
        with self.engine.begin() as conn:
            conn.execute(text(
                "INSERT INTO company (id, name, tagline, type, status, "
                "volume_path, network_alias, container_id, container_port, "
                "base_url, personas, guardrails, created_at, updated_at) "
                "VALUES ('legacy1234abcd', 'LegacyCo', 'tagline', 'quickstart', "
                "'running', '/data/co/legacy', 'co-legacy', "
                "'docker-container-abc123', 43739, '', '[]', '[]', 0.0, 0.0)"
            ))
            conn.execute(text(
                "INSERT INTO company (id, name, tagline, type, status, "
                "volume_path, network_alias, container_id, container_port, "
                "base_url, personas, guardrails, created_at, updated_at) "
                "VALUES ('subproc5678ef', 'SubprocCo', 'tagline', 'quickstart', "
                "'running', '/data/co/subproc', 'co-subproc', "
                "'subprocess-12345', 43740, '', '[]', '[]', 0.0, 0.0)"
            ))
            conn.execute(text(
                "INSERT INTO company (id, name, tagline, type, status, "
                "volume_path, network_alias, container_id, container_port, "
                "base_url, personas, guardrails, created_at, updated_at) "
                "VALUES ('fresh0000ab', 'FreshCo', 'tagline', 'quickstart', "
                "'running', '/data/co/fresh', 'co-fresh', "
                "'docker-container-xyz789', 43741, "
                "'http://agent-corp-company-fresh0000ab:43741', '[]', '[]', 0.0, 0.0)"
            ))

    def tearDown(self):
        self.engine.dispose()
        os.unlink(self.tmp.name)

    def _get_base_url(self, cid: str) -> str:
        with self.engine.begin() as conn:
            r = conn.execute(text(
                "SELECT base_url FROM company WHERE id = :i"
            ), {"i": cid}).first()
            return r[0] if r else None

    def test_docker_legacy_backfills_with_network_alias(self):
        """A docker-spawned company with base_url='' should get the
        network-alias URL: http://agent-corp-company-{id}:{port}."""
        _run_light_migrations(self.engine)
        url = self._get_base_url("legacy1234abcd")
        self.assertEqual(
            url, "http://agent-corp-company-legacy1234abcd:43739",
            f"expected network-alias URL, got: {url!r}",
        )

    def test_subprocess_legacy_left_alone(self):
        """A subprocess-spawned company with base_url='' should KEEP
        the empty base_url — the localhost fallback in
        _company_base_url is correct for subprocess mode."""
        _run_light_migrations(self.engine)
        url = self._get_base_url("subproc5678ef")
        self.assertEqual(
            url, "",
            f"subprocess-spawned company base_url should stay empty, got: {url!r}",
        )

    def test_fresh_row_with_base_url_not_overwritten(self):
        """A row that already has a non-empty base_url (created in
        v0.8.4+) should NOT be touched by the backfill."""
        _run_light_migrations(self.engine)
        url = self._get_base_url("fresh0000ab")
        self.assertEqual(
            url, "http://agent-corp-company-fresh0000ab:43741",
            f"fresh row base_url was modified, got: {url!r}",
        )

    def test_backfill_is_idempotent(self):
        """Running the backfill twice should be a no-op the second
        time. This is the same property _run_light_migrations
        already has for column adds."""
        _run_light_migrations(self.engine)
        url_after_first = self._get_base_url("legacy1234abcd")
        _run_light_migrations(self.engine)
        url_after_second = self._get_base_url("legacy1234abcd")
        self.assertEqual(
            url_after_first, url_after_second,
            f"backfill is not idempotent: "
            f"first={url_after_first!r} second={url_after_second!r}",
        )

    def test_backfill_skips_row_with_no_container_id(self):
        """A row with no container_id (shouldn't happen in practice,
        but we shouldn't crash on it) should be left alone."""
        with self.engine.begin() as conn:
            conn.execute(text(
                "INSERT INTO company (id, name, tagline, type, status, "
                "volume_path, network_alias, container_id, container_port, "
                "base_url, personas, guardrails, created_at, updated_at) "
                "VALUES ('emptycid000', 'EmptyCo', 'tagline', 'quickstart', "
                "'running', '/data/co/empty', 'co-empty', NULL, 43742, '', "
                "'[]', '[]', 0.0, 0.0)"
            ))
        _run_light_migrations(self.engine)
        url = self._get_base_url("emptycid000")
        self.assertEqual(
            url, "",
            f"row with NULL container_id should be skipped, got: {url!r}",
        )


if __name__ == "__main__":
    unittest.main()
