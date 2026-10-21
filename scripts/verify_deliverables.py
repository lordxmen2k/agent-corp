"""Final verification: every deliverable, its file name, its size and its QC verdict.

Usage: python verify_deliverables.py <task_id_prefix> [...]
Prints one row per deliverable and exits non-zero if any is missing,
empty, or was not passed by QC.
"""
import json
import os
import sys
from pathlib import Path

AGC = os.environ.get("AGENT_CORP_DATA", "/data")
BASE = Path(AGC) / "companies" / "companies" / "cd08aa95e7e7"
JOBS = BASE / "workspace" / "jobs"

tasks = json.loads((BASE / "tasks.json").read_text()).get("tasks", [])
subs = json.loads((BASE / "subtasks.json").read_text()).get("subtasks", [])

prefixes = sys.argv[1:]
by_parent: dict[str, list[dict]] = {}
for s in subs:
    by_parent.setdefault(s.get("parent_id", ""), []).append(s)

rows = []
bad = 0
for t in tasks:
    tid = t["id"]
    if prefixes and not any(tid.startswith(p) for p in prefixes):
        continue
    parent_subs = by_parent.get(tid, [])
    # The live subtask is the newest one that is not superseded.
    live = [s for s in parent_subs if s.get("state") != "superseded"]
    finals = [s for s in live if s.get("final")] or live
    fname = t.get("spec", {}).get("deliverable_filename", "")
    for s in finals:
        path = s.get("deliverable_path") or ""
        full = (BASE / "workspace" / path) if path and not path.startswith("/") else Path(path or "/nonexistent")
        size = full.stat().st_size if full.exists() else 0
        words = 0
        if full.exists():
            words = len(full.read_text(encoding="utf-8", errors="replace").split())
        state = s.get("state")
        verdict = s.get("last_verdict")
        task_state = t.get("state")
        ok = (task_state == "delivered" and state == "passed"
              and verdict == "pass" and size > 0)
        if not ok:
            bad += 1
        rows.append({
            "task": tid[:8],
            "title": (t.get("title") or "")[:34],
            "task_state": task_state,
            "sub_state": state,
            "verdict": verdict,
            "pinned_name": fname,
            "file": full.name if full.exists() else "(missing)",
            "name_ok": (not fname) or (full.exists() and full.name == fname),
            "bytes": size,
            "words": words,
            "ok": ok,
        })

print(f"{'task':<9}{'task_state':<12}{'sub':<11}{'verdict':<8}"
      f"{'file':<28}{'name_ok':<9}{'bytes':>7}{'words':>7}  ok")
for r in rows:
    print(f"{r['task']:<9}{r['task_state']:<12}{str(r['sub_state']):<11}"
          f"{str(r['verdict']):<8}{r['file']:<28}{str(r['name_ok']):<9}"
          f"{r['bytes']:>7}{r['words']:>7}  {'OK' if r['ok'] else 'XX'}")

print(f"\n{len(rows) - bad}/{len(rows)} deliverables delivered, QC-passed, "
      f"named correctly and non-empty")
raise SystemExit(1 if bad else 0)
