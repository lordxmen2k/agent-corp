"""Monitor the task phase of the six verification jobs.

Prints each job's current phase and every phase transition it makes, so
the state machine is visible. Exits when every job is terminal or the
time budget runs out.
"""
import json
import os
import sys
import time
from pathlib import Path

AGC = os.environ.get("AGENT_CORP_DATA", "/data")
BASE = Path(AGC) / "companies" / "companies" / "cd08aa95e7e7"
TASKS = BASE / "tasks.json"
TERMINAL = {"delivered", "declined", "retired", "failed"}
BUDGET_S = int(os.environ.get("MONITOR_BUDGET", "5400"))
INTERVAL = int(os.environ.get("MONITOR_INTERVAL", "45"))

JOB_IDS = sys.argv[1:] or []
if not JOB_IDS:
    rec = Path("/tmp/submitted_jobs.json")
    if rec.exists():
        rows = json.loads(rec.read_text(encoding="utf-8"))
        JOB_IDS = [str(r["legacy_job_id"]) for r in rows if r.get("legacy_job_id")]
JOB_IDS = [j[:8] for j in JOB_IDS]


def load() -> dict:
    try:
        data = json.loads(TASKS.read_text(encoding="utf-8"))
    except Exception:
        return {}
    out = {}
    for t in data.get("tasks", []):
        tid = t.get("id", "")
        if not any(tid.startswith(j) for j in JOB_IDS):
            continue
        out[tid[:8]] = t
    return out


def main() -> int:
    seen: dict[str, list[str]] = {}
    start = time.time()
    last_line = ""
    while True:
        tasks = load()
        if tasks:
            parts = []
            for j in JOB_IDS:
                t = tasks.get(j)
                parts.append(f"{j}:{t.get('state','?') if t else '?'}")
            done = sum(1 for j in JOB_IDS
                       if tasks.get(j) and tasks[j].get("state") in TERMINAL)
            line = f"[{time.strftime('%H:%M:%S')}] {done}/{len(JOB_IDS)} terminal | " + " | ".join(parts)
            if line != last_line:
                print(line, flush=True)
                last_line = line
            # Report new phase transitions
            for j in JOB_IDS:
                t = tasks.get(j)
                if not t:
                    continue
                hist = t.get("history", []) or []
                # v2.2.12: a refused backward move is recorded in the
                # history with a REJECTED note. It is NOT a transition
                # and must not be reported as one.
                phases = [f"{h.get('from')}->{h.get('to')}" for h in hist
                          if h.get("to")
                          and not str(h.get("note", "")).startswith("REJECTED")]
                if phases != seen.get(j):
                    new = phases[len(seen.get(j, [])):]
                    if new:
                        print(f"    {j} phase: {' ; '.join(new)}", flush=True)
                    seen[j] = phases
            if done == len(JOB_IDS) and tasks:
                print("ALL JOBS TERMINAL", flush=True)
                return 0
        if time.time() - start > BUDGET_S:
            print("MONITOR TIMEOUT", flush=True)
            return 1
        time.sleep(INTERVAL)


if __name__ == "__main__":
    raise SystemExit(main())
