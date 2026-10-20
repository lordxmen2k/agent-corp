"""Dump the message flow for the tracked verification tasks from messages.jsonl.

Reads only the tail of the log (it can be large) and prints
(from -> to, kind, task, short body) so the orchestrator chain is visible.
"""
import json
import subprocess
import sys

TASKS = ["3e262806", "83cb0215", "1cbfccba", "5b1a4c45", "c0fec26a", "ae8e68b7"]
LOG = "/data/companies/companies/cd08aa95e7e7/messages.jsonl"
TAIL = int(sys.argv[1]) if len(sys.argv) > 1 else 4000

out = subprocess.run(
    ["docker", "exec", "agent-corp-control-plane", "tail", "-n", str(TAIL), LOG],
    capture_output=True, text=True, errors="replace").stdout

rows = []
for ln in out.splitlines():
    ln = ln.strip()
    if not ln:
        continue
    try:
        m = json.loads(ln)
    except Exception:
        continue
    tid = str(m.get("task_id") or "")
    if any(t in tid for t in TASKS) or not tid:
        body = m.get("body") or {}
        txt = ""
        for k in ("text", "content", "summary", "verdict", "quote", "decision", "result"):
            v = body.get(k)
            if isinstance(v, str) and v.strip():
                txt = v
                break
        if not txt:
            txt = json.dumps(body)[:180]
        txt = " ".join(str(txt).split())[:190]
        rows.append((m.get("timestamp", 0), m.get("from_role"), m.get("to_role"),
                     (m.get("kind") or "").replace("MessageKind.", ""), tid[:8], txt))

import datetime
for ts, fr, to, kind, tid, txt in rows:
    try:
        t = datetime.datetime.fromtimestamp(ts).strftime("%H:%M:%S")
    except Exception:
        t = str(ts)
    print(f"{t} {str(fr):<12} -> {str(to):<12} {kind:<12} {tid:<8} {txt}")
