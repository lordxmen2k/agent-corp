"""How long did each job take, from the first history entry to the last?"""
import json
import os
from pathlib import Path

agc = os.environ.get("AGENT_CORP_DATA", "/data")
base = Path(agc) / "companies" / "companies" / "cd08aa95e7e7"
tasks = json.loads((base / "tasks.json").read_text(encoding="utf-8")).get("tasks", [])

rows = []
for t in tasks:
    hist = t.get("history") or []
    if not hist:
        continue
    stamps = []
    for h in hist:
        for k in ("at", "ts", "timestamp", "when", "created_at"):
            if isinstance(h.get(k), (int, float)):
                stamps.append(h[k])
                break
    if len(stamps) < 2:
        continue
    rows.append((max(stamps) - min(stamps), t.get("state"), t.get("id")[:8],
                 str(t.get("title"))[:46]))

rows.sort(reverse=True)
print(f"{'span_s':>8}  {'state':<12} {'id':<9} title")
for span, state, tid, title in rows:
    if span < 60:
        continue
    print(f"{span:>8.0f}  {state:<12} {tid:<9} {title}")
