"""Find subtasks still 'running' on a task that is already finished.

A subtask left running on a delivered or retired task is a leak: the
work is never going to be reviewed, and it keeps the role's queue busy.
"""
import json
import os
from pathlib import Path

agc = os.environ.get("AGENT_CORP_DATA", "/data")
base = Path(agc) / "companies" / "companies" / "cd08aa95e7e7"

tasks = {t["id"]: t for t in
         json.loads((base / "tasks.json").read_text(encoding="utf-8")).get("tasks", [])}
subs = json.loads((base / "subtasks.json").read_text(encoding="utf-8")).get("subtasks", [])

FINISHED = {"delivered", "declined", "retired", "failed", "awaiting_user_approval"}
OPEN_SUB = {"running", "in_qc", "pending", "assigned"}

leaks = []
for s in subs:
    parent = tasks.get(s.get("parent_id", ""))
    if parent is None:
        continue
    if parent.get("state") in FINISHED and s.get("state") in OPEN_SUB:
        leaks.append((parent["id"][:8], parent.get("state"), s.get("id", "")[:8],
                      s.get("assigned_to"), s.get("state"), s.get("created_at", 0)))

if not leaks:
    print("no leaked subtasks: every open subtask belongs to an open task")
else:
    print(f"{len(leaks)} leaked subtask(s):")
    for leak in leaks:
        print(f"  parent {leak[0]} ({leak[1]})  sub {leak[2]} {leak[3]} "
              f"state={leak[4]} created={leak[5]:.0f}")
