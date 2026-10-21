"""Deploy source files into the running container with LF line endings.

The host checkout is CRLF on Windows; the container runs LF. Python
handles both, but keeping the deployed copy byte-identical to a
normalized checkout makes the drift check meaningful.

Usage:  python scripts/deploy_to_container.py [file ...]
With no arguments it deploys the full v2.2.11 set.
"""
from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONTAINER = "agent-corp-control-plane"
KERNEL = "/usr/local/lib/python3.12/site-packages/agentkernel"

DEFAULT_SET = [
    ("agentkernel/agentkernel/agent.py", f"{KERNEL}/agent.py"),
    ("agentkernel/agentkernel/task_flow.py", f"{KERNEL}/task_flow.py"),
    ("agentkernel/agentkernel/tools.py", f"{KERNEL}/tools.py"),
    ("agentkernel/agentkernel/bus.py", f"{KERNEL}/bus.py"),
    ("agentkernel/agentkernel/prompts.py", f"{KERNEL}/prompts.py"),
    ("agentkernel/agentkernel/stall.py", f"{KERNEL}/stall.py"),
    ("agentkernel/agentkernel/task.py", f"{KERNEL}/task.py"),
    ("agentkernel/agentkernel/task_store.py", f"{KERNEL}/task_store.py"),
    ("agentkernel/agentkernel/__init__.py", f"{KERNEL}/__init__.py"),
    ("company-image/app/main.py", "/company-image/app/main.py"),
]


def deploy(rel: str, remote: str) -> bool:
    src = ROOT / rel
    if not src.exists():
        print(f"MISSING {rel}")
        return False
    data = src.read_bytes().replace(b"\r\n", b"\n")
    with tempfile.NamedTemporaryFile(suffix=".py", delete=False) as fh:
        fh.write(data)
        staged = fh.name
    try:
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
