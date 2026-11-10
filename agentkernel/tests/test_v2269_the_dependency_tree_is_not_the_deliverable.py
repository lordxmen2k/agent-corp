"""v2.2.269: THE DEPENDENCY TREE IS NOT THE DELIVERABLE.

    "I asked you to fix it all why you give me excuses and unfinished
    jobs"

WHAT THE CUSTOMER WAS GOING TO GET. The LumiGreet job (8d350c8a) runs
``npm install`` inside its own folder, so ``node_modules`` sits next
to the deliverable: 173 MB and 8,511 files. The customer's archive is
built from the job folder, so that dependency tree was going to ship
-- a quarter of a gigabyte of files that are reproducible from
``package-lock.json`` and are not the customer's work.

It was also a lie in the consistency check. Since v2.2.268 the
deliverable is what ships, so a page that links to ``/favicon.ico``
must not be satisfied by ``node_modules/pino/favicon.ico``.

ONE rule, in the ONE place that decides what the package carries:
``package.EXCLUDED_NAMES``.
"""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel import package  # noqa: E402


class TestThePackageCarriesTheWork(unittest.TestCase):
    def test_the_dependency_tree_is_not_packed(self) -> None:
        """THE FIX. The customer's download stays small."""
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root = Path(tmp)
            (root / "node_modules" / "pino").mkdir(parents=True)
            (root / "node_modules" / "pino" / "favicon.ico").write_bytes(
                b"\x00")
            (root / "frontend").mkdir()
            (root / "frontend" / "index.html").write_text("<html/>",
                                                         encoding="utf-8")
            names = package.list_files(root)
            self.assertIn("frontend/index.html", names)
            self.assertNotIn("node_modules/pino/favicon.ico", names)
            self.assertFalse([n for n in names if n.startswith("node_modules")])

    def test_the_archive_does_not_carry_it(self) -> None:
        """THE FIX. The archive and the listing agree."""
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root = Path(tmp)
            (root / "node_modules" / "left-pad").mkdir(parents=True)
            (root / "node_modules" / "left-pad" / "index.js").write_text(
                "module.exports = 1;\n", encoding="utf-8")
            (root / "index.html").write_text("<html/>", encoding="utf-8")
            archive = root / "deliverable.zip"
            manifest = package.package_directory(root, archive, "zip")
            self.assertTrue(manifest)
            import zipfile
            with zipfile.ZipFile(archive) as z:
                entries = z.namelist()
            self.assertIn("index.html", entries)
            self.assertFalse([e for e in entries if "node_modules" in e],
                             "the dependency tree shipped: %r" % (entries,))


if __name__ == "__main__":
    unittest.main()
