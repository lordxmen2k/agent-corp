"""Print the head of a deliverable file (QC review)."""
import os
import sys
from pathlib import Path

AGC = os.environ.get("AGENT_CORP_DATA", "/data")
WS = Path(AGC) / "companies" / "companies" / "cd08aa95e7e7" / "workspace" / "jobs"

tid = sys.argv[1]
name = sys.argv[2] if len(sys.argv) > 2 else ""
max_lines = int(sys.argv[3]) if len(sys.argv) > 3 else 45

for d in sorted(p for p in WS.iterdir() if p.is_dir()):
    if not d.name.startswith(tid):
        continue
    for f in sorted(p for p in d.iterdir() if p.is_file()):
        if name and f.name != name:
            continue
        text = f.read_text(encoding="utf-8", errors="replace")
        print(f"===== {d.name[:8]}/{f.name}  {len(text)} bytes  "
              f"{len(text.split())} words =====")
        print("\n".join(text.splitlines()[:max_lines]))
        print()
