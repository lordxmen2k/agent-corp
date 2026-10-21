"""The eval rubric: a deterministic, objective score for a deliverable.

Why a rubric
------------
Quality was never given a definition, so "did the company do the job
well?" was answered by a human reading a file and deciding. That does
not scale, does not produce a number, and does not survive a rewrite of
the kernel.

The rubric scores a deliverable on five dimensions, every one of them
objectively checkable:

``contract``     the file is the file the brief asked for (right name,
                 right place). A deliverable with the wrong name is not
                 the deliverable.
``structure``    the required sections are present.
``substance``    it says enough -- the word count clears the minimum.
``fidelity``     it contains no placeholder or banned filler.
``completeness`` every required field or column is there.

The content-level rules are the SAME code the kernel uses to decide
whether a deliverable is acceptable (``agentkernel.drafts.check_text``),
so the rubric and the QC can never disagree about what "good" means. A
file the kernel would reject cannot score above the pass threshold on
the matching brief.

This module is import-safe and dependency-free: CI runs it with no API
key and no network.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
_KERNEL = REPO_ROOT / "agentkernel"
if str(_KERNEL) not in sys.path:
    sys.path.insert(0, str(_KERNEL))

from agentkernel.drafts import check_text  # noqa: E402

EVALS_DIR = Path(__file__).resolve().parent
BRIEFS_PATH = EVALS_DIR / "briefs.json"
EXPECTED_DIR = EVALS_DIR / "expected"

# The default weighting. A brief may override any of them.
DEFAULT_WEIGHTS: dict[str, float] = {
    "contract": 0.15,
    "structure": 0.30,
    "substance": 0.25,
    "fidelity": 0.20,
    "completeness": 0.10,
}

DIMENSIONS = tuple(DEFAULT_WEIGHTS)

DEFAULT_PASS_THRESHOLD = 0.80


# ---- briefs -------------------------------------------------------------

def load_briefs(path: Path | str | None = None) -> list[dict[str, Any]]:
    """The eval set: 20 briefs."""
    p = Path(path) if path else BRIEFS_PATH
    data = json.loads(p.read_text(encoding="utf-8"))
    briefs = data["briefs"] if isinstance(data, dict) else data
    return list(briefs)


def brief_by_id(brief_id: str,
                briefs: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    for b in (briefs if briefs is not None else load_briefs()):
        if b.get("id") == brief_id:
            return b
    raise KeyError(f"no such brief: {brief_id}")


def expected_path(brief: dict[str, Any]) -> Path:
    """Where the reference deliverable for this brief lives."""
    return EXPECTED_DIR / f"{brief['id']}.md"


# ---- scoring ------------------------------------------------------------

def _weights(brief: dict[str, Any]) -> dict[str, float]:
    w = dict(DEFAULT_WEIGHTS)
    override = (brief.get("rubric") or {}).get("weights")
    if isinstance(override, dict):
        for k, v in override.items():
            if k in w:
                try:
                    w[k] = float(v)
                except (TypeError, ValueError):
                    pass
    return w


def _contract_score(brief: dict[str, Any], path: str | None) -> tuple[float, str]:
    """Did the deliverable land as the file the brief asked for?"""
    expected = str(brief.get("output_path") or "")
    if not expected:
        return 1.0, ""
    if not path:
        # Nothing to compare against -- the caller has no file at all.
        return 0.0, f"no deliverable file (expected {expected})"
    got = Path(str(path)).name
    want = Path(expected).name
    if got == want:
        return 1.0, ""
    return 0.0, f"the file is named {got}, the brief asked for {want}"


def _structure_score(brief: dict[str, Any], content: str) -> tuple[float, str]:
    sections = (brief.get("rubric") or {}).get("required_sections") or []
    if not sections:
        return 1.0, ""
    found = [s for s in sections if str(s).lower() in content.lower()]
    if len(found) == len(sections):
        return 1.0, ""
    missing = [s for s in sections if s not in found]
    return len(found) / len(sections), "missing section(s): " + ", ".join(missing)


def _substance_score(brief: dict[str, Any], content: str) -> tuple[float, str]:
    minimum = int((brief.get("rubric") or {}).get("min_words") or 0)
    if minimum <= 0:
        return 1.0, ""
    words = len(content.split())
    if words >= minimum:
        return 1.0, ""
    return words / minimum, f"{words} words, the brief asked for at least {minimum}"


def _fidelity_score(brief: dict[str, Any], content: str) -> tuple[float, str]:
    """No placeholder or banned filler.

    Uses the kernel's own check, so the rubric and the QC agree.
    """
    checks = (brief.get("rubric") or {})
    failures = check_text(content, {
        "no_banned_phrases": checks.get("no_banned_phrases") or [],
    }, path=str(brief.get("output_path") or ""))
    if not failures:
        return 1.0, ""
    return 0.0, "; ".join(failures)


def _completeness_score(brief: dict[str, Any], content: str) -> tuple[float, str]:
    """Every required field or column is present."""
    fields = (brief.get("rubric") or {}).get("required_fields") or []
    if not fields:
        return 1.0, ""
    lowered = content.lower()
    missing = [f for f in fields if str(f).lower() not in lowered]
    if not missing:
        return 1.0, ""
    return (len(fields) - len(missing)) / len(fields), \
        "missing field(s): " + ", ".join(str(m) for m in missing)


def score(brief: dict[str, Any], content: str,
          path: str | None = None) -> dict[str, Any]:
    """Score a deliverable against its brief.

    Returns ``{"scores": {...}, "total": float, "passed": bool,
    "issues": [...], "threshold": float}``.
    """
    content = content or ""
    contract, i_contract = _contract_score(brief, path)
    structure, i_structure = _structure_score(brief, content)
    substance, i_substance = _substance_score(brief, content)
    fidelity, i_fidelity = _fidelity_score(brief, content)
    completeness, i_completeness = _completeness_score(brief, content)

    scores = {
        "contract": contract,
        "structure": structure,
        "substance": substance,
        "fidelity": fidelity,
        "completeness": completeness,
    }
    weights = _weights(brief)
    total = sum(scores[k] * weights.get(k, 0.0) for k in scores)
    issues = [i for i in (i_contract, i_structure, i_substance,
                          i_fidelity, i_completeness) if i]
    threshold = float(brief.get("pass_threshold", DEFAULT_PASS_THRESHOLD))

    # GATES.
    #
    # The first four dimensions are exactly the kernel's deterministic
    # checks: the pinned file, the required sections, the minimum word
    # count, the banned phrases. The kernel does not score these, it
    # FAILS the subtask on them -- so the rubric must not score them
    # either. A deliverable that the QC would reject cannot pass here.
    #
    # ``completeness`` is the rubric's own dimension and stays weighted:
    # it says how much of what was asked for is actually there.
    gates = {
        "contract": contract,
        "structure": structure,
        "substance": substance,
        "fidelity": fidelity,
    }
    failed_gates = [k for k, v in gates.items() if v < 1.0]
    return {
        "id": brief.get("id"),
        "title": brief.get("title"),
        "role": brief.get("role"),
        "scores": scores,
        "gates": {k: (v >= 1.0) for k, v in gates.items()},
        "failed_gates": failed_gates,
        "total": round(total, 4),
        "threshold": threshold,
        "passed": (not failed_gates) and total >= threshold,
        "issues": issues,
        "words": len(content.split()),
    }


def score_file(brief: dict[str, Any], path: Path | str) -> dict[str, Any]:
    """Score a deliverable that is on disk."""
    p = Path(path)
    content = p.read_text(encoding="utf-8", errors="replace") if p.exists() else ""
    return score(brief, content, path=str(p))


def aggregate(results: list[dict[str, Any]]) -> dict[str, Any]:
    """The overall picture: the mean per dimension and the pass rate."""
    if not results:
        return {"briefs": 0, "passed": 0, "pass_rate": 0.0, "mean_total": 0.0,
                "dimensions": {}}
    dims: dict[str, float] = {}
    for d in DIMENSIONS:
        vals = [r["scores"].get(d, 0.0) for r in results]
        dims[d] = round(sum(vals) / len(vals), 4)
    passed = sum(1 for r in results if r["passed"])
    return {
        "briefs": len(results),
        "passed": passed,
        "pass_rate": round(passed / len(results), 4),
        "mean_total": round(sum(r["total"] for r in results) / len(results), 4),
        "dimensions": dims,
    }


def format_report(results: list[dict[str, Any]],
                  summary: dict[str, Any] | None = None) -> str:
    """A human-readable report."""
    lines = []
    head = (f"{'brief':<32}{'role':<13}{'con':>5}{'str':>5}{'sub':>5}"
            f"{'fid':>5}{'cmp':>5}{'total':>8}  ")
    lines.append(head)
    lines.append("-" * len(head))
    for r in results:
        s = r["scores"]
        mark = "ok " if r["passed"] else "FAIL"
        lines.append(
            f"{str(r['id'])[:31]:<32}{str(r['role'])[:12]:<13}"
            f"{s['contract']:>5.2f}{s['structure']:>5.2f}{s['substance']:>5.2f}"
            f"{s['fidelity']:>5.2f}{s['completeness']:>5.2f}{r['total']:>8.3f}"
            f"  {mark}")
        for issue in r.get("issues", []):
            lines.append(f"      - {issue}")
    summary = summary or aggregate(results)
    lines.append("-" * len(head))
    dims = summary["dimensions"]
    lines.append(
        f"{'MEAN':<32}{'':<13}"
        f"{dims.get('contract', 0):>5.2f}{dims.get('structure', 0):>5.2f}"
        f"{dims.get('substance', 0):>5.2f}{dims.get('fidelity', 0):>5.2f}"
        f"{dims.get('completeness', 0):>5.2f}{summary['mean_total']:>8.3f}")
    lines.append(f"pass rate: {summary['passed']}/{summary['briefs']} "
                 f"({summary['pass_rate'] * 100:.0f}%)")
    return "\n".join(lines)
