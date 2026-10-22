"""Does os.kill(pid, SIGTERM) work on a Windows child process?

v2.2.44. The control plane stops a company subprocess with
``os.kill(pid, 15)``. On Linux that is SIGTERM. On Windows, ``os.kill``
only supports CTRL_C_EVENT and CTRL_BREAK_EVENT; every other signal
number is passed to TerminateProcess as an exit code. This measures
what actually happens, because the control plane's log says
"stop failed: [WinError 5] Access is denied" and the company keeps
running.
"""
from __future__ import annotations

import os
import subprocess
import sys
import time


def main() -> int:
    proc = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(120)"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    print(f"child pid = {proc.pid}")
    time.sleep(0.5)
    print("alive after start:", proc.poll() is None)
    try:
        os.kill(proc.pid, 15)
        print("os.kill(pid, 15): OK")
    except Exception as e:  # noqa: BLE001
        print(f"os.kill(pid, 15) FAILED: {type(e).__name__}: {e}")
    time.sleep(1.0)
    print("alive after kill:", proc.poll() is None, "rc =", proc.poll())
    try:
        proc.terminate()
        proc.wait(timeout=5)
        print("proc.terminate(): OK, rc =", proc.returncode)
    except Exception as e:  # noqa: BLE001
        print(f"proc.terminate() FAILED: {type(e).__name__}: {e}")
    print("---")
    print("os.kill on Windows: signal 15 is not SIGTERM; it is")
    print("TerminateProcess(handle, 15) with PROCESS_ALL_ACCESS.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
