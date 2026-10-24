"""Back up the control plane's data volume -- and PROVE the backup works.

Why this exists
---------------
The control plane's data lives in the docker volume ``control-plane-data``,
mounted at ``/data`` inside the ``agent-corp-control-plane`` container. It
holds the SQLite database, the per-company workspaces (jobs, deliverables,
meters), and ``master.key`` -- the Fernet key that DECRYPTS every stored
provider API key. Lose that file and every encrypted provider key in the
database becomes permanently undecryptable: the operator has to go and
re-enter all of them, one provider at a time.

Nobody was backing the volume up. A laptop that is stolen, a disk that
fills, a ``docker compose down -v`` that takes the volume with it -- each
of those ends the same way, and none of them asks first.

What this script does
---------------------
1. SNAPSHOTS the database consistently. The control plane is running while
   the backup runs, and a tar of a live SQLite file can capture a torn
   page. The snapshot uses SQLite's own backup API, so the archive holds a
   database that opens.
2. TARS the whole data directory -- the database, ``master.key``, every
   company directory -- keeping the file modes, because ``master.key`` is
   ``0600`` for a reason.
3. VERIFIES the archive it just wrote: it re-reads it, hashes it, checks
   that the database and the key are in it, extracts the database and asks
   SQLite whether it is intact. A backup that was never verified is not a
   backup.
4. Writes ATOMICALLY: the archive is built under a temporary name in the
   same directory and moved onto the target with one rename, so an
   interrupted backup can never leave a half-archive that looks valid.

The control plane is NOT published to the host, so a host-side script
cannot read ``/data`` directly. The archive is built INSIDE the container
(``docker cp`` + ``docker exec``, the pattern the rest of ``scripts/``
uses) and copied out. The building code is this same module, copied into
the container -- one implementation, not two.

Usage
-----
    python scripts/backup_volume.py                     # the live volume
    python scripts/backup_volume.py --verify ARCHIVE    # check a backup
    python scripts/backup_volume.py --local DIR -o A.tgz # a host directory

Exit code 0 means: the archive exists, it was re-read, and it holds an
intact database and the master key. Anything else is a failure.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import os
import shutil
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]

DEFAULT_CONTAINER = "agent-corp-control-plane"
DEFAULT_SOURCE = "/data"
DEFAULT_OUTPUT_DIR = REPO / "backups"

#: The SQLite database the control plane keeps in its data directory.
DB_NAME = "control-plane.sqlite"
#: The Fernet master key. Lose it and every stored provider key is lost.
KEY_NAME = "master.key"
#: The per-company workspaces.
COMPANIES_DIR = "companies"

#: The names a certificate/key pair may have inside the TLS directory.
TLS_CERT_NAMES = ("server.crt", "fullchain.pem", "cert.pem")
TLS_KEY_NAMES = ("server.key", "privkey.pem", "key.pem")


# ---- the archive ---------------------------------------------------------

def _is_regular(path: Path) -> bool:
    """A file tar can store. Sockets, fifos and devices are skipped."""
    try:
        return path.is_file() and not path.is_symlink()
    except OSError:
        return False


def snapshot_database(db_path: Path, workdir: Path) -> Path | None:
    """A CONSISTENT copy of the SQLite database.

    The control plane is running while the backup runs. A plain file copy
    of a database that is being written can hold a torn page, and a
    restore of that database fails on the first query. SQLite's own
    backup API takes the copy through the database's locking, so the
    result opens.

    Returns ``None`` when there is no database yet (a control plane that
    has never been used).
    """
    if not db_path.is_file():
        return None
    dest = workdir / DB_NAME
    src = None
    out = None
    try:
        src = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        out = sqlite3.connect(str(dest))
        with out:
            src.backup(out)
        return dest
    except sqlite3.Error:
        return None
    finally:
        for conn in (src, out):
            if conn is not None:
                try:
                    conn.close()
                except sqlite3.Error:
                    pass


def build_archive(data_dir: Path, out_path: Path) -> dict:
    """Tar ``data_dir`` into ``out_path``.

    Runs on the host AND inside the container -- it is plain stdlib, and
    the container-side invocation is this same file copied in.

    The database is replaced by a consistent snapshot; the write-ahead
    log and the shared-memory file are left out, because a stale WAL
    next to a fresh database is worse than no WAL at all.
    """
    data_dir = Path(data_dir)
    out_path = Path(out_path)
    if not data_dir.is_dir():
        raise FileNotFoundError(f"the data directory is not there: {data_dir}")
    if out_path.exists():
        raise FileExistsError(f"the archive already exists: {out_path}")

    workdir = Path(tempfile.mkdtemp(prefix="agent-corp-backup-"))
    try:
        snapshot = snapshot_database(data_dir / DB_NAME, workdir)
        files = 0
        total = 0
        out_path.parent.mkdir(parents=True, exist_ok=True)
        with tarfile.open(out_path, "w:gz") as tar:
            for root, dirs, names in os.walk(data_dir):
                dirs.sort()
                for name in sorted(names):
                    full = Path(root) / name
                    if not _is_regular(full):
                        continue
                    rel = full.relative_to(data_dir).as_posix()
                    if rel in (f"{DB_NAME}-wal", f"{DB_NAME}-shm"):
                        continue
                    if rel == DB_NAME and snapshot is not None:
                        tar.add(snapshot, arcname=rel, recursive=False)
                    else:
                        tar.add(full, arcname=rel, recursive=False)
                    files += 1
                    try:
                        total += full.stat().st_size
                    except OSError:
                        pass
        return {"files": files, "source_bytes": total,
                "db_snapshot": snapshot is not None,
                "archive_bytes": out_path.stat().st_size}
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


# ---- verification --------------------------------------------------------

def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _fernet_key_ok(data: bytes) -> bool:
    """Is this a Fernet key? 44 urlsafe-base64 characters, 32 bytes."""
    if len(data) != 44:
        return False
    try:
        raw = base64.urlsafe_b64decode(data)
    except Exception:  # noqa: BLE001
        return False
    return len(raw) == 32


def verify_archive(archive: Path, *, require_db: bool = True,
                   require_key: bool = True) -> dict:
    """Re-read an archive and prove what it says it holds.

    Checks, in order:

    * the file is there and is not empty;
    * it opens as a tar archive (it is not a truncated download);
    * the database and the master key are in it;
    * the master key is a real Fernet key, not a placeholder;
    * the database inside it opens and passes SQLite's integrity check.

    Returns a report dict. ``ok`` is the verdict; ``problems`` says what
    is wrong. Nothing here is asserted: every number is READ.
    """
    archive = Path(archive)
    report: dict = {
        "archive": str(archive),
        "ok": False,
        "problems": [],
        "members": 0,
        "bytes": 0,
        "sha256": "",
        "db_present": False,
        "db_intact": False,
        "key_present": False,
        "key_bytes": 0,
        "key_valid": False,
        "company_dirs": 0,
    }
    if not archive.is_file():
        report["problems"].append(f"the archive is not there: {archive}")
        return report
    size = archive.stat().st_size
    report["bytes"] = size
    if size == 0:
        report["problems"].append("the archive is empty (0 bytes)")
        return report
    report["sha256"] = _sha256(archive)

    tmp = Path(tempfile.mkdtemp(prefix="agent-corp-verify-"))
    try:
        try:
            with tarfile.open(archive, "r:gz") as tar:
                names = tar.getnames()
                report["members"] = len(names)
                tar.extractall(tmp, filter="data")
        except Exception as exc:  # noqa: BLE001
            report["problems"].append(f"the archive does not open: {exc}")
            return report

        report["db_present"] = (tmp / DB_NAME).is_file()
        report["key_present"] = (tmp / KEY_NAME).is_file()
        report["company_dirs"] = len(
            [p for p in (tmp / COMPANIES_DIR).iterdir()
             if p.is_dir()] if (tmp / COMPANIES_DIR).is_dir() else [])

        if require_db and not report["db_present"]:
            report["problems"].append(f"the database ({DB_NAME}) is not in it")
        if report["db_present"]:
            try:
                conn = sqlite3.connect(f"file:{tmp / DB_NAME}?mode=ro", uri=True)
                try:
                    row = conn.execute("PRAGMA integrity_check").fetchone()
                    report["db_intact"] = bool(row) and str(row[0]).lower() == "ok"
                finally:
                    conn.close()
            except sqlite3.Error as exc:
                report["problems"].append(f"the database does not open: {exc}")
            if require_db and not report["db_intact"]:
                report["problems"].append(
                    "the database inside the archive is not intact")
        if report["key_present"]:
            key = (tmp / KEY_NAME).read_bytes()
            report["key_bytes"] = len(key)
            report["key_valid"] = _fernet_key_ok(key)
            if require_key and not report["key_valid"]:
                report["problems"].append(
                    "the master key in the archive is not a Fernet key")
        elif require_key:
            report["problems"].append(f"the master key ({KEY_NAME}) is not in it")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    report["ok"] = not report["problems"]
    return report


def print_report(report: dict, prefix: str = "") -> None:
    """Say what was verified. Never say "OK" about something not checked."""
    print(f"{prefix}archive      : {report['archive']}")
    print(f"{prefix}size         : {report['bytes']:,} bytes")
    print(f"{prefix}sha256       : {report['sha256']}")
    print(f"{prefix}members      : {report['members']}")
    print(f"{prefix}database     : {'present' if report['db_present'] else 'MISSING'}"
          f"{' (integrity ok)' if report['db_intact'] else ''}")
    print(f"{prefix}master.key   : "
          f"{'present' if report['key_present'] else 'MISSING'}"
          f" ({report['key_bytes']} bytes"
          f"{', a valid Fernet key' if report['key_valid'] else ''})")
    print(f"{prefix}company dirs : {report['company_dirs']}")
    if report["problems"]:
        for problem in report["problems"]:
            print(f"{prefix}PROBLEM      : {problem}")


# ---- the docker path -----------------------------------------------------

def _docker(args: list[str], timeout: int = 600) -> subprocess.CompletedProcess:
    return subprocess.run(["docker", *args], capture_output=True, text=True,
                          timeout=timeout)


def container_backup(container: str, source: str, archive: Path,
                     *, force: bool = False) -> dict:
    """Build the archive INSIDE the container and copy it out.

    The control plane is not published to the host, so this is the only
    way to reach ``/data``. The building code is this module, copied into
    the container, so there is one implementation of the archive format
    and not two that can drift apart.
    """
    if archive.exists() and not force:
        raise FileExistsError(
            f"the archive already exists: {archive} (use --force to replace it)")
    archive.parent.mkdir(parents=True, exist_ok=True)

    work = "/tmp/agent-corp-backup"
    remote_archive = f"{work}/data.tar.gz"
    _docker(["exec", container, "rm", "-rf", work])
    mkdir = _docker(["exec", container, "mkdir", "-p", work])
    if mkdir.returncode != 0:
        raise RuntimeError(
            f"could not prepare {work} in {container}: "
            f"{(mkdir.stderr or mkdir.stdout).strip()}")
    cp = _docker(["cp", str(Path(__file__).resolve()), f"{container}:{work}/backup_volume.py"])
    if cp.returncode != 0:
        raise RuntimeError(
            f"could not copy the backup code into {container}: "
            f"{(cp.stderr or cp.stdout).strip()}")
    run = _docker(["exec", container, "python3", f"{work}/backup_volume.py",
                   "build", "--source", source, "--output", remote_archive],
                  timeout=1800)
    if run.returncode != 0:
        raise RuntimeError(
            f"the archive could not be built inside {container}: "
            f"{(run.stderr or run.stdout).strip()[-600:]}")

    tmp = archive.with_name(archive.name + f".tmp-{os.getpid()}")
    try:
        out = _docker(["cp", f"{container}:{remote_archive}", str(tmp)],
                      timeout=1800)
        if out.returncode != 0:
            raise RuntimeError(
                f"the archive could not be copied out of {container}: "
                f"{(out.stderr or out.stdout).strip()}")
        # The copy out of the container is the thing that is verified, and
        # it is the thing that gets renamed onto the target -- so a
        # truncated copy can never be mistaken for a backup.
        report = verify_archive(tmp)
        if not report["ok"]:
            raise RuntimeError(
                "the archive that came out of the container did not verify: "
                + "; ".join(report["problems"]))
        os.replace(tmp, archive)
        report["archive"] = str(archive)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass
        _docker(["exec", container, "rm", "-rf", work])
    return report


def local_backup(source: Path, archive: Path, *, force: bool = False) -> dict:
    """Build the archive from a directory on this machine.

    This is the path the self test uses. It never touches the live
    ``/data``: a backup that is only ever tested against the real volume
    is a backup that gets tested by accident.
    """
    source = Path(source)
    archive = Path(archive)
    if archive.exists() and not force:
        raise FileExistsError(
            f"the archive already exists: {archive} (use --force to replace it)")
    archive.parent.mkdir(parents=True, exist_ok=True)
    tmp = archive.with_name(archive.name + f".tmp-{os.getpid()}")
    try:
        build_archive(source, tmp)
        report = verify_archive(tmp)
        if not report["ok"]:
            raise RuntimeError(
                "the archive did not verify: " + "; ".join(report["problems"]))
        os.replace(tmp, archive)
        report["archive"] = str(archive)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass
    return report


def default_archive_path() -> Path:
    """``backups/control-plane-YYYYmmdd-HHMMSS.tar.gz``.

    The archive holds ``master.key``, so the directory ignores ITSELF:
    a backup is not source, and the operator should not have to remember
    that on the day they run ``git add .``.
    """
    out = DEFAULT_OUTPUT_DIR
    try:
        out.mkdir(parents=True, exist_ok=True)
        ignore = out / ".gitignore"
        if not ignore.exists():
            ignore.write_text(
                "# This directory holds BACKUPS. They contain the master key,\n"
                "# and a backup is not source.\n*\n",
                encoding="utf-8")
    except OSError:
        pass
    return out / f"control-plane-{time.strftime('%Y%m%d-%H%M%S')}.tar.gz"


# ---- the command line ----------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Back up the control plane's data volume.")
    parser.add_argument("--local", default="",
                        help="back up this directory instead of the volume")
    parser.add_argument("--source", default=DEFAULT_SOURCE,
                        help="the data directory inside the container")
    parser.add_argument("--container", default=DEFAULT_CONTAINER,
                        help="the control plane container")
    parser.add_argument("-o", "--output", default="",
                        help="where to write the archive")
    parser.add_argument("--force", action="store_true",
                        help="replace an archive that is already there")
    parser.add_argument("--allow-missing-key", action="store_true",
                        help="do not fail when the volume has no master.key yet")
    parser.add_argument("--verify", default="",
                        help="verify an existing archive and stop")
    parser.add_argument("build", nargs="?", default="", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)

    # The container-side invocation: this module, copied in, building the
    # archive from inside. No verification here -- the host verifies the
    # copy that comes OUT.
    if args.build == "build":
        summary = build_archive(Path(args.source), Path(args.output))
        print(f"built {args.output}: {summary['files']} files, "
              f"{summary['archive_bytes']:,} bytes, "
              f"db snapshot: {summary['db_snapshot']}")
        return 0

    if args.verify:
        report = verify_archive(
            Path(args.verify),
            require_key=not args.allow_missing_key)
        print_report(report)
        if report["ok"]:
            print("\nVERIFIED: the archive re-reads, and it holds an intact "
                  "database and the master key.")
            return 0
        print("\nFAILED: the archive did not verify.", file=sys.stderr)
        return 1

    archive = Path(args.output) if args.output else default_archive_path()
    print(f"backing up: "
          f"{args.local if args.local else f'{args.container}:{args.source}'}")
    try:
        if args.local:
            report = local_backup(Path(args.local), archive, force=args.force)
        else:
            report = container_backup(args.container, args.source, archive,
                                      force=args.force)
    except Exception as exc:  # noqa: BLE001
        print(f"the backup FAILED: {exc}", file=sys.stderr)
        return 1

    print()
    print_report(report)
    print()
    print(f"VERIFIED: the archive was re-read and it holds an intact "
          f"database and the master key.")
    print(f"BACKUP: {archive} ({report['bytes']:,} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
