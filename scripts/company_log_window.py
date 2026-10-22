"""Print company container log lines inside a time window.

The log is 166 MB, so it is scanned backwards in blocks until the window
is fully covered.
"""
from __future__ import annotations

import sys

LOG = "/data/companies/companies/cd08aa95e7e7/container.log"


def main() -> int:
    start = sys.argv[1]
    end = sys.argv[2] if len(sys.argv) > 2 else "9999"
    block = 1 << 22
    buf = b""
    with open(LOG, "rb") as fh:
        fh.seek(0, 2)
        pos = fh.tell()
        while pos > 0:
            step = min(block, pos)
            pos -= step
            fh.seek(pos)
            buf = fh.read(step) + buf
            text = buf.decode("utf-8", errors="replace")
            if start in text and pos == 0:
                break
            # Stop once we have scrolled past the start of the window.
            if pos > 0 and text.count("\n") > 0:
                first_ts = text[:200].split(" ", 1)[0]
                if len(text.split("\n", 1)[0]) >= 19 and first_ts < start:
                    break
    out = []
    for ln in text.splitlines():
        ts = ln[:19]
        if start <= ts <= end:
            out.append(ln)
    for ln in out:
        print(ln)
    print(f"--- {len(out)} lines between {start} and {end} ---")
    return 0


if __name__ == "__main__":
    sys.exit(main())
