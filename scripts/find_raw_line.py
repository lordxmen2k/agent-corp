"""Print the raw bus lines that contain a timestamp, for exact inspection."""
from __future__ import annotations

import sys

MESSAGES = "/data/companies/companies/cd08aa95e7e7/messages.jsonl"


def main() -> int:
    needle = sys.argv[1]
    limit = int(sys.argv[2]) if len(sys.argv) > 2 else 2
    found = 0
    with open(MESSAGES, "r", encoding="utf-8", errors="replace") as fh:
        for line in fh:
            if needle not in line:
                continue
            print(line[:6000])
            print("\n" + "=" * 100 + "\n")
            found += 1
            if found >= limit:
                break
    return 0


if __name__ == "__main__":
    sys.exit(main())
