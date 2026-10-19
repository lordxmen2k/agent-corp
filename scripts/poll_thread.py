#!/usr/bin/env python3
"""Poll a thread's live state until it reaches a terminal state."""
import json
import sys
import time
import urllib.request

def call(method, path):
    req = urllib.request.Request("http://localhost:8080"+path, method=method)
    with urllib.request.urlopen(req, timeout=10) as r:
        return r.status, json.loads(r.read().decode())

tid = sys.argv[1] if len(sys.argv) > 1 else "f77518aab9ec"
last_state = None
for i in range(60):
    code, lv = call("GET", f"/api/v2/threads/{tid}/live")
    state = lv.get("state")
    if state != last_state:
        print(f"t={i*5}s  state={state}  live={lv.get('live')}  note={lv.get('note','')[:80]}")
        last_state = state
    if state in ("delivered", "done", "failed", "declined", "abandoned"):
        break
    time.sleep(5)
print()
print("=== Final live state ===")
print(json.dumps(lv, indent=2, default=str))