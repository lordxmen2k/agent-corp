"""Regression tests for message-log rotation (v2.2.4).

The first version of the rotation helper called ``log.warning(...)`` /
``log.info(...)`` but ``bus.py`` had no module-level ``log`` -- the other
call sites each did a local ``import logging; log = logging.getLogger(...)``.
The moment the 1.59 GB log crossed the 64 MB cap, ``_maybe_rotate_log``
raised ``NameError: name 'log' is not defined`` from inside ``publish()``,
which propagated out of the agent's ``think_and_act`` and killed the whole
company subprocess. The dashboard then showed "no data" and every new job
silently stalled in ``submitted``.

These tests pin the three properties the fix must guarantee:

  1. Rotation never raises.
  2. After a rotation the bus is still writable -- no message is dropped.
  3. The previous generation is kept on disk for debugging, and the live
     log stays small.

They also cover the ``replay()`` tail read, which is the other half of the
"1.59 GB file made every model turn take 19 s" fix.
"""
import asyncio
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel.bus import MessageBus as Bus, _read_tail_lines  # noqa: E402
from agentkernel.message import Message, MessageKind  # noqa: E402


class TestLogRotation(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.log_path = Path(self._tmp.name) / "messages.jsonl"
        self._old_cap = os.environ.get("AGENT_LOG_MAX_BYTES")
        # Tiny cap so a handful of messages triggers a rotation.
        os.environ["AGENT_LOG_MAX_BYTES"] = "2048"
        self.bus = Bus(self.log_path)

    def tearDown(self) -> None:
        try:
            self.bus.close()
        except Exception:
            pass
        if self._old_cap is None:
            os.environ.pop("AGENT_LOG_MAX_BYTES", None)
        else:
            os.environ["AGENT_LOG_MAX_BYTES"] = self._old_cap
        self._tmp.cleanup()

    def _publish(self, n: int) -> None:
        loop = asyncio.new_event_loop()
        try:
            for i in range(n):
                msg = Message.new(
                    from_role="CEO",
                    to_role="COO",
                    kind=MessageKind.REQUEST,
                    body={"i": i, "padding": "x" * 200},
                    task_id="t1",
                    company_id="c1",
                )
                loop.run_until_complete(self.bus.publish(msg))
        finally:
            loop.close()

    def _lines(self, path: Path) -> list[str]:
        if not path.exists():
            return []
        return [ln for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip()]

    def test_rotation_does_not_raise(self) -> None:
        """The bug: NameError('log') inside publish() killed the company."""
        # 60 publishes > the 50-write check interval and > the 2 KB cap.
        self._publish(60)
        # If rotation raised, publish() would have propagated it. Reaching
        # this line at all is the primary assertion.
        self.assertTrue(self.log_path.exists())

    def test_bus_still_writable_after_rotation(self) -> None:
        """After rotation the bus must still accept and persist messages."""
        self._publish(60)
        rotated = self.log_path.with_name(self.log_path.name + ".1")
        self.assertTrue(rotated.exists(), "expected a rotated .1 generation")

        live_lines = self._lines(self.log_path)
        old_lines = self._lines(rotated)
        # The live log restarted: it holds only the writes that happened
        # after the rotation, not all 60.
        self.assertLess(len(live_lines), 60,
                        "live log should have restarted after rotation")
        self.assertGreater(len(live_lines), 0)
        # Nothing was lost: every published message is in one generation.
        self.assertEqual(len(live_lines) + len(old_lines), 60)
        # The previous generation is kept for debugging and is the big one.
        self.assertGreater(len(old_lines), len(live_lines))

        # And the bus must still be appendable.
        self._publish(5)
        self.assertTrue(self.bus._log_fp is not None)
        self.assertEqual(len(self._lines(self.log_path)), len(live_lines) + 5)

    def test_replay_reads_tail_only(self) -> None:
        """replay() must return recent messages without slurping the file."""
        self._publish(20)
        msgs = self.bus.replay(limit=5)
        self.assertLessEqual(len(msgs), 5)
        self.assertTrue(msgs, "replay returned nothing")

    def test_tail_reader_handles_missing_and_short_files(self) -> None:
        missing = Path(self._tmp.name) / "nope.jsonl"
        self.assertEqual(_read_tail_lines(missing, max_lines=10), [])
        self.assertEqual(_read_tail_lines(self.log_path, max_lines=10), [])
        self.log_path.write_text("a\nb\nc\n", encoding="utf-8")
        self.assertEqual(_read_tail_lines(self.log_path, max_lines=10),
                         ["a", "b", "c"])


class TestModuleLoggerExists(unittest.TestCase):
    def test_bus_module_has_a_logger(self) -> None:
        """bus.py must expose a module-level `log` for helper functions."""
        import agentkernel.bus as bus_mod
        self.assertTrue(hasattr(bus_mod, "log"),
                        "bus.py has no module-level `log`")
        self.assertTrue(hasattr(bus_mod.log, "warning"))
        self.assertTrue(hasattr(bus_mod.log, "info"))


if __name__ == "__main__":
    unittest.main()
