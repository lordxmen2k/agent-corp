"""Grep the company container.log for a needle (fast tail-based search).

Usage: python grep_company_log.py <needle> [max_lines]
Reads the last N bytes of the log so it stays fast on a 84 MB file.
"""
import os
import sys
from pathlib import Path

agc = os.environ.get("AGENT_CORP_DATA", "/data")
base = Path(agc) / "companies" / "companies" / "cd08aa95e7e7"
log = base / "container.log"

needle = sys.argv[1]
max_lines = int(sys.argv[2]) if len(sys.argv) > 2 else 200
window = int(os.environ.get("LOG_WINDOW", "40000000"))  # 40 MB

size = log.stat().st_size
with log.open("rb") as fh:
    if size > window:
        fh.seek(size - window)
    data = fh.read().decode("utf-8", errors="replace")

lines = data.splitlines()
hits = [ln for ln in lines if needle in ln]
print(f"--- {len(hits)} hits for {needle!r} (last {max_lines}) ---")
for ln in hits[-max_lines:]:
    print(ln)
