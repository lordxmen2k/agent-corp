"""Dump the bus messages for one task, in order.

Reads the company's messages.jsonl and keeps the lines whose task_id
matches. Each entry is printed with its role, kind and a short body so
the turn can be read without pulling megabytes of JSON into the console.
"""
from __future__ import annotations

import json
import sys

MESSAGES = "/data/companies/companies/cd08aa95e7e7/messages.jsonl"


def _short(value, limit: int = 400) -> str:
    try:
        text = value if isinstance(value, str) else json.dumps(value)
    except (TypeError, ValueError):
        text = str(value)
    text = text.replace("\n", " ")
    return text[:limit]


def main() -> int:
    task_id = sys.argv[1]
    limit = int(sys.argv[2]) if len(sys.argv) > 2 else 60
    rows = []
    with open(MESSAGES, "r", encoding="utf-8", errors="replace") as fh:
        for line in fh:
            if task_id not in line:
                continue
            try:
                msg = json.loads(line)
            except ValueError:
                continue
            if str(msg.get("task_id") or "") != task_id:
                continue
            rows.append(msg)
    print(f"== {len(rows)} messages for task {task_id} ==")
    for msg in rows[-limit:]:
        ts = msg.get("timestamp")
        print(f"\n--- {ts} {msg.get('from_role')} -> {msg.get('to_role')} "
              f"[{msg.get('kind')}]")
        body = msg.get("body")
        print(_short(body))
    return 0


if __name__ == "__main__":
    sys.exit(main())
