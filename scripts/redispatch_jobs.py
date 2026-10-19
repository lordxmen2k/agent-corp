#!/usr/bin/env python3
"""Re-dispatch all 6 Fiverr-style job threads so they enter the new
COO inbox after the company subprocess restart.

For each thread id, hits POST /api/v2/threads/{id}/dispatch and prints
the new legacy_job_id (which may differ from the prior one if the
kernel created a fresh task row).
"""
import json
import sys
import urllib.request
import urllib.error

CONTROL_PLANE = "http://localhost:8080"

THREADS = [
    ("3185b2adae29", "Job 1 (landing page) — UI submission"),
    ("f8a3401697ab", "Job 2 (logo)"),
    ("f68fe9f0645f", "Job 3 (brand voice)"),
    ("c6c5c59d1271", "Job 4 (translation)"),
    ("66c1124d055d", "Job 5 (code docs)"),
    ("a1e2679ce0c7", "Job 6 (email sequence)"),
]


def post_json(path: str, body: dict | None = None) -> tuple[int, dict | str]:
    data = json.dumps(body or {}).encode("utf-8")
    req = urllib.request.Request(
        f"{CONTROL_PLANE}{path}",
        data=data,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", errors="replace")


def main() -> int:
    rc = 0
    for thread_id, label in THREADS:
        path = f"/api/v2/threads/{thread_id}/dispatch"
        status, body = post_json(path)
        snippet = json.dumps(body)[:200] if isinstance(body, (dict, list)) else str(body)[:200]
        marker = "OK " if status == 200 else "ERR"
        print(f"[{marker}] {status} {label} thread={thread_id} resp={snippet}")
        if status != 200:
            rc = 1
    return rc


if __name__ == "__main__":
    sys.exit(main())