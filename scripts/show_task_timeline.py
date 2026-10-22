"""Show the tasks created most recently, with their start and end times.

Used to measure how long a live eval brief actually takes, so a
deploy can be timed around the gap between briefs instead of landing
on top of one.
"""
import json
import time
from pathlib import Path

base = Path("/data/companies/companies/cd08aa95e7e7")
tasks = json.loads((base / "tasks.json").read_text(encoding="utf-8")).get("tasks", [])

now = time.time()
rows = []
for t in tasks:
    created = float(t.get("created_at") or 0)
    updated = float(t.get("updated_at") or 0)
    if created > 1e10:
        created /= 1000.0
    if updated > 1e10:
        updated /= 1000.0
    rows.append((created, updated, t.get("id", "")[:8], t.get("state"),
                 str(t.get("title", ""))[:44]))

rows.sort()
print("created            updated            id       state         title")
for created, updated, tid, state, title in rows[-14:]:
    age = (now - created) / 60.0
    span = (updated - created) / 60.0
    print(f"{age:8.1f}m ago  {span:8.1f}m span  {tid}  {state:<12} {title}")
