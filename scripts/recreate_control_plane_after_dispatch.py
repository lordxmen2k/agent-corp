"""Recreate the control plane right after a NEW job is dispatched.

Why the timing matters. The live eval runner dispatches each brief
through the control plane with NO retry: one HTTP call. If the
control plane is down at that moment the brief is lost. The eval's
POLL loop, on the other hand, swallows the error and tries again.

So the safe moment to recreate the control plane is immediately after
a dispatch has landed -- the next dispatch is then a full brief away
(8-15 minutes), and the brief in flight resumes on the company
runtime's boot recovery.

The gate: a new thread that is ALREADY DISPATCHED.

A thread is created first and dispatched second:

    POST /api/v2/threads            -> {"id": "..."}   (legacy_job_id: null)
    POST /api/v2/threads/{id}/dispatch                  (legacy_job_id: set)

Waiting for the thread alone is a RACE: the recreate can land between
the two calls and the dispatch POST then fails, which loses the brief
outright. ``legacy_job_id`` is set by the dispatch, so a thread that
carries one is a dispatch that has already landed. A short grace
period on top of that covers the company runtime starting up.

Usage: python recreate_control_plane_after_dispatch.py [timeout_s] [grace_s]
"""
import json
import subprocess
import sys
import time
import urllib.request

BASE = "http://localhost:8080"
REPO = r"G:\Projects\Agent_Corporation\agent-corp"
TIMEOUT = float(sys.argv[1]) if len(sys.argv) > 1 else 3600.0
GRACE = float(sys.argv[2]) if len(sys.argv) > 2 else 20.0


def newest_threads() -> list[dict]:
    """The newest threads, newest first.

    The list is ordered pinned DESC, updated_at DESC, so the FIRST
    entry is not necessarily the newest -- a pinned job always sorts
    first. Compare the ids as a SET, not the head.
    """
    try:
        with urllib.request.urlopen(
                f"{BASE}/api/v2/threads?limit=10&offset=0", timeout=20) as r:
            data = json.loads(r.read().decode("utf-8", "replace"))
    except Exception:
        return []
    return list(data.get("threads") or [])


def main() -> None:
    seen = {str(t.get("id") or "") for t in newest_threads()}
    print(f"current newest threads: {sorted(seen)}", flush=True)
    deadline = time.time() + TIMEOUT
    while time.time() < deadline:
        time.sleep(3)
        now = newest_threads()
        fresh = [t for t in now if str(t.get("id") or "") not in seen]
        if not fresh:
            continue
        # The dispatch must have LANDED, not just the thread.
        dispatched = [t for t in fresh if t.get("legacy_job_id")]
        if not dispatched:
            # A thread was created but not dispatched yet. Keep waiting
            # -- recreating now would kill the dispatch POST.
            continue
        ids = sorted(str(t.get("id") or "") for t in dispatched)
        print(f"new thread dispatched: {ids} -- grace {GRACE:.0f}s, "
              f"then recreating", flush=True)
        time.sleep(GRACE)
        # Re-check: the dispatch must still be attached.
        still = {str(t.get("id") or ""): t.get("legacy_job_id")
                 for t in newest_threads()}
        if not all(still.get(i) for i in ids):
            print("the dispatch did not stick -- not recreating", flush=True)
            return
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
