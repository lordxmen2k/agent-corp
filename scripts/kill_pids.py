"""Kill processes in the container by pid (SIGKILL), then report."""
import os
import signal
import sys

for raw in sys.argv[1:]:
    pid = int(raw)
    try:
        os.kill(pid, signal.SIGKILL)
        print(f"killed {pid}")
    except ProcessLookupError:
        print(f"{pid} not running")
    except OSError as e:
        print(f"{pid} failed: {e}")
