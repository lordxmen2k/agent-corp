"""v2.2.370 -- THE PACKER DOES NOT PACK BYTECODE.

Measured on the operator's own live job (48f3ba8f), 2026-11-30, on the
deployed v2.2.369 build -- the job that DELIVERED.

THE MEASUREMENT

The delivered package is 37,267 bytes and 15,532 of them are this:

    data/__pycache__/fetcher.cpython-312.pyc

The worker RAN its module, Python wrote the cache, and the packer packed
the cache. It was in the manifest too -- file_count 7 for six declared
files -- and it was in the reviewer's request: 15,529 characters of
bytecode in a request whose whole budget is 32,768.

A .pyc is a build artefact of the machine that ran the code. It is not
the code the customer asked for, it is not in the contract, and it is
never the deliverable.

THE RULE

THE PACKER PACKS THE DELIVERABLE, NOT THE JOB FOLDER. Python's compiled
cache is left out of the manifest, out of the listing and out of the
archive -- the three readers that decide what ships.

A DECLARED file still ships (v2.2.271): if the customer's contract names
a .pyc, that file is the customer's.

These tests fail on the old tree on the ASSERTION and not on an import.
"""
from __future__ import annotations

import tempfile
import unittest
import zipfile
from pathlib import Path

from agentkernel.package import (build_manifest, collect_files, list_files,
                                  package_directory, verify_package)


class _Case(unittest.TestCase):
    """A job folder with a source file and the cache Python left beside it."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.job = self.root / "job"
        (self.job / "data" / "__pycache__").mkdir(parents=True)
        (self.job / "server").mkdir(parents=True)
        (self.job / "data" / "fetcher.py").write_text(
            "def fetch_quotes():\n    return []\n", encoding="utf-8")
        (self.job / "data" / "__pycache__" / "fetcher.cpython-312.pyc").write_bytes(
            b"\x00\x0f\r\n\x00\x00\x00\x00" + b"compiled bytecode" * 64)
        (self.job / "server" / "main.py").write_text("app = 1\n", encoding="utf-8")

    def tearDown(self) -> None:
        self.tmp.cleanup()


class TestThePackerDoesNotPackBytecode(_Case):
    """v2.2.370."""

    def test_the_manifest_does_not_list_the_bytecode(self) -> None:
        """THE DEFECT. The manifest listed seven files for six."""
        entries = collect_files(self.job)
        paths = [e.path for e in entries]
        self.assertNotIn("data/__pycache__/fetcher.cpython-312.pyc", paths,
                         "the compiled cache is a build artefact of the "
                         "machine that ran the code, not the deliverable")
        self.assertEqual(len(paths), 2, "the six declared files, and only "
                         "those: %r" % (paths,))

    def test_the_listing_does_not_list_the_bytecode(self) -> None:
        paths = list_files(self.job)
        self.assertNotIn("data/__pycache__/fetcher.cpython-312.pyc", paths)
        self.assertIn("data/fetcher.py", paths,
                      "the real source file still comes along")

    def test_the_archive_does_not_contain_the_bytecode(self) -> None:
        """THE DEFECT. 15,532 of the package's 37,267 bytes."""
        out = self.root / "deliverable.zip"
        package_directory(self.job, out)
        with zipfile.ZipFile(out) as zf:
            names = zf.namelist()
        self.assertNotIn("data/__pycache__/fetcher.cpython-312.pyc", names,
                         "the customer's zip carried the worker's bytecode")
        self.assertIn("data/fetcher.py", names)
        self.assertIn("server/main.py", names)

    def test_the_manifest_and_the_archive_agree(self) -> None:
        """THE KEPT INVARIANT. The verifier still passes."""
        out = self.root / "deliverable.zip"
        manifest = build_manifest(self.job)
        package_directory(self.job, out)
        problems = verify_package(out, manifest, job_id="")
        self.assertEqual(
            [p for p in (problems or []) if "bytecode" in str(p)
             or "__pycache__" in str(p)], [],
            "the verifier sees no bytecode and the archive agrees with the "
            "manifest: %r" % (problems,))

    def test_a_declared_bytecode_file_still_ships(self) -> None:
        """THE KEPT INVARIANT. A DECLARED file ships (v2.2.271)."""
        entries = collect_files(self.job, declared=(
            "data/__pycache__/fetcher.cpython-312.pyc",))
        paths = [e.path for e in entries]
        self.assertIn("data/__pycache__/fetcher.cpython-312.pyc", paths,
                      "if the customer's contract names a .pyc, that file is "
                      "the customer's: %r" % (paths,))


if __name__ == "__main__":
    unittest.main()
