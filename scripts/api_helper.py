#!/usr/bin/env python3
"""Tiny helper to make API calls from CLI without PowerShell mangling."""
import json
import sys
import urllib.request

method, path = sys.argv[1], sys.argv[2]
body = json.loads(sys.argv[3]) if len(sys.argv) > 3 else None
url = f"http://localhost:8080{path}"
data = json.dumps(body).encode("utf-8") if body is not None else None
headers = {"Content-Type": "application/json"} if data else {}
req = urllib.request.Request(url, data=data, method=method, headers=headers)
try:
    print(urllib.request.urlopen(req).read().decode())
except urllib.error.HTTPError as e:
    print(f"HTTP {e.code}: {e.read().decode()}")
