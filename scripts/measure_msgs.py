"""Measure the size of the messages the bus delivered, by role.

Usage: python measure_msgs.py [role] [task_id_prefix]
Reads the tail of messages.jsonl (the live file) and reports the
largest bodies per role.
"""
import json
import os
import sys
from collections import defaultdict
from pathlib import Path

agc = os.environ.get("AGENT_CORP_DATA", "/data")
base = Path(agc) / "companies" / "companies" / "cd08aa95e7e7"
log = base / "messages.jsonl"

role = sys.argv[1] if len(sys.argv) > 1 else ""
pref = sys.argv[2] if len(sys.argv) > 2 else ""

size = log.stat().st_size
window = int(os.environ.get("LOG_WINDOW", "12000000"))
with log.open("rb") as fh:
    if size > window:
        fh.seek(size - window)
    data = fh.read().decode("utf-8", errors="replace")

rows = []
for line in data.splitlines():
    line = line.strip()
    if not line:
        continue
    try:
        m = json.loads(line)
    except Exception:
        continue
    to_role = str(m.get("to_role", ""))
    if role and to_role.lower() != role.lower():
        continue
    tid = str(m.get("task_id", "") or "")
    if pref and not tid.startswith(pref):
        continue
    body = m.get("body")
    n = len(json.dumps(body, default=str)) if body is not None else 0
    rows.append((n, to_role, m.get("kind"), tid[:8], str(m.get("id"))[:8]))

rows.sort(reverse=True)
print(f"{len(rows)} messages matching role={role!r} task={pref!r}")
for n, tr, kind, tid, mid in rows[:15]:
    print(f"{n:>8} chars  to={tr:<10} kind={kind:<10} task={tid} msg={mid}")
