"""Copy the six verified deliverables out of the company volume.

Usage: python export_deliverables.py <host_dest_dir>
"""
import json
import os
import shutil
import sys
from pathlib import Path

AGC = os.environ.get("AGENT_CORP_DATA", "/data")
BASE = Path(AGC) / "companies" / "companies" / "cd08aa95e7e7"
JOBS = BASE / "workspace" / "jobs"

WANT = {
    "9ce5c6fe": "flowsync-landing-page.md",
    "5f4c18fc": "bolt-brand-voice.md",
    "8b661d49": "miratent-translation.md",
    "87ac5397": "reconcile-wallet-docs.md",
    "cb1b3337": "pawpal-emails.md",
    "e0674fb2": "tico-logo.md",
}

dest = Path(sys.argv[1])
dest.mkdir(parents=True, exist_ok=True)
tasks = json.loads((BASE / "tasks.json").read_text()).get("tasks", [])
by_prefix = {t["id"][:8]: t for t in tasks}

for pref, name in WANT.items():
    t = by_prefix.get(pref)
    if t is None:
        print(f"{pref}: task not found")
        continue
    src = JOBS / t["id"] / name
    if not src.exists():
        print(f"{pref}: {name} not on disk")
        continue
    shutil.copy2(src, dest / name)
    print(f"{pref}: {name} -> {dest / name} ({src.stat().st_size} bytes)")
