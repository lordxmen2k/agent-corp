"""Print the kernel's crutch counters -- how often the kernel had to
cover for the model."""
import json
import os
from pathlib import Path

AGC = os.environ.get("AGENT_CORP_DATA", "/data")
BASE = Path(AGC) / "companies" / "companies" / "cd08aa95e7e7"

state = json.loads((BASE / "messages.kernel_state.json").read_text())
counters = state.get("crutch_counters") or {}
if not counters:
    print("no crutch counters in the kernel state")
else:
    total = sum(counters.values())
    print(f"{len(counters)} counters, {total} total interventions")
    for k, v in sorted(counters.items(), key=lambda kv: -kv[1]):
        print(f"  {v:>6}  {k}")
