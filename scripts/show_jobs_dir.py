"""List every file in a company job folder, with the first line and size."""
from __future__ import annotations

import os
import sys

ROOT = "/data/companies/companies/cd08aa95e7e7/workspace/jobs"


def main() -> int:
    target = sys.argv[1]
    path = os.path.join(ROOT, target)
    if not os.path.isdir(path):
        print(f"no such job folder: {path}")
        return 1
    for name in sorted(os.listdir(path)):
        full = os.path.join(path, name)
        if not os.path.isfile(full):
            continue
        size = os.path.getsize(full)
        with open(full, "r", encoding="utf-8", errors="replace") as fh:
            first = fh.readline().strip()
        print(f"  {name}  {size} bytes")
        print(f"      first line: {first[:110]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
