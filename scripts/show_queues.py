#!/usr/bin/env python3
"""Dump the agent message-queue state for the legacy company."""
import json
import sys
from pathlib import Path

path = sys.argv[1] if len(sys.argv) > 1 else "/data/companies/companies/a24f0f554f2a/messages.kernel_state.json"
data = json.loads(Path(path).read_text())
for role, q in data.items():
    n = len(q) if isinstance(q, list) else 0
    print(f"{role:20s}  qsize={n}")
print()
# Show last 3 messages.jsonl entries
ml = Path("/data/companies/companies/a24f0f554f2a/messages.jsonl")
if ml.exists():
    entries = [json.loads(line) for line in ml.read_text().splitlines() if line.strip()]
    print(f"messages.jsonl total: {len(entries)}")
    for e in entries[-3:]:
        print(f"  {e.get('timestamp', 0):.0f}  {e.get('from_role')} -> {e.get('to_role')}  kind={e.get('kind')}  action={e.get('body',{}).get('action','')}")