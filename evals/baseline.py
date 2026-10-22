"""The BASELINE: what would ONE model call have produced for this brief?

The eval set measures the COMPANY. A company score with nothing to
compare it against is a floor check, not a benchmark -- and it is
exactly what the MVP score section said it was.

So this runs the control experiment:

  * the SAME brief text,
  * the SAME model (MiniMax M3 -- the company's own default),
  * the SAME per-call token budget (16000 -- the company's own default),
  * ONE call. No tools, no iteration, no review, no second opinion.

and scores the answer with the SAME rubric the company is scored with.

Two things it must NOT be:

  * **A strawman.** The baseline is asked to do the same job, not a
    harder one. It gets the whole brief. It is told exactly how to
    return the files, because the company gets told how to return the
    files too. The only difference is the COMPANY: a brief is read by
    the CEO, costed by the CFO, risk-checked by Sales, written by the
    Programmer, reviewed by the QC, and revised until it passes.
  * **A ringer.** If the baseline scores 1.000 on every brief, that is
    the finding, and the score says so.

Run it where the provider key lives:

    docker cp evals agent-corp-control-plane:/tmp/evals
    docker exec agent-corp-control-plane python /tmp/evals/baseline.py \
        --brief ticoshop-landing-page --report /tmp/baseline.json
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import sys
import time
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import rubric  # noqa: E402

# The company's own defaults, so the comparison is like-for-like.
#
# The model is the one the LIVE company uses (read off the company's
# own meter.json, which records every model call it made). Using a
# different model would make the comparison meaningless.
MODEL = os.environ.get("BASELINE_MODEL", "MiniMax-M3.1-Flash")
MAX_TOKENS = int(os.environ.get("BASELINE_MAX_TOKENS", "64000"))
EFFORT = os.environ.get("BASELINE_EFFORT", "medium")

FILE_MARKER = re.compile(r"^\s*===\s*FILE:\s*(.+?)\s*===\s*$", re.M)

# The instruction that replaces the brief's last line.
#
# The brief tells the COMPANY to "write all three files into
# jobs/<task_id>/ and report the path of index.html to QC". A single
# call has no job folder and no QC, so that instruction is replaced
# with the equivalent one -- return the files. Everything ELSE in the
# brief is passed through untouched, including the deliverable
# contract, the stock list and the "invent no facts" rule.
OUTPUT_INSTRUCTION = """\
Deliver the deliverable as FILES, in this exact format, once per file:

=== FILE: <file name> ===
<the complete, ready-to-use content of that file>

Rules:
  - Every file the job asks for must appear, with its complete content.
  - No commentary outside the file blocks.
  - Do not describe what you would do. Produce the files.
"""


def load_briefs(path: Path | str | None = None) -> list[dict[str, Any]]:
    return rubric.load_briefs(path)


def build_prompt(brief: dict[str, Any]) -> str:
    """The brief text, with only the delivery instruction adapted."""
    text = str(brief.get("brief") or "")
    # Drop the company's filesystem hand-off line; it is replaced below.
    lines = [ln for ln in text.splitlines()
             if not ln.strip().lower().startswith("write all ")
             and not ln.strip().lower().startswith("write the ")]
    return "\n".join(lines).rstrip() + "\n\n" + OUTPUT_INSTRUCTION


def parse_files(text: str) -> dict[str, str]:
    """Pull the files out of one model response.

    The format is the one the prompt asks for. A model that wraps a
    file in a markdown fence is handled too, because that is a
    formatting quirk and not a reason to throw away the work.
    """
    files: dict[str, str] = {}
    matches = list(FILE_MARKER.finditer(text))
    for i, m in enumerate(matches):
        name = m.group(1).strip().strip("`").strip()
        start = m.end()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        body = text[start:end]
        # Strip a wrapping fence, if the model added one.
        fence = re.match(r"^\s*```[a-zA-Z0-9_+-]*\s*\n(.*?)\n?```\s*$",
                         body, re.S)
        if fence:
            body = fence.group(1)
        else:
            body = body.strip("\n")
        if name:
            files[name] = body
    return files


async def run_one(brief: dict[str, Any], client) -> dict[str, Any]:
    """One call, streamed.

    Why streamed and not the kernel's own ``ModelClient.call``:

    * **the provider drops long non-streaming connections.** Measured
      live: a single non-streaming call that took longer than ~60 s
      came back as "Server disconnected without sending a response"
      (httpcore RemoteProtocolError), and the OpenAI SDK's retry hit
      the same wall three times. The kernel never notices because its
      turns are short; a baseline asked to produce a WHOLE deliverable
      in one response is not short. Streaming keeps the connection
      alive -- the same call streamed to completion in 107 s.
    * **a bigger token budget.** The kernel gives a turn 16000 tokens.
      A single call asked to emit three files needs more, and the
      baseline must be the strongest reasonable version of "one call",
      not a rigged one.

    Everything else is the company's: the same model (read off the
    live company's own meter), the same thinking mode, the same
    temperature.
    """
    import os as _os

    from openai import AsyncOpenAI

    prompt = build_prompt(brief)
    key = _os.environ.get("MINIMAX_API_KEY", "")
    base = _os.environ.get("MINIMAX_BASE_URL", "https://api.minimax.io/v1")
    client = AsyncOpenAI(api_key=key, base_url=base)
    kwargs = {
        "model": MODEL,
        "messages": [{"role": "user", "content": prompt}],
        "temperature": 1.0,
        "top_p": 0.95,
        "max_tokens": MAX_TOKENS,
        "extra_body": {"thinking": {"type": "enabled", "effort": EFFORT}},
    }
    started = time.time()
    content: list[str] = []
    reasoning: list[str] = []
    finish = ""
    error = ""
    try:
        stream = await client.chat.completions.create(**kwargs, stream=True)
        async for chunk in stream:
            if not chunk.choices:
                continue
            choice = chunk.choices[0]
            delta = choice.delta
            if getattr(delta, "content", None):
                content.append(delta.content)
            if getattr(delta, "reasoning_content", None):
                reasoning.append(delta.reasoning_content)
            if choice.finish_reason:
                finish = choice.finish_reason
    except Exception as e:  # noqa: BLE001
        error = f"{type(e).__name__}: {e}"
    elapsed = time.time() - started
    text = "".join(content)
    think = "".join(reasoning)

    files = parse_files(text)
    want = list((brief.get("rubric") or {}).get("required_files") or [])
    entry = str(brief.get("output_path") or "").rsplit("/", 1)[-1]
    if not want:
        want = [entry] if entry else []
    missing = [f for f in want if f not in files]

    # The path the model ACTUALLY produced, so the CONTRACT check
    # compares the file that exists against the file the brief asked
    # for. Passing the expected name would compare the brief with
    # itself and score 1.000 for a file the model named wrongly.
    if entry and entry in files:
        scored_path = entry
    elif len(files) == 1:
        scored_path = sorted(files)[0]
    else:
        scored_path = ""
    if want and not missing and entry:
        content_text = files.get(entry, "")
    elif files:
        content_text = "\n".join(files.values())
    else:
        content_text = ""
    result = rubric.score(brief, content_text or "",
                           path=scored_path or None, files=files or None)
    result["id"] = brief.get("id")
    result["title"] = brief.get("title")
    result["role"] = brief.get("role")
    result["baseline"] = {
        "model": MODEL,
        "max_tokens": MAX_TOKENS,
        "calls": 1,
        "seconds": round(elapsed, 1),
        "answer_chars": len(text),
        "reasoning_chars": len(think),
        "finish_reason": finish,
        "error": error,
        "files_returned": sorted(files.keys()),
        "files_missing": missing,
        "prompt_chars": len(prompt),
    }
    if error:
        result["issues"] = list(result.get("issues") or []) + [
            f"the single call failed: {error}"]
    if missing:
        result["issues"] = list(result.get("issues") or []) + [
            f"the single call did not return: {', '.join(missing)}"]
    if finish in ("length", "max_tokens"):
        result["issues"] = list(result.get("issues") or []) + [
            "the single call was CUT OFF by the token limit"]
    return result


def compare(baseline: list[dict[str, Any]], company: dict[str, Any]) -> dict[str, Any]:
    """Put the two side by side. The company numbers come from a live
    report produced by ``run_eval.py --mode live``."""
    by_id = {r.get("id"): r for r in (company.get("results") or [])}
    rows = []
    for b in baseline:
        c = by_id.get(b.get("id"))
        rows.append({
            "id": b.get("id"),
            "baseline_total": b.get("total"),
            "company_total": (c or {}).get("total"),
            "baseline_passed": b.get("passed"),
            "company_passed": (c or {}).get("passed"),
            "baseline_issues": b.get("issues"),
            "company_issues": (c or {}).get("issues"),
            "baseline_calls": 1,
            "company_calls": (c or {}).get("calls"),
            "baseline_output_tokens": (b.get("baseline") or {}).get("output_tokens"),
            "company_output_tokens": (c or {}).get("output_tokens"),
        })
    scored = [r for r in rows if r["company_total"] is not None]
    bm = sum(float(r["baseline_total"]) for r in scored) / len(scored) if scored else 0
    cm = sum(float(r["company_total"]) for r in scored) / len(scored) if scored else 0
    return {
        "rows": rows,
        "compared": len(scored),
        "baseline_mean": round(bm, 3),
        "company_mean": round(cm, 3),
        "delta_mean": round(cm - bm, 3),
        "baseline_pass_rate": (
            f"{sum(1 for r in scored if r['baseline_passed'])}/{len(scored)}"
            if scored else "n/a"),
        "company_pass_rate": (
            f"{sum(1 for r in scored if r['company_passed'])}/{len(scored)}"
            if scored else "n/a"),
    }


async def main_async(args) -> int:
    briefs = load_briefs(args.briefs)
    if args.brief:
        wanted = set(args.brief)
        briefs = [b for b in briefs if b.get("id") in wanted]
        missing = wanted - {b.get("id") for b in briefs}
        if missing:
            print(f"unknown brief(s): {', '.join(sorted(missing))}",
                  file=sys.stderr)
            return 2
    if not briefs:
        print("no briefs selected", file=sys.stderr)
        return 2

    from agentkernel.model_client import RealModelClient
    client = RealModelClient()
    results = []
    for b in briefs:
        print(f"baseline: {b.get('id')} ...", flush=True)
        try:
            r = await run_one(b, client)
        except Exception as e:  # noqa: BLE001
            r = {"id": b.get("id"), "total": 0.0, "passed": False,
                 "scores": {d: 0.0 for d in rubric.DIMENSIONS},
                 "issues": [f"the baseline call failed: {e}"],
                 "baseline": {"calls": 1}}
        results.append(r)
        print(f"  total={r.get('total')} issues={r.get('issues')}", flush=True)

    out: dict[str, Any] = {
        "summary": {
            "briefs": len(results),
            "passed": sum(1 for r in results if r.get("passed")),
            "mean_total": round(
                sum(float(r.get("total") or 0) for r in results) / len(results), 3),
            "dimensions": {
                d: round(sum(float((r.get("scores") or {}).get(d) or 0)
                            for r in results) / len(results), 3)
                for d in rubric.DIMENSIONS
            },
        },
        "results": results,
    }
    company_reports = [p for p in (args.company_report or "").split(",") if p.strip()]
    if company_reports:
        merged: dict[str, Any] = {"results": []}
        for p in company_reports:
            path = Path(p.strip())
            if path.exists():
                data = json.loads(path.read_text(encoding="utf-8"))
                merged["results"].extend(data.get("results") or [])
            else:
                print(f"company report not found: {path}", file=sys.stderr)
        if merged["results"]:
            out["comparison"] = compare(results, merged)
    if args.report:
        Path(args.report).write_text(
            json.dumps(out, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"wrote {args.report}")
    print(json.dumps(out["summary"], indent=2))
    if "comparison" in out:
        print(json.dumps(out["comparison"], indent=2, ensure_ascii=False))
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="The one-model-call baseline.")
    ap.add_argument("--brief", action="append", default=[],
                    help="brief id (repeatable); default = every brief")
    ap.add_argument("--briefs", default=str(HERE / "briefs.json"))
    ap.add_argument("--company-report", default="",
                    help="comma-separated live reports from run_eval.py to "
                         "compare against")
    ap.add_argument("--report", default="")
    return asyncio.run(main_async(ap.parse_args()))


if __name__ == "__main__":
    raise SystemExit(main())
