"""The newest tasks, newest first, with their subtask roles and states."""
import json
import os
from pathlib import Path

agc = os.environ.get("AGENT_CORP_DATA", "/data")
base = Path(agc) / "companies" / "companies" / "cd08aa95e7e7"

tasks = json.loads((base / "tasks.json").read_text(encoding="utf-8")).get("tasks", [])
subs = json.loads((base / "subtasks.json").read_text(encoding="utf-8")).get("subtasks", [])

by_parent: dict[str, list] = {}
for s in subs:
    by_parent.setdefault(s.get("parent_id", ""), []).append(s)

n = int(os.environ.get("N", "10"))
for t in sorted(tasks, key=lambda x: x.get("created_at", 0), reverse=True)[:n]:
    tid = t["id"]
    ts = t.get("created_at", 0)
    print(f"{tid[:8]} {t.get('state','?'):<24} {ts:.0f} {str(t.get('title'))[:44]}")
    for s in by_parent.get(tid, []):
        spec = s.get("spec") or {}
        print(f"    sub {s.get('id','')[:8]} {s.get('assigned_to'):<14} "
              f"{s.get('state'):<14} rev={s.get('revision_count', 0)} "
              f"out={spec.get('output_path')}")
