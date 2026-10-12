"""Run all 6 v0.2 data jobs sequentially and grade each one.

Usage:
    python tests/run_all_data_jobs.py
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "tests"))

JOBS = [
    "01_hvac_leads",
    "02_ecommerce_catalog",
    "03_bookkeeping",
    "04_saas_outbound",
    "05_agency_reporting",
    "06_saas_support",
]


def run_data_job(job: str, port: int, api_key: str) -> dict:
    """Run one v0.2 data job and return the result."""
    env = os.environ.copy()
    env["MINIMAX_API_KEY"] = api_key
    proc = subprocess.run(
        [sys.executable, str(REPO / "tests" / "headless_data_job.py"),
         "--job", job, "--timeout", "180", "--port", str(port)],
        env=env, capture_output=True, text=True, timeout=300
    )
    return {
        "job": job,
        "stdout": proc.stdout,
        "stderr": proc.stderr,
        "returncode": proc.returncode,
    }


def grade_job(job: str, volume_root: Path) -> dict:
    """Find the agent's .md deliverable in the volume and grade it."""
    companies = list((volume_root / "companies").iterdir())
    if not companies:
        return {"job": job, "error": "no companies in volume"}
    vol = companies[0]
    # find .md files in volume
    md_files = list(vol.glob("*.md"))
    if not md_files:
        return {"job": job, "error": "no .md deliverable in volume", "vol": str(vol)}
    # pick the largest (most likely the deliverable)
    biggest = max(md_files, key=lambda f: f.stat().st_size)
    # run the grader
    grader = REPO / "jobs" / "grade.py"
    if not grader.exists():
        return {"job": job, "error": "no grader", "deliverable": str(biggest)}
    # only run grader for jobs that have a closed-list grading path
    if job not in ["01_hvac_leads", "03_bookkeeping", "06_saas_support"]:
        return {"job": job, "deliverable": str(biggest), "size_bytes": biggest.stat().st_size,
                "graded": False, "reason": "no closed-list grading for this job yet"}
    proc = subprocess.run(
        [sys.executable, str(grader), "--job", job, "--output", str(biggest)],
        capture_output=True, text=True, timeout=30
    )
    return {
        "job": job,
        "deliverable": str(biggest),
        "size_bytes": biggest.stat().st_size,
        "grader_stdout": proc.stdout,
        "grader_returncode": proc.returncode,
    }


def main() -> int:
    api_key = os.environ.get("MINIMAX_API_KEY")
    if not api_key:
        print("ERROR: set MINIMAX_API_KEY", file=sys.stderr)
        return 1
    out = {"jobs": [], "graded": []}
    port = 18100
    for job in JOBS:
        print(f"\n=== {job} ===", flush=True)
        t0 = time.time()
        r = run_data_job(job, port, api_key)
        dt = time.time() - t0
        # extract the datajob log lines
        for line in r["stdout"].split("\n"):
            if "[datajob]" in line:
                print(f"  {line}", flush=True)
        print(f"  elapsed: {dt:.0f}s, returncode: {r['returncode']}", flush=True)
        out["jobs"].append({"job": job, "duration_s": dt, "returncode": r["returncode"]})

        # grade
        data_root = Path(f"/tmp/agent-corp-datajob-{port}")
        if data_root.exists():
            grade = grade_job(job, data_root)
            out["graded"].append(grade)
            if "error" in grade:
                print(f"  GRADE: {grade['error']}", flush=True)
            else:
                if grade.get("grader_stdout"):
                    for line in grade["grader_stdout"].split("\n"):
                        if line.strip():
                            print(f"  {line}", flush=True)
                print(f"  deliverable: {Path(grade['deliverable']).name} ({grade['size_bytes']} bytes)", flush=True)
            # wipe before next job
            import shutil
            shutil.rmtree(data_root)
        port += 1
    Path("/tmp/v0.2_results.json").write_text(json.dumps(out, indent=2, default=str))
    print(f"\n=== Summary ===", flush=True)
    print(f"wrote /tmp/v0.2_results.json", flush=True)
    for g in out["graded"]:
        print(f"  {g.get('job')}: deliverable={Path(g.get('deliverable', 'NONE')).name if g.get('deliverable') else 'NONE'} "
              f"size={g.get('size_bytes', 0)} graded={g.get('grader_returncode', 'n/a')}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
