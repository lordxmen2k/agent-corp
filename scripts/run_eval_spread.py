#!/usr/bin/env python3
"""Measure the SPREAD of the eval set.

Why this tool exists
--------------------
Nineteen of the twenty live eval jobs scored exactly 1.000, so the mean
(about 0.99) said "nothing is broken" and nothing else. A set where every
score is the SAME cannot tell a good result from a great one, so it cannot
rank, it cannot calibrate a threshold, and it cannot detect a regression.
It is a FLOOR CHECK.

The five discriminating briefs (the ones that declare constraints) are
meant to have spread. This tool is the MEASUREMENT: it runs the set
against real agent output and reports the spread -- the count, the mean,
the minimum, the maximum, the spread (max - min), the standard deviation
and a histogram -- so "this set can rank" is a number and not an opinion.

Two modes, and the difference is the whole point
------------------------------------------------
``--dry-run``  Scores the reference deliverables under ``evals/expected/``.
               No agent, no network, no key, no tokens. This checks the
               MEASUREMENT and not the model. The report says which mode
               produced it, in every mode, because a number from one mode
               presented as a number from the other is worse than no
               number at all.

live           Runs the briefs through a real agent path and scores what
               actually came out. Two engines:

               ``model``    One real model call per brief, through the
                            kernel's own model client
                            (``agentkernel.model_client.RealModelClient``),
                            so the provider routing and the key handling
                            are the kernel's and not a second copy of them.
               ``company``  The real product path: a thread, a dispatch,
                            the company, the deliverable -- the same path
                            ``evals/run_eval.py --mode live`` drives.

Cost control: ``--briefs N`` (the first N), ``--brief ID`` (repeatable)
and ``--discriminating`` (only the briefs that declare constraints). The
report prints how many briefs ran and how many tokens were spent.

    python scripts/run_eval_spread.py --dry-run
    python scripts/run_eval_spread.py --briefs 5 --provider openai --model gpt-4o
    python scripts/run_eval_spread.py --discriminating --provider openai --model gpt-4o

The scoring maths is NOT re-implemented here: every number comes from
``evals/rubric.py``, which is the one implementation of the rules.
"""
from __future__ import annotations

import argparse
import asyncio
import importlib.util
import json
import os
import re
import statistics
import sys
import time
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
EVALS_DIR = REPO_ROOT / "evals"
KERNEL_DIR = REPO_ROOT / "agentkernel"
for _p in (str(EVALS_DIR), str(KERNEL_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)


def _load(name: str, path: Path):
    """Load a module from a path, the way the kernel's harness does.

    The names are qualified so that a module called ``baseline`` or
    ``run_eval`` sitting somewhere else on the path cannot be picked up
    by mistake: this tool must use THIS repo's fixture runner and THIS
    repo's file-block format.
    """
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


import rubric  # noqa: E402

baseline = _load("eval_baseline", EVALS_DIR / "baseline.py")
run_eval = _load("eval_run_eval", EVALS_DIR / "run_eval.py")

# The rubric's total is a weighted sum of fractions, so the best a
# deliverable can score is 1.0. It is stated in the report next to every
# score, because "0.86" means nothing without it.
MAX_SCORE = 1.0

# The env var each provider's key lives in -- the kernel's convention,
# read off ``agentkernel.model_client.RealModelClient._key``.
PROVIDER_ENV = {
    "openai": "OPENAI_API_KEY",
    "anthropic": "ANTHROPIC_API_KEY",
    "google": "GOOGLE_API_KEY",
    "minimax": "MINIMAX_API_KEY",
}

# The cheap key this repo is run with. It is read, never printed: the
# report names the SOURCE of a key, never its value.
DEFAULT_KEY_FILE = Path(
    r"G:\Projects\Agent_Corporation\Backup\Open_AI_API_Key.txt")

# The company's own hand-off clause ("write all three files into
# jobs/<task_id>/ and report the path of index.html to QC") is about the
# company's filesystem, not about the model: a single call has no job
# folder and no QC. The clause is REPLACED, not deleted -- the rest of
# the brief is passed through untouched, the facts, the contract and the
# requirements included.
#
# It is matched as a CLAUSE and not as a line: two briefs end with
# "At least 300 words. Write the finished file to jobs/<task_id>/... and
# report that exact path to QC.", and the "At least 300 words" is a
# requirement the model has to see.
_HANDOFF = re.compile(
    r"\bWrite\b[^\n]*?jobs/[^\n]*?QC\.[ \t]*", re.I)

# A key is a single token on a line. The file this repo uses holds one.
_KEY_LINE = re.compile(r"^[A-Za-z0-9_\-\.]{20,}$")


# ---- brief selection -----------------------------------------------------

def declares_constraints(brief: dict[str, Any]) -> bool:
    """Does this brief declare constraint checks?

    The five discriminating briefs do; the other twenty-three do not,
    and a brief that declares none is scored exactly as it was before
    the constraints dimension existed.
    """
    checks = brief.get("rubric") or {}
    return any(checks.get(key) for key in rubric.CONSTRAINT_KEYS)


def select_briefs(briefs: list[dict[str, Any]],
                   brief_ids: list[str] | None = None,
                   max_briefs: int | None = None,
                   only_discriminating: bool = False) -> list[dict[str, Any]]:
    """The briefs to run: the named ones, the first N, or the
    discriminating ones."""
    out = list(briefs)
    if only_discriminating:
        out = [b for b in out if declares_constraints(b)]
    if brief_ids:
        wanted = {str(b) for b in brief_ids}
        known = {str(b.get("id")) for b in out}
        missing = wanted - known
        if missing:
            raise ValueError(
                "no such brief(s): " + ", ".join(sorted(missing)))
        out = [b for b in out if str(b.get("id")) in wanted]
    if max_briefs is not None:
        if max_briefs < 0:
            raise ValueError("--briefs cannot be negative")
        out = out[:max_briefs]
    return out


# ---- the model path ------------------------------------------------------

def required_file_names(brief: dict[str, Any]) -> list[str]:
    """The file names the deliverable must have.

    A set brief names them in its rubric; a document brief's file is the
    one its output path names. The company tells the worker this too --
    the dispatch carries the deliverable filename -- so asking the model
    for the same names is like-for-like, not a hint.
    """
    names = [str(n) for n in
             ((brief.get("rubric") or {}).get("required_files") or [])]
    if not names:
        entry = Path(str(brief.get("output_path") or "")).name
        names = [entry] if entry else []
    return names


def file_instruction(brief: dict[str, Any]) -> str:
    """How the model is asked to return the deliverable.

    The format is the one ``evals/baseline.py`` parses (``=== FILE: ... ===``),
    so there is one format and one parser.
    """
    names = ", ".join(required_file_names(brief)) or "the file the brief names"
    return (
        "Deliver the deliverable as FILES, in this exact format, once per "
        "file:\n"
        "\n"
        "=== FILE: <file name> ===\n"
        "<the complete, ready-to-use content of that file>\n"
        "\n"
        "Rules:\n"
        f"  - These EXACT file names are required: {names}\n"
        "  - Every one of them must appear, with its complete content.\n"
        "  - No commentary outside the file blocks.\n"
        "  - Do not describe what you would do. Produce the files.\n"
    )


def build_prompt(brief: dict[str, Any]) -> str:
    """The brief text, with only the hand-off clause adapted."""
    text = str(brief.get("brief") or "")
    lines = [_HANDOFF.sub("", ln).rstrip() for ln in text.splitlines()]
    return "\n".join(lines).rstrip() + "\n\n" + file_instruction(brief)


def score_model_output(brief: dict[str, Any],
                       files: dict[str, str]) -> dict[str, Any]:
    """Score what the model returned, with the rubric.

    The path that is scored is the path the model ACTUALLY produced, so
    the contract check compares the file that exists against the file
    the brief asked for -- passing the expected name would compare the
    brief with itself and score 1.000 for a file named wrongly.
    """
    entry = Path(str(brief.get("output_path") or "")).name
    want = required_file_names(brief)
    missing = [w for w in want if w not in files]

    if entry and entry in files:
        scored_path = entry
    elif len(files) == 1:
        scored_path = sorted(files)[0]
    else:
        scored_path = ""

    if want and not missing and entry:
        content = files.get(entry, "")
    elif files:
        content = "\n".join(files.values())
    else:
        content = ""

    result = rubric.score(brief, content or "",
                           path=scored_path or None,
                           files=files or None)
    result["id"] = brief.get("id")
    result["title"] = brief.get("title")
    result["role"] = brief.get("role")
    result["meta"] = {
        "files_returned": sorted(files.keys()),
        "files_missing": missing,
    }
    if missing:
        result["issues"] = list(result.get("issues") or []) + [
            "the model did not return: " + ", ".join(missing)]
    if not files:
        result["issues"] = list(result.get("issues") or []) + [
            "the model returned no file blocks at all"]
    return result


def failed_result(brief: dict[str, Any], issue: str,
                  **meta: Any) -> dict[str, Any]:
    """A result for a brief that did not produce a deliverable.

    It has the same shape as a scored one, so the report and the summary
    do not need a second code path for "this one blew up".
    """
    return {
        "id": brief.get("id"),
        "title": brief.get("title"),
        "role": brief.get("role"),
        "scores": {d: 0.0 for d in rubric.DIMENSIONS},
        "gates": {},
        "failed_gates": list(rubric.DIMENSIONS),
        "total": 0.0,
        "threshold": float(brief.get("pass_threshold",
                                     rubric.DEFAULT_PASS_THRESHOLD)),
        "passed": False,
        "issues": [issue],
        "words": 0,
        "meta": dict(meta),
    }


async def run_live_model(briefs: list[dict[str, Any]], model: str,
                         max_tokens: int = 8192,
                         attempts: int = 2,
                         on_progress: Any = None) -> list[dict[str, Any]]:
    """Run every brief through ONE real model call and score the result.

    The call goes through the kernel's model client, so the provider
    routing and the usage numbers are the kernel's.

    A brief whose call failed is recorded as an ERROR and the run
    continues: a dead provider must not look like a zero-scoring
    deliverable. It is also retried once, because a dropped connection
    is a fault of the network and not a measurement of the model.

    An errored brief is EXCLUDED from the spread (see ``summarize``): a
    provider outage is not a quality signal, and scoring it 0.000 would
    put a fake 1.000-wide spread into a report that is supposed to
    measure the quality of what came back.
    """
    from agentkernel.model_client import RealModelClient

    client = RealModelClient()
    results: list[dict[str, Any]] = []
    for brief in briefs:
        brief_id = str(brief.get("id"))
        if on_progress:
            on_progress(f"live: {brief_id} ...", flush=True)
        started = time.time()
        response = None
        last_error = ""
        for attempt in range(max(1, attempts)):
            try:
                response = await client.call(
                    model,
                    [{"role": "user", "content": build_prompt(brief)}],
                    max_tokens=max_tokens,
                    role=str(brief.get("role") or ""),
                )
                break
            except Exception as exc:  # noqa: BLE001
                last_error = f"{type(exc).__name__}: {exc}"
                if attempt + 1 < max(1, attempts):
                    time.sleep(2.0)
        if response is None:
            results.append(failed_result(
                brief,
                f"the model call failed: {last_error}",
                error=True,
                seconds=round(time.time() - started, 1)))
            continue
        elapsed = round(time.time() - started, 1)
        files = baseline.parse_files(getattr(response, "text", "") or "")
        result = score_model_output(brief, files)
        usage = getattr(response, "usage", None)
        result["meta"].update({
            "model": model,
            "seconds": elapsed,
            "finish_reason": getattr(response, "finish_reason", "") or "",
            "input_tokens": int(getattr(usage, "input_tokens", 0) or 0),
            "output_tokens": int(getattr(usage, "output_tokens", 0) or 0),
        })
        if result["meta"]["finish_reason"] in ("length", "max_tokens"):
            result["issues"] = list(result.get("issues") or []) + [
                "the answer was CUT OFF by the token limit"]
        results.append(result)
    return results


def run_live_company(briefs: list[dict[str, Any]], base_url: str,
                      timeout_s: float,
                      on_progress: Any = None,
                      on_result: Any = None) -> list[dict[str, Any]]:
    """Run every brief through the REAL product path.

    A thread, a dispatch, the company, the deliverable -- the path
    ``evals/run_eval.py --mode live`` drives. It needs a running control
    plane and a running company; this is the engine that measures the
    company, not one model call.

    ``on_result`` is called with the results so far after EVERY brief.
    A live run takes tens of minutes per brief, so a report that only
    appears at the end is a report that is lost when the run is cut
    short -- and a measurement that is lost measures nothing.
    """
    results: list[dict[str, Any]] = []
    for brief in briefs:
        brief_id = str(brief.get("id"))
        if on_progress:
            on_progress(f"live: {brief_id} ...", flush=True)
        try:
            result = run_eval.run_live(brief, base_url=base_url,
                                       timeout_s=timeout_s)
        except Exception as exc:  # noqa: BLE001
            result = failed_result(
                brief, f"the job failed: {type(exc).__name__}: {exc}")
        result.setdefault("meta", {})
        results.append(result)
        if on_result:
            try:
                on_result(results)
            except Exception:  # noqa: BLE001
                pass
    return results


# ---- the summary ---------------------------------------------------------

def is_error(result: dict[str, Any]) -> bool:
    """Did this brief produce NO deliverable because the run broke?

    A dropped connection, a provider that refused the key, a job that
    never shipped: those are faults of the RUN, not of the deliverable.
    Scoring them 0.000 would put a fake spread into a report whose whole
    job is to measure a spread.
    """
    return bool((result.get("meta") or {}).get("error"))


def summarize(results: list[dict[str, Any]],
              bins: int = 10) -> dict[str, Any]:
    """The spread of a set of scores.

    ``mean``/``minimum``/``maximum``/``spread`` are the numbers the whole
    tool exists for. ``stdev`` is the POPULATION standard deviation (the
    set is the population, not a sample of one) and is labelled as such
    in the report.

    Briefs that produced no deliverable at all (the run broke) are
    EXCLUDED from the spread and counted separately. They are still
    rows in the report and they are still failures.
    """
    rows = list(results)
    errored = [r for r in rows if is_error(r)]
    scored = [r for r in rows if not is_error(r)]
    scores = [float(r.get("total") or 0.0) for r in scored]
    count = len(scores)
    histogram = [0] * bins
    for score in scores:
        index = min(bins - 1, max(0, int(score * bins)))
        histogram[index] += 1
    if not count:
        return {
            "briefs": len(rows), "scored": 0, "errored": len(errored),
            "error_ids": [str(r.get("id")) for r in errored],
            "passed": 0, "pass_rate": 0.0, "mean": 0.0,
            "minimum": 0.0, "maximum": 0.0, "spread": 0.0, "stdev": 0.0,
            "histogram": histogram, "scores": [],
        }
    mean = sum(scores) / count
    minimum = min(scores)
    maximum = max(scores)
    passed = sum(1 for r in scored if r.get("passed"))
    return {
        "briefs": len(rows),
        "scored": count,
        "errored": len(errored),
        "error_ids": [str(r.get("id")) for r in errored],
        "passed": passed,
        "pass_rate": round(passed / count, 4),
        "mean": round(mean, 6),
        "minimum": round(minimum, 6),
        "maximum": round(maximum, 6),
        "spread": round(maximum - minimum, 6),
        "stdev": round(statistics.pstdev(scores), 6) if count > 1 else 0.0,
        "histogram": histogram,
        "scores": [round(s, 6) for s in scores],
    }


def _best_and_worst(results: list[dict[str, Any]]) -> tuple[str, str]:
    """The worst and the best of the briefs that produced a deliverable.

    The errored ones are left out: they are not in the spread, and the
    verdict quotes the same numbers the spread does.
    """
    scored = [r for r in results if not is_error(r)]
    if not scored:
        return "", ""
    best = max(scored, key=lambda r: float(r.get("total") or 0.0))
    worst = min(scored, key=lambda r: float(r.get("total") or 0.0))
    return str(worst.get("id") or ""), str(best.get("id") or "")


def build_report(results: list[dict[str, Any]],
                 mode: str = "dry-run",
                 engine: str = "reference",
                 provider: str = "",
                 model: str = "",
                 tokens: dict[str, int] | None = None,
                 elapsed_s: float | None = None,
                 key_source: str = "",
                 max_score: float = MAX_SCORE,
                 bins: int = 10) -> str:
    """The human-readable report.

    It says WHICH MODE produced it, every per-brief score with the
    criteria it was scored on, and the spread of the whole set. A
    dry-run report never uses the word "live", and a live report never
    uses the words "dry-run": the mode is not a detail.
    """
    summary = summarize(results, bins=bins)
    live = str(mode).lower() == "live"
    lines: list[str] = []
    bar = "=" * 78
    lines.append(bar)
    lines.append(" EVAL SPREAD REPORT")
    lines.append(bar)
    if live:
        lines.append(f" mode        : LIVE -- briefs were run through the "
                     f"{engine} path")
        if model:
            lines.append(f"               provider {provider}, model {model}")
        lines.append("               real agent output, scored with "
                     "evals/rubric.py")
    else:
        lines.append(" mode        : DRY-RUN -- the reference deliverables "
                     "under evals/expected/")
        lines.append("               NO AGENT RAN, NO MODEL WAS CALLED AND "
                     "NO TOKENS WERE SPENT.")
        lines.append("               This checks the MEASUREMENT, not the "
                     "model.")
    lines.append(f" engine      : {engine}")
    lines.append(f" briefs run  : {summary['briefs']}")
    lines.append(f" model       : {model or 'n/a'}")
    lines.append(f" provider    : {provider or 'n/a'}")
    lines.append(f" key source  : {key_source or 'n/a'}")
    if tokens is None:
        lines.append(" tokens      : not reported by the runtime")
    else:
        lines.append(f" tokens      : {tokens.get('total', 0)} "
                     f"(in {tokens.get('input', 0)}, "
                     f"out {tokens.get('output', 0)})")
    if elapsed_s is not None:
        lines.append(f" elapsed     : {elapsed_s:.1f}s")
    lines.append(bar)
    lines.append("")
    lines.append("PER BRIEF")
    lines.append("-" * 78)
    for result in results:
        scores = result.get("scores") or {}
        total = float(result.get("total") or 0.0)
        threshold = float(result.get("threshold",
                                     rubric.DEFAULT_PASS_THRESHOLD))
        if result.get("passed"):
            mark = "PASS"
        elif is_error(result):
            mark = "ERROR"
        else:
            mark = "FAIL"
        brief_id = str(result.get("id") or "")
        # The id column is wide enough for the longest brief id in the set,
        # and always leaves a space before the score: a long id that runs
        # into the number makes the row unparseable, and an unparseable
        # row is a brief that has dropped out of the report.
        lines.append(f"  {brief_id:<36}{total:.3f}/{max_score:.3f}  {mark}  "
                     f"thr {threshold:.3f}")
        dims = "  ".join(
            f"{d} {float(scores.get(d, 0.0)):.2f}" for d in rubric.DIMENSIONS)
        lines.append(f"      {dims}")
        gates = result.get("gates") or {}
        failed = list(result.get("failed_gates") or [])
        if gates:
            lines.append(f"      gates: {len(gates) - len(failed)}/"
                         f"{len(gates)} passed"
                         + (f" (failed: {', '.join(failed)})" if failed
                            else ""))
        issues = list(result.get("issues") or [])
        lines.append("      issues: " + ("; ".join(issues) if issues
                                         else "none"))
        meta = result.get("meta") or {}
        if meta.get("files_missing"):
            lines.append("      files missing: "
                         + ", ".join(meta["files_missing"]))
        if meta.get("finish_reason"):
            lines.append(f"      finish reason: {meta['finish_reason']}"
                         f"  ({meta.get('seconds', 0)}s)")
    lines.append("-" * 78)
    lines.append("TOTAL")
    lines.append("-" * 78)
    lines.append(f" briefs scored        : {summary['briefs']}")
    lines.append(f" the spread is over   : {summary['scored']} brief(s)")
    if summary["errored"]:
        lines.append(f" run errors           : {summary['errored']} "
                     f"({', '.join(summary['error_ids'])}) -- no deliverable")
        lines.append("                         came back, EXCLUDED from the "
                     "spread")
    else:
        lines.append(" run errors           : 0")
    lines.append(f" passed               : {summary['passed']}/"
                 f"{summary['scored']} ({summary['pass_rate'] * 100:.0f}%)")
    lines.append(f" mean score           : {summary['mean']:.3f}")
    lines.append(f" minimum              : {summary['minimum']:.3f}")
    lines.append(f" maximum              : {summary['maximum']:.3f}")
    lines.append(f" SPREAD (max - min)   : {summary['spread']:.3f}")
    lines.append(f" std dev (population) : {summary['stdev']:.3f}")
    lines.append(" histogram of totals:")
    width = max(summary["histogram"]) or 1
    for index in range(len(summary["histogram"]) - 1, -1, -1):
        low = index / bins
        high = (index + 1) / bins
        count = summary["histogram"][index]
        bar_width = int(round(40 * count / width)) if width else 0
        lines.append(f"   {low:.2f} - {high:.2f} | "
                     f"{'#' * bar_width:<40} {count}")
    worst_id, best_id = _best_and_worst(results)
    if summary["spread"] == 0.0:
        if live:
            lines.append(" verdict: NO SPREAD -- every brief that came back "
                         "scored exactly the same.")
            lines.append("          A set where every score is identical "
                         "cannot rank a good result")
            lines.append("          against a great one. It is a FLOOR "
                         "CHECK, not a benchmark.")
        else:
            lines.append(" verdict: NO SPREAD across the reference "
                         "deliverables.")
            lines.append("          The references are the rubric's own "
                         "answer key, so a flat")
            lines.append("          result here says the MEASUREMENT works; "
                         "it says nothing")
            lines.append("          about how a real run ranks. The number "
                         "that matters is")
            lines.append("          the one from a run against real agent "
                         "output.")
    else:
        lines.append(f" verdict: SPREAD {summary['spread']:.3f} -- the set "
                     f"ranks: {worst_id} ({summary['minimum']:.3f}) up to "
                     f"{best_id} ({summary['maximum']:.3f}).")
    if summary["errored"]:
        lines.append(f" note: {summary['errored']} brief(s) produced no "
                     f"deliverable and are NOT in the spread: "
                     f"{', '.join(summary['error_ids'])}.")
    below = [str(r.get("id")) for r in results if not r.get("passed")]
    if below:
        lines.append("")
        lines.append(f" below the threshold: {len(below)} of "
                     f"{summary['briefs']}: {', '.join(below)}")
    lines.append(bar)
    return "\n".join(lines)


# ---- the key -------------------------------------------------------------

def routed_provider(model: str) -> str:
    """The provider the kernel routes this model id to.

    The kernel's own routing table, not a second copy of it: a copy
    would drift, and a drifted copy would look for the key in the wrong
    env var.
    """
    from agentkernel.model_client import RealModelClient

    return RealModelClient()._classify(model)


def resolve_api_key(provider: str, key_file: str | os.PathLike[str] | None,
                    env: dict[str, str] | None = None
                    ) -> tuple[str, str, str]:
    """Find the key for this provider.

    Returns ``(key, env_var_name, source)``. The env var wins; the file
    is the fallback. The KEY ITSELF is never returned to a caller that
    prints anything -- the source is, the value is not.
    """
    environ = os.environ if env is None else env
    name = PROVIDER_ENV.get(provider)
    if not name:
        raise ValueError(f"unknown provider {provider!r}; expected one of "
                         + ", ".join(sorted(PROVIDER_ENV)))
    value = (environ.get(name) or "").strip()
    if value:
        return value, name, f"{name} (environment)"
    if key_file:
        path = Path(key_file)
        if path.exists():
            text = path.read_text(encoding="utf-8", errors="replace")
            for line in text.splitlines():
                candidate = line.strip()
                if _KEY_LINE.match(candidate):
                    return candidate, name, f"file {path}"
    raise ValueError(
        f"no {provider} key: set {name} in the environment, or point "
        f"--api-key-file at a file that holds one "
        f"(the default is {DEFAULT_KEY_FILE})")


# ---- the CLI -------------------------------------------------------------

EXAMPLES = """\
examples:
  python scripts/run_eval_spread.py --dry-run
  python scripts/run_eval_spread.py --briefs 5 --provider openai --model gpt-4o
  python scripts/run_eval_spread.py --discriminating --provider openai --model gpt-4o
  python scripts/run_eval_spread.py --engine company --base-url http://localhost:8080
"""


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="run_eval_spread.py",
        description="Run the eval set and report the SPREAD of its "
                    "scores.",
        epilog=EXAMPLES,
        formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dry-run", action="store_true",
                        help="score the reference deliverables under "
                             "evals/expected/ instead of running agents: "
                             "no key, no network, no tokens")
    parser.add_argument("--briefs", "--max-briefs", dest="briefs", type=int,
                        default=None,
                        help="run the first N briefs of the set")
    parser.add_argument("--brief", action="append", default=[],
                        help="run only this brief id (repeatable)")
    parser.add_argument("--discriminating", action="store_true",
                        help="run only the briefs that declare constraint "
                             "checks (the ones that can show a spread)")
    parser.add_argument("--engine", choices=("model", "company"),
                        default="model",
                        help="model: one real model call per brief, through "
                             "the kernel's model client; company: the real "
                             "product path (needs a running control plane)")
    parser.add_argument("--provider", default="",
                        help="the provider to take the key from; it must "
                             "agree with the model id")
    parser.add_argument("--model", default="",
                        help="the model to run the briefs with")
    parser.add_argument("--max-tokens", type=int, default=8192,
                        help="the token budget for one model call")
    parser.add_argument("--api-key-file", default=str(DEFAULT_KEY_FILE),
                        help="a file that holds the provider's key")
    parser.add_argument("--no-key-file", action="store_true",
                        help="do not read a key file at all: the provider "
                             "key must come from the environment")
    parser.add_argument("--base-url", default=run_eval.DEFAULT_BASE_URL,
                        help="the control plane, for --engine company")
    parser.add_argument("--timeout", type=float,
                        default=run_eval.DEFAULT_LIVE_TIMEOUT,
                        help="seconds to wait per brief, for --engine company")
    parser.add_argument("--report", default="",
                        help="write the JSON report to this path")
    parser.add_argument("--json", action="store_true",
                        help="print the JSON report instead of the table")
    return parser


def _write_report_file(path: str, results: list[dict[str, Any]],
                       mode: str, engine: str, provider: str, model: str,
                       tokens: dict[str, int] | None) -> None:
    """Write the JSON report, if a path was asked for.

    Called after every brief, not only at the end. A live run takes tens
    of minutes per brief, and a report that appears only when the last
    brief is done is a report that is LOST when the run is cut short --
    and a measurement that is lost measures nothing. The report is
    written atomically enough for that purpose: the reader either sees
    the previous report or the new one, never half of one.
    """
    if not path:
        return
    payload = {"mode": mode, "engine": engine,
               "provider": provider, "model": model,
               "briefs_run": len(results), "tokens": tokens,
               "summary": summarize(results), "results": results}
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(target.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False),
                   encoding="utf-8")
    tmp.replace(target)


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    briefs = rubric.load_briefs()
    try:
        selected = select_briefs(
            briefs, brief_ids=args.brief, max_briefs=args.briefs,
            only_discriminating=args.discriminating)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    if not selected:
        print("no briefs selected", file=sys.stderr)
        return 2

    provider = ""
    model = args.model
    key_source = ""
    tokens: dict[str, int] | None = {"input": 0, "output": 0, "total": 0}
    started = time.time()

    if args.dry_run:
        mode = "dry-run"
        engine = "reference"
        results = run_eval.run_fixture(selected)
    else:
        mode = "live"
        engine = args.engine
        if engine == "company":
            # The company picks its own model; this engine cannot report
            # which one it used, and it says so rather than guessing.
            #
            # The report is written after EVERY brief, not at the end: a
            # live brief takes tens of minutes, and a report that only
            # exists once the last brief is done is a report that is
            # lost when the run is cut short.
            def _write_partial(done: list[dict[str, Any]]) -> None:
                _write_report_file(args.report, done, mode, engine,
                                   provider, model, None)

            results = run_live_company(selected, args.base_url, args.timeout,
                                       on_progress=print,
                                       on_result=_write_partial)
            tokens = None
        else:
            if not model:
                print("a live run needs --model (for example --model gpt-4o), "
                      "or use --dry-run to score the reference deliverables",
                      file=sys.stderr)
                return 2
            try:
                routed = routed_provider(model)
                if args.provider and args.provider.strip().lower() != routed:
                    print(f"--provider {args.provider} does not match the "
                          f"model {model}, which the kernel routes to "
                          f"{routed}", file=sys.stderr)
                    return 2
                provider = routed
                key, _name, key_source = resolve_api_key(
                    provider,
                    "" if args.no_key_file else args.api_key_file)
            except ValueError as exc:
                print(str(exc), file=sys.stderr)
                return 2
            # The kernel's client reads the key from the environment.
            os.environ[PROVIDER_ENV[provider]] = key
            results = asyncio.run(run_live_model(
                selected, model, max_tokens=args.max_tokens,
                on_progress=print))
            tokens = {"input": 0, "output": 0, "total": 0}
            for result in results:
                meta = result.get("meta") or {}
                tokens["input"] += int(meta.get("input_tokens") or 0)
                tokens["output"] += int(meta.get("output_tokens") or 0)
            tokens["total"] = tokens["input"] + tokens["output"]

    elapsed = time.time() - started
    report = build_report(results, mode=mode, engine=engine,
                          provider=provider, model=model, tokens=tokens,
                          elapsed_s=elapsed, key_source=key_source)
    summary = summarize(results)

    if args.json:
        print(json.dumps({"mode": mode, "engine": engine,
                          "provider": provider, "model": model,
                          "briefs_run": len(results), "tokens": tokens,
                          "summary": summary, "results": results},
                         indent=2, ensure_ascii=False))
    else:
        print(report)

    _write_report_file(args.report, results, mode, engine, provider, model,
                       tokens)
    if args.report:
        print(f"\nreport written to {args.report}")

    failed = [str(r.get("id")) for r in results if not r.get("passed")]
    if failed:
        print(f"\n{len(failed)} of {len(results)} brief(s) below their "
              f"threshold: {', '.join(failed)}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
