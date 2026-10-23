"""The archive has ONE name, and it does not change between versions
(v2.2.111).

Live symptom: the Tico Coffee job (``fd52ea79``). Version 1 shipped
``deliverable.zip`` (5877 bytes). The grounded change shipped version 2
-- and the kernel built ``index.zip`` (6375 bytes) and left the stale
``deliverable.zip`` in the folder next to it. The kernel's own verifier
said so:

    the package for fd52ea79 did not verify: ['deliverable.zip is in
    the deliverable folder but not in the package']

So the customer who had downloaded ``deliverable.zip`` for version 1 was
looking at an archive that did not carry their change, and the new
one had a name they had never seen.

The archive names the DELIVERABLE, not one of its files. A job that
never named one is "deliverable". And the name does not change when
the job is revised.

These tests fail on the old code.
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel.tools import _package_target_name  # noqa: E402

try:
    from agentkernel.tools import _kernel_archives
except ImportError:  # pragma: no cover - the old code has no such function
    _kernel_archives = None  # type: ignore[assignment]

PRIMARY = "jobs/job-1/index.html"


class TestTheArchiveHasOneName(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.tmp.cleanup)
        self.folder = Path(self.tmp.name)

    def test_a_job_that_never_named_one_is_deliverable(self):
        """THE DEFECT: the entry file's name became the archive's name."""
        self.assertEqual(_package_target_name({}, PRIMARY), "deliverable")
        self.assertEqual(
            _package_target_name({"package_format": "zip"}, PRIMARY),
            "deliverable")

    def test_the_name_does_not_change_between_versions(self):
        """THE DEFECT: version 1 was deliverable.zip, version 2 index.zip."""
        first = _package_target_name({}, PRIMARY)
        # A revision carries the same spec, plus the revision keys.
        second = _package_target_name(
            {"revision_of": "x", "base_version": 1, "change_request": "cr"},
            PRIMARY)
        self.assertEqual(first, second)

    def test_a_declared_name_wins(self):
        """THE OLD CASE: a job that named its deliverable."""
        self.assertEqual(
            _package_target_name({"deliverable_filename": "landing-page.md"},
                                 PRIMARY),
            "landing-page")

    def test_only_the_kernels_own_packages_are_recognised(self):
        """A worker-supplied archive is an input asset, not a package."""
        self.assertIsNotNone(
            _kernel_archives,
            "the kernel cannot tell its own packages from an input asset")
        (self.folder / "deliverable.zip").write_bytes(b"PK\x03\x04")
        (self.folder / "deliverable.zip.manifest.json").write_text("{}")
        (self.folder / "assets.zip").write_bytes(b"PK\x03\x04")
        names = sorted(p.name for p in _kernel_archives(self.folder))
        self.assertEqual(names, ["deliverable.zip"])


class TestTheFolderHoldsOnePackage(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.tmp.cleanup)
        self.folder = Path(self.tmp.name)
        (self.folder / "index.html").write_text("<html>page</html>",
                                                encoding="utf-8")
        (self.folder / "styles.css").write_text(".a{color:red}",
                                                encoding="utf-8")
        # The package the customer already has, under the name version 1
        # shipped it as.
        old = self.folder / "deliverable.zip"
        with zipfile.ZipFile(old, "w") as zf:
            zf.writestr("index.html", "<html>page</html>")
        (self.folder / "deliverable.zip.manifest.json").write_text("{}")

    def test_a_package_left_over_under_another_name_is_removed(self):
        """THE DEFECT: the folder ended up with two archives."""
        from agentkernel.tools import _package_job

        class _Sub:
            deliverable_path = PRIMARY

        class _Ctx:
            company_id = "c1"

        # The job folder is <data>/companies/<cid>/workspace/jobs/<task>.
        data = Path(self.tmp.name)
        job = data / "companies" / "c1" / "workspace" / "jobs" / "job-1"
        job.mkdir(parents=True, exist_ok=True)
        for name in ("index.html", "styles.css"):
            (job / name).write_text((self.folder / name).read_text(),
                                     encoding="utf-8")
        # The stale package under the WRONG name, as version 2 left it.
        stray = job / "index.zip"
        with zipfile.ZipFile(stray, "w") as zf:
            zf.writestr("index.html", "<html>page</html>")
        (job / "index.zip.manifest.json").write_text("{}")

        old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(data)
        try:
            rel, manifest, _problems = _package_job(
                _Ctx(), _Sub(), "job-1", {"package_format": "zip"})
        finally:
            if old is None:
                os.environ.pop("AGENT_CORP_DATA", None)
            else:
                os.environ["AGENT_CORP_DATA"] = old

        self.assertEqual(rel, "jobs/job-1/deliverable.zip")
        self.assertFalse(stray.exists(),
                         "the package left over under the old name must not "
                         "stay next to the new one")
        self.assertFalse((job / "index.zip.manifest.json").exists())
        with zipfile.ZipFile(job / "deliverable.zip") as zf:
            names = zf.namelist()
        self.assertNotIn("index.zip", names,
                         "the deliverable must not contain a zip inside it")
        self.assertIn("index.html", names)
        self.assertIn("styles.css", names)


if __name__ == "__main__":
    unittest.main()
