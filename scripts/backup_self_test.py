"""The backup/restore regression test.

This is the test that says the backup works. It exercises the whole
round trip -- BACKUP, VERIFY, RESTORE, VERIFY -- against a TEMPORARY
directory. It never touches the live ``/data``: a backup that is only
ever tested against the real volume is a backup that gets tested by
accident.

    python scripts/backup_self_test.py

Prints one line per check and a final PASS or FAIL. Exit code 0 means
every check passed; anything else means the backup is broken.
"""
from __future__ import annotations

import base64
import os
import shutil
import sqlite3
import sys
import tarfile
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import backup_volume  # noqa: E402
import restore_volume  # noqa: E402

CHECKS: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> bool:
    CHECKS.append((name, bool(ok), detail))
    print(f"  [{'ok  ' if ok else 'FAIL'}] {name}"
          f"{(' -- ' + detail) if detail else ''}")
    return bool(ok)


def build_fake_data_dir(root: Path) -> Path:
    """A control-plane data directory, with the parts that matter.

    * the SQLite database, with a row in it, so the restore can be
      checked against the CONTENT and not only against the file name;
    * ``master.key``, a real Fernet key, with mode 0600 -- the mode is
      part of what the backup has to keep;
    * a company directory with a job folder in it, so the restore is
      checked against the per-company workspace too.
    """
    data = root / "data"
    (data / "companies" / "acme" / "workspace" / "jobs" / "job-1").mkdir(
        parents=True, exist_ok=True)

    db = data / backup_volume.DB_NAME
    conn = sqlite3.connect(str(db))
    try:
        with conn:
            conn.execute("CREATE TABLE company (id TEXT PRIMARY KEY, name TEXT)")
            conn.execute("INSERT INTO company (id, name) VALUES (?, ?)",
                         ("acme", "Acme Freelance Co"))
    finally:
        conn.close()

    key = data / backup_volume.KEY_NAME
    key.write_bytes(base64.urlsafe_b64encode(os.urandom(32)))
    os.chmod(key, 0o600)

    deliverable = (data / "companies" / "acme" / "workspace" / "jobs"
                   / "job-1" / "deliverable.md")
    deliverable.write_text("# Acme deliverable\n\nThe work is done.\n",
                            encoding="utf-8")
    os.chmod(deliverable, 0o644)
    return data


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="agent-corp-backup-selftest-"))
    try:
        source = build_fake_data_dir(tmp)
        archive = tmp / "out" / "control-plane-test.tar.gz"

        print("1. the backup")
        report = backup_volume.local_backup(source, archive)
        check("the archive was written", archive.is_file())
        check("the archive is not empty", archive.stat().st_size > 0)
        check("the backup verified itself", report["ok"],
              "; ".join(report["problems"]))
        check("the archive holds the database", report["db_present"])
        check("the database inside the archive is intact", report["db_intact"])
        check("the archive holds the master key", report["key_present"])
        check("the master key is a real Fernet key", report["key_valid"])
        check("the company directory is in the archive",
              report["company_dirs"] >= 1)
        check("no temporary file was left behind",
              not list(archive.parent.glob("*.tmp-*")))

        print("2. the archive holds what it claims to hold")
        with tarfile.open(archive, "r:gz") as tar:
            names = tar.getnames()
        check("the database is a member", backup_volume.DB_NAME in names)
        check("the master key is a member", backup_volume.KEY_NAME in names)
        check("a company file is a member",
              any(n.endswith("deliverable.md") for n in names))

        print("3. a restore does nothing until it is told to")
        target = tmp / "restored"
        code = restore_volume.main(["--archive", str(archive),
                                    "--host", str(target)])
        check("the dry run succeeded", code == 0)
        check("the dry run wrote nothing",
              not target.exists() or not any(target.iterdir()))

        print("4. the restore")
        code = restore_volume.main(["--archive", str(archive),
                                    "--host", str(target), "--apply"])
        check("the restore succeeded", code == 0)
        check("the database was restored",
              (target / backup_volume.DB_NAME).is_file())
        check("the master key was restored",
              (target / backup_volume.KEY_NAME).is_file())
        check("the company workspace was restored",
              (target / "companies" / "acme" / "workspace" / "jobs" / "job-1"
               / "deliverable.md").is_file())
        restored_key = (target / backup_volume.KEY_NAME).read_bytes()
        check("the restored key is the key that was backed up",
              restored_key == (source / backup_volume.KEY_NAME).read_bytes())
        mode = (target / backup_volume.KEY_NAME).stat().st_mode & 0o777
        archived_mode = ((source / backup_volume.KEY_NAME).stat().st_mode
                         & 0o777)
        if os.name == "nt":
            # Windows has no POSIX modes: os.chmod only toggles the
            # read-only flag, so stat reports 0666 for a writable file
            # whatever the mode was asked to be. What can be checked here
            # is that the mode the archive carried is the mode that came
            # back. On Linux the real 0600 is checked below.
            check("the restored key kept the mode the archive had",
                  mode == archived_mode, f"{oct(mode)} vs {oct(archived_mode)}")
        else:
            check("the restored key kept its 0600 mode", mode == 0o600,
                  oct(mode))
        conn = sqlite3.connect(str(target / backup_volume.DB_NAME))
        try:
            row = conn.execute(
                "SELECT name FROM company WHERE id = ?", ("acme",)).fetchone()
        finally:
            conn.close()
        check("the restored database still holds the row", bool(row),
              str(row))

        print("5. a restore will not overwrite data by accident")
        code = restore_volume.main(["--archive", str(archive),
                                    "--host", str(target), "--apply"])
        check("the restore over existing data was refused", code == 1)
        code = restore_volume.main(["--archive", str(archive),
                                    "--host", str(target), "--apply",
                                    "--force"])
        check("the restore with --force is allowed", code == 0)

        print("6. an interrupted backup leaves no half-archive")
        broken = tmp / "out" / "broken.tar.gz"
        original = backup_volume.verify_archive
        try:
            def _explode(*_args, **_kwargs):
                raise RuntimeError("the disk filled up")
            backup_volume.verify_archive = _explode
            try:
                backup_volume.local_backup(source, broken)
                raised = False
            except RuntimeError:
                raised = True
        finally:
            backup_volume.verify_archive = original
        check("the failed backup raised", raised)
        check("the failed backup left no archive behind", not broken.exists())
        check("the failed backup left no temporary file behind",
              not list(broken.parent.glob("broken.tar.gz.tmp-*")))

        print("7. an existing archive is not clobbered by accident")
        try:
            backup_volume.local_backup(source, archive)
            refused = False
        except FileExistsError:
            refused = True
        check("the second backup was refused", refused)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    failed = [name for name, ok, _ in CHECKS if not ok]
    print()
    if failed:
        print(f"FAIL: {len(failed)} of {len(CHECKS)} checks failed:")
        for name in failed:
            print(f"  - {name}")
        return 1
    print(f"PASS: {len(CHECKS)} checks -- backup, verify, restore and verify "
          f"all work, and the guards hold.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
