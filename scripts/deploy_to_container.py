"""Deploy source files into the running container with LF line endings.

The host checkout is CRLF on Windows; the container runs LF. Python
handles both, but keeping the deployed copy byte-identical to a
normalized checkout makes the drift check meaningful.

The file list comes from ``scripts/deploy_manifest.py``, which the drift
check imports too. The two used to have separate lists, and a kernel
module could be changed on the host, pass every test, and never reach
the container -- the live runtime kept running the old code while the
repo said otherwise.

Usage:  python scripts/deploy_to_container.py [file ...]
With no arguments it deploys the whole manifest.
"""
from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from deploy_manifest import PAIRS  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
CONTAINER = "agent-corp-control-plane"

DEFAULT_SET = PAIRS


def deploy(rel: str, remote: str) -> bool:
    src = ROOT / rel
    if not src.exists():
        print(f"MISSING {rel}")
        return False
    data = src.read_bytes().replace(b"\r\n", b"\n")
    suffix = ".py" if remote.endswith(".py") else ("".join(Path(remote).suffixes))
    with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as fh:
        fh.write(data)
        staged = fh.name
    try:
        # The remote directory has to exist before docker cp can write
        # into it. The role cards live in a subdirectory that the image
        # may not have.
        remote_dir = str(Path(remote).parent)
        subprocess.run(
            ["docker", "exec", CONTAINER, "mkdir", "-p", remote_dir],
            capture_output=True, check=False)
        subprocess.run(["docker", "cp", staged, f"{CONTAINER}:{remote}"],
                       check=True, capture_output=True)
        print(f"OK  {rel:<44} -> {remote}")
        return True
    except subprocess.CalledProcessError as e:
        print(f"FAIL {rel}: {e.stderr.decode(errors='replace')[:300]}")
        return False
    finally:
        Path(staged).unlink(missing_ok=True)


def main() -> int:
    pairs = DEFAULT_SET
    if len(sys.argv) > 1:
        wanted = set(sys.argv[1:])
        pairs = [(r, d) for r, d in DEFAULT_SET if r in wanted]
        if not pairs:
            print("nothing matched", file=sys.stderr)
            return 2
    ok = all([deploy(r, d) for r, d in pairs])
    # Byte-compile in the container so a syntax error fails the deploy,
    # not the first live request.
    for rel, remote in pairs:
        if remote.endswith(".py"):
            r = subprocess.run(
                ["docker", "exec", CONTAINER, "python", "-m", "py_compile", remote],
                capture_output=True)
            if r.returncode != 0:
                print(f"COMPILE FAIL {remote}: {r.stderr.decode(errors='replace')[:400]}")
                ok = False
    print("DEPLOY OK" if ok else "DEPLOY FAILED")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
