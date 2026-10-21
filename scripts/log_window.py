"""Dump a time window of the company container.log.

Usage: python log_window.py HH:MM:SS [seconds]
"""
import os
import re
import sys
from pathlib import Path

agc = os.environ.get("AGENT_CORP_DATA", "/data")
base = Path(agc) / "companies" / "companies" / "cd08aa95e7e7"
log = base / "container.log"

start = sys.argv[1]
span = int(sys.argv[2]) if len(sys.argv) > 2 else 300
window = int(os.environ.get("LOG_WINDOW", "60000000"))

size = log.stat().st_size
with log.open("rb") as fh:
    if size > window:
        fh.seek(size - window)
    data = fh.read().decode("utf-8", errors="replace")

pat = re.compile(r"^(\d{4}-\d{2}-\d{2}) (\d{2}:\d{2}:\d{2})")
out = []
for ln in data.splitlines():
    m = pat.match(ln)
    if not m:
        continue
    hh, mm, ss = (int(x) for x in m.group(2).split(":"))
    t = hh * 3600 + mm * 60 + ss
    h0, m0, s0 = (int(x) for x in start.split(":"))
    t0 = h0 * 3600 + m0 * 60 + s0
    if t0 <= t <= t0 + span:
        out.append(ln)

print(f"--- {len(out)} lines in {start} +{span}s ---")
for ln in out:
    print(ln)
