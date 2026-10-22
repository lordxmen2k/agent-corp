"""Wait for the live eval to finish, then report.

The eval runner is the only thing left: it dispatches the remaining
briefs one at a time and writes its report at the very end. This
waits for that process to exit and then runs the reconciled scorer, so
the report reflects the briefs the runner abandoned but that later
shipped.
"""
import json
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
REPORT = REPO / "evals" / "live-report-all20.json"

sys.path.insert(0, str(REPO / "scripts"))


def eval_running() -> bool:
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "(Get-CimInstance Win32_Process -Filter \"Name='python.exe'\" "
             "| Where-Object { $_.CommandLine -like '*run_eval.py*' } "
             "| Measure-Object).Count"],
            capture_output=True, text=True, timeout=60)
        return int(out.stdout.strip() or "0") > 0
    except Exception:
        return False


def main() -> None:
    print("waiting for the live eval to finish...", flush=True)
    waited = 0
    while eval_running() and waited < 14400:
        time.sleep(20)
        waited += 20
        if waited % 600 == 0:
            print(f"  still running ({waited // 60} min)", flush=True)
    print("the eval has finished. scoring...", flush=True)
    subprocess.run(
        [sys.executable, str(REPO / "scripts" / "score_live_threads.py"),
         "--since", "1792627200", "--report", str(REPORT)],
        cwd=str(REPO))
    if REPORT.exists():
        data = json.loads(REPORT.read_text(encoding="utf-8"))
        print(json.dumps(data.get("summary", data), indent=1)[:2000])


if __name__ == "__main__":
    main()
