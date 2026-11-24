"""The measurement writer's self-test.

The measurement is the number the product earns, and it is taken once, on
a deployed build. Afterwards the numbers have to live in two documents --
the spec's section 11.16 and the CHANGELOG's measurement block -- and they
have to come from the report files rather than from somebody's memory.

So the writer that puts them there is checked here, and the checks are
regressions rather than features:

* **The update is idempotent.** Running it twice must leave one table, not
  two. The first version of this writer APPENDED its section, and the
  second run would have left two copies of section 11.16 in the spec --
  which is the class of bug this project keeps meeting: two readers, two
  answers.
* **A missing report is ``--`` and never a number.** A measurement that
  invents a cell is worse than a measurement that admits a gap.
* **A missing marker is refused.** The writer refuses to write a document
  it cannot find its region in, and it writes nothing when it refuses.
* **The prose survives.** The hand-written findings are never rewritten by
  the writer.

    python scripts/finalize_measurement_self_test.py

Prints one line per check and a final PASS or FAIL. Exit code 0 means
every check passed.
"""
from __future__ import annotations

import contextlib
import io
import json
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
sys.path.insert(0, str(HERE))

import finalize_measurement as fm  # noqa: E402

CHECKS: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> bool:
    CHECKS.append((name, bool(ok), detail))
    print(f"  [{'ok  ' if ok else 'FAIL'}] {name}"
          f"{(' -- ' + detail) if detail else ''}")
    return bool(ok)


# --------------------------------------------------------------------------
# a sandbox: the real reports, a synthetic final one
# --------------------------------------------------------------------------

#: The writer's FINAL_REPORT, saved once. The sandbox used to hard-code a
#: report path, which meant it stopped testing the run the documents are
#: actually waiting for the moment that run changed -- and it left the
#: module pointing at a report that has never existed.
_REAL_FINAL_REPORT = fm.FINAL_REPORT


def _sandbox(tmp: Path, final_report: dict | None) -> None:
    """Point the writer at a temporary repo copy."""
    evals = tmp / "evals"
    evals.mkdir(parents=True, exist_ok=True)
    for label, rel in fm.RUNS:
        if not rel:
            continue
        src = REPO / rel
        if src.exists():
            (tmp / rel).write_text(src.read_text(encoding="utf-8"),
                                    encoding="utf-8")
    if final_report is not None:
        (tmp / fm.FINAL_REPORT).write_text(
            json.dumps(final_report, indent=2), encoding="utf-8")
    fm.REPO = tmp
    fm.FINAL_REPORT = _REAL_FINAL_REPORT
    fm.SPEC = tmp / "spec.md"
    fm.CHANGELOG = tmp / "CHANGELOG.md"


def _restore() -> None:
    fm.REPO = REPO
    fm.FINAL_REPORT = _REAL_FINAL_REPORT
    fm.SPEC = REPO / "docs" / "specs" / "mvp-hardening.md"
    fm.CHANGELOG = REPO / "CHANGELOG.md"


def _synthetic_final() -> dict:
    """A final report that is NOT in the repo: two briefs, one passing."""
    return {
        "mode": "live",
        "engine": "company",
        "summary": {"briefs": 2, "scored": 2, "passed": 1, "mean": 0.5,
                    "minimum": 0.0, "maximum": 1.0, "spread": 1.0},
        "results": [
            {"id": "ticoshop-roast-calculator", "total": 1.0, "passed": True,
             "issues": [], "timed_out": False},
            {"id": "ticoshop-drip-arcade", "total": 0.0, "passed": False,
             "issues": ["the job did not ship before the 2400s timeout; "
                        "last state: open"], "timed_out": True},
        ],
    }


def _synthetic_final_current_shape() -> dict:
    """A final report in the shape the CURRENT runner writes.

    v2.2.300. ``rubric.aggregate`` -- the function the live runner and
    the final runner both call -- writes ``mean_total`` and writes NO
    ``spread`` at all. ``scripts/run_eval_spread.py`` writes ``mean``
    and ``spread``.

    The writer read ``mean`` and ``spread``. On a report the current
    runner produces it found NEITHER, so it wrote 0.000 into both cells:
    the final run would have printed a mean of 0.000 and a spread of
    0.000 no matter what the product actually earned.

    This report is the shape the FINAL run will produce, so the writer
    has to read it.
    """
    return {
        "mode": "live",
        "engine": "company",
        "summary": {"briefs": 2, "passed": 1, "pass_rate": 0.5,
                    "mean_total": 0.75,
                    "dimensions": {"contract": 1.0, "structure": 0.75}},
        "results": [
            {"id": "neuragreet-system-spec", "total": 1.0, "passed": True,
             "issues": [], "timed_out": False},
            {"id": "ticoshop-roast-calculator", "total": 0.5, "passed": False,
             "issues": ["a broken deliverable"], "timed_out": False},
        ],
    }


# --------------------------------------------------------------------------
# the checks
# --------------------------------------------------------------------------

def check_docs_are_in_sync() -> None:
    """The documents in the repo carry the numbers the reports hold."""
    print("1. the documents match the reports")
    buffer = io.StringIO()
    with contextlib.redirect_stdout(buffer):
        code = fm.main(["--check"])
    check("the check gate is green", code == 0,
          "" if code == 0 else "the documents are out of date with the "
                              "reports")


def check_idempotent() -> None:
    """Running the writer twice must not leave two tables behind."""
    print("2. the update is idempotent")
    spec = fm.SPEC.read_text(encoding="utf-8")
    changelog = fm.CHANGELOG.read_text(encoding="utf-8")
    data = fm.final_data()
    when = fm.final_date(data)

    spec_once = fm.update_file(fm.SPEC, fm.spec_regions(data, when))
    spec_twice = fm.apply_regions(spec_once, fm.spec_regions(data, when))
    check("the spec is unchanged by a second pass", spec_once == spec_twice)

    log_once = fm.update_file(fm.CHANGELOG, fm.changelog_regions(data, when))
    log_twice = fm.apply_regions(log_once, fm.changelog_regions(data, when))
    check("the changelog is unchanged by a second pass", log_once == log_twice)

    check("the spec still has one section 11.16",
          spec_once.count("## 11.16") == 1, f"{spec_once.count('## 11.16')}")
    check("the spec still has one comparison region",
          spec_once.count(fm._mark("comparison", "START")) == 1)
    check("the changelog still has one measurement block",
          changelog.count("## The measurement") == 1,
          f"{changelog.count('## The measurement')}")
    check("the changelog still has one summary region",
          log_once.count(fm._mark("summary", "START")) == 1)


def check_missing_marker_is_refused() -> None:
    """A document without its marker is refused, and nothing is written."""
    print("3. a missing marker is refused")
    with tempfile.TemporaryDirectory() as raw:
        tmp = Path(raw)
        spec = tmp / "spec.md"
        text = fm.SPEC.read_text(encoding="utf-8")
        broken = text.replace(fm._mark("comparison", "START"), "", 1)
        spec.write_text(broken, encoding="utf-8")
        refused = False
        try:
            fm.update_file(spec, {"comparison": "x"})
        except SystemExit:
            refused = True
        check("the writer refuses a document with no region", refused)
        check("the refused document was not written",
              spec.read_text(encoding="utf-8") == broken)


def check_missing_report_is_a_gap() -> None:
    """A run with no report renders as ``--``, never as a number."""
    print("4. a run with no report is a gap, not a number")
    with tempfile.TemporaryDirectory() as raw:
        tmp = Path(raw)
        _sandbox(tmp, final_report=None)
        try:
            table = fm.summary_table()
        finally:
            _restore()
    row = [ln for ln in table.splitlines() if ln.startswith("| v2.2.157 ")]
    check("the pending run has one row", len(row) == 1, str(row))
    check("the pending run is four gaps",
          bool(row) and row[0].count("--") == 4, str(row))
    check("the pending run has no number",
          bool(row) and "0.000" not in row[0], str(row))


def check_final_table_carries_the_numbers() -> None:
    """The final table is built from the report, not from a constant."""
    print("5. the final table carries the report's numbers")
    with tempfile.TemporaryDirectory() as raw:
        tmp = Path(raw)
        _sandbox(tmp, final_report=_synthetic_final())
        try:
            table = fm.final_table(fm.final_data())
            status = fm.status_text(fm.final_data(), "2026-10-27", True)
        finally:
            _restore()
    check("the passing brief is 1.000", "**1.000**" in table)
    check("the timing-out brief is a timeout", "**0.000 TIMEOUT**" in table)
    check("the summary line is the report's",
          "**2 briefs, 1 passed, mean 0.500, spread 1.000.**" in table)
    check("the status says the run was taken",
          "taken on 2026-10-27" in status)


def check_prose_survives() -> None:
    """The hand-written findings are never rewritten."""
    print("6. the prose survives the writer")
    spec = fm.SPEC.read_text(encoding="utf-8")
    data = fm.final_data()
    when = fm.final_date(data)
    updated = fm.update_file(fm.SPEC, fm.spec_regions(data, when))
    start = fm._mark("findings", "START")
    end = fm._mark("findings", "END")
    before = spec.partition(start)[2].partition(end)[0]
    after = updated.partition(start)[2].partition(end)[0]
    check("the findings region is byte for byte the same", before == after)
    # v2.2.162. The canary has to live in the HAND-WRITTEN prose, not in
    # a region the writer rewrites. It used to sit in the status region
    # ("A provider's limit is PERIODIC"), and when that region's text was
    # rewritten the canary walked off with it -- so the check failed on a
    # document the writer had done nothing wrong to.
    #
    # §10.167 is hand-written and far from every region, so it is the
    # canary now: if the writer ever eats the prose around the regions,
    # this is what notices.
    check("the writer does not touch the prose around it",
          "The plan was never asked for" in updated)


def check_comparison_shape() -> None:
    """One column per run that has a report, one row per brief."""
    print("7. the comparison table is shaped by the reports")
    block = fm.comparison_block(False, "**All {n} runs, brief by brief.**")
    lines = block.splitlines()
    header = [ln for ln in lines if ln.startswith("| brief |")][0]
    cells = len(header.split("|")) - 2
    columns = cells - 1  # the first cell is the brief's name
    reported = [label for label, rel in fm.RUNS if fm.load_report(rel)]
    check("one column per reported run", columns == len(reported),
          f"{columns} columns, {len(reported)} reports")
    rows = [ln for ln in lines if ln.startswith("| `")]
    briefs = {ln.split("`")[1] for ln in rows}
    check("one row per brief that was run", len(rows) == len(briefs),
          f"{len(rows)} rows")
    # v2.2.300. The table used to be checked with "five briefs at most",
    # which was an ASSUMPTION about the set rather than a contract: the
    # recovered v2.2.297 report carries the CUSTOMER'S Neuragreet brief,
    # so the table now names six briefs and always will. The contract is
    # the stronger one: the table names every brief a report holds, and
    # not one that no report holds.
    reported_briefs = set()
    for label, rel in fm.RUNS:
        report = fm.load_report(rel)
        if report is None:
            continue
        for entry in fm.entries(report):
            bid = str(entry.get("id") or "")
            if bid:
                reported_briefs.add(bid)
    check("the table names every brief a report holds",
          briefs == reported_briefs,
          f"{len(briefs)} briefs in the table, {len(reported_briefs)} in the "
          f"reports: {sorted(briefs ^ reported_briefs)}")


def check_the_writer_reads_the_numbers_the_runner_writes() -> None:
    """The writer reads the shape the CURRENT runner writes.

    v2.2.300. The final report is written by ``run_final_measurement.py``
    through ``rubric.aggregate``, which writes ``mean_total`` and no
    ``spread``. The writer read ``mean`` and ``spread``, so on the real
    report it found nothing and printed 0.000 for both -- a number that
    has nothing to do with the run.

    The old check above did not catch it: its synthetic report was in the
    OLD shape, which is the one the writer already understood.

    The row is picked by its EXACT cell -- ``| v2.2.343 |`` -- and not by a
    prefix. The runs table now carries two other rows for the SAME build
    (the two attempts the host killed), and a prefix match would pick the
    wrong row the moment a label began with the final label's text. The
    count is checked too, so a duplicated label is a failure and not a
    silently wrong row.
    """
    print("8. the writer reads the numbers the runner writes")
    with tempfile.TemporaryDirectory() as raw:
        tmp = Path(raw)
        _sandbox(tmp, final_report=_synthetic_final_current_shape())
        try:
            table = fm.final_table(fm.final_data())
            status = fm.status_text(fm.final_data(), "2026-11-12", True)
            rows = [ln for ln in fm.summary_table().splitlines()
                    if ln.startswith("| %s |" % fm.FINAL_LABEL)]
        finally:
            _restore()
    check("the mean is the report's mean_total", "mean 0.750" in table, table)
    check("the spread is the spread of the scores",
          "spread 0.500" in table, table)
    check("the final label names exactly ONE row", len(rows) == 1, str(rows))
    check("the summary row carries the mean",
          bool(rows) and "0.750" in rows[0], str(rows))
    check("the summary row is not a zero",
          bool(rows) and "| 0.000 |" not in rows[0], str(rows))
    check("the status carries the mean", "mean 0.750" in status, status)


def main() -> int:
    check_docs_are_in_sync()
    check_idempotent()
    check_missing_marker_is_refused()
    check_missing_report_is_a_gap()
    check_final_table_carries_the_numbers()
    check_prose_survives()
    check_comparison_shape()
    check_the_writer_reads_the_numbers_the_runner_writes()

    failures = [name for name, ok, _ in CHECKS if not ok]
    print()
    if failures:
        print(f"FAIL: {len(failures)} of {len(CHECKS)} checks failed")
        for name in failures:
            print(f"  - {name}")
        return 1
    print(f"PASS: {len(CHECKS)} checks")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
