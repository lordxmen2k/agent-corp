"""Show the interesting (non-idle) log lines for one role.

The company log is mostly "waiting for event" and "inbox timeout".
This filters those out so a real turn -- what the agent did, what it
was told, what it failed on -- is what is left.

Usage: python show_role_log.py <Role> [max_lines]
"""
import os
import sys
from pathlib import Path

agc = os.environ.get("AGENT_CORP_DATA", "/data")
base = Path(agc) / "companies" / "companies" / "cd08aa95e7e7"
log = base / "container.log"

role = sys.argv[1]
max_lines = int(sys.argv[2]) if len(sys.argv) > 2 else 80
window = int(os.environ.get("LOG_WINDOW", "60000000"))

NOISE = (
    "waiting for event",
    "inbox timeout",
    "_wait[",
    "run[" + role + "]: waiting",
)

size = log.stat().st_size
with log.open("rb") as fh:
    if size > window:
        fh.seek(size - window)
    data = fh.read().decode("utf-8", errors="replace")

hits = []
for ln in data.splitlines():
    if role not in ln:
        continue
    if any(n in ln for n in NOISE):
        continue
    hits.append(ln)
print(f"--- {len(hits)} non-idle lines for {role} ---")
for ln in hits[-max_lines:]:
    print(ln)
