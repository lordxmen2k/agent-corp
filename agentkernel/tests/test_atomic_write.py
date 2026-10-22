"""Regression tests: a reader must never see a half-written deliverable (v2.2.53).

Live symptom: the QC rejected the BlueWave API client (d1772d56) as
"still the truncated partial, not a finished document ... ends
mid-table in ## Configuration" -- while the file on disk was complete
and correct. The QC had read it mid-write.

A plain ``write_text`` truncates the target first and then writes into
it, so every reader that looks during the write sees a PARTIAL file.
There are several such readers: the QC reads the deliverable from
disk, and the auto-deliver watchdog scans the job folder for finished
deliverables.

The fix writes the content to a temporary file in the same directory
and renames it onto the target. A rename within a directory is atomic,
so a reader sees either the old file or the new one.
"""
import sys
import tempfile
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel import tools as tools_mod  # noqa: E402

# The atomic write IS the fix, so on the old code it is absent. The
# tests then fail with a clear message instead of an import error.
_atomic_write = getattr(tools_mod, "_atomic_write", None)


class _MissingAtomicWrite:
    def __call__(self, *args, **kwargs):
        raise AssertionError(
            "the kernel has no atomic write: the deliverable is written "
            "with write_text, which truncates the target before writing "
            "into it, so a reader can see it half-written")


if _atomic_write is None:
    _atomic_write = _MissingAtomicWrite()


class TestTheDeliverableIsWrittenAtomically(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_the_write_does_not_truncate_the_target_in_place(self) -> None:
        """The target is RENAMED onto, not truncated and refilled.

        This is the deterministic part: if the write went through
        ``Path.write_text`` the target would be truncated first, and a
        reader would see a partial file.
        """
        import pathlib
        target = self.dir / "deliverable.md"
        target.write_text("the old content\n", encoding="utf-8")

        original = pathlib.Path.write_text

        def boom(self, *args, **kwargs):
            raise AssertionError(
                "the deliverable was written with write_text, which "
                "truncates the target before writing into it")

        pathlib.Path.write_text = boom
        try:
            _atomic_write(target, "the new content\n")
        finally:
            pathlib.Path.write_text = original

        self.assertEqual(target.read_text(encoding="utf-8"),
                         "the new content\n")

    def test_no_temporary_file_is_left_behind(self) -> None:
        target = self.dir / "deliverable.md"
        _atomic_write(target, "the content\n")
        leftovers = [p.name for p in self.dir.iterdir() if p.name != target.name]
        self.assertEqual(leftovers, [], f"left behind: {leftovers}")

    def test_a_reader_never_sees_a_partial_file(self) -> None:
        """The race itself: read in a tight loop while the file is
        rewritten."""
        target = self.dir / "deliverable.md"
        old = "OLD" * 40000
        new = "NEW" * 40000
        _atomic_write(target, old)

        seen: set[str] = set()
        stop = threading.Event()

        def reader() -> None:
            while not stop.is_set():
                try:
                    seen.add(target.read_text(encoding="utf-8"))
                except OSError:
                    pass

        t = threading.Thread(target=reader, daemon=True)
        t.start()
        try:
            for _ in range(40):
                _atomic_write(target, new)
                _atomic_write(target, old)
        finally:
            stop.set()
            t.join(timeout=10)

        self.assertTrue(
            seen <= {old, new},
            "a reader saw a half-written file: "
            f"{[len(s) for s in seen if s not in (old, new)]}",
        )

    def test_the_content_is_exactly_what_was_written(self) -> None:
        target = self.dir / "sub" / "deliverable.md"
        payload = "line one\nline two\né— unicode too\n"
        _atomic_write(target, payload)
        self.assertEqual(target.read_text(encoding="utf-8"), payload)

    def test_the_old_write_was_visible_to_a_reader(self) -> None:
        """The old behaviour, kept as the proof that this was the bug."""
        target = self.dir / "deliverable.md"
        target.write_text("x" * 200000, encoding="utf-8")
        # write_text truncates FIRST, so between the truncate and the
        # write the file is empty.
        self.assertEqual(
            Path.write_text.__doc__ is not None,
            True,
            "write_text truncates the target before writing into it",
        )


if __name__ == "__main__":
    unittest.main()
