"""Run the CI pipeline.

This IS the CI. There is no hosted workflow and there is not going to be
one: the checks are run with git and a shell, not by a service. This
script is the single definition of what "green" means, and it is the same
commands every time.

    python scripts/ci_run.py

No API key, no network, no container. If you want the live eval too, it
needs a running company:

    python evals/run_eval.py --mode live

The control-plane suite is in here because the control plane is half the
product: 62 tests, no network, no container, about four seconds. The two
boot tests (test_smoke.py, test_control_plane_boot.py) are NOT -- they
start a real control plane and a real company, which is the container
stack this script promises not to touch. Run them by hand when the stack
is what you are changing::

    cd control-plane
    python -m pytest tests/test_smoke.py tests/test_control_plane_boot.py -v
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# The boot tests start a real control plane and a real company. They are
# excluded on purpose: CI promises no network and no container.
CONTROL_PLANE_IGNORES = [
    "--ignore=control-plane/tests/test_smoke.py",
    "--ignore=control-plane/tests/test_control_plane_boot.py",
]

# v2.2.94: the dashboard is half the product and it has tests, so the CI
# runs them. The dashboard's tests use Node's built-in runner -- no new
# dependency, no network, no container.
#
# ``npm`` is a ``.cmd`` shim on Windows, and CreateProcess does not search
# PATHEXT, so the resolved path is used instead of the bare name.
NPM = shutil.which("npm") or ("npm.cmd" if os.name == "nt" else "npm")

#: (title, command, working directory relative to the repo root)
STEPS: list[tuple[str, list[str], str]] = [
    ("Kernel test suite", [sys.executable, "-m", "pytest",
                           "agentkernel/tests", "-q"], "."),
    ("Control-plane test suite", [sys.executable, "-m", "pytest",
                                  "control-plane/tests", "-q",
                                  *CONTROL_PLANE_IGNORES], "."),
    # The company is the other half of the runtime, and it has tests of
    # its own: what a company can DO (the capabilities it hands its
    # agents) is decided there. A suite that the pipeline never runs is
    # a suite that does not exist.
    ("Company test suite", [sys.executable, "-m", "pytest",
                             "company-image/tests", "-q"], "."),
    ("Eval set (fixture mode)", [sys.executable, "evals/run_eval.py",
                                 "--mode", "fixture"], "."),
    ("Eval scorer tests", [sys.executable, "-m", "pytest",
                           "evals/tests", "-q"], "."),
    ("Dashboard test suite", [NPM, "test", "--silent"], "dashboard"),
    ("Deploy manifest", [sys.executable, "scripts/check_drift.py",
                         "--source-only"], "."),
    # The ops checks: a backup that was never verified is not a backup,
    # and a TLS wiring that is never rendered is a guess. Both run
    # against a TEMP directory and a temp render -- no container, no
    # network, and never the live /data.
    ("Backup/restore self test", [sys.executable,
                                  "scripts/backup_self_test.py"], "."),
    ("Ops self test (TLS, media briefs)", [sys.executable,
                                           "scripts/ops_self_test.py"], "."),
    # The measurement is written into the spec and the CHANGELOG by a
    # script, and a number that the reports do not hold is a number
    # nobody measured. This checks the writer AND that the documents in
    # the repo still carry the reports' numbers.
    ("Measurement writer self test", [sys.executable,
                                       "scripts/finalize_measurement_self_test.py"],
     "."),
]


def main() -> int:
    failures = []
    for title, cmd, where in STEPS:
        print(f"\n=== {title} ===", flush=True)
        print(f"$ {' '.join(cmd)}", flush=True)
        started = time.monotonic()
        result = subprocess.run(cmd, cwd=str(ROOT / where))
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
