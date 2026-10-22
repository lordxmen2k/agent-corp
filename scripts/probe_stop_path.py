"""Step through the control plane's stop path, one call at a time.

v2.2.44. Calling ``docker_ops.stop_company_container`` on a live company
crashes the CALLER on Windows -- no exception, no traceback, the
process just dies. This does the same steps by hand, printing after
each one, so the exact call is identified.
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
    data = Path(tempfile.mkdtemp(prefix="stop-probe-"))
    volume = data / "companies" / "probe123"
    volume.mkdir(parents=True, exist_ok=True)
    company_app = ROOT / "company-image" / "app" / "main.py"
    log_fp = open(volume / "container.log", "ab")
    env = os.environ.copy()
    env.update({
        "COMPANY_ID": "probe123",
        "COMPANY_PORT": "18235",
        "COMPANY_NETWORK_ALIAS": "company-probe123",
        "AGENT_CORP_DATA": str(volume.parent.parent),
        "PYTHONPATH": str(company_app.parent.parent) + os.pathsep
        + env.get("PYTHONPATH", ""),
    })
    proc = subprocess.Popen(
        [sys.executable, "-m", "app.main"],
        cwd=str(volume), env=env,
        stdout=log_fp, stderr=subprocess.STDOUT,
    )
    print(f"my pid   = {os.getpid()}")
    print(f"child pid= {proc.pid}")
    time.sleep(6)
    print(f"child alive = {proc.poll() is None}")

    print("--- os.kill(child, 15) ---", flush=True)
    try:
        os.kill(proc.pid, 15)
        print("  ok")
    except Exception as e:  # noqa: BLE001
        print(f"  RAISED {type(e).__name__}: {e}")
    time.sleep(1)
    print(f"  child alive now = {proc.poll() is None} rc={proc.poll()}")

    print("--- os.kill(child, 0)  (an existence probe on POSIX) ---",
          flush=True)
    try:
        os.kill(proc.pid, 0)
        print("  ok")
    except Exception as e:  # noqa: BLE001
        print(f"  RAISED {type(e).__name__}: {e}")
    time.sleep(1)
    print(f"  child alive now = {proc.poll() is None} rc={proc.poll()}")
    print("--- done ---", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
