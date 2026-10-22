"""Show where a substring occurs inside a raw bus line."""
from __future__ import annotations

import sys

MESSAGES = "/data/companies/companies/cd08aa95e7e7/messages.jsonl"


def main() -> int:
    needle_time = sys.argv[1]
    target = sys.argv[2]
    ctx = int(sys.argv[3]) if len(sys.argv) > 3 else 400
    with open(MESSAGES, "r", encoding="utf-8", errors="replace") as fh:
        for line in fh:
            if needle_time not in line:
                continue
            idx = 0
            while True:
                pos = line.find(target, idx)
                if pos < 0:
                    break
                print(f"--- at offset {pos} of {len(line)}")
                print(line[max(0, pos - ctx):pos + ctx])
                print()
                idx = pos + 1
            return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
