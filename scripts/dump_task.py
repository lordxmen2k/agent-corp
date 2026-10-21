"""Dump the full task + subtask history for one task id."""
import json
import os
import sys
from pathlib import Path

agc = os.environ.get("AGENT_CORP_DATA", "/data")
base = Path(agc) / "companies" / "companies" / "cd08aa95e7e7"

tasks = json.loads((base / "tasks.json").read_text()).get("tasks", [])
subs = json.loads((base / "subtasks.json").read_text()).get("subtasks", [])

want = sys.argv[1]
for t in tasks:
    if not t["id"].startswith(want):
        continue
    print(f"=== TASK {t['id'][:8]} state={t['state']} title={t.get('title')}")
    print(f"    spec.deliverable_filename={t.get('spec',{}).get('deliverable_filename')}")
    for h in t.get("history", []):
        print(f"    {h.get('at',0):.0f} {h.get('from')} -> {h.get('to')} by={h.get('by')} note={str(h.get('note'))[:160]}")
    for s in subs:
        if s.get("parent_id") != t["id"]:
            continue
        print(f"  -- SUB {s['id'][:8]} role={s.get('assigned_to')} state={s['state']} "
              f"final={s.get('final')} rev={s.get('revision_count')} "
              f"verdict={s.get('last_verdict')!r}")
        print(f"     path={s.get('deliverable_path')}")
        print(f"     notes={str(s.get('last_notes'))[:300]}")
        for h in s.get("history", []):
            print(f"     {h.get('at',0):.0f} {h.get('from')} -> {h.get('to')} by={h.get('by')} note={str(h.get('note'))[:200]}")
