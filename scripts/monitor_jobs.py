"""Monitor the 6 verification jobs to completion.

Polls the company task store and prints a compact state table. Used to
verify the full orchestrator chain (OWNER -> CEO -> Sales/CFO -> COO ->
worker -> QC -> Sales -> CEO -> deliver) actually runs end to end.
"""
import json
import os
import sys
import time
from pathlib import Path

COMPANY = "cd08aa95e7e7"


def load_tracked() -> dict[str, str]:
    """Return {short_job_id: label} for the tracked verification jobs.

    Prefers submitted_jobs.json (written by submit_six_final.py) and
    falls back to a hardcoded list when that file is absent.
    """
    p = Path("submitted_jobs.json")
    if p.exists():
        try:
            rows = json.loads(p.read_text(encoding="utf-8"))
            out = {}
            for r in rows:
                if r.get("legacy_job_id"):
                    out[str(r["legacy_job_id"])[:8]] = r.get("key", "?")
            if out:
                return out
        except Exception:
            pass
    return {
        "3e262806": "FlowSync landing",
        "83cb0215": "Tico logo",
        "1cbfccba": "Bolt brand voice",
        "5b1a4c45": "MiraTent translation",
        "c0fec26a": "reconcile_wallet docs",
        "ae8e68b7": "PawPal emails",
    }


JOBS = load_tracked()

TERMINAL = {"delivered", "failed", "abandoned", "cancelled", "done", "rejected"}


def find_dir() -> Path:
    for base in (Path("/data"),):
        if not base.exists():
            continue
        for hit in base.rglob("tasks.json"):
            if COMPANY in str(hit):
                return hit.parent
    return Path("/data/companies/companies") / COMPANY


def load_tasks(root: Path):
    p = root / "tasks.json"
    if not p.exists():
        return []
    raw = json.loads(p.read_text(encoding="utf-8"))
    if isinstance(raw, dict):
        tasks = raw.get("tasks", raw)
        if isinstance(tasks, dict):
            tasks = list(tasks.values())
    else:
        tasks = raw
    return [t for t in tasks if isinstance(t, dict)]


def state_of(t) -> str:
    v = t.get("state")
    if isinstance(v, dict):
        v = v.get("value", v)
    return str(v or t.get("status") or "?")


def main() -> int:
    root = find_dir()
    if not (root / "tasks.json").exists():
        print("tasks.json not found under", root)
        return 1

    deadline = time.time() + (int(sys.argv[1]) if len(sys.argv) > 1 else 3600)
    interval = int(sys.argv[2]) if len(sys.argv) > 2 else 30
    last = {}
    while time.time() < deadline:
        tasks = load_tasks(root)
        by_id = {}
        for t in tasks:
            tid = str(t.get("id", ""))
            for k in JOBS:
                if tid.startswith(k):
                    by_id[k] = t

        done = 0
        parts = []
        for k, label in JOBS.items():
            t = by_id.get(k)
            if not t:
                parts.append(f"{k}:MISSING")
                continue
            st = state_of(t)
            subs = t.get("subtasks") or []
            sub_states = {}
            for s in subs:
                sv = s.get("state") or s.get("status") or "?"
                if isinstance(sv, dict):
                    sv = sv.get("value", sv)
                sub_states[str(sv)] = sub_states.get(str(sv), 0) + 1
            tag = f"{k}:{st}"
            if sub_states:
                tag += "[" + ",".join(f"{a}={b}" for a, b in sorted(sub_states.items())) + "]"
            parts.append(tag)
            if st.lower() in TERMINAL:
                done += 1
            if last.get(k) != tag:
                last[k] = tag

        print(f"[{time.strftime('%H:%M:%S')}] {done}/{len(JOBS)} terminal | " + " | ".join(parts), flush=True)

        if done == len(JOBS):
            print("ALL JOBS REACHED A TERMINAL STATE", flush=True)
            return 0
        time.sleep(interval)
    print("TIMED OUT waiting for jobs", flush=True)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
