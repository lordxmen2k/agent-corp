"""Show subtask states for the tracked jobs."""
import json
import os
import sys
from pathlib import Path

COMPANY = "cd08aa95e7e7"
root = None
for hit in Path("/data").rglob("subtasks.json"):
    if COMPANY in str(hit):
        root = hit.parent
        break
if root is None:
    print("subtasks.json not found")
    raise SystemExit(1)

rec = Path("/tmp/submitted_jobs.json")
tracked = {}
if rec.exists():
    for r in json.loads(rec.read_text(encoding="utf-8")):
        if r.get("legacy_job_id"):
            tracked[str(r["legacy_job_id"])[:8]] = r.get("key")

raw = json.loads((root / "subtasks.json").read_text(encoding="utf-8"))
subs = raw.get("subtasks", raw) if isinstance(raw, dict) else raw
if isinstance(subs, dict):
    subs = list(subs.values())

print(f"{'subtask':<10} {'parent':<10} {'role':<12} {'state':<10} {'verdict':<8} path")
print("-" * 78)
for s in subs:
    if not isinstance(s, dict):
        continue
    pid = str(s.get("parent_id", ""))[:8]
    if pid not in tracked:
        continue
    dp = s.get("deliverable_path") or (s.get("spec") or {}).get("output_path", "")
    print(f"{str(s.get('id'))[:8]:<10} {pid:<10} {str(s.get('assigned_to'))[:12]:<12} "
          f"{str(s.get('state')):<10} {str(s.get('last_verdict')):<8} {dp}")

# Task states
raw = json.loads((root / "tasks.json").read_text(encoding="utf-8"))
tasks = raw.get("tasks", raw) if isinstance(raw, dict) else raw
if isinstance(tasks, dict):
    tasks = list(tasks.values())
print()
print(f"{'task':<10} {'state':<22} title")
print("-" * 78)
for t in tasks:
    if not isinstance(t, dict):
        continue
    tid = str(t.get("id", ""))[:8]
    if tid not in tracked:
        continue
    print(f"{tid:<10} {str(t.get('state')):<22} {str(t.get('title'))[:45]}")
