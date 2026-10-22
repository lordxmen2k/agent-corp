"""Find a task with a refused kernel auto-deliver and show where it lives.

The watchdog reads tasks.json from a path resolved by
_resolve_company_paths. The TaskStore writes to whatever path IT was
given. If those two paths differ, the watchdog is reading a file
nobody writes -- a stale snapshot -- and the store's state is the
truth.
"""
import json
import os
from pathlib import Path

agc = os.environ.get("AGENT_CORP_DATA", "/data")
cid = "cd08aa95e7e7"

print("candidate files:")
for p in (
    Path(agc) / cid / "tasks.json",
    Path(agc) / "companies" / cid / "tasks.json",
    Path(agc) / "companies" / "companies" / cid / "tasks.json",
):
    if p.exists():
        d = json.loads(p.read_text(encoding="utf-8")).get("tasks", [])
        states = {}
        for t in d:
            states[t.get("state")] = states.get(t.get("state"), 0) + 1
        print(f"  {p}  ({len(d)} tasks) {states}")
    else:
        print(f"  {p}  MISSING")

# Which task was refused the most?
main = Path(agc) / "companies" / "companies" / cid / "tasks.json"
if main.exists():
    tasks = json.loads(main.read_text(encoding="utf-8")).get("tasks", [])
    worst = []
    for t in tasks:
        n = sum(1 for h in (t.get("history") or [])
                if h.get("by") == "kernel" and "REJECTED" in str(h.get("note")))
        if n:
            worst.append((n, t.get("state"), t["id"][:8], t.get("updated_at")))
    worst.sort(reverse=True)
    print(f"\ntasks with refused kernel auto-delivers: {len(worst)}")
    for n, state, tid, upd in worst[:6]:
        print(f"  {n:>4} refusals  state={state:<12} {tid}  updated={upd}")
    if worst:
        n, state, tid, upd = worst[0]
        full = [t for t in tasks if t["id"].startswith(tid)][0]
        hist = [h for h in (full.get("history") or [])
                if h.get("by") == "kernel"][:3]
        print(f"\nfirst refusals for {tid}:")
        for h in hist:
            print("   ", json.dumps(h)[:200])
