"""A company's disk usage must be bounded.

v2.2.62. The live company directory was **1.8 GB for ~250 jobs**:

    1,593,555,166  messages.jsonl.1
      217,261,086  container.log
       34,516,439  messages.jsonl

Two of those three were leaks:

* the RETAINED generation of the message log was not capped -- it was
  the pre-cap history, kept "for debugging", and it was 1.59 GB (fixed
  in the kernel, with its own tests);
* the company's stdout log was appended to for the life of the company
  with nothing ever bounding it: 217 MB.

The stdout log has a constraint the message log does not: the
subprocess holds it open in APPEND mode. So it cannot be replaced --
renaming it would leave the subprocess writing into an unlinked inode
and the disk would keep growing anyway. The trim has to happen IN
PLACE: the tail moves to the front and the file is truncated.

These tests fail on the old code.
"""

import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.docker_ops import _trim_container_log  # noqa: E402


class TestTheContainerLogIsBounded(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.log = Path(self.tmp.name) / "container.log"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_a_log_over_the_cap_is_trimmed_in_place(self) -> None:
        self.log.write_bytes(b"OLD\n" * 500 + b"NEW\n" * 500)
        self.assertTrue(_trim_container_log(self.log, keep_bytes=2000))
        self.assertLessEqual(self.log.stat().st_size, 2400)

    def test_the_trim_keeps_the_same_file(self) -> None:
        """The subprocess holds this file open in append mode. Replacing
        it would leave it writing into an unlinked inode."""
        self.log.write_bytes(b"x" * 5000)
        before = os.stat(self.log).st_ino
        _trim_container_log(self.log, keep_bytes=1000)
        self.assertEqual(os.stat(self.log).st_ino, before,
                         "the log was replaced, so the subprocess's append "
                         "handle now writes into an unlinked inode")

    def test_the_tail_is_kept(self) -> None:
        """A debugger wants the recent history."""
        self.log.write_bytes(b"OLD\n" * 500 + b"NEW\n" * 500)
        _trim_container_log(self.log, keep_bytes=2000)
        text = self.log.read_text(encoding="utf-8", errors="replace")
        self.assertIn("NEW", text)
        self.assertNotIn("OLD\nOLD", text)

    def test_a_log_under_the_cap_is_left_alone(self) -> None:
        self.log.write_bytes(b"hello\n")
        self.assertFalse(_trim_container_log(self.log, keep_bytes=4096))
        self.assertEqual(self.log.read_bytes(), b"hello\n")

    def test_the_trim_never_raises(self) -> None:
        self.assertFalse(_trim_container_log(
            Path(self.tmp.name) / "missing.log", keep_bytes=4096))

    def test_an_append_handle_keeps_working_after_a_trim(self) -> None:
        """The real case: the subprocess writes, the supervisor trims,
        the subprocess writes again -- and the second write lands in the
        file, not in a hole."""
        self.log.write_bytes(b"x" * 5000)
        fp = open(self.log, "a", encoding="utf-8")
        try:
            _trim_container_log(self.log, keep_bytes=1000)
            fp.write("after-the-trim\n")
            fp.flush()
        finally:
            fp.close()
        text = self.log.read_text(encoding="utf-8", errors="replace")
        self.assertIn("after-the-trim", text)
        self.assertLessEqual(self.log.stat().st_size, 2000)


if __name__ == "__main__":
    unittest.main()
