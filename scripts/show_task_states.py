"""Print the legacy company task table with states and phase history."""
import json
import os
from pathlib import Path

agc = os.environ.get("AGENT_CORP_DATA", "/data")
base = Path(agc) / "companies" / "companies" / "cd08aa95e7e7"
tp = base / "tasks.json"
sp = base / "subtasks.json"

if not tp.exists():
    print(f"no tasks.json at {tp}")
    raise SystemExit(0)

tasks = json.loads(tp.read_text()).get("tasks", [])
subs = json.loads(sp.read_text()).get("subtasks", []) if sp.exists() else []
by_parent = {}
for s in subs:
    by_parent.setdefault(s.get("parent_id", ""), []).append(s)

print(f"tasks={len(tasks)} subtasks={len(subs)}")
counts = {}
for t in tasks:
    counts[t.get("state")] = counts.get(t.get("state"), 0) + 1
print("state counts:", json.dumps(counts))
print()
for t in sorted(tasks, key=lambda x: x.get("created_at", 0)):
    tid = t["id"]
    ps = by_parent.get(tid, [])
    finals = [s for s in ps if s.get("final")]
    hist = t.get("history", []) or []
    # A REJECTED entry records an ATTEMPT the kernel refused (the CEO
    # trying to move a delivered task back to in_progress). The task's
    # state did not change, so it must not be shown as the last move.
    applied = [h for h in hist
               if not str(h.get("note") or "").startswith("REJECTED")]
    last = applied[-1] if applied else {}
    print(f"{tid[:8]} {t.get('state','?'):<12} subs={len(ps):<2} finals={len(finals):<2} "
          f"last={last.get('from','-')}->{last.get('to','-')} "
          f"{t.get('title','')[:38]}")
