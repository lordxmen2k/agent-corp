"""v2.2.271: A DECLARED FILE SHIPS, EVEN WHEN ITS NAME IS HIDDEN.

    "All this is your garbage, nothing works:"

WHAT THE CUSTOMER WAS GOING TO GET. The LumiGreet job (8d350c8a) has a
contract that names twenty-eight files. Four of them were NOT in the
customer's archive:

    .env.example
    .github/workflows/ci.yml
    .github/workflows/deploy.yml
    tests/integration/api.test.ts

The first three are HIDDEN names -- they begin with a dot -- and the
packaging left out every hidden path, because the KERNEL's own sidecars
(``.revisions``, ``.tmp``) are hidden and are not the customer's work.
So the customer's CI workflows and their environment example were
silently dropped from the zip, and the quality score read the contract
criterion as 0.

THE RULE. A hidden path is the kernel's business only when the
kernel's own sidecars are what it is. A file the CONTRACT names belongs
to the customer, whatever its name looks like -- and a secret that is
not declared (".env") still does not ship.

ONE reader: ``package.declared_names``.
"""
from __future__ import annotations

import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel import package  # noqa: E402

CONTRACT = {"required_files": [".env.example",
                               ".github/workflows/ci.yml",
                               "frontend/index.html",
                               "compose.yaml"]}


class TestThePackageCarriesTheContract(unittest.TestCase):
    def _folder(self, root: Path) -> None:
        (root / ".github" / "workflows").mkdir(parents=True)
        (root / ".github" / "workflows" / "ci.yml").write_text(
            "name: ci\n", encoding="utf-8")
        (root / ".env.example").write_text("POSTGRES_PASSWORD=\n",
                                           encoding="utf-8")
        (root / ".env").write_text("POSTGRES_PASSWORD=secret\n",
                                   encoding="utf-8")
        (root / "frontend").mkdir()
        (root / "frontend" / "index.html").write_text("<html/>",
                                                       encoding="utf-8")
        (root / "compose.yaml").write_text("services: {}\n", encoding="utf-8")

    def test_the_declared_hidden_files_ship(self) -> None:
        """THE FIX. The customer's CI and env example."""
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root = Path(tmp)
            self._folder(root)
            archive = root / "deliverable.zip"
            package.package_directory(root, archive, "zip",
                                      contract=CONTRACT)
            with zipfile.ZipFile(archive) as z:
                names = z.namelist()
        self.assertIn(".env.example", names)
        self.assertIn(".github/workflows/ci.yml", names)

    def test_a_secret_that_was_not_declared_does_not_ship(self) -> None:
        """THE FIX. The rule is not "hidden files ship"."""
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root = Path(tmp)
            self._folder(root)
            archive = root / "deliverable.zip"
            package.package_directory(root, archive, "zip",
                                      contract=CONTRACT)
            with zipfile.ZipFile(archive) as z:
                names = z.namelist()
        self.assertNotIn(".env", names)

    def test_the_listing_agrees_with_the_archive(self) -> None:
        """THE FIX. One reader, so the two cannot disagree."""
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root = Path(tmp)
            self._folder(root)
            names = package.list_files(
                root, declared=package.declared_names(CONTRACT))
        self.assertIn(".env.example", names)
        self.assertIn(".github/workflows/ci.yml", names)
        self.assertNotIn(".env", names)

    def test_the_verifier_does_not_call_a_good_package_broken(self) -> None:
        """THE FIX. The archive and the folder are compared the same way."""
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root = Path(tmp)
            self._folder(root)
            archive = root / "deliverable.zip"
            manifest = package.package_directory(root, archive, "zip",
                                                 contract=CONTRACT)
            ok, problems = package.verify_package(
                archive, manifest, folder=root,
                declared=package.declared_names(CONTRACT))
        self.assertTrue(ok, "the package did not verify: %r" % (problems,))

    def test_the_reader_names_both_forms(self) -> None:
        """THE FIX. ONE reader for what the customer asked for."""
        names = package.declared_names(CONTRACT)
        self.assertIn(".env.example", names)
        self.assertIn(".github/workflows/ci.yml", names)


if __name__ == "__main__":
    unittest.main()
