"""Run the CI pipeline.

This IS the CI. There is no hosted workflow and there is not going to be
one: the checks are run with git and a shell, not by a service. This
script is the single definition of what "green" means, and it is the same
three commands every time.

    python scripts/ci_run.py

No API key, no network, no container. If you want the live eval too, it
needs a running company:

    python evals/run_eval.py --mode live
"""
from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

STEPS: list[tuple[str, list[str]]] = [
    ("Kernel test suite", [sys.executable, "-m", "pytest",
                           "agentkernel/tests", "-q"]),
    ("Eval set (fixture mode)", [sys.executable, "evals/run_eval.py",
                                 "--mode", "fixture"]),
    ("Deploy manifest", [sys.executable, "scripts/check_drift.py",
                         "--source-only"]),
]


def main() -> int:
    failures = []
    for title, cmd in STEPS:
        print(f"\n=== {title} ===", flush=True)
        print(f"$ {' '.join(cmd)}", flush=True)
        started = time.monotonic()
        result = subprocess.run(cmd, cwd=str(ROOT))
        elapsed = time.monotonic() - started
        print(f"--- {title}: exit {result.returncode} "
              f"({elapsed:.1f}s)", flush=True)
        if result.returncode != 0:
            failures.append(title)
    print()
    if failures:
        print(f"CI FAILED: {failures}")
        return 1
    print("CI PASSED: every step is green")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
