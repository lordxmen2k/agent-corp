"""Audit every write_file in the bus: which path, when, and what it wrote.

Usage: audit_writes.py <path-fragment> [<path-fragment> ...]

For each write it prints the timestamp, the task the write belonged to,
the path, and the first line of the content. This is how a file that
holds the wrong document gets explained: the writes are the evidence.
"""
from __future__ import annotations

import json
import sys

MESSAGES = "/data/companies/companies/cd08aa95e7e7/messages.jsonl"


def main() -> int:
    fragments = sys.argv[1:]
    if not fragments:
        print("usage: audit_writes.py <path-fragment> [...]", file=sys.stderr)
        return 2
    rows = []
    with open(MESSAGES, "r", encoding="utf-8", errors="replace") as fh:
        for line in fh:
            if "write_file" not in line:
                continue
            if not any(f in line for f in fragments):
                continue
            try:
                msg = json.loads(line)
            except ValueError:
                continue
            body = msg.get("body")
            if not isinstance(body, dict):
                continue
            if body.get("tool") != "write_file":
                continue
            args = body.get("args") or {}
            path = str(args.get("path") or "")
            content = str(args.get("content") or "")
            head = content.split("\n", 1)[0][:90]
            rows.append((msg.get("timestamp"), msg.get("task_id"),
                         path, len(content), head))
    rows.sort(key=lambda r: r[0] or 0)
    print(f"== {len(rows)} write_file calls ==")
    for ts, task_id, path, size, head in rows:
        print(f"{ts} | task={task_id}\n    path={path} ({size} chars)\n"
              f"    head: {head}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
