"""Count advisor replies per task to detect duplicate fan-out verdicts.

v2.2.5 fixed the "Sales answers YELLOW, then GREEN, then YELLOW" storm.
This checks the live message log: a healthy task has at most one Sales
verdict and one CFO quote per fan-out round.
"""
import json
import os
import subprocess
import sys
from collections import Counter, defaultdict

LOG = "/data/companies/companies/cd08aa95e7e7/messages.jsonl"
TAIL = int(sys.argv[1]) if len(sys.argv) > 1 else 6000

if os.path.exists(LOG):
    # Running inside the container: read the file directly.
    with open(LOG, "rb") as f:
        f.seek(0, os.SEEK_END)
        size = f.tell()
        f.seek(max(0, size - 40_000_000))
        out = f.read().decode("utf-8", errors="replace")
    out = "\n".join(out.splitlines()[-TAIL:])
else:
    out = subprocess.run(
        ["docker", "exec", "agent-corp-control-plane", "tail", "-n", str(TAIL), LOG],
        capture_output=True, text=True, errors="replace").stdout

verdicts = defaultdict(list)
quotes = defaultdict(list)
requests = defaultdict(Counter)
barrier_events = Counter()

for ln in out.splitlines():
    ln = ln.strip()
    if not ln:
        continue
    try:
        m = json.loads(ln)
    except Exception:
        continue
    tid = str(m.get("task_id") or "")
    if not tid:
        continue
    frm, to = m.get("from_role"), m.get("to_role")
    kind = str(m.get("kind") or "")
    body = m.get("body") or {}
    if frm == "Sales" and to == "CEO" and kind == "response":
        verdicts[tid].append(str(body.get("text", ""))[:40])
    if frm == "CFO" and to == "CEO" and kind == "response":
        quotes[tid].append(str(body.get("text", ""))[:40])
    if frm == "CEO" and to in ("Sales", "CFO") and kind == "request":
        requests[tid][to] += 1
    if kind == "status" and isinstance(body, dict) and body.get("event"):
        barrier_events[(tid[:8], body.get("event"))] += 1

print(f"{'task':<10} {'CEO->Sales':<11} {'CEO->CFO':<10} {'Sales verdicts':<15} {'CFO quotes':<11}")
print("-" * 62)
for tid in sorted(set(list(verdicts) + list(quotes) + list(requests))):
    v = len(verdicts.get(tid, []))
    q = len(quotes.get(tid, []))
    rs = requests.get(tid, Counter())
    flag = ""
    if v > 1 or q > 1:
        flag = "  <== DUPLICATE VERDICT"
    if rs.get("Sales", 0) > 1 or rs.get("CFO", 0) > 1:
        flag += "  <== REPEAT REQUEST"
    print(f"{tid[:8]:<10} {rs.get('Sales', 0):<11} {rs.get('CFO', 0):<10} "
          f"{v:<15} {q:<11}{flag}")

print()
print("--- barrier events ---")
for (tid, ev), n in sorted(barrier_events.items()):
    print(f"  {tid} {ev} x{n}")
