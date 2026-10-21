"""The eval runner.

Two modes, and the difference matters:

``--mode fixture``  Scores the committed reference deliverables against
                    the briefs. No API key, no network, no running
                    company. This is what CI runs: it proves the rubric
                    is satisfiable (every brief has a deliverable that
                    actually passes it) and that the scorer is correct.
                    It is a test of the RUBRIC, not of the model.

``--mode live``     Runs each brief through the REAL product path --
                    ``POST /api/v2/threads`` -> dispatch -> the company
                    -> the deliverable -- and scores what actually came
                    out. The orchestrator is never bypassed: there are
                    no direct model calls and no hand-made files. This
                    is a test of the SYSTEM.

The fixture mode is the gate that can run anywhere. The live mode needs
a running company and a MiniMax key, so it is run deliberately.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

import rubric  # noqa: E402

DEFAULT_BASE_URL = "http://localhost:8080"

# The states that mean the job has finished, and the ones that mean it
# finished badly.
_TERMINAL_OK = ("delivered", "completed", "done")
_TERMINAL_BAD = ("failed", "declined", "retired", "lost", "cancelled")


# ---- fixture mode --------------------------------------------------------

def run_fixture(briefs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Score every brief's reference deliverable."""
    results = []
    for brief in briefs:
        path = rubric.expected_path(brief)
        if not path.exists():
            results.append({
                "id": brief.get("id"),
                "title": brief.get("title"),
                "role": brief.get("role"),
                "scores": {d: 0.0 for d in rubric.DIMENSIONS},
                "total": 0.0,
                "threshold": float(brief.get("pass_threshold",
                                             rubric.DEFAULT_PASS_THRESHOLD)),
                "passed": False,
                "issues": [f"the reference deliverable is missing: {path.name}"],
                "words": 0,
            })
            continue
        results.append(rubric.score_file(brief, path))
    return results


# ---- live mode -----------------------------------------------------------

def _get(url: str, timeout: float = 30.0) -> Any:
    with urllib.request.urlopen(url, timeout=timeout) as r:
        raw = r.read()
    try:
        return json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return raw.decode("utf-8", errors="replace")


def _post(url: str, payload: dict, timeout: float = 30.0) -> Any:
    req = urllib.request.Request(
        url, data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def run_live(brief: dict[str, Any], base_url: str = DEFAULT_BASE_URL,
             timeout_s: float = 900.0,
             poll_s: float = 10.0) -> dict[str, Any]:
    """Run one brief through the product path and score the result.

    The result is only scored once the job has SHIPPED. The deliverable
    file appears as soon as the worker writes it, which is before the QC
    has ruled on it; scoring then would measure a draft.
    """
    base = base_url.rstrip("/")
    filename = Path(str(brief.get("output_path") or "")).name
    thread = _post(f"{base}/api/v2/threads", {
        "title": brief.get("title"),
        "brief": brief.get("brief"),
        "deliverable_filename": filename,
    })
    thread_id = thread["id"]
    dispatch = _post(f"{base}/api/v2/threads/{thread_id}/dispatch", {})
    # The dispatch can come back BEFORE the thread is attached to the
    # legacy job -- it answers {"state": "lost", "live": false} with no
    # ids at all. So the ids are taken from the live view, which is
    # authoritative, and the dispatch response is only the fallback.
    company_id = dispatch.get("legacy_company_id") or ""
    task_id = dispatch.get("legacy_task_id") or ""

    deadline = time.time() + timeout_s
    content = ""
    path_used = ""
    state = ""
    polls = 0
    while time.time() < deadline:
        polls += 1
        try:
            live = _get(f"{base}/api/v2/threads/{thread_id}/live")
        except Exception:
            live = {}
        company_id = live.get("legacy_company_id") or company_id
        task_id = live.get("legacy_task_id") or task_id
        state = str(live.get("state") or live.get("legacy_task_state") or "")
        if state in _TERMINAL_BAD:
            break
        # ONLY a finished job is scored.
        #
        # The deliverable file appears as soon as the worker writes it --
        # which is BEFORE the QC has ruled on it. Scoring at that point
        # measures a draft, and a draft the QC has already rejected is
        # exactly the thing the eval must not pass. So the file is
        # fetched only once the job has actually shipped.
        if state in _TERMINAL_OK:
            if company_id and task_id:
                folder = f"jobs/{task_id}"
                try:
                    listing = _get(
                        f"{base}/api/companies/{company_id}"
                        f"/deliverables?path={folder}")
                except Exception:
                    listing = {}
                for entry in (listing.get("files") or []):
                    # The API returns the path RELATIVE TO THE
                    # WORKSPACE, e.g. "jobs/<task>/<file>". It is
                    # already the path we want -- joining it onto the
                    # folder again would ask for a file that does not
                    # exist.
                    raw = str(entry.get("path") or entry.get("name") or "")
                    if not raw.endswith(filename):
                        continue
                    rel = raw if "/" in raw else f"{folder}/{raw}"
                    try:
                        content = _get(
                            f"{base}/api/companies/{company_id}"
                            f"/deliverables/raw?path={rel}")
                    except Exception:
                        content = ""
                    path_used = rel
                    break
            if content:
                break
        time.sleep(poll_s)

    if isinstance(content, bytes):
        content = content.decode("utf-8", errors="replace")
    if state not in _TERMINAL_OK:
        # The job never shipped. That is a failure, and it is NOT the
        # same as a deliverable that failed the rubric: say which.
        return {
            "id": brief.get("id"), "title": brief.get("title"),
            "role": brief.get("role"),
            "scores": {d: 0.0 for d in rubric.DIMENSIONS},
            "total": 0.0, "threshold": 0.8, "passed": False,
            "issues": [f"the job did not ship (state: {state or 'unknown'})"],
            "words": 0, "state": state, "thread_id": thread_id,
            "task_id": task_id,
        }
    result = rubric.score(brief, content or "", path=path_used or filename)
    result["state"] = state
    result["thread_id"] = thread_id
    result["task_id"] = task_id
    return result


# ---- reporting -----------------------------------------------------------

def main() -> int:
    ap = argparse.ArgumentParser(description="Run the agent-corp eval set.")
    ap.add_argument("--mode", choices=("fixture", "live"), default="fixture",
                    help="fixture scores the reference deliverables; live "
                         "runs the briefs through the product path")
    ap.add_argument("--brief", action="append", default=[],
                    help="run only this brief id (repeatable)")
    ap.add_argument("--base-url", default=DEFAULT_BASE_URL,
                    help="the control plane, for --mode live")
    ap.add_argument("--timeout", type=float, default=900.0,
                    help="seconds to wait per brief, for --mode live")
    ap.add_argument("--report", default="",
                    help="write the JSON report to this path")
    ap.add_argument("--json", action="store_true",
                    help="print the report as JSON instead of a table")
    args = ap.parse_args()

    briefs = rubric.load_briefs()
    if args.brief:
        wanted = set(args.brief)
        briefs = [b for b in briefs if b.get("id") in wanted]
        if not briefs:
            print(f"no brief matched {sorted(wanted)}", file=sys.stderr)
            return 2

    if args.mode == "fixture":
        results = run_fixture(briefs)
    else:
        results = []
        for brief in briefs:
            print(f"running {brief['id']} ...", flush=True)
            try:
                results.append(run_live(brief, base_url=args.base_url,
                                         timeout_s=args.timeout))
            except Exception as e:  # noqa: BLE001
                results.append({
                    "id": brief.get("id"), "title": brief.get("title"),
                    "role": brief.get("role"),
                    "scores": {d: 0.0 for d in rubric.DIMENSIONS},
                    "total": 0.0, "threshold": 0.8, "passed": False,
                    "issues": [f"the run failed: {e}"], "words": 0,
                })

    summary = rubric.aggregate(results)
    if args.json:
        print(json.dumps({"summary": summary, "results": results}, indent=2))
    else:
        print(rubric.format_report(results, summary))

    if args.report:
        Path(args.report).write_text(
            json.dumps({"summary": summary, "results": results}, indent=2),
            encoding="utf-8")
        print(f"\nreport written to {args.report}")

    if args.mode == "fixture":
        # The fixture mode asserts the RUBRIC: every reference
        # deliverable must pass its own brief. A failure here means the
        # rubric is unsatisfiable or the scorer is wrong -- not that the
        # model did badly.
        failed = [r["id"] for r in results if not r["passed"]]
        if failed:
            print(f"\nFAILED: {len(failed)} brief(s) whose reference "
                  f"deliverable does not pass its own rubric: {failed}",
                  file=sys.stderr)
            return 1
        print(f"\nall {summary['briefs']} reference deliverables pass their "
              f"own rubric")
    else:
        failed = [r["id"] for r in results if not r["passed"]]
        if failed:
            print(f"\nFAILED: {len(failed)} brief(s) below the threshold: "
                  f"{failed}", file=sys.stderr)
            return 1
        print(f"\nall {summary['briefs']} briefs passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
