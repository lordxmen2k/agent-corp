"""Diagnose one deliverable path resolution."""
import json
import os
import sys
import traceback
from pathlib import Path

AGC = os.environ.get("AGENT_CORP_DATA", "/data")
BASE = Path(AGC) / "companies" / "companies" / "cd08aa95e7e7"
print("AGC:", repr(AGC), "BASE:", BASE)

subs = json.loads((BASE / "subtasks.json").read_text()).get("subtasks", [])
prefix = sys.argv[1]
for s in subs:
    if not str(s.get("parent_id", "")).startswith(prefix):
        continue
    dp = s.get("deliverable_path")
    print("state:", s.get("state"), "dp:", repr(dp))
    full = BASE / "workspace" / dp
    print("  full:", repr(str(full)))
    print("  exists():", full.exists())
    try:
        st = os.stat(str(full))
        print("  os.stat ok:", st.st_size)
    except OSError as e:
        print("  os.stat FAILED:", type(e).__name__, e)
    parent = full.parent
    print("  parent exists:", parent.exists())
    try:
        print("  parent listing:", os.listdir(str(parent)))
    except OSError as e:
        print("  listdir FAILED:", type(e).__name__, e)
        traceback.print_exc()
