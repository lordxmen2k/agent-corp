"""Dump one role's tool calls for a task, to see whether a turn loops."""
import json
import os
import sys
from collections import Counter

LOG = "/data/companies/companies/cd08aa95e7e7/messages.jsonl"
TASK = sys.argv[1]
ROLE = sys.argv[2] if len(sys.argv) > 2 else "CFO"
MAX = int(sys.argv[3]) if len(sys.argv) > 3 else 60

with open(LOG, "rb") as f:
    f.seek(0, os.SEEK_END)
    size = f.tell()
    f.seek(max(0, size - 60_000_000))
    raw = f.read().decode("utf-8", errors="replace")

rows = []
for ln in raw.splitlines():
    ln = ln.strip()
    if not ln:
        continue
    try:
        m = json.loads(ln)
    except Exception:
        continue
    if TASK not in str(m.get("task_id") or ""):
        continue
    if m.get("from_role") != ROLE:
        continue
    body = m.get("body") or {}
    if m.get("kind") == "tool_call":
        args = body.get("args") or {}
        tgt = args.get("to") or args.get("path") or args.get("command") or ""
        rows.append((m.get("timestamp"), "TOOLCALL",
                     str(body.get("tool")), str(tgt)[:60]))
    elif m.get("kind") == "response":
        rows.append((m.get("timestamp"), "RESPONSE", "-",
                     str(body.get("text", ""))[:70]))
    elif m.get("kind") == "request":
        rows.append((m.get("timestamp"), "REQUEST", str(m.get("to_role")), "-"))
    elif m.get("kind") == "status":
        rows.append((m.get("timestamp"), "STATUS", "-",
                     json.dumps(body)[:80]))

import datetime
for ts, kind, a, b in rows[-MAX:]:
    try:
        t = datetime.datetime.fromtimestamp(ts).strftime("%H:%M:%S")
    except Exception:
        t = str(ts)
    print(f"{t} {kind:<9} {a:<12} {b}")
print()
c = Counter(r[1] for r in rows)
print("counts:", dict(c))
