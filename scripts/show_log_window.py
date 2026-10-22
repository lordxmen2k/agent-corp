"""Dump the company log between two clock times, minus the watchdog spam.

Usage: python show_log_window.py "01:00:00" "01:12:00"
The auto-deliver watchdog logs every 15 s for every task, which
drowns everything else. This drops those lines so a single turn can
be read.
"""
import os
import sys
from pathlib import Path

agc = os.environ.get("AGENT_CORP_DATA", "/data")
base = Path(agc) / "companies" / "companies" / "cd08aa95e7e7"
log = base / "container.log"

start = sys.argv[1]
end = sys.argv[2] if len(sys.argv) > 2 else "23:59:59"
window = int(os.environ.get("LOG_WINDOW", "60000000"))

SPAM = (
    "auto-deliver",
    "inbox timeout",
    "waiting for event",
)

size = log.stat().st_size
with log.open("rb") as fh:
    if size > window:
        fh.seek(size - window)
    data = fh.read().decode("utf-8", errors="replace")

out = []
for ln in data.splitlines():
    if len(ln) < 19:
        continue
    stamp = ln[11:19]
    if not (start <= stamp <= end):
        continue
    if any(s in ln for s in SPAM):
        continue
    out.append(ln)
print(f"--- {len(out)} lines between {start} and {end} ---")
for ln in out[-300:]:
    print(ln)
