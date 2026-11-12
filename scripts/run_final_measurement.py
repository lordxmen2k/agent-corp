"""The FINAL measurement: six briefs on the build that ships.

Six briefs, one report, and the ORDER is deliberate:

  1. ``neuragreet-system-spec`` -- the CUSTOMER's own brief, word for
     word, and the most complex one in the set. It goes FIRST so the
     headline result exists early: if the session ends before the whole
     set is through, the number the customer asked for is already on
     disk.
  2. the five standard briefs, in the order every earlier run used, so
     the series stays comparable.

The harness runs one brief at a time and writes one report, so this
runs it twice and MERGES the two reports into one -- the same shape the
writer reads (``summary`` + ``results``), with the summary recomputed
by the rubric itself and not by hand.

The timeout stays at 2400 s, the value every earlier run used. A timeout
that is shorter than the thing it measures does not measure it.
"""
import json
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "evals"))

import rubric  # noqa: E402

TIMEOUT = 2400
OUT = REPO / "evals" / "live-report-stress-v2287.json"

CUSTOMER_FIRST = ["neuragreet-system-spec"]
STANDARD = [
    "ticoshop-roast-calculator",
    "ticoshop-drip-arcade",
    "saltcreek-teaser-package",
    "sablewood-logo-suite",
    "grayling-settlement-reconciliation",
]


def run(ids: list[str], report: Path) -> list[dict]:
    cmd = [sys.executable, str(REPO / "evals" / "run_eval.py"),
           "--mode", "live", "--timeout", str(TIMEOUT),
           "--report", str(report)]
    for bid in ids:
        cmd += ["--brief", bid]
    print("RUN:", " ".join(cmd), flush=True)
    subprocess.run(cmd, cwd=str(REPO), check=False)
    if not report.exists():
        print("NO REPORT for %s" % ids, flush=True)
        return []
    return list(json.loads(report.read_text(encoding="utf-8")).get("results") or [])


def main() -> int:
    tmp = REPO / "evals" / "_part-a.json"
    tmp2 = REPO / "evals" / "_part-b.json"
    results: list[dict] = []
    results += run(CUSTOMER_FIRST, tmp)
    results += run(STANDARD, tmp2)
    summary = rubric.aggregate(results)
    OUT.write_text(json.dumps({"summary": summary, "results": results},
                               indent=2), encoding="utf-8")
    for path in (tmp, tmp2):
        if path.exists():
            path.unlink()
    print("\nFINAL REPORT: %s" % OUT, flush=True)
    print(rubric.format_report(results, summary), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
