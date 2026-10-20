"""Show the company meter: model, call count, tokens, last call time."""
import json
import os
from pathlib import Path

root = None
for hit in Path("/data").rglob("meter.json"):
    if "cd08aa95e7e7" in str(hit):
        root = hit
        break
if root is None:
    print("meter.json not found")
    raise SystemExit(1)

m = json.loads(root.read_text(encoding="utf-8"))
print("path:", root)
for k in ("total_calls", "total_input_tokens", "total_output_tokens", "last_call_ts", "model"):
    if k in m:
        print(f"  {k}: {m[k]}")
for k, v in m.items():
    if k not in ("total_calls", "total_input_tokens", "total_output_tokens", "last_call_ts", "model", "calls"):
        if not isinstance(v, (dict, list)):
            print(f"  {k}: {v}")
if "calls" in m and isinstance(m["calls"], list):
    print(f"  calls logged: {len(m['calls'])}")
    for c in m["calls"][-8:]:
        print("   ", json.dumps(c)[:220])
if "by_model" in m:
    print("  by_model:", json.dumps(m["by_model"])[:600])
