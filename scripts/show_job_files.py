"""List the deliverable files for a set of task ids."""
import os
import sys
from pathlib import Path

AGC = os.environ.get("AGENT_CORP_DATA", "/data")
WS = Path(AGC) / "companies" / "companies" / "cd08aa95e7e7" / "workspace" / "jobs"

ids = sys.argv[1:]
all_dirs = sorted(p for p in WS.iterdir() if p.is_dir()) if WS.exists() else []
if not ids:
    ids = [p.name for p in all_dirs]

for tid in ids:
    match = [p for p in all_dirs if p.name.startswith(tid)]
    if not match:
        print(f"{tid}: (no dir)")
        continue
    for d in match:
        files = sorted(p for p in d.iterdir() if p.is_file())
        if not files:
            print(f"{d.name[:8]}: (empty)")
            continue
        for p in files:
            text = p.read_text(encoding="utf-8", errors="replace")
            words = len(text.split())
            print(f"{d.name[:8]}: {p.name:<32} {len(text):>7} bytes {words:>5} words")
