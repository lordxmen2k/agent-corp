"""Fetch a URL from inside the container (no curl available)."""
import json
import sys
import urllib.request

url = sys.argv[1]
try:
    with urllib.request.urlopen(url, timeout=8) as r:
        raw = r.read().decode("utf-8", errors="replace")
except Exception as e:
    print(f"ERROR: {e}")
    raise SystemExit(1)

try:
    print(json.dumps(json.loads(raw), indent=1)[:6000])
except Exception:
    print(raw[:6000])
