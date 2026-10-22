"""Regression tests: stopping a company must never touch another process.

v2.2.44. The live boot test lost its own test process when it deleted a
company -- no traceback, no output, just gone.

The cause was in ``stop_company_container``:

* it killed by the PID in ``container.pid``, a file the module's own
  comment calls "a hint that can go stale". A stale PID on Windows
  belongs to whatever process the OS has recycled it to;
* it used ``os.kill(pid, 0)`` as a liveness check. On POSIX that asks
  "does this process exist?". On Windows CPython maps it to
  ``TerminateProcess(handle, 0)`` -- so the code that meant to LOOK at
  the process KILLED it, and never raised ``ProcessLookupError``.

These tests pin the behaviour: the liveness check must not signal, and
the stop must go through the process object the registry holds.
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "control-plane"))

from app import docker_ops  # noqa: E402


def _spawn_sleeper() -> subprocess.Popen:
    return subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(120)"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )


class TestPidAlive(unittest.TestCase):
    """The liveness check must ASK, not KILL."""

    def test_a_live_process_is_reported_alive(self) -> None:
        proc = _spawn_sleeper()
        try:
            self.assertTrue(docker_ops._pid_alive(proc.pid))
        finally:
            proc.kill()
            proc.wait(timeout=5)

    def test_a_dead_process_is_reported_dead(self) -> None:
        proc = _spawn_sleeper()
        proc.kill()
        proc.wait(timeout=5)
        self.assertFalse(docker_ops._pid_alive(proc.pid))

    def test_the_check_does_not_kill_the_process(self) -> None:
        """The regression: os.kill(pid, 0) is a kill on Windows.

        On Windows CPython maps any signal other than CTRL_C_EVENT /
        CTRL_BREAK_EVENT to TerminateProcess(handle, signal). So
        os.kill(pid, 0) terminates the process with exit code 0 -- the
        old loop killed the very company it was waiting for, and could
        equally kill an unrelated process that had inherited the pid.
        """
        proc = _spawn_sleeper()
        try:
            docker_ops._pid_alive(proc.pid)
            docker_ops._pid_alive(proc.pid)
            time.sleep(0.3)
            self.assertIsNone(
                proc.poll(),
                "the liveness check terminated the process it was checking")
        finally:
            proc.kill()
            proc.wait(timeout=5)

    def test_a_recycled_pid_does_not_kill_its_new_owner(self) -> None:
        """A stale pid must not terminate whoever holds it now."""
        proc = _spawn_sleeper()
        proc.kill()
        proc.wait(timeout=5)
        # The pid is free. Ask about it: nothing may be signalled.
        docker_ops._pid_alive(proc.pid)
        # And the current process is obviously still here.
        self.assertTrue(docker_ops._pid_alive(os.getpid()))


class TestStopCompanyContainer(unittest.TestCase):
    """The stop must go through the process object, not a pid file."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.volume = Path(self.tmp.name) / "companies" / "acme"
        self.volume.mkdir(parents=True, exist_ok=True)
        self.proc = _spawn_sleeper()
        docker_ops._register_subprocess(docker_ops._SubprocessRecord(
            proc=self.proc,
            company_id="acme",
            volume=self.volume,
            port=1234,
            network_alias="company-acme",
            base_url="http://localhost:1234",
        ))

    def tearDown(self) -> None:
        docker_ops._unregister_subprocess("acme")
        if self.proc.poll() is None:
            self.proc.kill()
            self.proc.wait(timeout=5)
        self.tmp.cleanup()

    def test_the_registered_process_is_stopped(self) -> None:
        (self.volume / "container.pid").write_text(
            str(self.proc.pid), encoding="utf-8")
        ok = docker_ops.stop_company_container(self.volume)
        self.assertTrue(ok)
        time.sleep(0.3)
        self.assertIsNotNone(self.proc.poll(), "the company was not stopped")

    def test_a_stale_pid_file_does_not_kill_the_live_company(self) -> None:
        """The regression, end to end.

        The pid file names a process that is gone. The company the
        registry knows about must still be stopped -- and nothing else
        may be signalled.
        """
        (self.volume / "container.pid").write_text("999999", encoding="utf-8")
        ok = docker_ops.stop_company_container(self.volume)
        self.assertTrue(ok, "the registered company should be stopped")
        time.sleep(0.3)
        self.assertIsNotNone(self.proc.poll())

    def test_the_caller_survives_the_stop(self) -> None:
        """The caller's own pid must never be the one signalled."""
        mine = os.getpid()
        (self.volume / "container.pid").write_text(str(mine), encoding="utf-8")
        try:
            docker_ops.stop_company_container(self.volume)
        except Exception:  # noqa: BLE001
            pass
        # If the caller had been terminated, this line would not run.
        self.assertTrue(docker_ops._pid_alive(mine))


if __name__ == "__main__":
    unittest.main()
