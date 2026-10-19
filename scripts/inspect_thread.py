#!/usr/bin/env python3
"""Inspect current thread states."""
import json
import urllib.request

def call(method, path):
    req = urllib.request.Request("http://localhost:8080"+path, method=method)
    with urllib.request.urlopen(req, timeout=10) as r:
        return r.status, json.loads(r.read().decode())

code, body = call("GET", "/api/v2/threads")
threads = sorted(body["threads"], key=lambda t: t["updated_at"], reverse=True)
for t in threads[:5]:
    print(t["id"], "|", t["state"], "|", t["title"])

print()
print("=== Live state of latest thread ===")
code, lv = call("GET", f"/api/v2/threads/{threads[0]['id']}/live")
print(json.dumps(lv, indent=2, default=str))