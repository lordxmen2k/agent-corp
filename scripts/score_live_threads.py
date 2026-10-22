"""Score a live eval run from the control plane's own state.

Why this exists
---------------
``evals/run_eval.py`` writes its report only after the LAST brief
finishes. A 20-brief live run takes hours, and a runner that dies at
brief 19 takes the report with it -- along with the only record of what
the other 19 produced.

This script does not depend on the runner at all. It reads the threads
the run created, fetches the deliverable each one shipped, and scores
it with the same rubric. It is a reconstruction, not a replacement: the
runner's report is authoritative when it exists, and this exists so that
a dead runner does not also destroy the evidence.

Matching a brief to its thread
------------------------------
A thread records the brief's title, so the title identifies the brief.
``--since`` bounds the run window, because the same brief has been run
more than once. When more than one thread matches a brief inside the
window, the NEWEST wins -- that is the one this run created.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.request
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
EVALS = REPO_ROOT / "evals"
sys.path.insert(0, str(EVALS))

import rubric  # noqa: E402

DEFAULT_BASE_URL = "http://localhost:8080"

_TERMINAL_OK = ("delivered", "completed", "done")
_TERMINAL_BAD = ("failed", "declined", "retired", "lost", "cancelled")


def _get(url: str, timeout: float = 30.0) -> Any:
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def _all_threads(base: str, page: int = 100) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    offset = 0
    while True:
        payload = _get(f"{base}/api/v2/threads?limit={page}&offset={offset}")
        batch = payload.get("threads") or payload.get("items") or []
        if not batch:
            break
        out.extend(batch)
        offset += len(batch)
        if len(batch) < page:
            break
    return out


def _created(thread: dict[str, Any]) -> float:
    value = thread.get("created_at")
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str) and value:
        try:
            from datetime import datetime
            return datetime.fromisoformat(
                value.replace("Z", "+00:00")).timestamp()
        except ValueError:
            return 0.0
    return 0.0


def _fetch_deliverable(base: str, company_id: str, task_id: str,
                       filename: str) -> tuple[str, str]:
    """The shipped file's text and its workspace-relative path.

    The live view already carries the file's content, so it is tried
    first; the raw file endpoint is the fallback.
    """
    folder = f"jobs/{task_id}"
    try:
        live = _get(f"{base}/api/v2/threads/"
                    f"{task_id and ''}").get("files", [])
    except Exception:  # noqa: BLE001
        live = []
    for entry in live:
        raw = str(entry.get("path") or entry.get("name") or "")
        if raw.endswith(filename):
            return str(entry.get("content") or ""), raw
    try:
        listing = _get(f"{base}/api/companies/{company_id}"
                       f"/deliverables?path={folder}")
    except Exception:  # noqa: BLE001
        return "", ""
    for entry in (listing.get("files") or []):
        raw = str(entry.get("path") or entry.get("name") or "")
        if not raw.endswith(filename):
            continue
        rel = raw if "/" in raw else f"{folder}/{raw}"
        try:
            content = _get(f"{base}/api/companies/{company_id}"
                           f"/deliverables/raw?path={rel}")
        except Exception:  # noqa: BLE001
            content = ""
        if isinstance(content, bytes):
            content = content.decode("utf-8", errors="replace")
        return str(content), rel
    return "", ""


def _deliverable_from_live(base: str, thread_id: str,
                           filename: str) -> tuple[str, str]:
    try:
        live = _get(f"{base}/api/v2/threads/{thread_id}/live")
    except Exception:  # noqa: BLE001
        return "", ""
    for entry in (live.get("deliverables") or []):
        name = str(entry.get("name") or "")
        path = str(entry.get("path") or "")
        if name == filename or path.endswith(filename):
            content = entry.get("content")
            if content:
                return str(content), path
    return "", ""


def main() -> int:
    ap = argparse.ArgumentParser(
        description="Score a live eval run from the control plane's state.")
    ap.add_argument("--base-url", default=DEFAULT_BASE_URL)
    ap.add_argument("--since", type=float, default=0.0,
                    help="unix epoch; only threads created after it count")
    ap.add_argument("--report", default="",
                    help="write the JSON report to this path")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    base = args.base_url.rstrip("/")
    briefs = rubric.load_briefs()
    threads = _all_threads(base)

    # Newest thread per brief title, inside the run window.
    index: dict[str, dict[str, Any]] = {}
    for th in threads:
        if _created(th) < args.since:
            continue
        title = str(th.get("title") or "")
        if not title:
            continue
        prev = index.get(title)
        if prev is None or _created(th) >= _created(prev):
            index[title] = th

    results: list[dict[str, Any]] = []
    for brief in briefs:
        fname = Path(str(brief.get("output_path") or "")).name
        th = index.get(str(brief.get("title") or ""))
        threshold = float(brief.get("pass_threshold",
                                    rubric.DEFAULT_PASS_THRESHOLD))
        if th is None:
            results.append({
                "id": brief.get("id"), "title": brief.get("title"),
                "role": brief.get("role"),
                "scores": {d: 0.0 for d in rubric.DIMENSIONS},
                "total": 0.0, "threshold": threshold, "passed": False,
                "issues": ["the brief was never dispatched in this run"],
                "words": 0, "state": "not_started",
                "thread_id": "", "task_id": "",
                "timed_out": False, "attached": False,
            })
            continue

        thread_id = str(th.get("id"))
        try:
            live = _get(f"{base}/api/v2/threads/{thread_id}/live")
        except Exception as e:  # noqa: BLE001
            live = {"error": str(e)}
        company_id = str(live.get("legacy_company_id") or "")
        task_id = str(live.get("legacy_task_id") or th.get("legacy_job_id") or "")
        thread_state = str(live.get("state") or "")
        task_state = str(live.get("legacy_task_state") or "")
        shipped = task_state in _TERMINAL_OK or thread_state in _TERMINAL_OK

        content, path_used = _deliverable_from_live(base, thread_id, fname)
        if not content and company_id and task_id:
            content, path_used = _fetch_deliverable(
                base, company_id, task_id, fname)

        if shipped and content:
            result = rubric.score(brief, content, path=path_used or fname)
        else:
            state = task_state or thread_state or "unknown"
            result = {
                "id": brief.get("id"), "title": brief.get("title"),
                "role": brief.get("role"),
                "scores": {d: 0.0 for d in rubric.DIMENSIONS},
                "total": 0.0, "threshold": threshold, "passed": False,
                "issues": [f"the job did not ship (state: {state})"],
                "words": 0, "state": state,
            }
        result["thread_id"] = thread_id
        result["task_id"] = task_id
        result["timed_out"] = not shipped
        result["attached"] = False
        results.append(result)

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
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
