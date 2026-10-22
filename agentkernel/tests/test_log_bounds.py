"""The company's disk usage must be bounded, not "one generation".

v2.2.62. The live company directory was **1.8 GB for ~250 jobs**:

    1,593,555,166  messages.jsonl.1
      217,261,086  container.log
       34,516,439  messages.jsonl

The message log itself was capped at 64 MB (v2.2.4), and that worked --
the live file was 34 MB. But the RETAINED generation was not capped:
``messages.jsonl.1`` was the pre-cap history, kept "for debugging",
and it was 1.59 GB. "Keep one previous generation" is not a disk budget;
it is a promise that the disk will be as big as the biggest log the
company ever wrote.

So:

* the retained generation is trimmed to the same cap, keeping the TAIL
  (a debugger wants the recent history; the head of a 1.59 GB log is
  from a job nobody is looking at any more);
* the trim also runs at STARTUP, so a deploy reclaims the space at once
  instead of waiting for the next rotation;
* the CURRENT log is never touched.

These tests fail on the old code.
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel.bus import MessageBus, _trim_log_file  # noqa: E402


class TestTheRetainedGenerationIsBounded(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.log = self.root / "messages.jsonl"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _write(self, path: Path, size: int) -> None:
        path.write_bytes(b"x" * size)

    def test_a_retained_log_over_the_cap_is_trimmed_at_startup(self) -> None:
        """The live case: the company restarts and the space comes back."""
        prev = self.log.with_name(self.log.name + ".1")
        self._write(prev, 4096)
        os.environ["AGENT_LOG_MAX_BYTES"] = "1024"
        try:
            bus = MessageBus(self.log)
            try:
                self.assertLessEqual(prev.stat().st_size, 2048,
                                     "the retained generation was not trimmed "
                                     "at startup")
            finally:
                bus.close()
        finally:
            os.environ.pop("AGENT_LOG_MAX_BYTES", None)

    def test_the_current_log_is_never_trimmed(self) -> None:
        """The live log is the live one. Trimming it would lose messages."""
        self._write(self.log, 4096)
        os.environ["AGENT_LOG_MAX_BYTES"] = "1024"
        try:
            bus = MessageBus(self.log)
            try:
                self.assertEqual(self.log.stat().st_size, 4096)
            finally:
                bus.close()
        finally:
            os.environ.pop("AGENT_LOG_MAX_BYTES", None)

    def test_the_trim_keeps_the_tail(self) -> None:
        """A debugger wants the recent history."""
        p = self.root / "big.log"
        p.write_bytes(b"OLD\n" * 1000 + b"NEW\n" * 1000)
        self.assertTrue(_trim_log_file(p, 2000))
        text = p.read_text(encoding="utf-8", errors="replace")
        self.assertIn("NEW", text)
        self.assertNotIn("OLD\nOLD", text)
        self.assertIn("trimmed", text.splitlines()[0])

    def test_a_file_under_the_cap_is_left_alone(self) -> None:
        p = self.root / "small.log"
        p.write_bytes(b"hello\n")
        self.assertFalse(_trim_log_file(p, 4096))
        self.assertEqual(p.read_bytes(), b"hello\n")

    def test_the_trim_never_raises(self) -> None:
        p = self.root / "missing.log"
        self.assertFalse(_trim_log_file(p, 4096))


class TestTheDiskStaysBounded(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.log = self.root / "messages.jsonl"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_the_company_directory_stays_bounded_over_many_jobs(self) -> None:
        """The whole point: a company that runs a lot of jobs must not
        fill the disk."""
        os.environ["AGENT_LOG_MAX_BYTES"] = "8192"
        try:
            bus = MessageBus(self.log)
            try:
                for i in range(400):
                    bus._log_fp.write(
                        '{"id": "m%d", "timestamp": 0, "from_role": "CEO", '
                        '"to_role": "COO", "kind": "request", "task_id": "t", '
                        '"body": {"n": %d}}\n' % (i, i))
                    bus._log_fp.flush()
                    if i % 50 == 0:
                        bus._maybe_rotate_log()
            finally:
                bus.close()
        finally:
            os.environ.pop("AGENT_LOG_MAX_BYTES", None)
        total = 0
        for name in ("messages.jsonl", "messages.jsonl.1"):
            p = self.log.with_name(name)
            if p.exists():
                total += p.stat().st_size
        prev = self.log.with_name(self.log.name + ".1")
        if prev.exists():
            # The RETAINED generation is the thing that used to be
            # unbounded (1.59 GB). It must be capped.
            self.assertLessEqual(prev.stat().st_size, 8 * 1024 + 512,
                                 "the retained generation is not bounded")
        # The live log may overshoot the cap between rotation checks (the
        # check runs every 50 writes), so the bound is a small multiple
        # of the cap -- not the cap.
        self.assertLessEqual(total, 3 * 8 * 1024,
                             f"the company directory grew to {total} bytes "
                             f"for 400 messages")


if __name__ == "__main__":
    unittest.main()
