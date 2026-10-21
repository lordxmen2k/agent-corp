"""Dump recent bus messages involving a role (or any role)."""
import json
import os
import sys
from pathlib import Path

AGC = os.environ.get("AGENT_CORP_DATA", "/data")
LOG = Path(AGC) / "companies" / "companies" / "cd08aa95e7e7" / "messages.jsonl"

since = float(sys.argv[1]) if len(sys.argv) > 1 else 0.0
role_arg = sys.argv[2] if len(sys.argv) > 2 else "all"
roles = set(role_arg.split(",")) if role_arg not in ("", "all") else set()
limit = int(sys.argv[3]) if len(sys.argv) > 3 else 20

rows = []
with open(LOG, "rb") as fh:
    fh.seek(max(0, os.path.getsize(LOG) - 12_000_000))
    for ln in fh.read().decode("utf-8", "replace").splitlines():
        ln = ln.strip()
        if not ln:
            continue
        try:
            m = json.loads(ln)
        except Exception:
            continue
        ts = float(m.get("timestamp") or 0)
        if ts < since:
            continue
        frm = m.get("from_role")
        to = m.get("to_role")
        if roles and frm not in roles and to not in roles:
            continue
        body = json.dumps(m.get("body"), ensure_ascii=False)[:240]
        rows.append(f"{ts:.0f} {frm}->{to} [{m.get('kind')}] {body}")

print(f"{len(rows)} messages")
for r in rows[-limit:]:
    print(r)
