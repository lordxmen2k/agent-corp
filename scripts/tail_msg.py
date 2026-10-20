"""Print the last N messages from the company message log, compactly."""
import datetime
import json
import os
import sys

LOG = "/data/companies/companies/cd08aa95e7e7/messages.jsonl"
N = int(sys.argv[1]) if len(sys.argv) > 1 else 30
ONLY = sys.argv[2] if len(sys.argv) > 2 else ""

rows = []
with open(LOG, "rb") as f:
    f.seek(0, os.SEEK_END)
    size = f.tell()
    f.seek(max(0, size - 3_000_000))
    for ln in f.read().decode("utf-8", "replace").splitlines():
        ln = ln.strip()
        if not ln:
            continue
        try:
            m = json.loads(ln)
        except Exception:
            continue
        if ONLY and ONLY not in str(m.get("from_role")):
            continue
        rows.append(m)

for m in rows[-N:]:
    b = m.get("body") or {}
    try:
        ts = datetime.datetime.fromtimestamp(m.get("timestamp")).strftime("%H:%M:%S")
    except Exception:
        ts = str(m.get("timestamp"))
    kind = str(m.get("kind", "")).replace("MessageKind.", "")
    if kind == "TOOL_CALL":
        extra = "%s %s" % (b.get("tool"), json.dumps(b.get("args"))[:150])
    else:
        extra = str(b.get("text") or b.get("event") or b.get("verdict") or "")[:110]
    print("%s %-9s -> %-9s %-10s %-8s %s" % (
        ts, m.get("from_role"), m.get("to_role"), kind,
        str(m.get("task_id"))[:8], extra))
