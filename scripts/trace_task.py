"""Dump a task's full history plus the messages that mention it."""
import json
import os
import sys
from pathlib import Path

AGC = os.environ.get("AGENT_CORP_DATA", "/data")
BASE = Path(AGC) / "companies" / "companies" / "cd08aa95e7e7"
TASK = sys.argv[1]

tasks = json.loads((BASE / "tasks.json").read_text(encoding="utf-8")).get("tasks", [])
full = None
for t in tasks:
    if t["id"].startswith(TASK):
        full = t
        break
if full is None:
    print("task not found")
    raise SystemExit(0)

print(f"task {full['id']} state={full['state']} title={full['title'][:60]}")
print("history:")
for h in full.get("history", []):
    print(f"  {h.get('from')} -> {h.get('to')}  by={h.get('by')}  note={str(h.get('note'))[:90]}")
print("notes:")
for n in full.get("notes", []):
    print(f"  {n}")
print()

log = BASE / "messages.jsonl"
rows = []
with open(log, "rb") as fh:
    fh.seek(0, os.SEEK_END)
    size = fh.tell()
    fh.seek(max(0, size - 40_000_000))
    for ln in fh.read().decode("utf-8", "replace").splitlines():
        ln = ln.strip()
        if not ln:
            continue
        try:
            m = json.loads(ln)
        except Exception:
            continue
        tid = str(m.get("task_id") or "")
        body = m.get("body") or {}
        if not isinstance(body, dict):
            body = {"text": str(body)}
        if tid.startswith(full["id"]) or body.get("task_id") == full["id"]:
            rows.append(m)

print(f"messages touching the task: {len(rows)}")
for m in rows:
    body = m.get("body") or {}
    if not isinstance(body, dict):
        body = {"text": str(body)}
    btxt = json.dumps(body, ensure_ascii=False)[:220]
    print(f"  {m.get('timestamp',0):.0f} {m.get('from_role')}->{m.get('to_role')} "
          f"[{m.get('kind')}] task_id={str(m.get('task_id'))[:8]} {btxt}")
