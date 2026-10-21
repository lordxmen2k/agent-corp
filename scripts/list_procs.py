"""List the container's processes with their command lines."""
import os
import sys

rows = []
for pid in sorted(os.listdir("/proc")):
    if not pid.isdigit():
        continue
    try:
        with open(f"/proc/{pid}/cmdline", "rb") as fh:
            cmd = fh.read().replace(b"\x00", b" ").decode("utf-8", "replace").strip()
    except OSError:
        continue
    if not cmd:
        continue
    try:
        with open(f"/proc/{pid}/stat") as fh:
            stat = fh.read().split()
        ppid = stat[3]
    except OSError:
        ppid = "?"
    rows.append((pid, ppid, cmd[:160]))

for pid, ppid, cmd in rows:
    print(f"{pid:>7} ppid={ppid:<7} {cmd}")
