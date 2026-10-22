"""Tests for the v0.8.18 subprocess supervisor.

The supervisor lives in control-plane/app/docker_ops.py. It has two
public surfaces that we exercise here:

  * The in-memory registry (register / unregister / get / list),
    which is the source of truth for "is this company subprocess
    alive right now?"
  * respawn_all_dead, the boot-time + periodic function that walks
    the company table and brings every dead subprocess back. This
    is the fix for the "every company dies on the next up" bug.

We avoid actually launching a company subprocess in these tests
(the company app boots 7 agents and takes seconds) by monkeypatching
subprocess.Popen to return a fake Popen-shaped object that we can
flip between "alive" (poll() returns None) and "dead" (poll()
returns a non-None exit code).
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "agentkernel"))

# Force a temp data dir so we don't pollute anything
_TEST_DATA = Path(tempfile.mkdtemp(prefix="agent-corp-supervisor-test-"))
os.environ["AGENT_CORP_DATA"] = str(_TEST_DATA)


def _make_session():
    """Lazy import so missing sqlalchemy skips cleanly without
    blowing up at module load."""
    from app.db import make_session
    return make_session()


class _FakePopen:
    """Mimics subprocess.Popen enough for docker_ops to think it's
    real. ``poll()`` returns None until ``mark_dead`` is called, then
    it returns 0 (an arbitrary "exited normally" code)."""

    next_pid = 90000  # high to avoid colliding with anything real

    def __init__(self, alive: bool = True):
        self.pid = _FakePopen.next_pid
        _FakePopen.next_pid += 1
        self._alive = alive
        self._returncode: int | None = None

    def poll(self) -> int | None:
        if self._alive:
            return None
        return self._returncode if self._returncode is not None else 0

    def mark_dead(self, returncode: int = 0) -> None:
        self._alive = False
        self._returncode = returncode

    def terminate(self) -> None:
        self.mark_dead(returncode=-15)

    def kill(self) -> None:
        self.mark_dead(returncode=-9)


def _patch_popen(monkeypatch_target=None) -> list[_FakePopen]:
    """Replace subprocess.Popen in docker_ops with a factory that
    records every call. Returns the list of fake procs in spawn order."""
    created: list[_FakePopen] = []
    if monkeypatch_target is None:
        import app.docker_ops as ops_mod
        monkeypatch_target = ops_mod.subprocess

    real_popen = monkeypatch_target.Popen

    def fake_popen(*args, **kwargs):
        # Make sure the spawn thinks it's talking to a real Popen
        # but record a fake instead.
        created.append(_FakePopen(alive=True))
        return created[-1]

    monkeypatch_target.Popen = fake_popen
    # Popen is referenced via the module attribute, so swap it there
    import app.docker_ops as ops_mod
    ops_mod.subprocess.Popen = fake_popen  # belt + suspenders

    return created


class TestSubprocessRegistry(unittest.TestCase):
    """Pure unit tests of the in-memory registry — no DB, no spawn."""

    def setUp(self):
        from app import docker_ops
        docker_ops.reset_registry_for_tests()

    def test_register_then_get_round_trips(self):
        from app import docker_ops
        proc = _FakePopen()
        rec = docker_ops._SubprocessRecord(
            proc=proc,
            company_id="cid1",
            volume=Path("/tmp/cid1"),
            port=4000,
            network_alias="company-cid1",
            base_url="http://localhost:4000",
        )
        docker_ops._register_subprocess(rec)
        got = docker_ops.get_subprocess_record("cid1")
        self.assertIs(got, rec)
        self.assertEqual(got.base_url, "http://localhost:4000")
        self.assertEqual(got.port, 4000)

    def test_get_returns_none_for_unknown_company(self):
        from app import docker_ops
        self.assertIsNone(docker_ops.get_subprocess_record("nope"))

    def test_dead_proc_is_pruned_on_lookup(self):
        """If the registered proc has exited, get_subprocess_record
        must return None (not the dead record) AND remove the entry
        so future lookups are cheap."""
        from app import docker_ops
        proc = _FakePopen()
        rec = docker_ops._SubprocessRecord(
            proc=proc,
            company_id="cid-dead",
            volume=Path("/tmp/cid-dead"),
            port=4000,
            network_alias="x",
            base_url="x",
        )
        docker_ops._register_subprocess(rec)
        # Simulate the process dying
        proc.mark_dead()
        # Lookup should prune + return None
        self.assertIsNone(docker_ops.get_subprocess_record("cid-dead"))
        # And a second lookup stays None (registry actually cleaned)
        self.assertIsNone(docker_ops.get_subprocess_record("cid-dead"))

    def test_register_replaces_old_proc(self):
        """Registering a new record for the same company must terminate
        the old proc — never two live subprocesses for one company."""
        from app import docker_ops
        old_proc = _FakePopen()
        new_proc = _FakePopen()
        rec_old = docker_ops._SubprocessRecord(
            proc=old_proc, company_id="cid-x",
            volume=Path("/tmp"), port=4000, network_alias="x", base_url="x",
        )
        docker_ops._register_subprocess(rec_old)
        rec_new = docker_ops._SubprocessRecord(
            proc=new_proc, company_id="cid-x",
            volume=Path("/tmp"), port=4001, network_alias="x", base_url="x",
        )
        docker_ops._register_subprocess(rec_new)
        # old proc should have been terminated (alive=False now)
        self.assertIsNotNone(old_proc.poll(), "old proc should be marked dead")
        self.assertIsNone(new_proc.poll(), "new proc should still be alive")
        got = docker_ops.get_subprocess_record("cid-x")
        self.assertIs(got, rec_new)

    def test_list_managed_subprocesses_only_returns_alive(self):
        from app import docker_ops
        a = _FakePopen()
        b = _FakePopen()
        b.mark_dead()  # dead before we even add it
        # b is dead, but we still register it (mirrors a race: register
        # then immediate exit). list_managed_subprocesses must filter.
        docker_ops._register_subprocess(docker_ops._SubprocessRecord(
            proc=a, company_id="alive",
            volume=Path("/tmp"), port=4000, network_alias="x", base_url="x",
        ))
        docker_ops._register_subprocess(docker_ops._SubprocessRecord(
            proc=b, company_id="dead",
            volume=Path("/tmp"), port=4001, network_alias="x", base_url="x",
        ))
        live = docker_ops.list_managed_subprocesses()
        self.assertIn("alive", live)
        self.assertNotIn("dead", live)

    def test_unregister_removes_entry(self):
        from app import docker_ops
        rec = docker_ops._SubprocessRecord(
            proc=_FakePopen(), company_id="cid",
            volume=Path("/tmp"), port=4000, network_alias="x", base_url="x",
        )
        docker_ops._register_subprocess(rec)
        self.assertIsNotNone(docker_ops.get_subprocess_record("cid"))
        docker_ops._unregister_subprocess("cid")
        self.assertIsNone(docker_ops.get_subprocess_record("cid"))


class TestRespawnSubprocess(unittest.TestCase):
    """respawn_subprocess is idempotent: if a live one is registered,
    it returns it; otherwise it spawns a fresh one. These tests cover
    both branches with a mocked Popen (no real subprocess)."""

    def setUp(self):
        from app import docker_ops
        docker_ops.reset_registry_for_tests()
        self._created_procs: list[_FakePopen] = []
        self._patch = mock.patch(
            "app.docker_ops.subprocess.Popen",
            side_effect=self._fake_popen_factory,
        )
        self._patch.start()

    def tearDown(self):
        self._patch.stop()
        from app import docker_ops
        docker_ops.reset_registry_for_tests()

    def _fake_popen_factory(self, *args, **kwargs):
        # Match subprocess.Popen's positional/keyword signature well
        # enough that callers don't see a TypeError.
        p = _FakePopen()
        self._created_procs.append(p)
        return p

    def test_first_call_spawns_and_registers(self):
        from app import docker_ops
        volume = self._make_volume("company-vol-a")
        info = docker_ops.respawn_subprocess(
            "cid-a", volume, "company-cid-a", port=14555,
        )
        self.assertIsNotNone(info)
        self.assertEqual(info.backend, "subprocess")
        self.assertEqual(info.port, 14555)
        self.assertEqual(info.base_url, "http://localhost:14555")
        # registered
        rec = docker_ops.get_subprocess_record("cid-a")
        self.assertIsNotNone(rec)
        self.assertEqual(rec.port, 14555)
        # exactly one Popen call happened
        self.assertEqual(len(self._created_procs), 1)

    def test_second_call_returns_existing_no_double_spawn(self):
        """Idempotent: if a live subprocess is already registered, a
        second respawn call must NOT spawn a second one. This is the
        behavior the periodic supervisor depends on."""
        from app import docker_ops
        volume = self._make_volume("company-vol-b")
        first = docker_ops.respawn_subprocess("cid-b", volume, "x", port=14556)
        second = docker_ops.respawn_subprocess("cid-b", volume, "x", port=14557)
        self.assertEqual(len(self._created_procs), 1, "second respawn must not spawn")
        # Second call returns the first one's info (port preserved)
        self.assertEqual(second.port, first.port)
        self.assertEqual(second.base_url, first.base_url)

    def test_call_after_death_spawns_fresh(self):
        """If the registered subprocess has died, respawn must
        spawn a fresh one — this is the actual "supervisor brings
        dead companies back" path."""
        from app import docker_ops
        volume = self._make_volume("company-vol-c")
        docker_ops.respawn_subprocess("cid-c", volume, "x", port=14558)
        self.assertEqual(len(self._created_procs), 1)
        # Kill the registered proc — next respawn should spawn again
        first_proc = self._created_procs[0]
        first_proc.mark_dead()
        # find_free_port is called when port is None; we pass explicit
        # port here to keep the test deterministic.
        info = docker_ops.respawn_subprocess("cid-c", volume, "x", port=14559)
        self.assertEqual(len(self._created_procs), 2)
        self.assertEqual(info.port, 14559)

    def _make_volume(self, name: str) -> Path:
        """Create a real on-disk volume so _spawn_subprocess can open
        the container.log file. We never read it; the test only
        cares that the file opens."""
        v = _TEST_DATA / "volumes" / name
        v.mkdir(parents=True, exist_ok=True)
        return v


class TestRespawnAllDead(unittest.TestCase):
    """End-to-end: walk the company table, respawn every dead one.
    Uses a real SQLite DB in a temp dir, but mocks Popen so no
    company subprocess actually starts."""

    def setUp(self):
        try:
            import sqlalchemy  # noqa
        except ImportError as e:
            self.skipTest(f"sqlalchemy not installed: {e}")
        from app import docker_ops
        docker_ops.reset_registry_for_tests()
        # Fresh DB for every test
        self._db_dir = Path(tempfile.mkdtemp(prefix="agent-corp-sup-db-"))
        os.environ["AGENT_CORP_DATA"] = str(self._db_dir)
        # Force the engine to recreate against this dir
        from app import db
        db._engine = None
        db._SessionLocal = None
        db._ScopedSession = None
        self._created_procs: list[_FakePopen] = []
        self._patch = mock.patch(
            "app.docker_ops.subprocess.Popen",
            side_effect=self._fake_popen_factory,
        )
        self._patch.start()

    def tearDown(self):
        self._patch.stop()
        from app import docker_ops
        docker_ops.reset_registry_for_tests()

    def _fake_popen_factory(self, *args, **kwargs):
        p = _FakePopen()
        self._created_procs.append(p)
        return p

    def _make_company_row(self, status="running"):
        from app.db import get_engine, get_session, Company
        get_engine(self._db_dir / "control-plane")
        s = get_session()
        # Build a real volume on disk so the supervisor doesn't skip us
        volume = self._db_dir / "companies" / "abc123"
        volume.mkdir(parents=True, exist_ok=True)
        (volume / "company.json").write_text('{"id":"abc123","name":"x"}')
        (volume / "providers.json").write_text('{}')
        c = Company(
            id="abc123",
            name="Test Co",
            tagline="",
            type="marketing_agency",
            status=status,
            volume_path=str(volume),
            network_alias="company-abc123",
            container_id=None,
            container_port=7000,
            base_url="",
        )
        s.add(c)
        s.commit()
        return c

    def _skip_if_no_db(self):
        try:
            import sqlalchemy  # noqa
        except ImportError as e:
            self.skipTest(f"sqlalchemy not installed: {e}")

    def test_respawn_all_dead_creates_subprocess_for_dead_company(self):
        self._skip_if_no_db()
        """The boot-time case: control plane restarted, all subprocesses
        are dead, DB has one company. After respawn_all_dead, the
        company has a live subprocess AND its base_url is patched."""
        from app import docker_ops
        from app.db import make_session, Company
        c = self._make_company_row(status="running")
        summary = docker_ops.respawn_all_dead(_make_session)
        self.assertEqual(summary["respawned"], ["abc123"])
        self.assertEqual(summary["already_running"], [])
        # DB row was patched. Read via a fresh non-scoped session
        # because get_session() is thread-scoped and may cache the
        # pre-supervisor state.
        s = make_session()
        try:
            row = s.query(Company).filter_by(id="abc123").first()
            self.assertEqual(row.status, "running")
            self.assertTrue(
                row.base_url.startswith("http://localhost:"),
                f"base_url not patched, got {row.base_url!r}",
            )
            self.assertIsNotNone(row.container_id)
        finally:
            s.close()
        # Registry has it
        rec = docker_ops.get_subprocess_record("abc123")
        self.assertIsNotNone(rec)

    def test_respawn_all_dead_skips_already_running(self):
        self._skip_if_no_db()
        """If a subprocess is already registered for a company (e.g.
        the control plane booted, respawned it, and is now polling
        30 seconds later), respawn_all_dead must NOT spawn a second
        one."""
        from app import docker_ops
        from app.db import get_session, Company
        c = self._make_company_row(status="running")
        # Pretend the supervisor already spawned this company earlier
        volume = Path(c.volume_path)
        docker_ops.respawn_subprocess("abc123", volume, c.network_alias, port=14600)
        n_before = len(self._created_procs)
        # The supervisor probes the port before it trusts a registered
        # child: a process that is alive but not serving is a zombie.
        # The fake child does not serve, so the probe is stubbed here.
        # The zombie case has its own test below.
        original = docker_ops._port_responsive
        docker_ops._port_responsive = lambda port: True
        try:
            summary = docker_ops.respawn_all_dead(_make_session)
        finally:
            docker_ops._port_responsive = original
        self.assertEqual(summary["respawned"], [])
        self.assertEqual(summary["already_running"], ["abc123"])
        self.assertEqual(len(self._created_procs), n_before, "no extra spawns")

    def test_respawn_all_dead_respawns_a_zombie(self):
        """Alive but not serving is dead.

        A child whose HTTP port refuses is a zombie -- the process is
        there but the server never opened -- and the supervisor has to
        replace it, or the company is unreachable forever with nothing
        in the logs to say why.
        """
        self._skip_if_no_db()
        from app import docker_ops
        c = self._make_company_row(status="running")
        volume = Path(c.volume_path)
        docker_ops.respawn_subprocess("abc123", volume, c.network_alias, port=14601)
        n_before = len(self._created_procs)
        # The probe fails, which is the default for the fake child.
        original = docker_ops._port_responsive
        docker_ops._port_responsive = lambda port: False
        try:
            summary = docker_ops.respawn_all_dead(_make_session)
        finally:
            docker_ops._port_responsive = original
        self.assertEqual(summary["already_running"], [])
        self.assertEqual(summary["respawned"], ["abc123"])
        self.assertGreater(len(self._created_procs), n_before,
                           "the zombie must be replaced")

    def test_respawn_all_dead_skips_superseded(self):
        self._skip_if_no_db()
        """Tombstoned (recreated) companies must not be touched — the
        dashboard shows them with a 'Replaced by <new>' link and
        spawning them would be a port-conflict race with the new one."""
        from app import docker_ops
        from app.db import get_session, Company
        self._make_company_row(status="superseded")
        summary = docker_ops.respawn_all_dead(_make_session)
        self.assertEqual(summary["respawned"], [])
        self.assertEqual(summary["skipped"], ["abc123"])
        self.assertEqual(len(self._created_procs), 0)

    def test_respawn_all_dead_skips_missing_volume(self):
        self._skip_if_no_db()
        """If the company's volume was deleted out-of-band (manual
        rm -rf, or partial migration), the supervisor must skip
        rather than crash. base_url should NOT be patched for it."""
        from app import docker_ops
        from app.db import get_session, Company
        # Make a row whose volume_path doesn't exist
        from app.db import get_engine
        get_engine(self._db_dir / "control-plane")
        s = get_session()
        c = Company(
            id="ghost",
            name="Ghost Co",
            tagline="",
            type="marketing_agency",
            status="running",
            volume_path=str(self._db_dir / "companies" / "ghost"),  # never mkdir
            network_alias="company-ghost",
            container_id=None,
            container_port=7000,
            base_url="",
        )
        s.add(c)
        s.commit()
        summary = docker_ops.respawn_all_dead(_make_session)
        self.assertEqual(summary["respawned"], [])
        self.assertEqual(summary["skipped"], ["ghost"])
        self.assertEqual(len(self._created_procs), 0)
        # base_url stays empty (not patched)
        row = s.query(Company).filter_by(id="ghost").first()
        self.assertEqual(row.base_url, "")

    def test_a_company_whose_volume_is_gone_is_marked_stopped(self):
        """v2.2.72. A company with no volume cannot be started.

        Leaving the row in "starting" for ever meant two things the
        operator could see: the dashboard showed a company that was
        booting (it never would be), and the supervisor logged a
        WARNING about it every 30 seconds, for ever -- which is the log
        the operator's log view shows, so it pushed the real warnings
        out of sight.
        """
        from app import docker_ops
        from app.db import get_session, Company
        from app.db import get_engine
        get_engine(self._db_dir / "control-plane")
        s = get_session()
        c = Company(
            id="ghost2",
            name="Ghost Co",
            tagline="",
            type="marketing_agency",
            status="starting",
            volume_path=str(self._db_dir / "companies" / "ghost2"),  # never mkdir
            network_alias="company-ghost2",
            container_id=None,
            container_port=7001,
            base_url="",
        )
        s.add(c)
        s.commit()
        summary = docker_ops.respawn_all_dead(_make_session)
        self.assertEqual(summary["stopped"], ["ghost2"])
        self.assertEqual(summary["respawned"], [])
        self.assertEqual(len(self._created_procs), 0)
        # The supervisor wrote the row through its own session, so this
        # one still holds a cached copy. Expire it before asking.
        s.expire_all()
        row = s.query(Company).filter_by(id="ghost2").first()
        self.assertEqual(row.status, "stopped",
                         "a company with no volume must say it is stopped, "
                         "not that it is starting")
        # and it is NOT warned about again on the next tick
        again = docker_ops.respawn_all_dead(_make_session)
        self.assertEqual(again["stopped"], ["ghost2"])
        self.assertEqual(again["respawned"], [])


if __name__ == "__main__":
    unittest.main()