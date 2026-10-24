"""Is the live Kestrel job progressing, and did the REVISION change the file?

Runs INSIDE the control-plane container.
"""
import hashlib
import json
import os
from pathlib import Path

agc = os.environ.get("AGENT_CORP_DATA", "/data")
base = Path(agc) / "companies" / "companies" / "cd08aa95e7e7"

tasks = json.loads((base / "tasks.json").read_text(encoding="utf-8")).get("tasks", [])
tasks.sort(key=lambda t: t.get("updated_at") or 0)
live = tasks[-1]
print(f"job {live.get('id','?')[:8]}  state={live.get('state')}  "
      f"updated_at={live.get('updated_at')}")

subs_path = base / "subtasks.json"
subs = []
if subs_path.exists():
    d = json.loads(subs_path.read_text(encoding="utf-8"))
    subs = d.get("subtasks") or d.get("subtasks", [])
subs = [s for s in subs if s.get("parent_id") == live.get("id")]
print(f"\n{len(subs)} subtasks for this job:")
for s in subs:
    spec = s.get("spec") or {}
    print(f"  {s.get('id','?')[:8]} {s.get('state'):<11} role={s.get('assigned_to'):<12} "
          f"rev_of={str(spec.get('revision_of') or '-')[:8]} "
          f"out={str(spec.get('output_path') or '-')[-40:]}")

# The file the brief asked for
target = None
for s in subs:
    spec = s.get("spec") or {}
    op = spec.get("output_path") or ""
    if op:
        target = op
        break
if target:
    p = base / "workspace" / target
    print(f"\ndeclared deliverable: {target}")
    if p.exists():
        data = p.read_bytes()
        print(f"  exists: {len(data)} bytes  sha256={hashlib.sha256(data).hexdigest()[:16]}")
        print(f"  THE REJECTED DRAFT WAS sha256=0c9012bd (1368 bytes)")
        print("  ->", "STILL THE REJECTED BYTES" if hashlib.sha256(data).hexdigest().startswith("0c9012bd")
              else "THE FILE CHANGED (the revision wrote something new)")
    else:
        print("  does not exist yet")

# the QC verdicts on this job
verd = base / "qc_verdicts.json"
if verd.exists():
    try:
        v = json.loads(verd.read_text(encoding="utf-8"))
        items = v if isinstance(v, list) else (v.get("verdicts") or [])
        mine = [x for x in items if x.get("task_id") == live.get("id")]
        print(f"\nQC verdicts on this job: {len(mine)}")
        for x in mine:
            print(f"  {x.get('subtask_id','?')[:8]} pass={x.get('pass')} "
                  f"hash={str(x.get('content_hash') or '')[:16]} "
                  f"notes={str(x.get('notes') or '')[:90]}")
    except Exception as e:
        print("verdicts unreadable:", e)
