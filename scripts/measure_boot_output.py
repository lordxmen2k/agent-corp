"""Measure how much the company container writes to stdout at boot.

The smoke test starts the company container with ``stdout=PIPE`` and
never drains it until the test FAILS. A verbose boot can fill the pipe
buffer, and then the subprocess blocks on write -- the app never reaches
"ready" and the health check times out. This measures the boot output
so the hypothesis is a number, not a guess.
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    data = tempfile.mkdtemp(prefix="boot-size-")
    env = os.environ.copy()
    env.update({
        "COMPANY_ID": "boot-size",
        "COMPANY_PORT": "18123",
        "AGENT_CORP_DATA": data,
    })
    proc = subprocess.Popen(
        [sys.executable, "-m", "app.main"],
        cwd=str(ROOT / "company-image"),
        env=env,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
    )
    time.sleep(12)
    proc.kill()
    out = proc.stdout.read() if proc.stdout else b""
    print(f"boot wrote {len(out)} bytes to stdout in 12s")
    print("a Windows pipe buffer is 4096 bytes; Linux 65536")
    print(f"lines: {out.count(bytes([10]))}")
    print("--- first 400 bytes ---")
    print(out[:400].decode(errors="replace"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
