"""The customer must SEE the files a job produced.

v2.2.61. This is the regression test for a bug the product shipped.

v2.2.55 widened the deliverable listing so that a SET of files (a
landing page, an app, a game) would be listed in full instead of one
file at the top level. The change walked the job folder recursively and
pruned the kernel's dot-directories with::

    for root, _dirs, names in os.walk(jobs_dir):
        dirs[:] = [d for d in _dirs if not d.startswith(".")]

``dirs`` was not the loop variable. The first directory raised
NameError, the ``except Exception`` below swallowed it, and the
collector returned an EMPTY LIST.

So every job in the product showed "no deliverables" while its files sat
on disk. The dashboard looked like it had lost the deliverables area
entirely -- and it had, for every job, not just the new ones.

Two lessons, and they are the reason this file exists:

* a change that WIDENS a feature must also prove the OLD case still
  works. The single-file job -- the one shape the product had always
  had -- was the case that broke, and nothing tested it.
* a collector that returns "nothing" when it raises is
  indistinguishable from "not delivered yet". So the walk may not fail
  quietly: it logs and re-raises.

These tests fail on the v2.2.55/v2.2.60 code.
"""

import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.thread_dispatch import (  # noqa: E402
    _collect_workspace_deliverables, _package_summary,
)


class TestTheDeliverableListing(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.job = Path(self.tmp.name) / "jobs" / "task-1"
        self.job.mkdir(parents=True)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _write(self, rel: str, text: str) -> Path:
        p = self.job / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
        return p

    def test_a_single_document_is_listed(self) -> None:
        """The shape the product always had. It must keep working."""
        self._write("flowsync-landing-page.md", "# FlowSync\n\nReal-time ops.\n")
        files = _collect_workspace_deliverables(str(self.job))
        self.assertEqual([f["name"] for f in files],
                         ["flowsync-landing-page.md"])

    def test_a_set_of_files_is_listed(self) -> None:
        self._write("index.html", "<html><body>hi</body></html>")
        self._write("styles.css", "body{}")
        self._write("app.js", "console.log(1);")
        files = _collect_workspace_deliverables(str(self.job))
        self.assertEqual(sorted(f["name"] for f in files),
                         ["app.js", "index.html", "styles.css"])

    def test_a_nested_folder_is_listed(self) -> None:
        self._write("assets/logo.svg", "<svg/>")
        self._write("index.html", "<html></html>")
        files = _collect_workspace_deliverables(str(self.job))
        names = {f["name"] for f in files}
        self.assertIn("index.html", names)
        self.assertIn("logo.svg", names)

    def test_the_kernels_own_sidecars_are_not_deliverables(self) -> None:
        self._write("index.html", "<html></html>")
        self._write(".revisions/index.v-1.html", "<html>old</html>")
        files = _collect_workspace_deliverables(str(self.job))
        names = {f["name"] for f in files}
        self.assertIn("index.html", names)
        self.assertNotIn("index.v-1.html", names)

    def test_the_newest_file_is_first(self) -> None:
        self._write("first.md", "one")
        os.utime(self.job / "first.md", (1000, 1000))
        self._write("second.md", "two")
        os.utime(self.job / "second.md", (2000, 2000))
        files = _collect_workspace_deliverables(str(self.job))
        self.assertEqual(files[0]["name"], "second.md")

    def test_a_missing_folder_is_empty_not_an_error(self) -> None:
        files = _collect_workspace_deliverables(str(self.job / "nope"))
        self.assertEqual(files, [])

    def test_the_walk_never_fails_quietly(self) -> None:
        """A collector that returns "nothing" when it raises cannot be
        told apart from "not delivered yet". That is how a broken
        feature looks like a feature that has nothing to show."""
        import app.thread_dispatch as td
        real_walk = os.walk

        def boom(*args, **kwargs):
            raise RuntimeError("the walk is broken")

        td.os.walk = boom
        try:
            with self.assertRaises(RuntimeError):
                _collect_workspace_deliverables(str(self.job))
        finally:
            td.os.walk = real_walk


class TestThePackageSummary(unittest.TestCase):
    """The archive and the manifest, read from the same listing."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.job = Path(self.tmp.name) / "jobs" / "task-1"
        self.job.mkdir(parents=True)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_the_archive_and_the_manifest_are_picked_out(self) -> None:
        (self.job / "index.html").write_text("<html></html>", encoding="utf-8")
        (self.job / "deliverable.zip").write_bytes(b"PK\x03\x04rest")
        (self.job / "deliverable.zip.manifest.json").write_text(
            '{"format": "zip", "file_count": 1}', encoding="utf-8")
        files = _collect_workspace_deliverables(str(self.job))
        package, manifest = _package_summary(files)
        self.assertIsNotNone(package)
        self.assertEqual(package["name"], "deliverable.zip")
        self.assertEqual(manifest.get("file_count"), 1)


if __name__ == "__main__":
    unittest.main()
