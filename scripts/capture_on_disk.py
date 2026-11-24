"""THE ON-DISK DIAGNOSTIC: what the company actually produced, scored.

The runner scores a job only once the job has SHIPPED. A deliverable the QC
rejected is not a deliverable, and a draft the QC has not ruled on is not a
draft -- so a job that never closes scores 0.000 and the report says "did not
ship". That number and the ON-DISK number are DIFFERENT numbers, and a report
that states only one of them is not a report.

So this copies the job's own folder out of the container and scores it with
the SAME rubric and the SAME brief the runner used. The numbers it writes to
``evals/_parts/on-disk.json`` are the second number:

    python scripts/capture_on_disk.py --task <task_id> --brief <brief_id>

WHAT IT WRITES

One row per job in ``evals/_parts/on-disk.json``:

    {"brief_id": ..., "task_id": ..., "total": 1.0, "passed": true,
     "scores": {...}, "gates": {...}, "failed_gates": [...], "bytes": 44583,
     "files": {"name": 5599, ...}, "extras": [...]}

``extras`` are the files the job folder holds that the brief did not declare.
A rubric scores a set on the whole package, so an extra file can satisfy a
check the DECLARED file should have satisfied -- which is why the extras are
named and counted rather than ignored.

THE RULE IT OBeys

It reads the bytes that are on disk. It does not ask the control plane what
it thinks shipped, and it does not repair anything: a missing file is
reported as missing, and a broken one as broken.
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "evals"))
import rubric  # noqa: E402

PARTS = REPO / "evals" / "_parts"
ON_DISK = PARTS / "on-disk.json"

DEFAULT_COMPANY = "178ad5f5cb64"
DEFAULT_CONTAINER = "agent-corp-control-plane"


def load_rows() -> dict:
    if not ON_DISK.exists():
        return {}
    try:
        return json.loads(ON_DISK.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def copy_job(container: str, company: str, task_id: str, dest: Path) -> None:
    """The job's folder, copied out of the container."""
    src = "/data/companies/%s/workspace/jobs/%s" % (company, task_id)
    dest.mkdir(parents=True, exist_ok=True)
    out = subprocess.run(["docker", "cp", "%s:%s/." % (container, src),
                          str(dest)],
                         capture_output=True, text=True,
                         encoding="utf-8", errors="replace", timeout=600)
    if out.returncode != 0:
        raise SystemExit("docker cp failed: %s" % (out.stderr or out.stdout)[:400])


def score(container: str, company: str, task_id: str, brief_id: str) -> dict:
    brief = rubric.brief_by_id(brief_id)
    if not brief:
        raise SystemExit("no brief with the id %r" % brief_id)

    declared = list((brief.get("rubric") or {}).get("required_files") or [])
    entry = str(brief.get("output_path") or "")
    if not declared:
        # A DOCUMENT brief declares no set of files -- it names ONE output.
        declared = [entry.split("/")[-1]]
    declared = [d for d in declared if d]

    tmp = Path(tempfile.mkdtemp(prefix="ondisk_"))
    try:
        copy_job(container, company, task_id, tmp)
        files: dict[str, str] = {}
        sizes: dict[str, int] = {}
        for name in declared:
            p = tmp / name
            if p.is_file():
                files[name] = p.read_text(encoding="utf-8", errors="replace")
                sizes[name] = p.stat().st_size
            else:
                files[name] = ""

        present = [n for n, c in files.items() if c]
        # The KERNEL's own artefacts are not the worker's: the package it
        # builds, its manifest, and the revision history it keeps. They are
        # listed separately, because "the worker shipped a file the brief
        # did not ask for" and "the kernel keeps a package" are different
        # facts and must not be counted as one.
        kernel_files = []
        extras = []
        for p in sorted(tmp.rglob("*")):
            if not p.is_file():
                continue
            rel = p.relative_to(tmp).as_posix()
            if rel in declared or rel == "conversation.jsonl":
                continue
            if (rel in ("deliverable.zip", "deliverable.zip.manifest.json")
                    or rel.startswith(".revisions/")):
                kernel_files.append(rel)
            else:
                extras.append(rel)

        row: dict = {
            "brief_id": brief_id,
            "task_id": task_id,
            "declared_files": declared,
            "present_files": len(present),
            "files": sizes,
            "extras": extras,
            "kernel_files": kernel_files,
            "bytes": sum(sizes.values()),
        }
        if not present:
            row.update({"total": None, "passed": None,
                        "scores": {}, "gates": {}, "failed_gates": [],
                        "note": "nothing was produced"})
            return row

        content = files.get(entry) or files[present[0]]
        result = rubric.score(brief, content, path=entry or None, files=files)
        row.update({
            "total": result.get("total"),
            "passed": result.get("passed"),
            "scores": result.get("scores"),
            "gates": result.get("gates"),
            "failed_gates": result.get("failed_gates") or [],
            "issues": result.get("issues") or [],
            "words": result.get("words"),
        })
        return row
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description="score a job's own folder on disk and record the number")
    ap.add_argument("--task", required=True, help="the job id")
    ap.add_argument("--brief", required=True, help="the brief id")
    ap.add_argument("--company", default=DEFAULT_COMPANY)
    ap.add_argument("--container", default=DEFAULT_CONTAINER)
    args = ap.parse_args(argv)

    row = score(args.container, args.company, args.task, args.brief)
    rows = load_rows()
    # The key carries the JOB, not just the brief: a brief that was run
    # twice has two folders and two numbers, and the report has to be able
    # to say which is which.
    key = "%s@%s" % (args.brief, args.task[:8])
    rows[key] = row
    PARTS.mkdir(parents=True, exist_ok=True)
    ON_DISK.write_text(json.dumps(rows, indent=2) + "\n", encoding="utf-8")

    print("the on-disk score of %s (%s)" % (args.brief, args.task[:8]))
    print("  total    %s" % row.get("total"))
    print("  passed   %s" % row.get("passed"))
    print("  gates    %s" % json.dumps(row.get("gates")))
    print("  failed   %s" % (row.get("failed_gates") or "none"))
    print("  bytes    %d" % row.get("bytes", 0))
    print("  files    %s" % json.dumps(row.get("files")))
    if row.get("extras"):
        print("  extras   %s" % ", ".join(row["extras"]))
    if row.get("kernel_files"):
        print("  kernel   %s" % ", ".join(row["kernel_files"]))
    for issue in row.get("issues") or []:
        print("  issue    %s" % str(issue)[:300])
    print("wrote %s" % ON_DISK.relative_to(REPO))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
