"""Show the subtasks of a task: output path, final flag, role, state."""
import json
import os
import sys
from pathlib import Path

AGC = os.environ.get("AGENT_CORP_DATA", "/data")
BASE = Path(AGC) / "companies" / "companies" / "cd08aa95e7e7"

ids = sys.argv[1:]
tasks = json.loads((BASE / "tasks.json").read_text(encoding="utf-8")).get("tasks", [])
subs = json.loads((BASE / "subtasks.json").read_text(encoding="utf-8")).get("subtasks", [])

by_parent = {}
for s in subs:
    by_parent.setdefault(s.get("parent_id", ""), []).append(s)

for t in tasks:
    tid = t["id"]
    if not any(tid.startswith(i) for i in ids):
        continue
    print(f"== {tid[:8]} state={t['state']} spec.deliverable_filename="
          f"{(t.get('spec') or {}).get('deliverable_filename')!r}")
    for s in by_parent.get(tid, []):
        spec = s.get("spec") or {}
        print(f"   sub {s.get('id','')[:8]} final={s.get('final')} "
              f"role={s.get('assigned_to'):<12} state={s.get('state'):<8} "
              f"out={spec.get('output_path')!r}")
        if spec.get("output_path"):
            print(f"        spec keys: {sorted(spec.keys())}")
    print()
