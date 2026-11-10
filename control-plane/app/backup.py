"""THE CUSTOMER'S WORK, SAVED SOMEWHERE IT CANNOT DIE WITH THE BOX.

WHY (the customer's words):

    "you need a separate data volume on a container that cant just die
    without being saved somewhere and survives anything"
    "if I had given this to a client and both functionality or any
    other kind of functionality that was previously there was not
    present"

WHAT IS TRUE NOW, AND WHAT IS NOT

The control plane's data -- the threads, the bots, the skills, the
plugins, and every company's workspace -- lives on a NAMED DOCKER
VOLUME (``agent-corp_control-plane-data``), so the container can be
destroyed and the data comes back. That is real, and it is not enough:

    * the container may be RECREATED (it was, on 2026-10-27, and the
      dashboard went blank because the network alias was not carried
      over -- the volume was fine, the WIRING was not);
    * a volume and the disk under it are ONE thing. Nothing copies the
      data anywhere else, so a lost volume is a lost client.

So this takes a SNAPSHOT:

    * the control plane's SQLite, copied with SQLite's own backup API,
      so the copy is consistent even while the database is being written
      to -- a plain file copy of a WAL database can capture half a
      transaction, and a half-captured database is worse than none;
    * the data root's other files (the workspaces, the avatars) as one
      gzipped tar;
    * a manifest, so a restore can say what it is restoring.

and writes it to EVERY destination it is given:

    * a folder on the volume -- a copy that survives the container;
    * a folder on the HOST -- a copy that survives the volume.

The host copy is the one that survives "anything", and it is the one
the operator can copy to a NAS, a cloud bucket or a second machine.

Nothing here needs a new dependency: ``sqlite3``, ``tarfile`` and
``gzip`` are in the standard library.
"""
from __future__ import annotations

import json
import logging
import os
import shutil
import sqlite3
import tarfile
import time
from pathlib import Path
from typing import Any

log = logging.getLogger("agent-corp.backup")

#: The name of the database inside the data root.
DB_NAME = "control-plane.sqlite"

#: The name of the manifest inside a snapshot.
MANIFEST_NAME = "manifest.json"

#: The name of the archive of everything else.
ARCHIVE_NAME = "data.tar.gz"


def data_root() -> Path:
    """Where the control plane's data lives."""
    return Path(os.environ.get("AGENT_CORP_DATA", "/data"))


def backup_destinations(root: Path | None = None) -> list[Path]:
    """Every place a snapshot should land.

    * the volume itself -- a copy that survives the container;
    * ``AGENT_CORP_BACKUP_DIR`` -- the HOST's disk, when it is mounted
      in. That is the copy that survives the volume, and the one the
      operator can take off the machine.
    """
    root = root or data_root()
    out: list[Path] = [root / "backups"]
    extra = (os.environ.get("AGENT_CORP_BACKUP_DIR") or "").strip()
    if extra:
        out.append(Path(extra))
    return out


def _copy_sqlite(source: Path, target: Path) -> int:
    """Copy a SQLite database CONSISTENTLY.

    SQLite's own backup API copies a live database safely: it takes the
    locks it needs and produces a database that passes ``PRAGMA
    integrity_check``. Copying the file with ``shutil`` does not: a
    database in WAL mode has three files, and the copy can catch the
    main file before the write-ahead log is applied to it.

    Returns the number of bytes written.
    """
    target.parent.mkdir(parents=True, exist_ok=True)
    src = sqlite3.connect("file:%s?mode=ro" % source, uri=True)
    try:
        dst = sqlite3.connect(str(target))
        try:
            with dst:
                src.backup(dst)
        finally:
            dst.close()
    finally:
        src.close()
    # The copy is in WAL mode, so SQLite leaves its write-ahead log and
    # its shared-memory file next to it. They belong to the LIVE
    # database, not to the copy, and a stale WAL next to a restored
    # database is how a restore turns into a corrupt database.
    for extra in (target.name + "-wal", target.name + "-shm"):
        try:
            (target.parent / extra).unlink()
        except OSError:
            pass
    return target.stat().st_size


def _archive_everything_else(root: Path, target: Path,
                              skip: set[str]) -> int:
    """Tar the data root, minus the database and the snapshots."""
    root = root.resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    written = 0
    with tarfile.open(target, "w:gz") as tar:
        for path in sorted(root.rglob("*")):
            rel = path.relative_to(root)
            if rel.parts and rel.parts[0] in skip:
                continue
            if path.is_file() and path.name in (DB_NAME, DB_NAME + "-wal",
                                                DB_NAME + "-shm"):
                continue
            try:
                tar.add(path, arcname=str(rel), recursive=False)
                written += path.stat().st_size if path.is_file() else 0
            except OSError as exc:  # noqa: BLE001
                log.warning("backup: could not archive %s: %s", path, exc)
    return written


def snapshot(root: Path | None = None, destinations: list[Path] | None = None,
             keep: int = 6) -> dict[str, Any]:
    """Take a snapshot, and write it to every destination.

    Returns a summary: where each copy landed, how big it is, and what
    was in it. The summary is what the operator reads, so it says what
    was copied and not only that "it worked".
    """
    root = Path(root or data_root())
    dests = [Path(d) for d in (destinations if destinations is not None
                               else backup_destinations(root))]
    stamp = time.strftime("%Y%m%d-%H%M%S", time.gmtime())
    name = "snapshot-%s" % stamp
    db_path = root / DB_NAME

    out: dict[str, Any] = {"name": name, "at": stamp, "copies": [],
                           "database_bytes": 0, "archive_bytes": 0,
                           "threads": 0, "error": ""}
    if not db_path.exists():
        out["error"] = "there is no database at %s" % db_path
        return out

    for dest in dests:
        try:
            dest.mkdir(parents=True, exist_ok=True)
            folder = dest / name
            folder.mkdir(parents=True, exist_ok=True)
            db_bytes = _copy_sqlite(db_path, folder / DB_NAME)
            archive_bytes = _archive_everything_else(
                root, folder / ARCHIVE_NAME, skip={"backups"})
            counts = _table_counts(folder / DB_NAME)
            manifest = {
                "name": name,
                "created_at": stamp,
                "source": str(root),
                "database_bytes": db_bytes,
                "archive_bytes": archive_bytes,
                "tables": counts,
            }
            (folder / MANIFEST_NAME).write_text(
                json.dumps(manifest, indent=2), encoding="utf-8")
            out["copies"].append({
                "destination": str(dest),
                "folder": str(folder),
                "database_bytes": db_bytes,
                "archive_bytes": archive_bytes,
            })
            out["database_bytes"] = db_bytes
            out["archive_bytes"] = archive_bytes
            out["threads"] = int(counts.get("thread") or 0)
            log.info("backup: snapshot %s written to %s (%d threads)",
                     name, dest, out["threads"])
        except Exception as exc:  # noqa: BLE001
            log.exception("backup: the snapshot to %s failed", dest)
            out["copies"].append({"destination": str(dest), "error": str(exc)})

    if destinations is None:
        for dest in dests:
            prune(dest, keep=keep)
    return out


def _table_counts(db_path: Path) -> dict[str, int]:
    """How many rows are in each table -- so a restore can be checked."""
    out: dict[str, int] = {}
    try:
        con = sqlite3.connect("file:%s?mode=ro" % db_path, uri=True)
        try:
            names = [r[0] for r in con.execute(
                "SELECT name FROM sqlite_master WHERE type='table'")]
            for name in names:
                if name.startswith("sqlite_"):
                    continue
                try:
                    out[name] = int(con.execute(
                        "SELECT COUNT(*) FROM %s" % name).fetchone()[0])
                except Exception:  # noqa: BLE001
                    continue
        finally:
            con.close()
    except Exception:  # noqa: BLE001
        pass
    return out


def list_snapshots(destinations: list[Path] | None = None) -> list[dict[str, Any]]:
    """Every snapshot on disk, newest first."""
    root = data_root()
    dests = destinations if destinations is not None else backup_destinations(root)
    seen: set[str] = set()
    out: list[dict[str, Any]] = []
    for dest in dests:
        base = Path(dest)
        if not base.is_dir():
            continue
        for folder in sorted(base.glob("snapshot-*"), reverse=True):
            if folder.name in seen:
                continue
            seen.add(folder.name)
            manifest: dict[str, Any] = {}
            mpath = folder / MANIFEST_NAME
            if mpath.is_file():
                try:
                    manifest = json.loads(mpath.read_text(encoding="utf-8"))
                except Exception:  # noqa: BLE001
                    manifest = {}
            out.append({
                "name": folder.name,
                "destination": str(base),
                "folder": str(folder),
                "created_at": manifest.get("created_at", ""),
                "database_bytes": manifest.get("database_bytes", 0),
                "archive_bytes": manifest.get("archive_bytes", 0),
                "threads": (manifest.get("tables") or {}).get("thread", 0),
            })
    out.sort(key=lambda s: str(s.get("name") or ""), reverse=True)
    return out


def prune(destination: Path, keep: int = 24) -> int:
    """Keep the newest N snapshots, and remove the rest."""
    base = Path(destination)
    if not base.is_dir():
        return 0
    folders = sorted([p for p in base.glob("snapshot-*") if p.is_dir()],
                     reverse=True)
    removed = 0
    for folder in folders[max(0, keep):]:
        try:
            shutil.rmtree(folder)
            removed += 1
        except OSError as exc:  # noqa: BLE001
            log.warning("backup: could not remove %s: %s", folder, exc)
    return removed


def restore(snapshot_dir: Path, root: Path | None = None) -> dict[str, Any]:
    """Put a snapshot BACK.

    The database is copied over the live one (the live one is kept as
    ``.before-restore`` so a restore can itself be undone), and the
    archive is unpacked over the data root.
    """
    root = Path(root or data_root())
    folder = Path(snapshot_dir)
    out: dict[str, Any] = {"restored_from": str(folder), "root": str(root),
                           "database": False, "archive": False,
                           "error": ""}
    db_copy = folder / DB_NAME
    if not db_copy.is_file():
        out["error"] = "there is no database in %s" % folder
        return out
    root.mkdir(parents=True, exist_ok=True)
    live = root / DB_NAME
    if live.exists():
        try:
            shutil.copy2(live, root / (DB_NAME + ".before-restore"))
        except OSError as exc:  # noqa: BLE001
            log.warning("backup: could not keep the current database: %s", exc)
    # The WAL and the shared-memory file belong to the OLD database. A new
    # database next to them is a database the old WAL would corrupt.
    for extra in (DB_NAME + "-wal", DB_NAME + "-shm"):
        try:
            (root / extra).unlink()
        except OSError:
            pass
    shutil.copy2(db_copy, live)
    out["database"] = True

    archive = folder / ARCHIVE_NAME
    if archive.is_file():
        try:
            with tarfile.open(archive, "r:gz") as tar:
                tar.extractall(root)
            out["archive"] = True
        except Exception as exc:  # noqa: BLE001
            out["error"] = "the archive could not be unpacked: %s" % exc
    return out
