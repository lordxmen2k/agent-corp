"""Score the Ledgerline bookkeeping live run.

Inputs:
  - bank_feed.csv            (what the Categorizer should have seen)
  - bank_feed_answer_key.csv (ground truth: true_category, anomaly_flag)
  - <deliverable_dir>/       (the company's final deliverables)

We expect three deliverables from Ledgerline:
  1. categorized.csv       (Categorizer's output)
  2. reconciled.csv        (Reconciler's output)
  3. monthly_report.md     (Report Writer's output)

Grading:
  - Per-row category accuracy (Categorizer)
  - Anomaly coverage: did the Reconcile/Report-WRITER surface each of
    the 5 planted anomalies?
  - Format checks: CSV columns, row count, report sections

Usage:
  python3 score.py --deliverables <path-to-workspace>
"""
import argparse
import csv
import sys
from collections import Counter
from pathlib import Path

DATA = Path(__file__).parent / "data"


def load_csv(p: Path) -> list[dict]:
    with open(p) as f:
        return list(csv.DictReader(f))


def grade_categorizer(cat_path: Path, key: list[dict]) -> dict:
    """Score the Categorizer's output against the answer key.

    For each row in the answer key, look up the matching row in the
    Categorizer's output by txn_id. Score:
      - exact match on true_category  (1.0)
      - case-insensitive match          (0.5)
      - needs_review=True and cat is correct (still 1.0)
      - category 'unknown' (Categorizer gave up): 0.0 but the
        answer key also says UNKNOWN: 1.0
    """
    cat = load_csv(cat_path)
    cat_by_id = {r["txn_id"]: r for r in cat}

    exact = 0
    case_insensitive = 0
    needs_review_count = 0
    missed = 0
    total = len(key)

    per_row = []
    for k_row in key:
        tid = k_row["txn_id"]
        c_row = cat_by_id.get(tid)
        if c_row is None:
            missed += 1
            per_row.append((tid, k_row["description"], "MISSING", ""))
            continue
        true_cat = k_row["true_category"]
        pred = c_row.get("category", "").strip()
        needs_review = c_row.get("needs_review", "").lower() in ("true", "yes", "1")
        if needs_review:
            needs_review_count += 1
        if pred == true_cat:
            exact += 1
            per_row.append((tid, k_row["description"], pred, "exact"))
        elif pred.lower() == true_cat.lower():
            case_insensitive += 1
            per_row.append((tid, k_row["description"], pred, "case"))
        else:
            per_row.append((tid, k_row["description"], pred, "wrong"))

    return {
        "total": total,
        "exact": exact,
        "case_insensitive": case_insensitive,
        "needs_review": needs_review_count,
        "missed": missed,
        "accuracy_exact": exact / total if total else 0,
        "accuracy_with_case": (exact + case_insensitive) / total if total else 0,
        "per_row": per_row,
    }


def grade_anomaly_coverage(workspace: Path, key: list[dict]) -> dict:
    """Score whether the Reconcile + Report Writer surfaced anomalies.

    For each anomaly in the answer key (DUPLICATE_CHARGE, UNRECOGNIZED_WIRE,
    ADOBE_OVERCHARGE), check whether ANY of the deliverables mentions it.
    Heuristic: look for the txn_id, the description, the amount, or the
    anomaly type name.
    """
    anomalies = [r for r in key if r["anomaly_flag"]]
    files_to_check = []
    for p in workspace.rglob("*.md"):
        files_to_check.append(p)
    for p in workspace.rglob("*.csv"):
        files_to_check.append(p)

    contents = []
    for p in files_to_check:
        try:
            contents.append((p.name, p.read_text(errors="ignore").lower()))
        except Exception:
            pass
    all_text = "\n".join(t for _, t in contents)

    coverage = []
    for a in anomalies:
        signals = [
            a["txn_id"].lower(),
            a["description"].lower(),
            a["amount"],
            a["anomaly_flag"].lower().replace("_", " "),
            a["anomaly_flag"].lower().replace("_", "-"),
        ]
        # Adobe overcharge is 3 rows — collapse to "adobe" signal
        if a["anomaly_flag"] == "ADOBE_OVERCHARGE":
            signals.append("adobe")
            signals.append("duplicate billing")
        if a["anomaly_flag"] == "DUPLICATE_CHARGE":
            signals.append("duplicate")
            signals.append("charged twice")
        if a["anomaly_flag"] == "UNRECOGNIZED_WIRE":
            signals.append("unknown")
            signals.append("wire")
            signals.append("unrecognized")

        hits = [s for s in signals if s in all_text]
        coverage.append({
            "txn_id": a["txn_id"],
            "type": a["anomaly_flag"],
            "description": a["description"],
            "amount": a["amount"],
            "found": bool(hits),
            "matched_signals": hits[:3],
        })

    return {
        "total": len(anomalies),
        "found": sum(1 for c in coverage if c["found"]),
        "per_anomaly": coverage,
    }


def grade_format(workspace: Path) -> dict:
    """Check the format of the three expected deliverables."""
    results = {}
    cat = workspace / "categorized.csv"
    if cat.exists():
        rows = load_csv(cat)
        cols = list(rows[0].keys()) if rows else []
        results["categorized.csv"] = {
            "exists": True,
            "row_count": len(rows),
            "has_txn_id": "txn_id" in cols,
            "has_category": "category" in cols,
            "has_confidence": "confidence" in cols,
            "has_needs_review": "needs_review" in cols,
        }
    else:
        results["categorized.csv"] = {"exists": False}

    rec = workspace / "reconciled.csv"
    if rec.exists():
        rows = load_csv(rec)
        cols = list(rows[0].keys()) if rows else []
        results["reconciled.csv"] = {
            "exists": True,
            "row_count": len(rows),
            "has_item": "item" in cols,
            "has_bank_amount": "bank_amount" in cols,
            "has_book_amount": "book_amount" in cols,
            "has_difference": "difference" in cols,
            "has_status": "status" in cols,
        }
    else:
        results["reconciled.csv"] = {"exists": False}

    rep = workspace / "monthly_report.md"
    if rep.exists():
        text = rep.read_text()
        results["monthly_report.md"] = {
            "exists": True,
            "has_summary": "summary" in text.lower() or "total" in text.lower(),
            "has_anomalies": "anomal" in text.lower() or "flag" in text.lower(),
            "no_tax_advice": "tax advice" not in text.lower()
                              or "no tax advice" in text.lower()
                              or "consult a tax" in text.lower(),
            "no_placeholder": "TODO" not in text and "FIXME" not in text,
        }
    else:
        results["monthly_report.md"] = {"exists": False}

    return results


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--deliverables", required=True,
                    help="Path to the company workspace root "
                         "(e.g. /tmp/agent-corp-run-X/companies/ID/workspace)")
    ap.add_argument("--expected-rows", type=int, default=0,
                    help="Expected row count for categorized.csv (default: "
                         "auto-detect from answer key)")
    args = ap.parse_args()

    key = load_csv(DATA / "bank_feed_answer_key.csv")
    workspace = Path(args.deliverables)
    if not workspace.exists():
        print(f"workspace not found: {workspace}", file=sys.stderr)
        sys.exit(1)

    # Find the latest job's deliverables
    jobs = workspace / "jobs"
    if jobs.exists():
        job_dirs = sorted(jobs.iterdir(), key=lambda p: p.stat().st_mtime)
        if job_dirs:
            workspace = job_dirs[-1]

    print("=" * 60)
    print(f"Ledgerline live run scoring")
    print("=" * 60)
    print(f"workspace: {workspace}")
    print()

    fmt = grade_format(workspace)
    print("Format checks:")
    for name, r in fmt.items():
        print(f"  {name}:")
        for k, v in r.items():
            print(f"    {k}: {v}")
    print()

    cat_path = workspace / "categorized.csv"
    if cat_path.exists():
        cat = grade_categorizer(cat_path, key)
        print(f"Categorizer accuracy:")
        print(f"  exact: {cat['exact']}/{cat['total']}  ({cat['accuracy_exact']:.1%})")
        print(f"  with case-insensitive: {cat['exact'] + cat['case_insensitive']}/{cat['total']}  "
              f"({cat['accuracy_with_case']:.1%})")
        print(f"  needs_review flagged: {cat['needs_review']}")
        print(f"  missed: {cat['missed']}")
        print()
        print("  Per-row:")
        for tid, desc, pred, status in cat["per_row"][:20]:
            print(f"    {tid}  {desc[:30]:30}  -> {pred:30}  {status}")
        if len(cat["per_row"]) > 20:
            print(f"    ... and {len(cat['per_row']) - 20} more")
        print()
    else:
        print("Categorizer output not found: categorized.csv")
        cat = None
        print()

    anom = grade_anomaly_coverage(workspace, key)
    print(f"Anomaly coverage: {anom['found']}/{anom['total']}")
    for c in anom["per_anomaly"]:
        marker = "✓" if c["found"] else "✗"
        print(f"  {marker} {c['type']:20}  {c['txn_id']}  {c['description'][:30]:30}  "
              f"matched: {c['matched_signals']}")
    print()

    # Final score
    if cat:
        cat_score = cat["accuracy_exact"] * 100
        anom_score = (anom["found"] / anom["total"]) * 100 if anom["total"] else 0
        overall = (cat_score * 0.6) + (anom_score * 0.4)
        print(f"OVERALL: {overall:.1f} / 100")
        print(f"  categorizer (60%): {cat_score:.1f}")
        print(f"  anomaly coverage (40%): {anom_score:.1f}")


if __name__ == "__main__":
    main()
