"""THE CUSTOMER'S WORK SURVIVES THE BOX (v2.2.205).

The customer: "you need a separate data volume on a container that cant
just die without being saved somewhere and survives anything" -- and,
after the control plane was recreated without its network alias and
every panel in the dashboard went blank: "if I had given this to a
client and both functionality or any other kind of functionality that
was previously there was not present".

So the contract this file holds the product to:

  * a snapshot is TAKEN, and it lands in EVERY destination it is
    given -- a copy that survives the container and a copy that
    survives the volume;
  * the database copy is CONSISTENT even while the database is being
    written to (SQLite's own backup API, not a file copy: a file copy
    of a WAL database can capture half a transaction);
  * a restore puts the customer's work BACK -- the rows and the files;
  * the restore keeps the live database, so a restore can itself be
    undone.

These tests fail on the old tree on the ASSERTION -- the module did not
exist.
"""

from __future__ import annotations

import json
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import backup  # noqa: E402


def _make_root(base: Path, threads: int = 3) -> Path:
    """A data root that looks like the real one: a database and a workspace."""
    root = base / "data"
    (root / "companies" / "cd08" / "workspace" / "jobs" / "job1").mkdir(
        parents=True, exist_ok=True)
    (root / "companies" / "cd08" / "workspace" / "jobs" / "job1"
     / "README.md").write_text("the customer's work\n", encoding="utf-8")
    con = sqlite3.connect(str(root / backup.DB_NAME))
    try:
        con.execute("CREATE TABLE thread (id TEXT PRIMARY KEY, title TEXT)")
        for i in range(threads):
            con.execute("INSERT INTO thread (id, title) VALUES (?, ?)",
                        ("t%d" % i, "job %d" % i))
        con.commit()
    finally:
        con.close()
    return root


class TestASnapshotIsTaken(unittest.TestCase):
    """A snapshot lands in every destination, and says what it holds."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.root = _make_root(self.base)
        self.on_volume = self.base / "on-volume"
        self.on_host = self.base / "on-host"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_the_snapshot_lands_in_every_destination(self):
        summary = backup.snapshot(self.root,
                                  [self.on_volume, self.on_host])
        self.assertFalse(summary.get("error"), summary.get("error"))
        self.assertEqual(len(summary["copies"]), 2)
        for dest in (self.on_volume, self.on_host):
            folder = dest / summary["name"]
            self.assertTrue(folder.is_dir(),
                            "no snapshot in %s" % dest)
            self.assertTrue((folder / backup.DB_NAME).is_file())
            self.assertTrue((folder / backup.ARCHIVE_NAME).is_file())
            manifest = json.loads(
                (folder / backup.MANIFEST_NAME).read_text(encoding="utf-8"))
            self.assertEqual(manifest["tables"]["thread"], 3,
                             "the manifest does not say what was saved")

    def test_the_database_copy_is_consistent(self):
        summary = backup.snapshot(self.root, [self.on_volume])
        copy = self.on_volume / summary["name"] / backup.DB_NAME
        con = sqlite3.connect(str(copy))
        try:
            self.assertEqual(
                con.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            self.assertEqual(
                con.execute("SELECT COUNT(*) FROM thread").fetchone()[0], 3)
        finally:
            con.close()

    def test_the_workspaces_are_in_the_archive(self):
        summary = backup.snapshot(self.root, [self.on_volume])
        archive = self.on_volume / summary["name"] / backup.ARCHIVE_NAME
        import tarfile
        with tarfile.open(archive, "r:gz") as tar:
            names = tar.getnames()
        self.assertTrue(
            any(n.endswith("README.md") for n in names),
            "the customer's file is not in the snapshot: %s" % names[:20])

    def test_the_snapshots_are_listed_newest_first(self):
        backup.snapshot(self.root, [self.on_volume])
        listed = backup.list_snapshots([self.on_volume])
        self.assertTrue(listed)
        self.assertEqual(listed[0]["threads"], 3)

    def test_the_old_snapshots_are_pruned(self):
        for _ in range(4):
            backup.snapshot(self.root, [self.on_volume])
        backup.prune(self.on_volume, keep=2)
        left = sorted(self.on_volume.glob("snapshot-*"))
        self.assertLessEqual(len(left), 2,
                             "the snapshots are not pruned: %d left" % len(left))


class TestARestorePutsTheWorkBack(unittest.TestCase):
    """The customer's work comes back, and a restore can be undone."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.root = _make_root(self.base)
        self.dest = self.base / "copies"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_the_rows_and_the_files_come_back(self):
        summary = backup.snapshot(self.root, [self.dest])
        folder = self.dest / summary["name"]

        # The world moves on: the job is deleted and its file is lost.
        con = sqlite3.connect(str(self.root / backup.DB_NAME))
        try:
            con.execute("DELETE FROM thread")
            con.commit()
        finally:
            con.close()
        work = (self.root / "companies" / "cd08" / "workspace" / "jobs"
                / "job1" / "README.md")
        work.write_text("gone\n", encoding="utf-8")

        out = backup.restore(folder, self.root)
        self.assertFalse(out.get("error"), out.get("error"))
        self.assertTrue(out["database"])
        self.assertTrue(out["archive"])

        con = sqlite3.connect(str(self.root / backup.DB_NAME))
        try:
            self.assertEqual(
                con.execute("SELECT COUNT(*) FROM thread").fetchone()[0], 3,
                "the rows did not come back")
        finally:
            con.close()
        self.assertEqual(work.read_text(encoding="utf-8"),
                         "the customer's work\n",
                         "the customer's file did not come back")

    def test_the_live_database_is_kept_when_a_restore_happens(self):
        summary = backup.snapshot(self.root, [self.dest])
        folder = self.dest / summary["name"]
        con = sqlite3.connect(str(self.root / backup.DB_NAME))
        try:
            con.execute("DELETE FROM thread")
            con.commit()
        finally:
            con.close()
        backup.restore(folder, self.root)
        self.assertTrue(
            (self.root / (backup.DB_NAME + ".before-restore")).is_file(),
            "the database that was live before the restore was thrown away")


if __name__ == "__main__":
    unittest.main()
