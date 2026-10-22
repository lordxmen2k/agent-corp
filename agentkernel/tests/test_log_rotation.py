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
import json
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
        """After rotation the bus must still accept and persist messages.

        v2.2.62: the retained generation is now BOUNDED (trimmed to the
        cap, keeping the tail), so "every published message is in one
        generation" is no longer the property -- and it was never the
        property in production either: every rotation DELETED the
        previous generation, so the messages in it were already gone.
        The test never noticed because it only rotated once.

        The properties that are pinned now:
          1. the live log holds only the writes after the rotation;
          2. the retained generation is bounded by the cap;
          3. the trim is RECORDED, so a reader can tell that history was
             dropped rather than assume it was never written;
          4. the bus is still appendable;
          5. a READER sees the tail across the boundary (see
             ``test_a_reader_sees_the_tail_across_a_rotation``).
        """
        self._publish(60)
        rotated = self.log_path.with_name(self.log_path.name + ".1")
        self.assertTrue(rotated.exists(), "expected a rotated .1 generation")

        live_lines = self._lines(self.log_path)
        # The live log restarted: it holds only the writes that happened
        # after the rotation, not all 60. It may even be EMPTY -- the
        # last write can be the one that crossed the cap and triggered
        # the rotation, which leaves a fresh, empty live file. That is
        # legal; what is NOT legal is a reader seeing nothing.
        self.assertLess(len(live_lines), 60,
                        "live log should have restarted after rotation")

        # v2.2.62: the retained generation is bounded by the cap.
        cap = int(os.environ.get("AGENT_LOG_MAX_BYTES", "67108864"))
        self.assertLessEqual(
            rotated.stat().st_size, cap + 512,
            "the retained generation is not bounded, so the company's disk "
            "usage is not bounded either")
        # And the trim says so.
        self.assertIn("trimmed", rotated.read_text(encoding="utf-8",
                                                   errors="replace")[:200])

        # The bus must still be appendable.
        before = len(self._lines(self.log_path))
        self._publish(5)
        self.assertTrue(self.bus._log_fp is not None)
        self.assertEqual(len(self._lines(self.log_path)), before + 5)

    def test_a_reader_sees_the_tail_across_a_rotation(self) -> None:
        """A rotation must not hide a running job's messages.

        v2.2.62. The kernel rotates the message log at the cap and keeps
        the previous generation as ``messages.jsonl.1``. A reader that
        opened ONLY the live file saw NOTHING for the messages written
        just before the rotation -- and the live work view then showed
        an empty conversation for a job that was running fine.

        So the reader reads both generations, oldest first. The proof is
        not "the live file is non-empty" (the live file may legitimately
        be empty right after a rotation); the proof is that the reader
        sees STRICTLY MORE than the live file alone.
        """
        self._publish(60)
        rotated = self.log_path.with_name(self.log_path.name + ".1")
        self.assertTrue(rotated.exists(), "expected a rotated generation")

        live_idx = set()
        for ln in self._lines(self.log_path):
            try:
                live_idx.add(json.loads(ln).get("body", {}).get("i"))
            except Exception:
                pass

        seen_idx = set()
        seen = self.bus.replay(limit=1000)
        for m in seen:
            if isinstance(m.body, dict):
                seen_idx.add(m.body.get("i"))

        self.assertTrue(seen, "the reader saw nothing at all")
        self.assertGreater(
            len(seen_idx), len(live_idx),
            "the reader lost the retained generation: the live file holds "
            f"{len(live_idx)} messages, the reader saw {len(seen_idx)}")

    def test_two_rotations_do_not_grow_the_disk_without_bound(self) -> None:
        """The company ran ~250 jobs and its directory was 1.8 GB. The
        disk has to stay bounded however many rotations happen."""
        for _ in range(4):
            self._publish(60)
        total = 0
        for name in ("messages.jsonl", "messages.jsonl.1"):
            p = self.log_path.with_name(name)
            if p.exists():
                total += p.stat().st_size
        cap = int(os.environ.get("AGENT_LOG_MAX_BYTES", "67108864"))
        self.assertLessEqual(total, 3 * cap,
                             f"the company directory grew to {total} bytes "
                             f"after 240 messages")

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
