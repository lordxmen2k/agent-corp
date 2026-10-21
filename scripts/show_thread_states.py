"""Show the dashboard-facing state of the recent threads."""
import json
import sys
import urllib.request

BASE = "http://localhost:8080"
PREFIXES = sys.argv[1:]

with urllib.request.urlopen(f"{BASE}/api/v2/threads", timeout=20) as r:
    data = json.load(r)
threads = data if isinstance(data, list) else data.get("threads", [])

print(f"threads: {len(threads)}")
shown = 0
for t in threads:
    tid = str(t.get("id", ""))
    job = str(t.get("legacy_job_id") or "")
    if PREFIXES and not any(job.startswith(p) for p in PREFIXES):
        continue
    if not PREFIXES and t.get("state") not in ("submitted", "working", "open"):
        continue
    shown += 1
    print(json.dumps({
        "thread": tid[:10], "title": (t.get("title") or "")[:34],
        "state": t.get("state"), "legacy_job": job[:8],
        "legacy_task_state": t.get("legacy_task_state"),
        "derived_from": t.get("derived_from"),
        "assigned": [b[:8] for b in (t.get("assigned_bots") or [])],
    }, default=str))
if not shown:
    print("(no matching threads)")
