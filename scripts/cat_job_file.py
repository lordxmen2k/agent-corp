"""Print a job's deliverable from the company data volume."""
import os
import sys
from pathlib import Path

agc = os.environ.get("AGENT_CORP_DATA", "/data")
base = Path(agc) / "companies" / "companies" / "cd08aa95e7e7"

task_id = sys.argv[1]
name = sys.argv[2] if len(sys.argv) > 2 else ""
folder = base / "jobs" / task_id
if not folder.exists():
    print(f"no folder: {folder}")
    raise SystemExit(0)
for f in sorted(folder.rglob("*")):
    if f.is_file():
        print(f"--- {f.relative_to(base)} ({f.stat().st_size} bytes) ---")
        if not name or f.name == name:
            print(f.read_text(encoding="utf-8", errors="replace")[:6000])
