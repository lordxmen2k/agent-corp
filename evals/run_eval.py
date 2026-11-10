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
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

import rubric  # noqa: E402

DEFAULT_BASE_URL = "http://localhost:8080"

# How long a real job takes.
#
# Measured from the company task history (seconds from the first state
# change to the last): 397, 489, 720, 766, 847, 1041, 1434, 1732 for the
# nine jobs that shipped. A job that goes through a QC rejection and a
# revision runs longer still -- the second Acme job was still working at
# 1400 s.
#
# The old default of 900 s was SHORTER THAN FOUR OF THE NINE DELIVERED
# JOBS, so the live mode reported "the job did not ship" for jobs that
# were merely still working. A timeout that is shorter than the thing it
# measures does not measure it. The default now covers a real job.
DEFAULT_LIVE_TIMEOUT = 3600.0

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
        # v2.2.55: a SET deliverable is scored on the whole reference
        # folder, not on the entry point alone.
        files = rubric.expected_files(brief)
        if files is not None:
            content = path.read_text(encoding="utf-8", errors="replace")
            results.append(rubric.score(brief, content, path=str(path),
                                         files=files))
            continue
        results.append(rubric.score_file(brief, path))
    return results


# ---- live mode -----------------------------------------------------------

def _api_key() -> str:
    """The control plane's API key, if one is configured.

    v2.2.103. The control plane refuses an unkeyed request on every
    ``/api`` route once a key is configured (that is the "authentication
    by default, not by configuration" gap that was closed). The live eval
    runner was still calling the API with no key at all, so it could
    only ever work against a deployment with no key -- which is not the
    deployment a customer runs.

    Three sources, in the order the product itself uses them: the
    environment, the key file, and the repo's secrets file. The key is
    never printed.
    """
    key = str(os.environ.get("AGENT_CORP_API_KEY") or "").strip()
    if key:
        return key
    key_file = str(os.environ.get("AGENT_CORP_API_KEY_FILE") or "").strip()
    if key_file:
        try:
            for line in Path(key_file).read_text(encoding="utf-8").splitlines():
                if line.strip().startswith("AGENT_CORP_API_KEY="):
                    return line.split("=", 1)[1].strip().strip("'\"")
        except OSError:
            pass
    secrets = Path(__file__).resolve().parents[1] / "config" / "secrets.env"
    try:
        for line in secrets.read_text(encoding="utf-8").splitlines():
            if line.strip().startswith("AGENT_CORP_API_KEY="):
                return line.split("=", 1)[1].strip().strip("'\"")
    except OSError:
        pass
    return ""


def _auth_headers() -> dict[str, str]:
    key = _api_key()
    return {"X-API-Key": key} if key else {}


def _get(url: str, timeout: float = 30.0) -> Any:
    req = urllib.request.Request(url, method="GET")
    for name, value in _auth_headers().items():
        req.add_header(name, value)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read()
    try:
        return json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return raw.decode("utf-8", errors="replace")


def _post(url: str, payload: dict, timeout: float = 30.0) -> Any:
    headers = {"Content-Type": "application/json"}
    headers.update(_auth_headers())
    req = urllib.request.Request(
        url, data=json.dumps(payload).encode(),
        headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def _dispatch(brief: dict[str, Any], base: str) -> tuple[str, dict[str, Any]]:
    """Open a thread and dispatch it through the product path.

    Returns the thread id and the dispatch response. The dispatch can
    come back BEFORE the thread is attached to the legacy job -- it
    answers ``{"state": "lost", "live": false}`` with no ids at all -- so
    the ids are taken from the live view, which is authoritative, and the
    dispatch response is only the fallback.
    """
    filename = Path(str(brief.get("output_path") or "")).name
    thread = _post(f"{base}/api/v2/threads", {
        "title": brief.get("title"),
        "brief": brief.get("brief"),
        "deliverable_filename": filename,
        # v2.2.276: the job is opened with the bar it will be judged
        # against, so the PRODUCT's promise and the harness's mark are
        # the same number and the two can never disagree. The bar
        # itself is the product's feature (it defaults to 0.90 and the
        # customer may change it before the job is submitted); the eval
        # simply sets it to the threshold it has always used, so the
        # scores stay comparable with every earlier run.
        "quality_bar": float(brief.get("pass_threshold",
                                        rubric.DEFAULT_PASS_THRESHOLD)),
    })
    thread_id = thread["id"]
    dispatch = _post(f"{base}/api/v2/threads/{thread_id}/dispatch", {})
    return thread_id, dispatch


def _fetch_deliverable(base: str, company_id: str, task_id: str,
                       filename: str,
                       want_files: list[str] | None = None
                       ) -> tuple[str, str, dict[str, str]]:
    """Fetch the shipped deliverable for a job.

    Returns ``(content, path, files)``.

    ``files`` is the WHOLE deliverable when the brief names the files of
    a set deliverable -- a landing page is index.html AND styles.css
    AND app.js, and a rubric that only ever sees the entry point is a
    rubric that cannot tell a page from a paragraph. It is a mapping of
    file name to content.
    """
    folder = f"jobs/{task_id}"
    try:
        listing = _get(f"{base}/api/companies/{company_id}"
                       f"/deliverables?path={folder}")
    except Exception:
        return "", "", {}
    entries = listing.get("files") or []

    def _read(rel: str) -> str:
        try:
            body = _get(f"{base}/api/companies/{company_id}"
                        f"/deliverables/raw?path={rel}")
        except Exception:
            return ""
        if isinstance(body, bytes):
            body = body.decode("utf-8", errors="replace")
        return str(body)

    files: dict[str, str] = {}
    if want_files:
        for want in want_files:
            want = str(want).lstrip("./")
            for entry in entries:
                raw = str(entry.get("path") or entry.get("name") or "")
                if raw == want or raw.endswith("/" + want):
                    rel = raw if "/" in raw else f"{folder}/{raw}"
                    files[want] = _read(rel)
                    break

    for entry in entries:
        # The API returns the path RELATIVE TO THE WORKSPACE, e.g.
        # "jobs/<task>/<file>". It is already the path we want -- joining
        # it onto the folder again would ask for a file that does not
        # exist.
        raw = str(entry.get("path") or entry.get("name") or "")
        if not raw.endswith(filename):
            continue
        rel = raw if "/" in raw else f"{folder}/{raw}"
        content = _read(rel)
        return content, rel, files
    return "", "", files


def run_live(brief: dict[str, Any], base_url: str = DEFAULT_BASE_URL,
             timeout_s: float = DEFAULT_LIVE_TIMEOUT,
             poll_s: float = 10.0,
             thread_id: str = "") -> dict[str, Any]:
    """Run one brief through the product path and score the result.

    The result is only scored once the job has SHIPPED. The deliverable
    file appears as soon as the worker writes it, which is before the QC
    has ruled on it; scoring then would measure a draft.

    ``thread_id`` attaches to a job that was ALREADY dispatched instead of
    opening a new one. A real job can outlive the runner's patience (or
    the operator's terminal), and re-dispatching it would waste a job to
    measure a job that already exists.
    """
    base = base_url.rstrip("/")
    filename = Path(str(brief.get("output_path") or "")).name
    company_id = ""
    task_id = ""
    if thread_id:
        attached = True
    else:
        attached = False
        thread_id, dispatch = _dispatch(brief, base)
        company_id = dispatch.get("legacy_company_id") or ""
        task_id = dispatch.get("legacy_task_id") or ""

    deadline = time.time() + timeout_s
    content = ""
    path_used = ""
    files: dict[str, str] = {}
    state = ""
    polls = 0
    # v2.2.55: a brief that names the files of a set deliverable is
    # scored on the WHOLE set, not on the entry point alone.
    want_files = list((brief.get("rubric") or {}).get("required_files") or [])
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
                content, path_used, files = _fetch_deliverable(
                    base, company_id, task_id, filename, want_files)
            if content:
                break
        time.sleep(poll_s)

    if isinstance(content, bytes):
        content = content.decode("utf-8", errors="replace")
    if state not in _TERMINAL_OK:
        # The job never shipped. That is a failure, and it is NOT the
        # same as a deliverable that failed the rubric: say which.
        #
        # "We ran out of patience" and "the job died" are different
        # findings and must not be reported as the same one.
        timed_out = state not in _TERMINAL_BAD
        if timed_out:
            issue = (f"the job did not ship before the {timeout_s:.0f}s "
                     f"timeout; last state: {state or 'unknown'}")
        else:
            issue = f"the job did not ship (state: {state})"
        return {
            "id": brief.get("id"), "title": brief.get("title"),
            "role": brief.get("role"),
            "scores": {d: 0.0 for d in rubric.DIMENSIONS},
            "total": 0.0, "threshold": 0.8, "passed": False,
            "issues": [issue], "words": 0, "state": state,
            "thread_id": thread_id, "task_id": task_id,
            "timed_out": timed_out, "attached": attached,
        }
    # The path handed to the rubric is the path of the file that WAS
    # delivered -- or nothing, when nothing was delivered. Handing it
    # the EXPECTED name when the file is missing would make the
    # contract gate pass on a job that shipped no file at all, which
    # is the one thing the gate exists to catch. The baseline harness
    # (evals/baseline.py) and the product's own score endpoint
    # (control-plane/app/v2_api.py) use this same rule: one rule, one
    # number, wherever the work was judged.
    result = rubric.score(brief, content or "", path=path_used or None,
                           files=files or None)
    result["state"] = state
    result["thread_id"] = thread_id
    result["task_id"] = task_id
    result["timed_out"] = False
    result["attached"] = attached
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
    ap.add_argument("--timeout", type=float, default=DEFAULT_LIVE_TIMEOUT,
                    help="seconds to wait per brief, for --mode live")
    ap.add_argument("--attach", default="",
                    help="for --mode live: score a thread that was already "
                         "dispatched instead of opening a new one")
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
                                         timeout_s=args.timeout,
                                         thread_id=args.attach))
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
