"""THE DIFFICULTY LADDER'S REPORT -- assembled from the runner's own files.

A measurement is a set of NUMBERS, and a number nobody measured is the one
failure mode a measurement has. So this script owns the numbers and nothing
else: it reads the runner's part files and the on-disk capture and writes the
report. The prose around them is written by hand, and this script never
touches it.

    python scripts/finalize_difficulty_ladder.py

WHAT IT WRITES

* ``evals/live-report-difficulty-ladder.json`` -- the three graded briefs,
  scored by the runner through the real product path.
* ``evals/live-report-difficulty-ladder-firstpass.json`` -- the FIRST live
  pass of every brief that was run again after its brief was fixed. They are
  kept under their OWN name for the reason every other report in this repo is
  kept under its own name: a report that cannot tell a broken brief from a
  broken product is not a report.

TWO NUMBERS, BOTH STATED

The runner scores a job only once the job has SHIPPED, so a job that never
closes scores 0.000 and the report says "did not ship". That number and the
ON-DISK number -- what the company actually produced, scored with the same
rubric -- are DIFFERENT numbers. This script merges both into every row, so
the report cannot state one without the other.

THE RULE IT OBeys

A brief whose part file does not exist is NOT written as a zero. A zero is
a measurement; a missing file is the absence of one, and the two are
different facts. If a part file is missing this script says so and writes
the row as a gap.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "evals"))
import rubric  # noqa: E402

PARTS = REPO / "evals" / "_parts"
ON_DISK = PARTS / "on-disk.json"
REPORT = REPO / "evals" / "live-report-difficulty-ladder.json"
FIRSTPASS = REPO / "evals" / "live-report-difficulty-ladder-firstpass.json"

#: The ladder, in the order it was run.
LADDER = [
    ("ridgeline-standfirst", "SIMPLE"),
    ("beaconform-invoice-checker", "MEDIUM"),
    ("nimbusdesk-saas", "HARD"),
]

#: What each first pass was, and why it was run again. A first pass is kept
#: under its own name because the brief it was measured against is not the
#: brief that ships.
FIRSTPASS_NOTES = {
    "ridgeline-standfirst":
        "the FIRST live pass of the SIMPLE brief. It shipped in 87 s and "
        "scored 0.9925 on every dimension except substance: 114 words "
        "against the rubric's 120-word floor -- a number the brief never "
        "said. The brief now states it, and this row is kept under its own "
        "name so the two passes are never confused.",
    "nimbusdesk-saas":
        "the FIRST live pass of the HARD brief. The job did not ship "
        "before the 3600 s timeout, and what it left on disk scored 0.700: "
        "the one failing gate wanted the endpoint prefix '/api' in the API "
        "document, and the brief never said the endpoints sit under /api. "
        "The worker wrote GET /customers and documented its choice. The "
        "brief now names the prefix, and this row is kept under its own "
        "name so the two passes are never confused.",
}


def read_part(brief_id: str, suffix: str = "") -> tuple[list[dict], str]:
    """The runner's own rows for a brief, or the reason there are none."""
    path = PARTS / ("%s%s.json" % (brief_id, suffix))
    if not path.exists():
        return [], ("the runner wrote no report for this brief -- the file "
                    "%s does not exist" % path.name)
    data = json.loads(path.read_text(encoding="utf-8"))
    results = data.get("results") or []
    if not results:
        return [], ("the runner's report for this brief holds no rows")
    return results, ""


def on_disk_rows() -> dict[str, dict]:
    """The on-disk captures, keyed by the job they were taken from."""
    if not ON_DISK.exists():
        return {}
    try:
        rows = json.loads(ON_DISK.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return rows if isinstance(rows, dict) else {}


def find_on_disk(task_id: str) -> dict | None:
    """The capture of ONE job. The job id is what identifies it -- a brief
    that was run twice has two folders and two numbers."""
    if not task_id:
        return None
    for row in on_disk_rows().values():
        if isinstance(row, dict) and row.get("task_id") == task_id:
            return row
    return None


def write_report(path: Path, results: list[dict], note: str) -> None:
    payload = {
        "summary": rubric.aggregate(results),
        "results": results,
    }
    if note:
        payload["note"] = note
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def main() -> int:
    rows: list[dict] = []
    gaps: list[str] = []
    for brief_id, grade in LADDER:
        got, why = read_part(brief_id)
        if not got:
            gaps.append("%s: %s" % (brief_id, why))
            continue
        row = dict(got[0])
        row["grade"] = grade
        disk = find_on_disk(str(row.get("task_id") or ""))
        if disk is not None:
            row["on_disk"] = disk
        rows.append(row)

    if not rows:
        print("NO REPORTS. Nothing is written; a missing measurement is not "
              "a zero.")
        for g in gaps:
            print("  %s" % g)
        return 1

    write_report(REPORT, rows,
                 "the difficulty ladder: three graded briefs run live, one at "
                 "a time, through the real product path "
                 "(POST /api/v2/threads -> dispatch -> the company -> the "
                 "deliverable -> QC -> the package -> the score). Every row "
                 "carries BOTH numbers: the runner's number, which scores a "
                 "job only once it has SHIPPED, and the on-disk number, "
                 "which scores what the company actually produced.")

    # The first passes, kept under their own name.
    first_rows: list[dict] = []
    for brief_id, grade in LADDER:
        got, _why = read_part(brief_id, ".first-pass")
        if not got:
            continue
        row = dict(got[0])
        row["grade"] = grade
        note = FIRSTPASS_NOTES.get(brief_id)
        if note:
            row["note"] = note
        disk = find_on_disk(str(row.get("task_id") or ""))
        if disk is not None:
            row["on_disk"] = disk
        first_rows.append(row)

    if first_rows:
        write_report(FIRSTPASS, first_rows,
                     "the FIRST live pass of every brief the ladder had to "
                     "run twice, because its brief did not say something "
                     "its rubric gates on. They are kept under their own "
                     "name so the two passes are never confused, and they "
                     "are measurements, not excuses.")

    print("the ladder:")
    for brief_id, grade in LADDER:
        row = next((r for r in rows if r.get("id") == brief_id), None)
        if row is None:
            print("  %-26s %-7s -- no report" % (brief_id, grade))
            continue
        disk = row.get("on_disk") or {}
        print("  %-26s %-7s %-7s passed=%-5s on_disk=%-7s gates_failed=%s"
              % (brief_id, grade, row.get("total"), row.get("passed"),
                 disk.get("total"), row.get("failed_gates") or "none"))
    for g in gaps:
        print("  GAP  %s" % g)
    print()
    print("wrote %s" % REPORT.relative_to(REPO))
    if FIRSTPASS.exists():
        print("wrote %s" % FIRSTPASS.relative_to(REPO))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
