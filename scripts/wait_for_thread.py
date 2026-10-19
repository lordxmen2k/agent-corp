#!/usr/bin/env python3
"""Wait for a Thread to reach a terminal state and dump its deliverable.

Used to verify that a real Bot actually produced something useful, not just
that the state machine said "done"."""
from __future__ import annotations

import json
import sys
import time
import urllib.request
import urllib.error

BASE = "http://localhost:8080"


def call(method, path, body=None):
    req = urllib.request.Request(BASE + path, method=method)
    if body is not None:
        req.add_header("Content-Type", "application/json")
        req.data = json.dumps(body).encode()
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return r.status, json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", errors="replace")
        try:
            body = json.loads(body)
        except Exception:
            pass
        return e.code, body


def find_recent_thread():
    code, body = call("GET", "/api/v2/threads")
    if code != 200:
        return None
    threads = body.get("threads", [])
    threads.sort(key=lambda t: t.get("updated_at", 0), reverse=True)
    return threads[0] if threads else None


def wait_for_terminal(thread_id: str, timeout_s: int = 180):
    """Wait for a Thread to leave the open / awaiting_bot states. Returns
    the final live state dict."""
    deadline = time.time() + timeout_s
    last_state = None
    while time.time() < deadline:
        code, body = call("GET", f"/api/v2/threads/{thread_id}/live")
        if code == 200:
            live = body
            state = live.get("state") or "unknown"
            if state != last_state:
                print(f"  [{time.strftime('%H:%M:%S')}] state={state}  note={live.get('note', '')}")
                last_state = state
            if state in ("delivered", "done", "failed", "declined", "abandoned"):
                return live
        else:
            print(f"  live returned {code}: {body}")
        time.sleep(5)
    print(f"  TIMED OUT after {timeout_s}s — last state: {last_state}")
    return None


def main():
    print("=== Finding most recent Thread ===")
    t = find_recent_thread()
    if not t:
        print("No threads in DB. Submit one from Home first.")
        return
    print(f"  id={t['id']}  state={t['state']}  title={t['title']!r}")
    print(f"  brief={t.get('brief','')!r}")
    print()

    print(f"=== Waiting for Thread {t['id']} to reach terminal state ===")
    live = wait_for_terminal(t["id"])
    if not live:
        print()
        print("Thread did not finish. Aborting.")
        sys.exit(1)

    print()
    print(f"=== Final live state ===")
    print(json.dumps(live, indent=2, default=str)[:3000])

    # Try to fetch the full thread state and any deliverable file paths
    print()
    print(f"=== Thread detail ===")
    code, thread = call("GET", f"/api/v2/threads/{t['id']}")
    print(json.dumps(thread, indent=2, default=str)[:1500])

    # Look for deliverable references in the live payload
    payload_str = json.dumps(live, default=str)
    if "deliverable" in payload_str or "outputs/" in payload_str or ".md" in payload_str or ".json" in payload_str:
        print()
        print("=== Deliverable detected — printing any paths ===")
        for k, val in (live or {}).items():
            if isinstance(val, str) and ("outputs/" in val or val.endswith(".md") or val.endswith(".json")):
                print(f"  {k}: {val}")


if __name__ == "__main__":
    main()