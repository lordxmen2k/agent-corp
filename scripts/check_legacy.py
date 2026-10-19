#!/usr/bin/env python3
"""Diagnose the legacy runtime and dispatch a thread."""
import json
import subprocess
import urllib.request

BASE = "http://localhost:8080"

def call(method, path, body=None):
    import urllib.error
    req = urllib.request.Request(BASE + path, method=method)
    if body is not None:
        req.add_header("Content-Type", "application/json")
        req.data = json.dumps(body).encode()
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return r.status, json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode())

# 1. List legacy companies
print("=== Legacy companies (via /api/companies) ===")
code, body = call("GET", "/api/companies")
print(json.dumps(body, indent=2, default=str)[:1500])
print()

# 2. List v2 bots
print("=== V2 bots ===")
code, body = call("GET", "/api/v2/bots")
for b in body["bots"]:
    print(f"  {b['id'][:10]}  {b['name']:20s}  {b['kind']:20s}  heartbeat={b.get('last_heartbeat_at')}")

# 3. Dispatch a fresh thread with a brief that requires real work
print()
print("=== Creating + dispatching fresh thread ===")
code, body = call("POST", "/api/v2/threads", {
    "title": "Write a 3-bullet product launch announcement",
    "brief": "Write a 3-bullet product launch announcement for 'Cogito 3.0' — a self-hosted agent platform. Audience: technical founders. Tone: honest, no marketing fluff. Each bullet = one concrete thing.",
    "assigned_bots": [],
})
tid = body["id"]
print(f"  created thread {tid}")
print(f"  state={body}")

# Now actually dispatch
print()
print("=== Dispatching ===")
code, body = call("POST", f"/api/v2/threads/{tid}/dispatch", {})
print(f"  status={code}")
print(f"  body={body}")

# Check live state immediately
print()
print("=== Live state (immediately after dispatch) ===")
import time; time.sleep(2)
code, lv = call("GET", f"/api/v2/threads/{tid}/live")
print(json.dumps(lv, indent=2, default=str)[:2000])

print()
print(f"Thread id: {tid}")