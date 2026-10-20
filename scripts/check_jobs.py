"""Print the state of the tracked verification jobs from the company task store."""
import json
import os
import sys
from pathlib import Path

DATA = Path(os.environ.get("AGENT_CORP_DATA", "/data/companies"))
COMPANY = "cd08aa95e7e7"

JOBS = {
    "3e262806": "FlowSync landing page",
    "83cb0215": "Tico logo",
    "1cbfccba": "Bolt brand voice",
    "5b1a4c45": "MiraTent translation",
    "c0fec26a": "reconcile_wallet docs",
    "ae8e68b7": "PawPal email sequence",
}


def find_tasks() -> Path:
    """The company dir lives at a variable depth under /data."""
    candidates = [
        DATA / "companies" / COMPANY / "tasks.json",
        DATA / COMPANY / "tasks.json",
        Path("/data/companies/companies") / COMPANY / "tasks.json",
    ]
    for c in candidates:
        if c.exists():
            return c
    for base in (Path("/data"), DATA):
        if not base.exists():
            continue
        for hit in base.rglob("tasks.json"):
            if COMPANY in str(hit):
                return hit
    return candidates[0]


tasks_path = find_tasks()
if not tasks_path.exists():
    print("tasks.json missing at", tasks_path)
    sys.exit(1)

raw = json.loads(tasks_path.read_text(encoding="utf-8"))
if isinstance(raw, dict):
    tasks = raw.get("tasks", raw)
    if isinstance(tasks, dict):
        tasks = list(tasks.values())
else:
    tasks = raw

by_id = {}
for t in tasks:
    if isinstance(t, dict):
        tid = str(t.get("id", ""))
        for k in JOBS:
            if tid.startswith(k) or k in tid:
                by_id[k] = t

print(f"{'job':<10} {'state':<22} {'subtasks':<9} description")
print("-" * 78)
for k, label in JOBS.items():
    t = by_id.get(k)
    if not t:
        print(f"{k:<10} {'NOT FOUND':<22} {'-':<9} {label}")
        continue
    st = t.get("state") or t.get("status") or "?"
    subs = t.get("subtasks") or []
    print(f"{k:<10} {str(st):<22} {len(subs):<9} {label}")

# Deliverables present on disk?
ws = tasks_path.parent / "workspace" / "jobs"
print()
print("workspace/jobs:")
if ws.exists():
    for d in sorted(ws.iterdir()):
        if not d.is_dir():
            continue
        files = [f.name for f in d.iterdir() if f.is_file()]
        if any(k in d.name for k in JOBS) or files:
            tag = "  <== TRACKED" if any(k in d.name for k in JOBS) else ""
            print(f"  {d.name}: {files}{tag}")
else:
    print("  (missing)")
