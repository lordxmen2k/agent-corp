"""A REFUSAL MUST NOT POINT INTO ANOTHER JOB (v2.2.211).

THE BUG (live, 2026-10-27, the LumiGreet job).

The Engineer asked for ``jobs/122636d1/index.html`` -- a job id from a
DIFFERENT customer job -- and the kernel refused the read, correctly.
But the refusal's note said "read one of the entries listed in
available", and ``available`` listed the OTHER JOB's files. So the
refusal pointed the worker INTO the folder it had just refused, and
the worker kept going there until the tool cap.

So the refusal now names the other job, names the worker's OWN job
folder, and lists the worker's own folder.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

from agentkernel import tools  # noqa: E402


class TestARefusalMustNotPointIntoAnotherJob(unittest.TestCase):
    """v2.2.211. THE CORRECTION POINTS THE RIGHT WAY."""

    def _root(self, tmp: str) -> Path:
        root = Path(tmp)
        # The worker's own job, with one file in it.
        own = root / "workspace" / "jobs" / "mine-1111"
        own.mkdir(parents=True)
        (own / "index.html").write_text("<html>mine</html>", encoding="utf-8")
        # Another job, which the worker must not read.
        other = root / "workspace" / "jobs" / "other-2222"
        other.mkdir(parents=True)
        (other / "index.html").write_text("<html>theirs</html>", encoding="utf-8")
        return root

    def test_a_cross_job_read_names_the_other_job_and_its_own(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            root = self._root(tmp)
            out = tools._file_not_found(
                root, "jobs/other-2222/index.html", "jobs/other-2222/index.html",
                [str(root / "workspace" / "jobs" / "other-2222" / "index.html")],
                task_id="mine-1111", role="Engineer")
            self.assertIn("another job", str(out.get("error", "")).lower())
            self.assertEqual(out.get("another_job"), "other-2222")
            note = str(out.get("note") or "")
            self.assertIn("another job", note.lower())
            self.assertIn("jobs/mine-1111", note,
                          "the refusal does not name the worker's own job")

    def test_a_cross_job_read_lists_the_workers_own_folder(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            root = self._root(tmp)
            out = tools._file_not_found(
                root, "jobs/other-2222/index.html", "jobs/other-2222/index.html",
                [], task_id="mine-1111", role="Engineer")
            available = out.get("available") or []
            self.assertIn("index.html", available,
                          "the refusal does not list the worker's own files")
            for name in available:
                self.assertNotIn("other-2222", str(name),
                                 "the refusal points into the other job")

    def test_a_repeated_cross_job_read_asks_the_worker_to_stop(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            root = self._root(tmp)
            out = tools._file_not_found(
                root, "jobs/other-2222/index.html", "jobs/other-2222/index.html",
                [], task_id="mine-1111", role="Engineer", reads=3)
            self.assertIn("Stop asking", str(out.get("note") or ""))

    def test_a_miss_in_the_workers_own_job_is_not_a_cross_job(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            root = self._root(tmp)
            out = tools._file_not_found(
                root, "jobs/mine-1111/app.js", "jobs/mine-1111/app.js",
                [], task_id="mine-1111", role="Engineer")
            self.assertNotIn("another_job", out)
            self.assertTrue(out.get("not_written_yet"),
                            "the worker's own unwritten file was not named")


if __name__ == "__main__":
    unittest.main()
