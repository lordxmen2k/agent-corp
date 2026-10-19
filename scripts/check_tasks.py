#!/usr/bin/env python3
"""Print the state of every task in the legacy company task queue."""
import json
import sys
from pathlib import Path

path = sys.argv[1] if len(sys.argv) > 1 else "/data/companies/companies/a24f0f554f2a/tasks.json"
data = json.loads(Path(path).read_text())
for t in data["tasks"]:
    print(f"{t['id'][:8]}  {t['state']:18s}  {t['title'][:60]}")
print()
print(f"Total: {len(data['tasks'])} tasks")