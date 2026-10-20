"""Print the full spec of tasks matching a prefix, for brief inspection."""
import json
import sys
from pathlib import Path

COMPANY = "cd08aa95e7e7"
prefix = sys.argv[1] if len(sys.argv) > 1 else "c0fec26a"

root = None
for hit in Path("/data").rglob("tasks.json"):
    if COMPANY in str(hit):
        root = hit.parent
        break
if root is None:
    print("tasks.json not found")
    raise SystemExit(1)

raw = json.loads((root / "tasks.json").read_text(encoding="utf-8"))
tasks = raw.get("tasks", raw) if isinstance(raw, dict) else raw
if isinstance(tasks, dict):
    tasks = list(tasks.values())

for t in tasks:
    if not isinstance(t, dict):
        continue
    tid = str(t.get("id", ""))
    if tid.startswith(prefix):
        print(f"=== {tid} ===")
        print("title:", t.get("title"))
        print("state:", t.get("state"), t.get("status"))
        spec = t.get("spec")
        if isinstance(spec, str):
            try:
                spec = json.loads(spec)
            except Exception:
                pass
        print("spec:")
        print(json.dumps(spec, indent=2, ensure_ascii=False)[:4000])
        print("subtasks:", len(t.get("subtasks") or []))
        print()
