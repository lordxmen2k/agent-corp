"""Show recent agent activity for one task from the company container log."""
import re
import subprocess
import sys

TASK = sys.argv[1] if len(sys.argv) > 1 else "1cbfccba"
N = int(sys.argv[2]) if len(sys.argv) > 2 else 60

LOG = "/data/companies/companies/cd08aa95e7e7/container.log"

out = subprocess.run(
    ["docker", "exec", "agent-corp-control-plane", "tail", "-c", "3000000", LOG],
    capture_output=True, text=True, errors="replace").stdout

lines = out.splitlines()
hits = [ln for ln in lines if TASK in ln or TASK[:8] in ln]
if not hits:
    print(f"no log lines mention {TASK}")
else:
    print(f"--- last {N} lines mentioning {TASK} ---")
    for ln in hits[-N:]:
        print(ln)

print()
print("--- last 40 log lines overall (any task) ---")
for ln in lines[-40:]:
    print(ln)
