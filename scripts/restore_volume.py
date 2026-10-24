"""Restore a control-plane backup -- carefully, and on purpose.

Why this is a separate script
------------------------------
A restore is the most dangerous thing an operator can do to this system.
It overwrites the database, the workspaces and the master key with what
was in an archive. If it runs by accident, the damage is not the archive
-- it is the live data it just replaced.

So the rules are blunt:

* **A restore is a DRY RUN until ``--apply`` is given.** With no
  ``--apply`` the script reads the archive, prints exactly what it would
  do, and touches nothing.
* **Existing data is never overwritten without ``--force``.** A target
  that already holds a database is refused, because restoring over it
  destroys the state the company is running on right now.
* **A running control plane is refused.** The database is open while the
  control plane runs; restoring under it corrupts both. Stop the control
  plane first (the runbook says how), or pass ``--force`` and accept
  that.

Usage
-----
    python scripts/restore_volume.py --archive backups/control-plane-*.tar.gz
    python scripts/restore_volume.py --archive ... --apply
    python scripts/restore_volume.py --archive ... --host /tmp/restore --apply
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from backup_volume import (  # noqa: E402
    COMPANIES_DIR,
    DB_NAME,
    KEY_NAME,
    _sha256,
    verify_archive,
)

DEFAULT_CONTAINER = "agent-corp-control-plane"
DEFAULT_TARGET = "/data"


# ---- the plan ------------------------------------------------------------

def inspect_archive(archive: Path) -> dict:
    """What is in the archive, and what it would do to a target."""
    archive = Path(archive)
    plan: dict = {
        "archive": str(archive),
        "ok": False,
        "problems": [],
        "members": [],
        "db_present": False,
        "key_present": False,
        "key_bytes": 0,
        "company_dirs": 0,
    }
    if not archive.is_file():
        plan["problems"].append(f"the archive is not there: {archive}")
        return plan
    try:
        with tarfile.open(archive, "r:gz") as tar:
            names = tar.getnames()
    except Exception as exc:  # noqa: BLE001
        plan["problems"].append(f"the archive does not open: {exc}")
        return plan
    plan["members"] = names
    plan["db_present"] = DB_NAME in names
    plan["key_present"] = KEY_NAME in names
    plan["company_dirs"] = len(
        {n.split("/")[1] for n in names
         if n.startswith(f"{COMPANIES_DIR}/") and n.count("/") >= 1})
    if not plan["db_present"]:
        plan["problems"].append(f"the archive has no {DB_NAME} in it")
    if not plan["key_present"]:
        plan["problems"].append(f"the archive has no {KEY_NAME} in it")
    plan["ok"] = not plan["problems"]
    return plan


def target_conflicts(target: Path, members: list[str]) -> list[str]:
    """The members that are already there. Restoring over them is the
    thing ``--force`` is for."""
    conflicts = []
    for name in members:
        path = target / name
        if path.exists():
            conflicts.append(name)
    return conflicts


def target_is_populated(target: Path) -> bool:
    """Does the target already hold control-plane data?"""
    if not target.is_dir():
        return False
    if (target / DB_NAME).exists() or (target / KEY_NAME).exists():
        return True
    return bool((target / COMPANIES_DIR).is_dir()
                and any((target / COMPANIES_DIR).iterdir()))


# ---- the restore ---------------------------------------------------------

def _restore_members(archive: Path, target: Path) -> int:
    """Extract the archive into ``target``.

    The extraction keeps the file modes (``master.key`` is 0600 in the
    archive and 0600 after the restore) and refuses absolute paths and
    ``..``, so an archive cannot write outside the target.

    The master key's mode is set to 0600 EXPLICITLY afterwards, rather
    than trusted to the archive: the key decrypts every provider
    credential in the system, and a restore must not be the thing that
    makes it world-readable.
    """
    target.mkdir(parents=True, exist_ok=True)
    count = 0
    with tarfile.open(archive, "r:gz") as tar:
        members = tar.getmembers()
        tar.extractall(target, members=members, filter="data")
        count = len(members)
    key = target / KEY_NAME
    if key.is_file():
        try:
            os.chmod(key, 0o600)
        except OSError:
            pass
    return count


def verify_restored(target: Path, archive: Path) -> dict:
    """After the restore: is the data there, and is it the data that was
    in the archive?"""
    report: dict = {"ok": False, "problems": [], "db_present": False,
                    "db_intact": False, "key_present": False,
                    "key_bytes": 0, "key_mode": "", "key_matches": False}
    db = target / DB_NAME
    key = target / KEY_NAME
    report["db_present"] = db.is_file()
    report["key_present"] = key.is_file()
    if report["db_present"]:
        import sqlite3
        try:
            conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
            try:
                row = conn.execute("PRAGMA integrity_check").fetchone()
                report["db_intact"] = bool(row) and str(row[0]).lower() == "ok"
            finally:
                conn.close()
        except sqlite3.Error as exc:
            report["problems"].append(f"the restored database does not open: {exc}")
    else:
        report["problems"].append(f"the database was not restored ({DB_NAME})")
    if report["key_present"]:
        data = key.read_bytes()
        report["key_bytes"] = len(data)
        try:
            report["key_mode"] = oct(key.stat().st_mode & 0o777)
        except OSError:
            report["key_mode"] = "?"
        try:
            with tarfile.open(archive, "r:gz") as tar:
                member = tar.getmember(KEY_NAME)
                same = tar.extractfile(member).read() == data
            report["key_matches"] = bool(same)
        except Exception:  # noqa: BLE001
            report["key_matches"] = False
        if not report["key_matches"]:
            report["problems"].append(
                "the restored master key is not the key in the archive")
    else:
        report["problems"].append(f"the master key was not restored ({KEY_NAME})")
    report["ok"] = not report["problems"]
    return report


def local_restore(archive: Path, target: Path, *, force: bool = False,
                  apply: bool = False) -> dict:
    """Restore into a directory on this machine."""
    plan = inspect_archive(archive)
    conflicts = target_conflicts(target, plan["members"])
    if apply and not force and conflicts:
        raise RuntimeError(
            f"the target already holds {len(conflicts)} of the files in the "
            f"archive (for example {conflicts[0]!r}); pass --force to "
            f"overwrite them")
    if apply:
        count = _restore_members(archive, target)
        plan["restored_files"] = count
        plan["verify"] = verify_restored(target, archive)
        plan["applied"] = True
    else:
        plan["applied"] = False
        plan["conflicts"] = len(conflicts)
    return plan


def container_existing_files(container: str, target: str) -> list[str]:
    """The files that are already in the container's data directory.

    Read-only, and it is the SAME list the restore uses to decide
    whether it would overwrite something: one list, one reader.
    """
    script = (
        "import os,sys\n"
        "root=sys.argv[1]\n"
        "out=[]\n"
        "for base,dirs,names in os.walk(root):\n"
        "    for name in names:\n"
        "        full=os.path.join(base,name)\n"
        "        out.append(os.path.relpath(full,root).replace(os.sep,'/'))\n"
        "print('\\n'.join(out))\n"
    )
    run = subprocess.run(
        ["docker", "exec", container, "python3", "-c", script, target],
        capture_output=True, text=True)
    if run.returncode != 0:
        return []
    return [line.strip() for line in run.stdout.splitlines() if line.strip()]


def docker_restore(archive: Path, container: str, target: str, *,
                   force: bool = False, apply: bool = False) -> dict:
    """Restore into the control plane's data directory, through docker.

    The control plane is not published to the host, so the archive is
    copied in and unpacked there.
    """
    plan = inspect_archive(archive)
    running = subprocess.run(
        ["docker", "inspect", "-f", "{{.State.Running}}", container],
        capture_output=True, text=True)
    is_running = running.stdout.strip() == "true"
    plan["container_running"] = is_running
    existing = set(container_existing_files(container, target))
    conflicts = sorted(existing & set(plan["members"]))
    plan["conflicts"] = len(conflicts)
    if apply and is_running and not force:
        raise RuntimeError(
            f"{container} is RUNNING: the database is open and restoring "
            f"under it corrupts both. Stop the control plane first "
            f"(docker compose stop control-plane) or pass --force.")
    if apply and conflicts and not force:
        raise RuntimeError(
            f"the target already holds {len(conflicts)} of the files in the "
            f"archive (for example {conflicts[0]!r}); pass --force to "
            f"overwrite them")
    if not apply:
        plan["applied"] = False
        return plan

    work = "/tmp/agent-corp-restore"
    tmp = archive.with_name(archive.name + f".tmp-{os.getpid()}")
    try:
        shutil.copyfile(archive, tmp)
        subprocess.run(["docker", "exec", container, "rm", "-rf", work],
                       capture_output=True, text=True)
        subprocess.run(["docker", "exec", container, "mkdir", "-p", work],
                       capture_output=True, text=True, check=True)
        cp = subprocess.run(
            ["docker", "cp", str(tmp), f"{container}:{work}/restore.tar.gz"],
            capture_output=True, text=True)
        if cp.returncode != 0:
            raise RuntimeError(
                f"the archive could not be copied into {container}: "
                f"{(cp.stderr or cp.stdout).strip()}")

        # Unpack with python inside the container: the archive is a python
        # tar, and python is the one thing that is certainly there.
        unpack = subprocess.run(
            ["docker", "exec", container, "python3", "-c",
             "import tarfile,sys;"
             "t=tarfile.open(sys.argv[1],'r:gz');"
             "t.extractall(sys.argv[2],filter='data')",
             f"{work}/restore.tar.gz", target],
            capture_output=True, text=True)
        if unpack.returncode != 0:
            raise RuntimeError(
                f"the archive could not be unpacked in {container}: "
                f"{(unpack.stderr or unpack.stdout).strip()[-400:]}")
        # The master key decrypts every provider key in the system, so
        # its mode is set explicitly after the restore rather than
        # trusted to the archive.
        subprocess.run(
            ["docker", "exec", container, "python3", "-c",
             "import os,sys;p=os.path.join(sys.argv[1],'master.key');"
             "os.path.isfile(p) and os.chmod(p,0o600)",
             target],
            capture_output=True, text=True)
        subprocess.run(["docker", "exec", container, "rm", "-rf", work],
                       capture_output=True, text=True)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass
    plan["applied"] = True
    plan["verify"] = verify_restored_in_container(container, target)
    return plan


def verify_restored_in_container(container: str, target: str) -> dict:
    """Verify the restore from inside the container."""
    script = (
        "import json,sqlite3,os,sys\n"
        "target=sys.argv[1]\n"
        "out={'db_present':False,'db_intact':False,'key_present':False,"
        "'key_bytes':0,'key_mode':'','problems':[]}\n"
        "db=os.path.join(target,'control-plane.sqlite')\n"
        "key=os.path.join(target,'master.key')\n"
        "out['db_present']=os.path.isfile(db)\n"
        "out['key_present']=os.path.isfile(key)\n"
        "if out['db_present']:\n"
        "    c=sqlite3.connect('file:'+db+'?mode=ro',uri=True)\n"
        "    row=c.execute('PRAGMA integrity_check').fetchone()\n"
        "    out['db_intact']=bool(row) and str(row[0]).lower()=='ok'\n"
        "    c.close()\n"
        "if out['key_present']:\n"
        "    out['key_bytes']=os.path.getsize(key)\n"
        "    out['key_mode']=oct(os.stat(key).st_mode & 0o777)\n"
        "print(json.dumps(out))\n"
    )
    run = subprocess.run(["docker", "exec", container, "python3", "-c", script,
                          target], capture_output=True, text=True)
    if run.returncode != 0:
        return {"ok": False, "problems": [
            f"the restored data could not be checked: "
            f"{(run.stderr or run.stdout).strip()[-300:]}"],
            "db_present": False, "db_intact": False,
            "key_present": False, "key_bytes": 0, "key_mode": ""}
    import json
    report = json.loads(run.stdout or "{}")
    problems = list(report.get("problems") or [])
    if not report.get("db_present"):
        problems.append("the database was not restored")
    elif not report.get("db_intact"):
        problems.append("the restored database is not intact")
    if not report.get("key_present"):
        problems.append("the master key was not restored")
    report["problems"] = problems
    report["ok"] = not problems
    return report


# ---- the command line ----------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Restore a control-plane backup (dry run by default).")
    parser.add_argument("--archive", required=True,
                        help="the archive to restore")
    parser.add_argument("--target", default=DEFAULT_TARGET,
                        help="where to restore inside the container")
    parser.add_argument("--host", default="",
                        help="restore into a directory on THIS machine")
    parser.add_argument("--container", default=DEFAULT_CONTAINER,
                        help="the control plane container")
    parser.add_argument("--apply", action="store_true",
                        help="actually restore (without it: dry run)")
    parser.add_argument("--force", action="store_true",
                        help="overwrite data that is already there")
    args = parser.parse_args(argv)

    archive = Path(args.archive)
    print(f"archive : {archive}")
    if not archive.is_file():
        print("FAILED: the archive is not there.", file=sys.stderr)
        return 1

    plan = inspect_archive(archive)
    if not plan["ok"]:
        for problem in plan["problems"]:
            print(f"PROBLEM : {problem}", file=sys.stderr)
        return 1
    print(f"sha256  : {_sha256(archive)}")
    print(f"members : {len(plan['members'])}")
    print(f"database: {'present' if plan['db_present'] else 'MISSING'}")
    print(f"key     : {'present' if plan['key_present'] else 'MISSING'}")

    if args.host:
        target = Path(args.host)
        mode = "host"
    else:
        target = Path(args.target)
        mode = "container"

    if mode == "host":
        conflicts = target_conflicts(target, plan["members"])
        print(f"target  : {target} (this machine)")
        print(f"there   : {len(conflicts)} of the files are already there")
    else:
        existing = set(container_existing_files(args.container, str(target)))
        conflicts = sorted(existing & set(plan["members"]))
        print(f"target  : {args.container}:{target}")
        print(f"there   : {len(conflicts)} of the files are already there")
        if conflicts:
            print(f"          (for example {conflicts[0]!r})")

    if not args.apply:
        print("\nDRY RUN: nothing was changed.")
        print("Re-run with --apply to restore.")
        return 0

    try:
        if mode == "host":
            result = local_restore(archive, target, force=args.force, apply=True)
        else:
            result = docker_restore(archive, args.container, str(target),
                                    force=args.force, apply=True)
    except Exception as exc:  # noqa: BLE001
        print(f"\nFAILED: {exc}", file=sys.stderr)
        return 1

    verify = result.get("verify") or {}
    print(f"\nrestored {result.get('restored_files', '?')} member(s)")
    print(f"database: {'present' if verify.get('db_present') else 'MISSING'}"
          f"{' (integrity ok)' if verify.get('db_intact') else ''}")
    print(f"key     : {'present' if verify.get('key_present') else 'MISSING'}"
          f" ({verify.get('key_bytes', 0)} bytes, mode {verify.get('key_mode', '?')})")
    for problem in verify.get("problems") or []:
        print(f"PROBLEM : {problem}", file=sys.stderr)
    if not verify.get("ok"):
        print("\nFAILED: the restore did not verify.", file=sys.stderr)
        return 1
    print("\nRESTORED and VERIFIED: the database opens and the master key "
          "is in place.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
