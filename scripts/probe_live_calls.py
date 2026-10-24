"""What is the live job's agent actually DOING? Tool calls and their results.

Runs INSIDE the control-plane container.
"""
import json
import os
from collections import Counter
from pathlib import Path

agc = os.environ.get("AGENT_CORP_DATA", "/data")
base = Path(agc) / "companies" / "companies" / "cd08aa95e7e7"
ml = base / "messages.jsonl"

tasks = json.loads((base / "tasks.json").read_text(encoding="utf-8")).get("tasks", [])
tasks.sort(key=lambda t: t.get("updated_at") or 0)
tid = tasks[-1].get("id")
print(f"job {tid[:8]}  state={tasks[-1].get('state')}")

rows = []
with ml.open("r", encoding="utf-8", errors="replace") as fh:
    for line in fh:
        try:
            m = json.loads(line)
        except Exception:
            continue
        if m.get("task_id") != tid:
            continue
        kind = str(m.get("kind") or "")
        if kind != "tool_call":
            continue
        body = m.get("body") or {}
        res = body.get("result")
        flag = ""
        if isinstance(res, dict):
            if res.get("refused"):
                flag = "REFUSED"
            elif res.get("already_written"):
                flag = "ALREADY_WRITTEN"
            elif res.get("error"):
                flag = "ERROR"
        rows.append((m.get("timestamp") or 0, str(body.get("tool")),
                     flag, json.dumps(res)[:120] if res is not None else ""))

rows.sort()
print(f"\n{len(rows)} tool calls in this job:")
for ts, tool, flag, res in rows:
    print(f"  {tool:<14} {flag:<14} {res}")

print("\ntool histogram:", dict(Counter(r[1] for r in rows)))
print("flags:", dict(Counter(r[2] for r in rows if r[2])))
