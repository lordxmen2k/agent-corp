"""A NESTED JOB TREE IS NOT PART OF THE JOB'S OWN TREE (v2.2.322).

Found LIVE on the customer's own job, measured on the deployed v2.2.321
build, 2026-11-22: the LumiGreet job
``44c4247c-b201-4c5f-aa68-6a773cb85135`` (Software Developer Corp
``b0882d0f5ac3``).

WHAT HAPPENED
-------------

The job owes three PWA icons, and the web manifest names all three::

    "icons": [
      {"src": "/icons/icon-192.png", "sizes": "192x192"},
      {"src": "/icons/icon-512.png", "sizes": "512x512"},
      {"src": "/icons/icon-maskable-512.png", "sizes": "512x512"}
    ]

Two of them landed at the declared path. The third landed HERE::

    <job folder>/jobs/44c4247c-.../frontend/public/icons/icon-512.png

A path that names the job folder TWICE (v2.2.321 found how it got
there: the kernel's own brief named the canonical path to a script whose
working directory IS the job folder).

THE LOOP
--------

The manifest reader resolves an asset by looking for a file with that
name ANYWHERE under the job folder. The doubled copy's name ends with
``icons/icon-512.png``, so the reader found it -- and the reader is the
ONE that says where the file belongs. So the closure said the job owed::

    jobs/44c4247c-.../frontend/public/icons/icon-512.png

a path that names the job folder twice. The plan made a piece for it,
the piece wrote it there, and the next reading found it there again.
The job looped for ever on an icon, and the DECLARED file was never
written at all.

THE MEASURED PROOF
-------------------

The closure of the customer's job, read out of the deployed build:

    frontend/public/icons/icon-192.png
    jobs/44c4247c-.../frontend/public/icons/icon-512.png      <-- DOUBLED
    frontend/public/icons/icon-maskable-512.png
    frontend/vite.config.ts

Two icons clean, one doubled -- the one whose copy is in the nested
tree. The manifest itself is CORRECT; it says ``/icons/icon-512.png``.

THE RULE
--------

**The package is the job's OWN tree.** A member whose path starts with
``jobs/`` is not part of it -- that is the packer's rule (v2.2.321) --
and a path that names the job folder is not a path inside the job
folder. So the manifest reader must not resolve an asset to a file in a
nested tree, and the existence check must not be satisfied by one.

These tests fail on the old tree on the ASSERTION.
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

from agentkernel import manifestcheck  # noqa: E402

JOB = "44c4247c-b201-4c5f-aa68-6a773cb85135"
ICON = "frontend/public/icons/icon-512.png"
MANIFEST = "frontend/public/manifest.webmanifest"

MANIFEST_CONTENT = """{
  "name": "LumiGreet",
  "icons": [
    {"src": "/icons/icon-192.png", "sizes": "192x192", "type": "image/png"},
    {"src": "/icons/icon-512.png", "sizes": "512x512", "type": "image/png"},
    {"src": "/icons/icon-maskable-512.png", "sizes": "512x512",
     "type": "image/png"}
  ]
}
"""


class _Tree(unittest.TestCase):
    """A job folder, with a manifest and one icon."""

    def setUp(self) -> None:
        self._tmp = tempfile.mkdtemp(prefix="v2322-")
        self.root = Path(self._tmp)
        (self.root / "frontend" / "public" / "icons").mkdir(parents=True)
        (self.root / "frontend" / "public" / MANIFEST.split(
            "frontend/public/")[1]).write_text(
                MANIFEST_CONTENT, encoding="utf-8")

    def _write_icon(self, rel: str) -> Path:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"\x89PNG\r\n\x1a\n" + b"x" * 64)
        return path

    def _write_the_nested_copy(self) -> Path:
        return self._write_icon("jobs/%s/%s" % (JOB, ICON))


class TestTheExistence(_Tree):
    """A NESTED COPY DOES NOT SATISFY THE REFERENCE."""

    def test_the_nested_copy_does_not_satisfy_the_reference(self) -> None:
        self._write_the_nested_copy()
        self.assertFalse(
            manifestcheck._exists_in(self.root, "/icons/icon-512.png"),
            "the icon is not in the package: it is inside a nested jobs/ "
            "tree, and the declared file is not there at all")

    def test_the_copy_in_the_job_tree_satisfies_the_reference(self) -> None:
        """The old case still works: the file in the tree is found."""
        self._write_icon(ICON)
        self.assertTrue(
            manifestcheck._exists_in(self.root, "/icons/icon-512.png"),
            "the icon is in the job's own tree")

    def test_the_missing_reference_is_reported(self) -> None:
        self._write_icon("frontend/public/icons/icon-192.png")
        self._write_the_nested_copy()
        missing = manifestcheck.missing_references(
            MANIFEST_CONTENT, self.root)
        self.assertIn("/icons/icon-512.png", missing,
                      "the manifest points at an icon the package does not "
                      "hold: the nested copy is not the package")
        self.assertNotIn("/icons/icon-192.png", missing,
                         "an icon the package holds is not missing")


class TestTheResolution(_Tree):
    """THE FILE BELONGS INSIDE THE JOB'S OWN TREE."""

    def test_the_asset_resolves_to_the_job_relative_path(self) -> None:
        self._write_the_nested_copy()
        resolved = manifestcheck._resolve_asset(
            self.root, "frontend/public", "icons/icon-512.png")
        self.assertEqual(ICON, resolved,
                         "the file belongs at the path inside the job "
                         "folder, not at the doubled path the nested copy "
                         "sits at")

    def test_the_asset_resolves_to_the_copy_that_is_in_the_tree(self) -> None:
        """The old case still works: the file that is there wins."""
        self._write_icon(ICON)
        self._write_the_nested_copy()
        resolved = manifestcheck._resolve_asset(
            self.root, "frontend/public", "icons/icon-512.png")
        self.assertEqual(ICON, resolved,
                         "the copy in the job's own tree is the one")

    def test_the_referenced_paths_are_all_inside_the_job_folder(self) -> None:
        self._write_the_nested_copy()
        paths = manifestcheck.referenced_asset_paths(
            self.root, MANIFEST, MANIFEST_CONTENT)
        for path in paths:
            self.assertFalse(path.startswith("jobs/"),
                             "a path that names the job folder is not a path "
                             "inside the job folder: %r" % (path,))

    def test_the_nested_tree_is_not_part_of_the_job(self) -> None:
        self.assertTrue(manifestcheck._is_in_the_job_tree(ICON),
                        "the job's own files are in its own tree")
        self.assertFalse(manifestcheck._is_in_the_job_tree(
            "jobs/%s/%s" % (JOB, ICON)),
            "a nested job folder is not part of this job's tree")


if __name__ == "__main__":
    unittest.main()
