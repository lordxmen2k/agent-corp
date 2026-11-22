"""THE PACKER AND THE VERIFIER MUST READ THE SAME TREE.

v2.2.326. Found LIVE, in the customer's own job (company ``b0882d0f5ac3``,
job ``44c4247c-b201-4c5f-aa68-6a773cb85135``), on the deployed v2.2.325
build on 2026-11-22.

The worker wrote a PWA icon at a path that names the job folder twice::

    <job folder>/jobs/44c4247c-.../frontend/public/icons/icon-512.png

The packer re-roots that path (v2.2.321), so the archive and its manifest
DO hold ``frontend/public/icons/icon-512.png``. The VERIFIER did not: it
compared the archive against the RAW folder listing, so it said::

    jobs/<job>/frontend/public/icons/icon-512.png is in the deliverable
        folder but not in the package
    frontend/public/icons/icon-512.png is in the package but not in the
        deliverable folder

Two false problems about one file that was in the package all along -- and
the delivery was BLOCKED on them. A package that cannot verify is a
package that cannot ship, so a disagreement between the two readers of the
job's tree is a delivery blocker, not a cosmetic difference.

THE RULE

One reader for the name a path ships under, and the verifier reads the
folder through the packer's own reader.

These tests fail on the old code, and they fail on ASSERTIONS: the old
``verify_package`` has no ``job_id``, so the call is wrapped and the
TypeError is turned into a statement of what the verifier must be able to
do. A missing keyword is a fact about the code, and a fact is asserted,
not raised.
"""
from __future__ import annotations

import sys
import unittest
import zipfile
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel import package as pkg  # noqa: E402

JOB = "44c4247c-b201-4c5f-aa68-6a773cb85135"
ICON = "frontend/public/icons/icon-512.png"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64


def _the_reader() -> object:
    """The one reader of the name a path ships under.

    A packer and a verifier that each carry their own copy of the rule is
    how the two copies drifted -- so the reader is ONE function, and this
    is how the test asks for it.
    """
    reader = getattr(pkg, "_the_shipped_name", None)
    if reader is None:
        raise AssertionError(
            "there must be ONE reader of the name a path ships under, and "
            "the packer and the verifier must both ask it: the package "
            "module has no _the_shipped_name")
    return reader


class TestOneReaderForTheShippedName(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    # ---- the reader itself ---------------------------------------------
    def test_the_reader_exists(self) -> None:
        _the_reader()

    def test_the_reader_keeps_a_path_that_is_already_in_the_tree(self) -> None:
        reader = _the_reader()
        self.assertEqual(reader("compose.yaml", "jobs/%s/" % JOB, set()),
                         "compose.yaml")

    def test_the_reader_re_roots_a_path_that_names_the_job_folder_twice(
            self) -> None:
        reader = _the_reader()
        doubled = "jobs/%s/%s" % (JOB, ICON)
        self.assertEqual(reader(doubled, "jobs/%s/" % JOB, set()), ICON,
                         "a path that names the job folder twice is the "
                         "same file: it ships at the path the job owes")

    def test_the_reader_drops_another_jobs_tree(self) -> None:
        reader = _the_reader()
        self.assertIsNone(
            reader("jobs/other-job/stray.txt", "jobs/%s/" % JOB, set()),
            "another job's folder is not part of this package")

    def test_the_declared_path_wins_over_the_doubled_copy(self) -> None:
        reader = _the_reader()
        doubled = "jobs/%s/%s" % (JOB, ICON)
        self.assertIsNone(reader(doubled, "jobs/%s/" % JOB, {ICON}),
                          "the customer gets ONE file: the one at the "
                          "declared path")

    # ---- the verifier reads the tree the way the packer read it --------
    def _folder(self) -> Path:
        """A job folder whose icon was written at the DOUBLED path."""
        doubled = self.root / "jobs" / JOB
        (doubled / "frontend" / "public" / "icons").mkdir(parents=True)
        (doubled / "frontend" / "public" / "icons" / "icon-512.png").write_bytes(
            PNG)
        (self.root / "compose.yaml").write_text("services: {}\n",
                                                 encoding="utf-8")
        return self.root

    def _verify(self, archive: Path, manifest: object, folder: Path):
        try:
            return pkg.verify_package(archive, manifest, folder=folder,
                                      job_id=JOB)
        except TypeError as exc:
            raise AssertionError(
                "the verifier must be able to read the job's tree the way "
                "the packer read it, so it has to be told which job this "
                "is: %s" % exc) from exc

    def test_a_package_whose_file_sits_at_the_doubled_path_verifies(
            self) -> None:
        """THE FIX. The file is in the package; the verifier must say so."""
        root = self._folder()
        archive = root / "deliverable.zip"
        manifest = pkg.package_directory(root, archive, "zip", job_id=JOB)
        ok, problems = self._verify(archive, manifest, root)
        self.assertTrue(ok, "the package did not verify: %r" % (problems,))

    def test_the_verifier_and_the_packer_agree_on_the_names(self) -> None:
        root = self._folder()
        archive = root / "deliverable.zip"
        manifest = pkg.package_directory(root, archive, "zip", job_id=JOB)
        listed = {f.path for f in manifest.files}
        self.assertIn(ICON, listed,
                      "the packer ships the icon at the path the job owes")
        with zipfile.ZipFile(archive) as zf:
            in_the_zip = {n for n in zf.namelist() if not n.endswith("/")}
        self.assertEqual(in_the_zip - {pkg.MANIFEST_NAME}, listed,
                         "the manifest describes EXACTLY what is in the "
                         "archive")

    def test_the_archive_really_holds_the_icon_at_the_declared_path(
            self) -> None:
        root = self._folder()
        archive = root / "deliverable.zip"
        pkg.package_directory(root, archive, "zip", job_id=JOB)
        with zipfile.ZipFile(archive) as zf:
            names = set(zf.namelist())
        self.assertIn(ICON, names)
        self.assertFalse([n for n in names if n.startswith("jobs/")],
                         "the package is the job's own tree")


class TestTheOldCaseStillHolds(unittest.TestCase):
    """The cases that were right before are right now."""

    def setUp(self) -> None:
        self.tmp = TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "app.js").write_text("console.log('hello');",
                                          encoding="utf-8")
        (self.root / "index.html").write_text("<h1>Acme</h1>",
                                              encoding="utf-8")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_a_good_package_verifies(self) -> None:
        archive = self.root / "out.zip"
        manifest = pkg.package_directory(self.root, archive, "zip")
        ok, problems = pkg.verify_package(archive, manifest, folder=self.root)
        self.assertTrue(ok, problems)

    def test_a_missing_file_is_still_caught(self) -> None:
        archive = self.root / "out.zip"
        manifest = pkg.package_directory(self.root, archive, "zip")
        (self.root / "app.js").unlink()
        ok, problems = pkg.verify_package(archive, manifest, folder=self.root)
        self.assertFalse(ok)
        self.assertTrue(any("app.js" in p for p in problems))

    def test_a_stale_package_is_still_caught(self) -> None:
        archive = self.root / "out.zip"
        manifest = pkg.package_directory(self.root, archive, "zip")
        (self.root / "extra.js").write_text("new", encoding="utf-8")
        ok, problems = pkg.verify_package(archive, manifest, folder=self.root)
        self.assertFalse(ok)
        self.assertTrue(any("extra.js" in p for p in problems))

    def test_the_archive_never_contains_itself(self) -> None:
        archive = self.root / "out.zip"
        pkg.package_directory(self.root, archive, "zip")
        with zipfile.ZipFile(archive) as zf:
            names = zf.namelist()
        self.assertNotIn("out.zip", names)
        self.assertNotIn("out.zip.manifest.json", names)

    def test_a_package_without_a_job_id_is_unchanged(self) -> None:
        """Without the job id the reader cannot re-root, and that stands."""
        doubled = self.root / "jobs" / JOB
        doubled.mkdir(parents=True, exist_ok=True)
        (doubled / "zebra.txt").write_text("x", encoding="utf-8")
        rels = [rel for _path, rel in pkg._safe_members(self.root, (), ())]
        self.assertIn("jobs/%s/zebra.txt" % JOB, rels)


if __name__ == "__main__":
    unittest.main()
