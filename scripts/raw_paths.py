"""Print the raw deliverable_path recorded for each subtask of a task."""
import json
import os
import sys
from pathlib import Path

AGC = os.environ.get("AGENT_CORP_DATA", "/data")
BASE = Path(AGC) / "companies" / "companies" / "cd08aa95e7e7"
subs = json.loads((BASE / "subtasks.json").read_text()).get("subtasks", [])
pref = sys.argv[1] if len(sys.argv) > 1 else ""
for s in subs:
    if pref and not str(s.get("parent_id", "")).startswith(pref):
        continue
    dp = s.get("deliverable_path")
    full = BASE / "workspace" / dp if dp else None
    print(f"{s.get('parent_id','')[:8]} {s.get('id','')[:8]} state={s.get('state'):<11} "
          f"path={dp!r}")
    if full is not None:
        print(f"    resolved={full} exists={full.exists()}")
