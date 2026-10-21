"""Compare source files on the host against the deployed copies in the container.

The repo is the source of truth, but the running container holds baked-in
copies. Any drift means the live behaviour does not match what the tests
exercise -- which is exactly the class of bug that keeps biting this
project. This script prints SHA256 for both sides.
"""
import hashlib
import json
import sys

PAIRS = [
    ("agentkernel/agentkernel/agent.py", "/usr/local/lib/python3.12/site-packages/agentkernel/agent.py"),
    ("agentkernel/agentkernel/bus.py", "/usr/local/lib/python3.12/site-packages/agentkernel/bus.py"),
    ("agentkernel/agentkernel/budgets.py", "/usr/local/lib/python3.12/site-packages/agentkernel/budgets.py"),
    ("agentkernel/agentkernel/model_client.py", "/usr/local/lib/python3.12/site-packages/agentkernel/model_client.py"),
    ("agentkernel/agentkernel/prompts.py", "/usr/local/lib/python3.12/site-packages/agentkernel/prompts.py"),
    ("agentkernel/agentkernel/tools.py", "/usr/local/lib/python3.12/site-packages/agentkernel/tools.py"),
    ("agentkernel/agentkernel/task_flow.py", "/usr/local/lib/python3.12/site-packages/agentkernel/task_flow.py"),
    ("agentkernel/agentkernel/stall.py", "/usr/local/lib/python3.12/site-packages/agentkernel/stall.py"),
    ("agentkernel/agentkernel/task_store.py", "/usr/local/lib/python3.12/site-packages/agentkernel/task_store.py"),
    ("agentkernel/agentkernel/task.py", "/usr/local/lib/python3.12/site-packages/agentkernel/task.py"),
    ("agentkernel/agentkernel/__init__.py", "/usr/local/lib/python3.12/site-packages/agentkernel/__init__.py"),
    ("control-plane/app/main.py", "/app/app/main.py"),
    ("control-plane/app/v2_api.py", "/app/app/v2_api.py"),
    ("control-plane/app/thread_dispatch.py", "/app/app/thread_dispatch.py"),
    ("control-plane/app/bot_models.py", "/app/app/bot_models.py"),
    ("control-plane/app/docker_ops.py", "/app/app/docker_ops.py"),
    ("company-image/app/main.py", "/company-image/app/main.py"),
]

root = sys.argv[1] if len(sys.argv) > 1 else "."


def sha(data: bytes) -> str:
    """Hash normalized content.

    A Windows checkout can carry CRLF while the container copy is LF.
    That is not drift -- the executed code is identical -- so normalize
    line endings before comparing.
    """
    return hashlib.sha256(data.replace(b"\r\n", b"\n")).hexdigest()[:12]


def main() -> int:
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
