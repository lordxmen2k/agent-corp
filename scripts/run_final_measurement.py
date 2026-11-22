"""The FINAL measurement: six briefs on the build that ships.

Six briefs, one report, and the ORDER is deliberate:

  1. ``neuragreet-system-spec`` -- the CUSTOMER's own brief, word for
     word, and the most complex one in the set. It goes FIRST so the
     headline result exists early: if the session ends before the whole
     set is through, the number the customer asked for is already on
     disk.
  2. the five standard briefs, in the order every earlier run used, so
     the series stays comparable.

ONE BRIEF AT A TIME, AND EACH ONE LEAVES ITS OWN REPORT.

The timeout stays at 2400 s, the value every earlier run used. A timeout
that is shorter than the thing it measures does not measure it.

Why one brief at a time
-----------------------
The older runner handed the whole set to one ``run_eval.py`` call. The
report was written at the END, so a run that died at brief four took
the first three with it -- and a measurement whose report was never
flushed is a GAP, not a number. The run before this one was stopped for
exactly that reason: its first brief was still going and its report
never existed.

So every brief gets its own part file under ``evals/_parts/``, and the
merged report is rewritten after EVERY brief. A brief whose part file
already exists is not run again -- the measurement resumes where it
stopped, and a short run is recorded rather than hidden.
"""
import json
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "evals"))

import rubric  # noqa: E402

TIMEOUT = 2400
#: v2.2.325. The report's name carries the build it measured, and it must
#: be the SAME path ``scripts/finalize_measurement.py`` reads -- the writer
#: refuses to write a number it cannot point at.
OUT = REPO / "evals" / "live-report-stress-v2331.json"
PARTS = REPO / "evals" / "_parts"

CUSTOMER_FIRST = ["neuragreet-system-spec"]
STANDARD = [
    "ticoshop-roast-calculator",
    "ticoshop-drip-arcade",
    "saltcreek-teaser-package",
    "sablewood-logo-suite",
    "grayling-settlement-reconciliation",
]


def run_one(brief_id: str) -> list[dict]:
    """Run one brief and keep its report, whatever happens next."""
    part = PARTS / ("%s.json" % brief_id)
    if part.exists():
        print("SKIP %s -- its report is already on disk" % brief_id, flush=True)
        return list(json.loads(part.read_text(encoding="utf-8")).get("results")
                    or [])
    PARTS.mkdir(parents=True, exist_ok=True)
    cmd = [sys.executable, str(REPO / "evals" / "run_eval.py"),
           "--mode", "live", "--timeout", str(TIMEOUT),
           "--report", str(part), "--brief", brief_id]
    print("RUN:", " ".join(cmd), flush=True)
    subprocess.run(cmd, cwd=str(REPO), check=False)
    if not part.exists():
        print("NO REPORT for %s" % brief_id, flush=True)
        return []
    return list(json.loads(part.read_text(encoding="utf-8")).get("results") or [])


def merge() -> list[dict]:
    """Every part on disk, in the order the briefs were run."""
    results: list[dict] = []
    for brief_id in CUSTOMER_FIRST + STANDARD:
        part = PARTS / ("%s.json" % brief_id)
        if not part.exists():
            continue
        results += list(json.loads(part.read_text(encoding="utf-8")).get(
            "results") or [])
    return results


def main() -> int:
    for brief_id in CUSTOMER_FIRST + STANDARD:
        run_one(brief_id)
        # The merged report is written after EVERY brief, so the number
        # for the briefs that are done exists even if the run stops.
        results = merge()
        summary = rubric.aggregate(results)
        OUT.write_text(json.dumps({"summary": summary, "results": results},
                                   indent=2), encoding="utf-8")
    results = merge()
    summary = rubric.aggregate(results)
    OUT.write_text(json.dumps({"summary": summary, "results": results},
                               indent=2), encoding="utf-8")
    print("\nFINAL REPORT: %s" % OUT, flush=True)
    print(rubric.format_report(results, summary), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
