"""Recreate the control plane right after a NEW job is dispatched.

Why the timing matters. The live eval runner dispatches each brief
through the control plane with NO retry: one HTTP call. If the
control plane is down at that moment the brief is lost. The eval's
POLL loop, on the other hand, swallows the error and tries again.

So the safe moment to recreate the control plane is immediately after
a dispatch has landed -- the next dispatch is then a full brief away
(8-15 minutes), and the brief in flight resumes on the company
runtime's boot recovery.

This script:
  1. notes the newest task id,
  2. waits for a task id it has not seen before,
  3. recreates the control plane at once.

Usage: python recreate_control_plane_after_dispatch.py
"""
import json
import subprocess
import sys
import time
import urllib.request

BASE = "http://localhost:8080"
COMPANY = "cd08aa95e7e7"
REPO = r"G:\Projects\Agent_Corporation\agent-corp"
TIMEOUT = float(sys.argv[1]) if len(sys.argv) > 1 else 3600.0


def newest_task_ids() -> set[str]:
    """The ids of the newest threads.

    The list is ordered pinned DESC, updated_at DESC, so the FIRST
    entry is not necessarily the newest -- a pinned job always sorts
    first. Compare the SET, not the head.
    """
    try:
        with urllib.request.urlopen(
                f"{BASE}/api/v2/threads?limit=5&offset=0", timeout=20) as r:
            data = json.loads(r.read().decode("utf-8", "replace"))
    except Exception:
        return set()
    return {str(t.get("id") or "") for t in (data.get("threads") or [])}


def main() -> None:
    seen = newest_task_ids()
    print(f"current newest threads: {sorted(seen)}", flush=True)
    deadline = time.time() + TIMEOUT
    while time.time() < deadline:
        time.sleep(5)
        now = newest_task_ids()
        fresh = now - seen
        if fresh:
            print(f"new thread dispatched: {sorted(fresh)} -- recreating now",
                  flush=True)
            out = subprocess.run(
                ["docker", "compose", "up", "-d", "control-plane"],
                cwd=REPO, capture_output=True, text=True, timeout=600)
            print(out.stdout[-2000:])
            print(out.stderr[-2000:])
            print("recreate done", flush=True)
            return
    print("timed out waiting for a new dispatch", flush=True)


if __name__ == "__main__":
    main()
