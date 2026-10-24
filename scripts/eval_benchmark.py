#!/usr/bin/env python3
"""Is the eval set a BENCHMARK or a FLOOR CHECK?

v2.2.132.

The 20-brief live run scored 19 of 20 briefs at 1.000. A set where every
reasonable answer gets full marks is a FLOOR CHECK: it says a deliverable
is not terrible, and nothing else. It cannot tell a good deliverable from
a great one, and it cannot validate a quality predictor.

A BENCHMARK has to be able to FAIL. This script proves that, per brief,
with two numbers:

  reference  the score the brief's OWN reference deliverable gets. If it
             is not full marks, the brief is not satisfiable and the set
             is broken, not hard.
  broken     the score the brief's OWN defect gets. Every brief carries a
             defect: the realistic mistake a competent-but-imperfect
             deliverable makes -- a wrong number, a dropped step, a
             section written as prose. If the broken deliverable still
             passes, the brief is a FLOOR CHECK and this says so, out
             loud, in the summary.

A brief that scores 1.000 against its reference AND 1.000 against its own
defect is not a hard brief. It is a brief that cannot tell a good
deliverable from a bad one.

Usage:
    python scripts/eval_benchmark.py            # the table and the summary
    python scripts/eval_benchmark.py --json     # the same, as JSON
    python scripts/eval_benchmark.py --strict   # exit 1 if any brief is a
                                                # floor check
    python scripts/eval_benchmark.py --live evals/live-report-spread.json

The live report is only ever READ. It is written by scripts/run_eval_spread.py
against the deployed product, and this script never touches it.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from evals import rubric  # noqa: E402

DEFAULT_LIVE_REPORT = REPO / "evals" / "live-report-spread.json"


def _live_scores(path: Path | None) -> dict[str, float]:
    """The live score per brief, read from a live report. Never written."""
    if not path or not Path(path).is_file():
        return {}
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    out: dict[str, float] = {}
    for row in data.get("results") or []:
        brief_id = row.get("id")
        if brief_id and row.get("total") is not None:
            out[str(brief_id)] = float(row["total"])
    return out


def evaluate(briefs: list[dict] | None = None,
             live: dict[str, float] | None = None) -> list[dict]:
    """Score every brief twice: its reference, and its own defect."""
    rows: list[dict] = []
    for brief in (briefs if briefs is not None else rubric.load_briefs()):
        brief_id = str(brief.get("id"))
        files = rubric.reference_deliverable(brief)
        entry = Path(str(brief.get("output_path") or "")).name
        content = "\n".join(files.values())

        ref = rubric.score(brief, content, path=entry, files=files)
        broken, note = rubric.apply_defect(brief, files)
        if broken == files:
            broken_result = None
            broken_score = None
        else:
            broken_result = rubric.score(
                brief, "\n".join(broken.values()), path=entry, files=broken)
            broken_score = round(float(broken_result["total"]), 4)

        has_defect = bool(rubric.defect_for(brief))
        can_fail = bool(
            broken_result is not None and not broken_result["passed"])
        if not has_defect:
            kind = "NO DEFECT MODEL"
        elif broken_result is None:
            kind = "DEFECT DID NOT APPLY"
        elif can_fail:
            kind = "CAN FAIL"
        else:
            kind = "FLOOR CHECK"

        rows.append({
            "id": brief_id,
            "role": brief.get("role"),
            "reference": round(float(ref["total"]), 4),
            "reference_passed": bool(ref["passed"]),
            "broken": broken_score,
            "broken_passed": (bool(broken_result["passed"])
                              if broken_result else None),
            "failed_gates": (broken_result["failed_gates"]
                             if broken_result else []),
            "can_fail": can_fail,
            "kind": kind,
            "defect": note,
            "live": (live or {}).get(brief_id),
        })
    return rows


def _table(rows: list[dict]) -> str:
    head = (f"{'brief':<38}{'ref':>7}{'broken':>8}  {'can fail':<9}"
            f"{'live':>7}  defect")
    lines = [head, "-" * len(head)]
    for row in rows:
        live = "-" if row["live"] is None else f"{row['live']:.3f}"
        broken = "-" if row["broken"] is None else f"{row['broken']:.3f}"
        lines.append(
            f"{row['id']:<38}{row['reference']:>7.3f}{broken:>8}  "
            f"{('yes' if row['can_fail'] else 'NO'):<9}{live:>7}  "
            f"{row['defect']}")
    return "\n".join(lines)


def _summary(rows: list[dict]) -> str:
    total = len(rows)
    satisfiable = sum(1 for r in rows if r["reference_passed"])
    can_fail = sum(1 for r in rows if r["can_fail"])
    floor = [r["id"] for r in rows if not r["can_fail"]]
    broken_scores = [r["broken"] for r in rows if r["broken"] is not None]
    spread = (max(broken_scores) - min(broken_scores)) if broken_scores else 0.0
    live_scores = [r["live"] for r in rows if r["live"] is not None]
    live_spread = (max(live_scores) - min(live_scores)) if live_scores else 0.0
    out = [
        f"{total} briefs",
        f"  satisfiable (reference is full marks): {satisfiable}/{total}",
        f"  can fail (the brief's own defect does not pass): "
        f"{can_fail}/{total}",
        f"  floor checks: {len(floor)}"
        + (f" -- {', '.join(floor)}" if floor else ""),
        f"  broken-score spread: {spread:.3f} "
        f"(min {min(broken_scores):.3f}, max {max(broken_scores):.3f})"
        if broken_scores else "  broken-score spread: n/a",
    ]
    if live_scores:
        out.append(f"  live spread over {len(live_scores)} scored briefs: "
                   f"{live_spread:.3f} (min {min(live_scores):.3f}, "
                   f"max {max(live_scores):.3f})")
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--json", action="store_true",
                        help="print the report as JSON")
    parser.add_argument("--strict", action="store_true",
                        help="exit 1 if any brief is a floor check")
    parser.add_argument("--live", default=None,
                        help="a live report to read (default: "
                             "evals/live-report-spread.json if it exists)")
    args = parser.parse_args(argv)

    live_path = Path(args.live) if args.live else DEFAULT_LIVE_REPORT
    rows = evaluate(live=_live_scores(live_path))

    if args.json:
        print(json.dumps({
            "briefs": len(rows),
            "can_fail": sum(1 for r in rows if r["can_fail"]),
            "floor_checks": [r["id"] for r in rows if not r["can_fail"]],
            "rows": rows,
        }, indent=2))
    else:
        print(_table(rows))
        print()
        print(_summary(rows))

    broken_references = [r["id"] for r in rows if not r["reference_passed"]]
    if broken_references:
        print("\nERROR: these briefs are not satisfiable by their own "
              f"reference deliverable: {', '.join(broken_references)}")
        return 2
    if args.strict and any(not r["can_fail"] for r in rows):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
