"""Compare source files on the host against the deployed copies in the container.

The repo is the source of truth, but the running container holds baked-in
copies. Any drift means the live behaviour does not match what the tests
exercise -- which is exactly the class of bug that keeps biting this
project. This script prints SHA256 for both sides.

The file list comes from ``scripts/deploy_manifest.py``, which the deploy
script imports too -- the two used to have separate lists, and a module
could be changed on the host and never reach the container.

Usage:
  python scripts/check_drift.py            compare host vs container
  python scripts/check_drift.py --source-only
                                           check the manifest only (no
                                           Docker needed -- this is what
                                           CI runs)
"""
import hashlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from deploy_manifest import (  # noqa: E402
    KERNEL_PACKAGE_DIR,
    KERNEL_PACKAGE_EXCLUDE,
    PAIRS,
)

root = sys.argv[1] if len(sys.argv) > 1 and not sys.argv[1].startswith("-") else "."


def sha(data: bytes) -> str:
    """Hash normalized content.

    A Windows checkout can carry CRLF while the container copy is LF.
    That is not drift -- the executed code is identical -- so normalize
    line endings before comparing.
    """
    return hashlib.sha256(data.replace(b"\r\n", b"\n")).hexdigest()[:12]


def source_only() -> int:
    """Check the manifest without touching Docker.

    Two things can go wrong here, and both mean the live runtime runs
    different code than the repo:

    1. a file in the manifest does not exist on the host;
    2. a kernel module exists on the host but is NOT in the manifest, so
       it never reaches the container.

    The second one is how ``budgets.py`` was left behind for a whole
    release: the host had a new function, the tests passed, and the
    container was still running the old module.
    """
    problems: list[str] = []
    shipped = set()
    for rel, remote in PAIRS:
        shipped.add(rel)
        path = Path(root) / rel
        if not path.exists():
            problems.append(f"in the manifest but missing on disk: {rel}")
            continue
        if rel.endswith(".py"):
            import py_compile
            import tempfile
            with tempfile.TemporaryDirectory() as tmp:
                try:
                    py_compile.compile(str(path), doraise=True,
                                       cfile=str(Path(tmp) / "check.pyc"))
                except py_compile.PyCompileError as e:
                    problems.append(f"does not compile: {rel}: {e}")

    pkg = Path(root) / KERNEL_PACKAGE_DIR
    if pkg.is_dir():
        # v2.2.46: scan the WHOLE package tree, not just its top level.
        # The role-card loader lives in ``role_cards/__init__.py`` and was
        # never in the manifest, so a change to how a card renders passed
        # every test on the host and never reached the container -- the
        # same failure this check exists to prevent, one directory down.
        for p in sorted(pkg.rglob("*.py")):
            if "__pycache__" in p.parts:
                continue
            rel = f"{KERNEL_PACKAGE_DIR}/{p.relative_to(pkg).as_posix()}"
            if p.name in KERNEL_PACKAGE_EXCLUDE:
                continue
            if rel not in shipped:
                problems.append(
                    f"kernel module is NOT in the deploy manifest, so it "
                    f"would never reach the container: {rel}")

    print(f"manifest: {len(PAIRS)} files")
    if problems:
        print("\nPROBLEMS:")
        for p in problems:
            print(f"  - {p}")
        return 1
    print("MANIFEST OK: every file exists, compiles, and every kernel "
          "module is shipped")
    return 0


def main() -> int:
    if "--source-only" in sys.argv:
        return source_only()
    mismatched = []
    for rel, remote in PAIRS:
        try:
            with open(f"{root}/{rel}", "rb") as f:
                local = f.read()
        except OSError as e:
            print(f"HOST-ERR {rel}: {e}")
            mismatched.append(rel)
            continue
        try:
            import subprocess
            out = subprocess.run(
                ["docker", "exec", "agent-corp-control-plane", "cat", remote],
                capture_output=True, check=True).stdout
        except Exception as e:
            print(f"CTR-ERR  {rel} -> {remote}: {e}")
            mismatched.append(rel)
            continue
        ok = sha(local) == sha(out)
        print(f"{'OK  ' if ok else 'DRIFT'} {rel:<42} {remote}")
        if not ok:
            print(f"       host={sha(local)} container={sha(out)}")
            mismatched.append(rel)
    print()
    if mismatched:
        print("MISMATCHED:", json.dumps(mismatched, indent=2))
        return 1
    print("ALL FILES IN SYNC")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
