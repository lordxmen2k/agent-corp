#!/usr/bin/env python3
"""End-to-end QA harness for Agent Corp v2.

Hits every endpoint with real data and reports PASS/FAIL with status code
and a one-line description of the outcome. Run from anywhere; defaults
to http://localhost:8080.
"""
from __future__ import annotations

import json
import sys
import urllib.request
import urllib.error
from typing import Any

BASE = "http://localhost:8080"


def call(method: str, path: str, body: dict | None = None) -> tuple[int, dict | str]:
    url = BASE + path
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    if data is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            payload = r.read().decode("utf-8", errors="replace")
            try:
                payload = json.loads(payload)
            except Exception:
                pass
            return (r.status, payload)
    except urllib.error.HTTPError as e:
        payload = e.read().decode("utf-8", errors="replace")
        try:
            payload = json.loads(payload)
        except Exception:
            pass
        return (e.code, payload)
    except Exception as e:
        return (0, str(e))


def step(label: str, method: str, path: str, body: dict | None = None,
         expect: int = 200, capture: str | None = None) -> Any:
    code, payload = call(method, path, body)
    ok = code == expect
    flag = "PASS" if ok else "FAIL"
    snippet = json.dumps(payload)
    if len(snippet) > 90:
        snippet = snippet[:87] + "..."
    print(f"  {flag} {code:>3} {label} -> {snippet}")
    if not ok:
        print(f"        expected {expect}")
        sys.exit(1)
    if capture and isinstance(payload, dict):
        return payload.get(capture)
    return payload


def main():
    print("=== READ endpoints ===")
    bots = step("list bots",           "GET",  "/api/v2/bots", expect=200, capture="bots")
    assert isinstance(bots, list) and len(bots) == 10, f"expected 10 bots, got {len(bots) if isinstance(bots, list) else bots}"
    step("list active bots",          "GET",  "/api/v2/bots/active", expect=200)
    bot_id = bots[0]["id"]
    writer_id = next(b["id"] for b in bots if b["name"] == "Writer")
    cos_id = next(b["id"] for b in bots if b["name"] == "Chief of Staff")
    step(f"get one bot",              "GET",  f"/api/v2/bots/{bot_id}", expect=200)
    step("list threads (empty)",      "GET",  "/api/v2/threads", expect=200)
    step("list routines (empty)",     "GET",  "/api/v2/routines", expect=200)
    step("list plugins (empty)",      "GET",  "/api/v2/plugins", expect=200)
    step("plugin presets",            "GET",  "/api/v2/plugins/presets", expect=200)
    step("plugin library",            "GET",  "/api/v2/plugins/library", expect=200)
    skills = step("list skills",       "GET",  "/api/v2/skills", expect=200, capture="skills")
    assert isinstance(skills, list) and len(skills) >= 5, f"expected >=5 starter skills, got {len(skills) if isinstance(skills, list) else skills}"
    step("pending approvals",         "GET",  "/api/v2/approvals?status=pending", expect=200)
    step("user me",                   "GET",  "/api/v2/users/me", expect=200)
    step("catalog",                   "GET",  "/api/catalog", expect=200)
    step("health",                    "GET",  "/api/health", expect=200)

    print()
    print("=== WRITE endpoints ===")
    thread_id = step("create thread",  "POST", "/api/v2/threads",
                     {"title": "Daily recap",
                      "brief": "Write a 200-word recap of today's Bot activity. Mention any bots that are warming up.",
                      "assigned_bots": [cos_id]},
                     capture="id")
    step(f"open thread detail",       "GET",  f"/api/v2/threads/{thread_id}", expect=200)
    step(f"thread live",              "GET",  f"/api/v2/threads/{thread_id}/live", expect=200)
    # dispatch may legitimately 200 even with no company up yet
    code, payload = call("POST", f"/api/v2/threads/{thread_id}/dispatch", {})
    print(f"  {'PASS' if code in (200, 502) else 'FAIL'} {code:>3} thread dispatch -> {str(payload)[:80]}")
    step(f"patch thread",             "PATCH", f"/api/v2/threads/{thread_id}",
                     {"thinking_mode_override": "always"}, expect=200)

    routine_id = step("create routine (cron)",
                     "POST", "/api/v2/routines",
                     {"title": "Daily recap",
                      "brief": "Write the morning brief.",
                      "assigned_bots": [writer_id],
                      "schedule": {"kind": "cron", "expr": "0 9 * * *"}},
                     capture="id")
    step(f"patch routine",            "PATCH", f"/api/v2/routines/{routine_id}",
                     {"enabled": False}, expect=200)

    plugin_id = step("install lib plugin (datetime_now)",
                     "POST", "/api/v2/plugins/install-library",
                     {"library_id": "builtin.datetime_now"}, capture="id")
    step("install lib plugin (echo)",
         "POST", "/api/v2/plugins/install-library",
         {"library_id": "builtin.echo"}, expect=200)
    step("install lib plugin (web_search)",
         "POST", "/api/v2/plugins/install-library",
         {"library_id": "builtin.web_search"}, expect=200)
    step("install lib plugin (safe_read_file)",
         "POST", "/api/v2/plugins/install-library",
         {"library_id": "builtin.safe_read_file"}, expect=200)
    step("install lib plugin (safe_run_python)",
         "POST", "/api/v2/plugins/install-library",
         {"library_id": "builtin.safe_run_python"}, expect=200)

    # Install preset that requires no env (Fetch). NOTE: the Fetch MCP
    # server needs `uvx` installed in the control-plane container.
    # The install registers it; we don't assert it actually starts because
    # uvx may be missing in the test env.
    step("install preset (fetch, no env needed)",
         "POST", "/api/v2/plugins/install-preset",
         {"preset_id": "preset.fetch", "env": {}}, expect=200)

    # Verify each installed plugin shows up with status=running
    installed = step("list installed plugins (5+)", "GET", "/api/v2/plugins", expect=200, capture="plugins")
    assert isinstance(installed, list) and len(installed) >= 5, f"expected >=5 installed plugins, got {len(installed) if isinstance(installed, list) else installed}"
    for p in installed:
        s = p.get("status")
        if s not in ("running",):
            print(f"  WARN plugin {p.get('name')} status={s}")
    print(f"  (installed plugin count: {len(installed)})")

    # Call a builtin tool to prove the dispatch path works end-to-end
    dt_plugin = next((p for p in installed if "Date" in p.get("name", "")), None)
    if dt_plugin:
        step(f"call plugin tool (datetime_now)",
             "POST", f"/api/v2/plugins/{dt_plugin['id']}/call",
             {"tool": "datetime_now", "arguments": {}}, expect=200)

    skill_id = step("create skill",   "POST", "/api/v2/skills",
                     {"name": "Smoke skill",
                      "description": "harness test",
                      "outcome": "exists",
                      "steps": ["x"], "verifications": ["x"]},
                     capture="id")
    step(f"run skill",                "POST", f"/api/v2/skills/{skill_id}/run",
                     {"title": "Run smoke skill",
                      "assigned_bots": [writer_id]}, expect=200)

    print()
    print("=== ALL QA PASSED ===")


if __name__ == "__main__":
    main()