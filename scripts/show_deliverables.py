"""Show the deliverable files for the tracked jobs: path, size, word count, head."""
import json
import os
import sys
from pathlib import Path

COMPANY = "cd08aa95e7e7"
root = None
for hit in Path("/data").rglob("tasks.json"):
    if COMPANY in str(hit):
        root = hit.parent
        break
if root is None:
    print("tasks.json not found")
    raise SystemExit(1)

rec = Path("/tmp/submitted_jobs.json")
tracked = {}
if rec.exists():
    for r in json.loads(rec.read_text(encoding="utf-8")):
        if r.get("legacy_job_id"):
            tracked[str(r["legacy_job_id"])[:8]] = (r.get("key"), r.get("deliverable_filename"))

ws = root / "workspace" / "jobs"
print(f"workspace: {ws}")
if not ws.exists():
    raise SystemExit(1)

for d in sorted(ws.iterdir()):
    if not d.is_dir():
        continue
    key = d.name[:8]
    if key not in tracked:
        continue
    name, want = tracked[key]
    files = sorted(p for p in d.iterdir() if p.is_file())
    print(f"\n=== {key}  ({name})  expected: {want} ===")
    for p in files:
        txt = p.read_text(encoding="utf-8", errors="replace")
        print(f"  {p.name}  {p.stat().st_size} bytes  {len(txt.split())} words")
        head = " / ".join(l.strip() for l in txt.splitlines() if l.strip())[:300]
        print(f"     {head}")
    if not files:
        print("  (no files yet)")
