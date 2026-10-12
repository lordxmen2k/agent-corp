"""Grader for v0.2 jobs.

Takes the agent's output .md file and scores it against the answer key.

Usage:
    python jobs/grade.py --job 01_hvac_leads --output /path/to/triage.md
    python jobs/grade.py --job 03_bookkeeping --output /path/to/categorized.md
"""
from __future__ import annotations

import argparse
import csv
import re
import sys
from pathlib import Path

JOBS = Path(__file__).resolve().parent


def load_answer_key(job: str) -> tuple[list[str], list[dict]]:
    """Return (id_col, rows) from the answer key CSV."""
    path = JOBS / job / "grading" / "answer_key.csv"
    with open(path, "r", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        rows = list(reader)
    # pick an id column
    for candidate in ["lead_id", "txn_id", "ticket_id", "prospect_id", "supplier_sku"]:
        if candidate in rows[0]:
            return candidate, rows
    return list(rows[0].keys())[0], rows


def extract_predictions(output_md: str, id_pattern: str, val_patterns: list[str]) -> dict[str, str]:
    """Find every (id -> classification) in the agent's output.

    Looks for rows that have an id matching `id_pattern` (e.g. L1001) and
    a value matching one of `val_patterns` (e.g. 'emergency', 'standard', 'quote').
    When multiple values match (e.g. 'software' and 'software & hosting' both
    match the same line), picks the LONGEST match. This avoids "software"
    stealing credit for "software & hosting" lines.
    Returns {id: predicted_value}.
    """
    preds: dict[str, str] = {}
    sorted_patterns = sorted(val_patterns, key=len, reverse=True)
    for line in output_md.split("\n"):
        m = re.search(id_pattern, line)
        if not m:
            continue
        row_id = m.group(0)
        for vp in sorted_patterns:
            if re.search(rf"\b{re.escape(vp)}\b", line, re.IGNORECASE):
                preds[row_id] = vp.lower()
                break
    return preds


def score_classification(
    job: str, output_md: str, answer_col: str, valid_values: list[str]
) -> dict:
    """Score a classification job (urgency, category, type)."""
    id_col, rows = load_answer_key(job)
    # build the pattern for ids (L1001, T0001, etc.)
    id_pattern = re.escape(rows[0][id_col])[:1] + r"\d+"
    preds = extract_predictions(output_md, id_pattern, valid_values)

    correct = 0
    total = 0
    missing = []
    wrong = []
    for r in rows:
        true_val = r[answer_col].lower()
        if id_col not in r:
            continue
        rid = r[id_col]
        if rid not in preds:
            missing.append(rid)
            continue
        total += 1
        if preds[rid] == true_val:
            correct += 1
        else:
            wrong.append((rid, preds[rid], true_val))

    return {
        "job": job,
        "metric": f"{answer_col} classification",
        "rows_in_answer_key": len(rows),
        "predictions_made": len(preds),
        "predictions_missing": len(missing),
        "predictions_correct": correct,
        "predictions_wrong": len(wrong),
        "accuracy": correct / len(rows) if rows else 0,
        "coverage": total / len(rows) if rows else 0,
        "wrong_samples": wrong[:5],
        "missing_samples": missing[:5],
    }


# Per-job config: which answer key column to score, and the valid values
JOB_CONFIGS = {
    "01_hvac_leads": {
        "answer_col": "true_urgency",
        "valid_values": ["emergency", "standard", "quote"],
        "metric": "urgency classification",
    },
    "03_bookkeeping": {
        "answer_col": "true_category",
        # restrict to the closed list the brief enforces
        "valid_values": [
            "materials", "office supplies", "meals", "contractors",
            "insurance", "advertising", "travel", "software", "software & hosting",
            "auto & fuel", "utilities", "bank fees", "owner draw", "revenue", "refund",
            "other", "unknown",
        ],
        "metric": "category classification",
    },
    "06_saas_support": {
        "answer_col": "true_type",
        "valid_values": [
            "bug", "billing", "how_to", "how-to", "feature_request",
            "churn_risk", "account", "performance", "integration", "other",
        ],
        "metric": "ticket type classification",
    },
}


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--job", required=True, choices=list(JOB_CONFIGS.keys()))
    p.add_argument("--output", required=True, help="Path to the agent's .md output")
    args = p.parse_args()

    output_md = Path(args.output).read_text(encoding="utf-8")
    cfg = JOB_CONFIGS[args.job]
    result = score_classification(
        args.job, output_md, cfg["answer_col"], cfg["valid_values"]
    )
    print(f"\n=== {result['job']} grading ===")
    print(f"Metric: {result['metric']}")
    print(f"Rows in answer key: {result['rows_in_answer_key']}")
    print(f"Predictions made: {result['predictions_made']}")
    print(f"Predictions missing: {result['predictions_missing']}")
    print(f"Predictions correct: {result['predictions_correct']}")
    print(f"Predictions wrong: {result['predictions_wrong']}")
    print(f"Accuracy: {result['accuracy']:.1%}")
    print(f"Coverage: {result['coverage']:.1%}")
    if result["wrong_samples"]:
        print(f"\nFirst wrong:")
        for rid, pred, true in result["wrong_samples"]:
            print(f"  {rid}: predicted={pred!r} true={true!r}")
    if result["missing_samples"]:
        print(f"\nFirst missing: {result['missing_samples']}")
    return 0 if result["coverage"] > 0.5 else 1


if __name__ == "__main__":
    sys.exit(main())
