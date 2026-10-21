"""Find the company subprocess's listening port and query its /api/agents."""
import json
import os
import re
import socket
import urllib.request
from pathlib import Path

agc = os.environ.get("AGENT_CORP_DATA", "/data")
base = Path(agc) / "companies" / "companies" / "cd08aa95e7e7"
pid = (base / "container.pid").read_text().strip()
print("company pid:", pid)

# The listening port is in the subprocess's own cmdline or env.
try:
    cmd = Path(f"/proc/{pid}/cmdline").read_bytes().decode("utf-8", "replace")
    print("cmdline:", cmd.replace("\x00", " ").strip())
except Exception as e:
    print("cmdline err:", e)

# Scan /proc/net/tcp for LISTEN sockets and probe them.
ports = []
try:
    for ln in Path("/proc/net/tcp").read_text().splitlines()[1:]:
        f = ln.split()
        if f[3] != "0A":  # LISTEN
            continue
        ports.append(int(f[1].split(":")[1], 16))
except Exception as e:
    print("tcp scan err:", e)

for p in sorted(set(ports)):
    for path in ("/api/agents", "/api/health"):
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{p}{path}", timeout=3) as r:
                body = r.read().decode("utf-8", "replace")
            print(f"\n=== port {p} {path} ===")
            try:
                print(json.dumps(json.loads(body), indent=1)[:5000])
            except Exception:
                print(body[:1500])
            break
        except Exception:
            continue
