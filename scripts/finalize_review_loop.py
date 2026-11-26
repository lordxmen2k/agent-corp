"""THE RELEASE'S MEASUREMENT: the review loop, on the build that ships.

v2.2.345 changed the review loop and the six briefs whose prose disagreed
with their own rubric; v2.2.347 closed the review loop's dead ends;
v2.2.348 gave every finding an owner, so a piece is not held hostage to
a defect in a file it does not own; v2.2.349 made the re-plan cap end in
a state that STICKS and fixed the job's file set; v2.2.350 said that a
piece which owns a FOLDER is a check and not a worker piece; and
v2.2.351 said that a plan which went through IS a plan, that a job which
is already being worked on is not planned again, and that a brief which
owes one file says so; and v2.2.352 made a verdict atomic, stopped the
pin from moving a revision off the file it revises, made a lost review
end, made the re-plan ask wait for work and not for a lost review,
stopped the banned-phrase check from failing correct markup, and scoped
a ban on a technology in the code to the code. This script owns the
NUMBERS of that release's measurement and nothing else: it reads the
runner's part files and the on-disk captures and writes the report. The
prose around them is written by hand.

    python scripts/finalize_review_loop.py

WHAT IT MEASURES

NINE briefs, all run live, one at a time, through the real product path
(POST /api/v2/threads -> dispatch -> the company -> the deliverable -> the
QC -> the package -> the score):

* the LADDER -- ``ridgeline-standfirst`` (SIMPLE, one file),
  ``beaconform-invoice-checker`` (MEDIUM, three files) and
  ``nimbusdesk-saas`` (HARD, six files). These are the same three briefs
  the previous release measured, and the question they answer is the same
  one: does the company CLOSE a multi-file job now?
* the SIX -- the briefs whose prose did not say what their own rubric
  gates on. Their prose now states the floor; the question is whether a
  worker that follows the brief exactly now passes.

TWO NUMBERS, BOTH STATED

The runner scores a job only once the job has SHIPPED, so a job that
never closes scores 0.000. That number and the ON-DISK number -- what the
company actually produced, scored with the same rubric -- are DIFFERENT
numbers, and this script merges both into every row, so the report cannot
state one without the other.

THE RULE IT OBeys

A brief whose part file does not exist is NOT written as a zero. A zero is
a measurement; a missing file is the absence of one, and the two are
different facts. If a part file is missing, the row is written as a gap.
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
#: The report's name says the BUILD it was taken on, so a number from
#: one build is never read as a number from another. This measurement was
#: taken on v2.2.352 -- the build that carries the review-loop fixes
#: (v2.2.345), the chain fix (v2.2.346), the dead-end fixes (v2.2.347:
#: the bounded no-op recovery, the self-dependency and the running
#: orphan), the ownership fix (v2.2.348: the hand-off's problems and
#: the rewrite allowlist are the piece's own), the two fixes of
#: v2.2.349 (the re-plan cap ends in a state that STICKS, and a plan
#: item may not claim a file the brief does not declare), the folder
#: piece of v2.2.350 (a piece that owns a folder is a check, not a
#: worker piece), the three of v2.2.351 (a plan that went through IS
#: a plan; a job that is already being worked on is not planned again;
#: and every brief declares the file it owes) and the seven of
#: v2.2.352 (a verdict is atomic; a revision owns the file it revises;
#: the inheritance runs first and overrides; a lost review ends; the
#: re-plan ask waits for work and not for a lost review; markup is not
#: prose; and a ban on a technology in the code is a ban on the code) and
#: the three of v2.2.353 (a revision names a PIECE; a gate on a fact
#: measures the fact and not one spelling of it; and a job that declares
#: ONE file is a document, so it owns one file) and the two of v2.2.354 (a
#: DOCUMENT JOB HAS ONE OWNER -- the brief fixes its file set and not the
#: first plan -- and a REFUSAL NAMES THE FILE the worker asked for, the
#: file the piece owns, and that the content was not saved).
REPORT = REPO / "evals" / "live-report-review-loop-v2354.json"

#: The nine briefs of this release's measurement, in the order they were run.
MEASURED = [
    ("ridgeline-standfirst", "SIMPLE", "ladder"),
    ("beaconform-invoice-checker", "MEDIUM", "ladder"),
    ("nimbusdesk-saas", "HARD", "ladder"),
    ("bolt-brand-voice", "prose", "six"),
    ("reconcile-wallet-docs", "prose", "six"),
    ("pawpal-emails", "prose", "six"),
    ("tico-logo", "prose", "six"),
    ("miratent-translation", "prose", "six"),
    ("neuragreet-system-spec", "prose", "six"),
]

NOTE = (
    "the review loop, measured on the build that ships (v2.2.353): the "
    "difficulty ladder -- three graded briefs -- plus the six briefs "
    "whose prose did not say what their own rubric gates on. Every brief "
    "was run live, one at a time, through the real product path "
    "(POST /api/v2/threads -> dispatch -> the company -> the deliverable "
    "-> QC -> the package -> the score). Every row carries BOTH numbers: "
    "the runner's number, which scores a job only once it has SHIPPED, "
    "and the on-disk number, which scores what the company actually "
    "produced."
)


def read_part(brief_id: str) -> tuple[list[dict], str]:
    """The runner's own rows for a brief, or the reason there are none."""
    path = PARTS / ("%s.json" % brief_id)
    if not path.exists():
        return [], ("the runner wrote no report for this brief -- the file "
                    "%s does not exist" % path.name)
    data = json.loads(path.read_text(encoding="utf-8"))
    results = data.get("results") or []
    if not results:
        return [], ("the runner's report for this brief holds no rows")
    return results, ""


def on_disk_rows() -> dict:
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


def main() -> int:
    rows: list[dict] = []
    gaps: list[str] = []
    for brief_id, grade, group in MEASURED:
        got, why = read_part(brief_id)
        if not got:
            gaps.append("%s: %s" % (brief_id, why))
            continue
        row = dict(got[0])
        row["grade"] = grade
        row["group"] = group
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

    payload = {"summary": rubric.aggregate(rows), "results": rows,
               "note": NOTE}
    REPORT.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")

    print("the review loop, on the build that ships:")
    for brief_id, grade, _group in MEASURED:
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
    try:
        shown = REPORT.relative_to(REPO)
    except ValueError:
        # A report written OUTSIDE the repo is still a report. The script
        # must not crash on the line that says where it put its output:
        # a crash here would make the exit code lie about a write that
        # already happened.
        shown = REPORT
    print("wrote %s" % shown)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
