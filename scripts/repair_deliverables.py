"""Repair the deliverable records corrupted by the pre-v2.2.23/26 bugs.

Two defects corrupted the task table:

1. v2.2.26 -- the kernel recorded the path the MODEL reported. The
   MiraTent worker misspelled the file name ("mirentent-..."), so the
   subtask pointed at a file that does not exist while the deliverable
   sat on disk under the right name.

2. v2.2.23 -- a late worker "delivered" call dragged a PASSED subtask
   back to in_qc, so a delivered task's subtask looked unreviewed.

This script repairs those records using the same rules the kernel now
enforces, and writes what it changed to the repair log. It only
touches tasks whose id starts with one of the given prefixes, and it
only ever moves a subtask FORWARD to the state its own recorded
verdict already says.
"""
import json
import os
import sys
import time
from pathlib import Path

AGC = os.environ.get("AGENT_CORP_DATA", "/data")
BASE = Path(AGC) / "companies" / "companies" / "cd08aa95e7e7"
WS = BASE / "workspace"

prefixes = sys.argv[1:]
if not prefixes:
    print("usage: repair_deliverables.py <task_id_prefix> [...]")
    raise SystemExit(2)

tasks = json.loads((BASE / "tasks.json").read_text())
subs = json.loads((BASE / "subtasks.json").read_text())
changed = []

for s in subs.get("subtasks", []):
    parent = str(s.get("parent_id", ""))
    if not any(parent.startswith(p) for p in prefixes):
        continue
    # 1. the deliverable path
    dp = str(s.get("deliverable_path") or "")
    spec = s.get("spec") or {}
    pinned = str(spec.get("output_path") or "")
    if dp:
        real = (WS / dp)
        if not real.exists() and pinned and (WS / pinned).exists():
            changed.append({
                "subtask": s.get("id", "")[:8],
                "task": parent[:8],
                "fix": "deliverable_path",
                "from": dp,
                "to": pinned,
            })
            s["deliverable_path"] = pinned
    # 2. the state, when the verdict says it was already ruled on
    verdict = str(s.get("last_verdict") or "")
    state = str(s.get("state") or "")
    if verdict == "pass" and state == "in_qc":
        changed.append({
            "subtask": s.get("id", "")[:8],
            "task": parent[:8],
            "fix": "state",
            "from": state,
            "to": "passed",
        })
        s["state"] = "passed"
        s.setdefault("history", []).append({
            "at": time.time(), "from": "in_qc", "to": "passed", "by": "repair",
            "note": ("the recorded verdict is 'pass'; the in_qc state came "
                     "from a late worker 'delivered' call and is repaired"),
        })

if changed:
    (BASE / "tasks.json").write_text(json.dumps(tasks, indent=2, default=str))
    (BASE / "subtasks.json").write_text(json.dumps(subs, indent=2, default=str))
    (BASE / "repair_log.json").write_text(json.dumps(changed, indent=2))

print(json.dumps(changed, indent=2))
print(f"{len(changed)} record(s) repaired")
