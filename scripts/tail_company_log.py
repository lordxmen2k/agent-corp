"""Tail the company container log.

The log is 166 MB, so it is read backwards in blocks. Prints the last N
lines, optionally filtered by a substring.
"""
from __future__ import annotations

import sys

LOG = "/data/companies/companies/cd08aa95e7e7/container.log"


def main() -> int:
    count = int(sys.argv[1]) if len(sys.argv) > 1 else 60
    needle = sys.argv[2] if len(sys.argv) > 2 else ""
    block = 1 << 20
    buf = b""
    with open(LOG, "rb") as fh:
        fh.seek(0, 2)
        pos = fh.tell()
        while pos > 0 and buf.count(b"\n") < count + 200:
            step = min(block, pos)
            pos -= step
            fh.seek(pos)
            buf = fh.read(step) + buf
    lines = buf.decode("utf-8", errors="replace").splitlines()
    tail = lines[-count:]
    if needle:
        tail = [ln for ln in tail if needle in ln]
    for ln in tail:
        print(ln)
    return 0


if __name__ == "__main__":
    sys.exit(main())
