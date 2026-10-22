"""Find bus messages by role pair and dump their bodies."""
from __future__ import annotations

import json
import sys

MESSAGES = "/data/companies/companies/cd08aa95e7e7/messages.jsonl"


def main() -> int:
    task_id = sys.argv[1]
    from_role = sys.argv[2]
    to_role = sys.argv[3]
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
            if msg.get("from_role") != from_role or msg.get("to_role") != to_role:
                continue
            print(f"--- {msg.get('timestamp')} {from_role} -> {to_role} "
                  f"[{msg.get('kind')}]")
            body = msg.get("body")
            text = body if isinstance(body, str) else json.dumps(body, indent=1)
            print(text[:1500])
            print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
