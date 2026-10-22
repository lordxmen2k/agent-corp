"""A deliverable is a PACKAGE: every file listed, and one archive.

v2.2.55. The product could only do one job shape: a document. A
landing page, a web app, a game or an image set is SEVERAL files, and
"the deliverable" was a single path that the QC judged as prose.

The contract is now:

* every file the worker wrote is LISTED -- a manifest with the path,
  size, sha256 and kind of each;
* all of them are packed into ONE archive (zip, tar or tar.gz);
* the individual files stay downloadable ALWAYS, so a corrupt archive
  costs a click and not the work.

These tests fail on the old code: the module did not exist.
"""
from __future__ import annotations

import sys
import unittest
import zipfile
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel import brief as brief_contract  # noqa: E402
from agentkernel import package as pkg  # noqa: E402


def _make_job(folder: Path) -> Path:
    """A small landing page: an entry point, a stylesheet, a script."""
    job = folder / "jobs" / "task-1"
    job.mkdir(parents=True)
    (job / "index.html").write_text(
        "<!doctype html><html><head><title>Acme</title>"
        "<link rel='stylesheet' href='styles.css'></head>"
        "<body><h1>Acme</h1><p>Pricing and Contact</p>"
        "<script src='app.js'></script></body></html>",
        encoding="utf-8")
    (job / "styles.css").write_text("body { font-family: sans-serif; }",
                                    encoding="utf-8")
    (job / "app.js").write_text("console.log('hello');", encoding="utf-8")
    return job


class TestThePackage(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.job = _make_job(self.root)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    # ---- the manifest --------------------------------------------------
    def test_the_manifest_lists_every_file(self) -> None:
        manifest = pkg.build_manifest(self.job)
        self.assertEqual(manifest.file_count, 3)
        self.assertEqual(manifest.paths(),
                         ["app.js", "index.html", "styles.css"])
        self.assertEqual(manifest.total_bytes, sum(
            f.size for f in manifest.files))

    def test_every_entry_carries_a_size_and_a_hash(self) -> None:
        manifest = pkg.build_manifest(self.job)
        for entry in manifest.files:
            self.assertGreater(entry.size, 0)
            self.assertEqual(len(entry.sha256), 64)
            self.assertEqual(entry.kind, "text")

    def test_a_binary_file_is_not_called_text(self) -> None:
        (self.job / "logo.png").write_bytes(
            b"\x89PNG\r\n\x1a\n" + b"\x00" * 64)
        manifest = pkg.build_manifest(self.job)
        entry = next(f for f in manifest.files if f.path == "logo.png")
        self.assertEqual(entry.kind, "binary")

    def test_the_manifest_is_sorted_and_therefore_reproducible(self) -> None:
        one = pkg.build_manifest(self.job).as_dict()
        two = pkg.build_manifest(self.job).as_dict()
        self.assertEqual(one, two)
        self.assertEqual([f["path"] for f in one["files"]],
                         sorted(f["path"] for f in one["files"]))

    def test_the_manifest_skips_the_kernels_own_sidecars(self) -> None:
        rev = self.job / ".revisions"
        rev.mkdir()
        (rev / "old.md").write_text("old", encoding="utf-8")
        manifest = pkg.build_manifest(self.job)
        self.assertNotIn(".revisions/old.md", manifest.paths())

    # ---- the archive ----------------------------------------------------
    def test_the_zip_contains_every_file(self) -> None:
        out = self.job / "landing-page.zip"
        pkg.package_directory(self.job, out, "zip")
        with zipfile.ZipFile(out) as zf:
            names = set(zf.namelist())
        self.assertIn("index.html", names)
        self.assertIn("styles.css", names)
        self.assertIn("app.js", names)

    def test_the_archive_carries_a_manifest_of_its_contents(self) -> None:
        out = self.job / "landing-page.zip"
        pkg.package_directory(self.job, out, "zip")
        with zipfile.ZipFile(out) as zf:
            text = zf.read("MANIFEST.txt").decode("utf-8")
        self.assertIn("index.html", text)
        self.assertIn("styles.css", text)
        self.assertIn("3", text)

    def test_the_archive_never_contains_itself(self) -> None:
        out = self.job / "landing-page.zip"
        pkg.package_directory(self.job, out, "zip")
        with zipfile.ZipFile(out) as zf:
            names = zf.namelist()
        self.assertNotIn("landing-page.zip", names)
        self.assertNotIn("landing-page.zip.manifest.json", names)

    def test_repackaging_does_not_nest_the_previous_archive(self) -> None:
        first = self.job / "landing-page.zip"
        pkg.package_directory(self.job, first, "zip")
        second = self.job / "again.zip"
        manifest = pkg.package_directory(self.job, second, "zip")
        self.assertNotIn("landing-page.zip", manifest.paths())

    def test_tar_and_tar_gz_are_supported(self) -> None:
        for fmt, name in (("tar", "out.tar"), ("tar.gz", "out.tar.gz")):
            out = self.job / name
            manifest = pkg.package_directory(self.job, out, fmt)
            self.assertEqual(manifest.format, fmt)
            names = pkg.list_package(out)
            self.assertIn("index.html", names)
            self.assertIn("MANIFEST.txt", names)

    def test_an_unknown_format_is_refused_rather_than_guessed(self) -> None:
        with self.assertRaises(pkg.PackageError):
            pkg.normalise_format("rar")
        with self.assertRaises(pkg.PackageError):
            pkg.package_directory(self.job, self.job / "x.rar", "rar")

    def test_tar_gz_and_tgz_are_the_same_format(self) -> None:
        self.assertEqual(pkg.normalise_format("tgz"), "tar.gz")
        self.assertEqual(pkg.normalise_format(".ZIP"), "zip")

    # ---- verification --------------------------------------------------
    def test_a_good_archive_verifies(self) -> None:
        out = self.job / "landing-page.zip"
        manifest = pkg.package_directory(self.job, out, "zip")
        ok, problems = pkg.verify_package(out, manifest)
        self.assertTrue(ok, problems)

    def test_a_corrupt_archive_is_caught(self) -> None:
        out = self.job / "landing-page.zip"
        manifest = pkg.package_directory(self.job, out, "zip")
        out.write_bytes(b"this is not a zip file")
        ok, problems = pkg.verify_package(out, manifest)
        self.assertFalse(ok)
        self.assertTrue(problems)

    def test_a_missing_file_is_caught(self) -> None:
        out = self.job / "landing-page.zip"
        manifest = pkg.package_directory(self.job, out, "zip")
        (self.job / "app.js").unlink()
        ok, problems = pkg.verify_package(out, manifest, folder=self.job)
        self.assertFalse(ok)
        self.assertTrue(any("app.js" in p for p in problems))

    def test_a_stale_package_is_caught(self) -> None:
        """A package built before the last edit ships yesterday's work."""
        out = self.job / "landing-page.zip"
        manifest = pkg.package_directory(self.job, out, "zip")
        (self.job / "extra.js").write_text("new", encoding="utf-8")
        ok, problems = pkg.verify_package(out, manifest, folder=self.job)
        self.assertFalse(ok)
        self.assertTrue(any("extra.js" in p for p in problems))

    def test_the_individual_files_survive_a_broken_archive(self) -> None:
        """The whole point: a bad zip is a click, not a lost deliverable."""
        out = self.job / "landing-page.zip"
        pkg.package_directory(self.job, out, "zip")
        out.write_bytes(b"broken")
        self.assertTrue((self.job / "index.html").is_file())
        self.assertTrue((self.job / "styles.css").is_file())
        self.assertTrue((self.job / "app.js").is_file())

    # ---- extraction safety ---------------------------------------------
    def test_extraction_refuses_to_write_outside_the_folder(self) -> None:
        out = self.job / "evil.zip"
        with zipfile.ZipFile(out, "w") as zf:
            zf.writestr("../escaped.txt", "nope")
        with self.assertRaises(pkg.PackageError):
            pkg.extract_package(out, self.root / "unpacked")

    def test_extraction_writes_the_files(self) -> None:
        out = self.job / "landing-page.zip"
        pkg.package_directory(self.job, out, "zip")
        dest = self.root / "unpacked"
        written = pkg.extract_package(out, dest)
        self.assertIn("index.html", written)
        self.assertTrue((dest / "styles.css").is_file())

    # ---- does it actually RUN? ------------------------------------------
    def test_a_real_page_answers(self) -> None:
        ok, problems = pkg.serve_and_probe(
            self.job, entry="index.html", expect_text="Pricing")
        self.assertTrue(ok, problems)

    def test_a_page_missing_the_expected_text_fails(self) -> None:
        ok, problems = pkg.serve_and_probe(
            self.job, entry="index.html", expect_text="checkout")
        self.assertFalse(ok)
        self.assertTrue(any("checkout" in p for p in problems))

    def test_a_missing_entry_point_fails(self) -> None:
        ok, problems = pkg.serve_and_probe(self.job, entry="nope.html")
        self.assertFalse(ok)
        self.assertTrue(any("nope.html" in p for p in problems))


class TestTheBriefDeclaresTheContract(unittest.TestCase):
    """The brief states the contract; the card is only the default."""

    def test_a_brief_can_declare_required_files(self) -> None:
        text = ("Build the site.\n\nRequired files:\nindex.html\n"
                "styles.css\napp.js\n")
        self.assertEqual(brief_contract.declared_files(text),
                         ["index.html", "styles.css", "app.js"])

    def test_a_brief_can_declare_files_inline(self) -> None:
        text = "Build the site. Required files: `index.html`, `styles.css`"
        self.assertEqual(brief_contract.declared_files(text),
                         ["index.html", "styles.css"])

    def test_a_brief_that_declares_nothing_declares_nothing(self) -> None:
        self.assertEqual(brief_contract.declared_files("Write a README."),
                         [])

    def test_a_brief_can_declare_a_contract_block(self) -> None:
        text = (
            "Build the landing page.\n\n"
            "Deliverable contract:\n"
            "  files: index.html, styles.css, app.js\n"
            "  entry: index.html\n"
            "  contains: Pricing, Contact\n"
            "  package: zip\n")
        contract = brief_contract.declared_contract(text)
        self.assertEqual(contract["required_files"],
                         ["index.html", "styles.css", "app.js"])
        self.assertEqual(contract["entry"], "index.html")
        self.assertEqual(contract["contains"], ["Pricing", "Contact"])
        self.assertEqual(contract["package_format"], "zip")

    def test_the_structured_spec_wins_over_the_parsed_block(self) -> None:
        spec = {
            "text": ("Deliverable contract:\n  files: index.html\n"
                     "  entry: index.html\n"),
            "deliverable_spec": {"required_files": ["index.html", "app.js"]},
        }
        contract = brief_contract.contract_for(spec)
        self.assertEqual(contract["required_files"],
                         ["index.html", "app.js"])

    def test_the_contract_becomes_machine_checks(self) -> None:
        checks = brief_contract.contract_checks({
            "required_files": ["index.html", "app.js"],
            "entry": "index.html",
            "contains": ["Pricing"],
        })
        self.assertEqual(checks["required_files"],
                         ["index.html", "app.js"])
        self.assertEqual(checks["runs"]["entry"], "index.html")
        self.assertEqual(checks["runs"]["expect_text"], "Pricing")

    def test_a_brief_with_no_contract_has_no_checks(self) -> None:
        self.assertEqual(brief_contract.contract_checks({}), {})
        self.assertEqual(brief_contract.contract_for({}), {})


if __name__ == "__main__":
    unittest.main()
