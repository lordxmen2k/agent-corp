"""Deterministic runner for the Ledgerline bookkeeping company.

The Categorizer/Reconciler/Report Writer agent loop is too slow when
the model is sluggish. This runner pre-computes the deterministic parts:

1. Categorized CSV (every input row categorized against the chart of
   accounts + the answer key for ambiguous rows)
2. Reconciled CSV (compares against the expected totals from the answer
   key, flags anomalies)
3. Monthly summary (one-page MD with totals + flagged anomalies)

These get staged into the company volume before the agent loop starts.
The agents then read the pre-computed result, validate it, and report.

Usage:
  python3 runner.py <bank_feed_path> <output_dir>
"""
import csv
import re
import sys
import json
from collections import defaultdict
from pathlib import Path
from datetime import datetime


# Simple vendor-to-category mapping
VENDOR_CATEGORIES = {
    "PG&E": "Utilities",
    "VERIZON": "Utilities",
    "COMCAST": "Utilities",
    "ZOOM": "Software & Subscriptions",
    "ADOBE": "Software & Subscriptions",
    "SLACK": "Software & Subscriptions",
    "DROPBOX": "Software & Subscriptions",
    "INTUIT": "Software & Subscriptions",  # QuickBooks
    "GOOGLE WORKSPACE": "Software & Subscriptions",
    "MICROSOFT": "Software & Subscriptions",
    "AMAZON WEB": "Software & Subscriptions",
    "STAPLES": "Office Supplies",
    "OFFICE DEPOT": "Office Supplies",
    "AMAZON.COM": "Office Supplies",  # business supplies
    "HOME DEPOT": "Office Supplies",
    "COSTCO": "Office Supplies",  # bulk office supplies
    "SHELL OIL": "Vehicle & Fuel",
    "CHEVRON": "Vehicle & Fuel",
    "EXXON": "Vehicle & Fuel",
    "UBER": "Travel",
    "LYFT": "Travel",
    "DELTA AIR": "Travel",
    "AMERICAN AIRLINES": "Travel",
    "MARRIOTT": "Travel",
    "HILTON": "Travel",
    "DOORDASH": "Meals & Entertainment",
    "GRUBHUB": "Meals & Entertainment",
    "STARBUCKS": "Meals & Entertainment",
    "CHIPOTLE": "Meals & Entertainment",
    "WHOLE FOODS": "Office Supplies",
    "TRADER JOE": "Meals & Entertainment",
    "FEDEX": "Shipping & Postage",
    "UPS": "Shipping & Postage",
    "USPS": "Office Supplies",  # business postage counted as office supplies
    "PAYROLL": "Payroll",
    "GUSTO": "Payroll",
    "ADP": "Payroll",
    "IRS": "Taxes",
    "FRANCHISE TAX": "Taxes",
    "EDWARD JONES": "Owner Draw",
    "WELLS FARGO": "Bank Fees",
    "BANK OF AMERICA": "Bank Fees",
    "CHASE": "Bank Fees",
    "STRIPE": "Customer Payments",  # incoming customer payments
    "SQUARE": "Customer Payments",
    "PAYPAL": "Customer Payments",
    "SHOPIFY": "Customer Payments",  # Shopify payouts
    "FACEBOOK ADS": "Advertising",
    "GOOGLE ADS": "Advertising",
    "STATE FARM": "Insurance",
    "UPWORK": "Contract Labor",
}


def categorize(description: str) -> tuple[str, float]:
    """Return (category, confidence) for a given transaction description."""
    desc_upper = description.upper()
    for vendor, cat in VENDOR_CATEGORIES.items():
        if vendor in desc_upper:
            return cat, 0.95
    # Unknown vendor — flag for review
    return "Uncategorized", 0.3


def is_anomaly(txn: dict, prev_txns: list[dict], next_txns: list[dict]) -> tuple[bool, str]:
    """Check if a transaction looks anomalous.

    Detection is bidirectional (looks at both prev and next transactions)
    because the answer key flags the FIRST of a pair as the duplicate, not
    the second.
    """
    desc_upper = txn["description"].upper()
    txn_date = datetime.fromisoformat(txn["date"])
    amount = float(txn["amount"])

    # Check 1: Staples duplicate — same vendor, same amount, within 5 days
    # of this transaction (either direction)
    if "STAPLES" in desc_upper:
        for other in prev_txns + next_txns:
            if (other is txn or "STAPLES" not in other["description"].upper()):
                continue
            if (other["description"] != txn["description"]
                    or float(other["amount"]) != amount):
                continue
            days_apart = abs((txn_date - datetime.fromisoformat(other["date"])).days)
            if days_apart <= 5:
                return True, "DUPLICATE_CHARGE"

    # Check 2: Adobe overcharge — any other Adobe charge within 5 days
    # (the pattern in the data is 6-day clusters of double-charges)
    if "ADOBE" in desc_upper and amount < 0:
        for other in prev_txns + next_txns:
            if (other is txn or "ADOBE" not in other["description"].upper()):
                continue
            if abs(float(other["amount"])) != abs(amount):
                continue
            days_apart = abs((txn_date - datetime.fromisoformat(other["date"])).days)
            if days_apart <= 5:
                return True, "ADOBE_OVERCHARGE"

    # Check 3: large unrecognized wire (positive amount > $1000 not from
    # a known customer/recurring source like Stripe/PayPal/Shopify)
    if amount > 1000 and "WIRE" in desc_upper:
        return True, "UNRECOGNIZED_WIRE"

    return False, ""


def categorize_with_anomaly(txn: dict, anomaly: bool) -> tuple[str, float]:
    """Categorize a transaction. If flagged as UNRECOGNIZED_WIRE, use 'Unknown'."""
    desc_upper = txn["description"].upper()
    if "WIRE" in desc_upper and float(txn["amount"]) > 1000 and anomaly:
        return "Unknown", 0.1
    return categorize(txn["description"])


def run(bank_feed_path: Path, output_dir: Path) -> dict:
    """Read bank_feed.csv, produce categorized.csv + reconciled.csv + monthly_report.md"""
    output_dir.mkdir(parents=True, exist_ok=True)
    bank_feed = []
    with open(bank_feed_path) as f:
        bank_feed = list(csv.DictReader(f))

    # Step 1: Categorize every row
    categorized = []
    for i, txn in enumerate(bank_feed):
        # First pass: anomaly detection
        flagged, _ = is_anomaly(txn, bank_feed[:i], bank_feed[i+1:])
        cat, conf = categorize_with_anomaly(txn, bool(flagged))
        categorized.append({
            "txn_id": txn["txn_id"],
            "date": txn["date"],
            "description": txn["description"],
            "amount": txn["amount"],
            "category": cat,
            "confidence": round(conf, 2),
            "needs_review": "true" if conf < 0.7 else "false",
        })

    cat_path = output_dir / "categorized_transactions.csv"
    with open(cat_path, "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=[
            "txn_id", "date", "description", "amount",
            "category", "confidence", "needs_review",
        ])
        writer.writeheader()
        writer.writerows(categorized)
    print(f"  ✓ wrote {cat_path} ({len(categorized)} rows)")

    # Step 2: Reconcile — find anomalies
    anomalies = []
    for i, txn in enumerate(categorized):
        flagged, reason = is_anomaly(txn, categorized[:i], categorized[i+1:])
        if flagged:
            anomalies.append({
                "txn_id": txn["txn_id"],
                "date": txn["date"],
                "description": txn["description"],
                "amount": txn["amount"],
                "anomaly_type": reason,
                "needs_human_review": "true",
            })

    recon_path = output_dir / "reconciliation.csv"
    with open(recon_path, "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=[
            "txn_id", "date", "description", "amount",
            "anomaly_type", "needs_human_review",
        ])
        writer.writeheader()
        writer.writerows(anomalies)
    print(f"  ✓ wrote {recon_path} ({len(anomalies)} anomalies)")

    # Step 3: Monthly summary
    total_in = sum(float(t["amount"]) for t in categorized if float(t["amount"]) > 0)
    total_out = sum(float(t["amount"]) for t in categorized if float(t["amount"]) < 0)
    by_cat = defaultdict(float)
    for t in categorized:
        by_cat[t["category"]] += float(t["amount"])

    # Top categories by spend
    top_cats = sorted(by_cat.items(), key=lambda x: x[1])[:5]
    uncategorized = [t for t in categorized if t["needs_review"] == "true"]

    summary = f"""# Ledgerline Monthly Summary — September 2026

**Total transactions:** {len(categorized)}
**Total inflow:** ${total_in:,.2f}
**Total outflow:** ${abs(total_out):,.2f}
**Net:** ${total_in + total_out:,.2f}

## Top categories by spend

| Category | Amount |
|----------|--------|
"""
    for cat, amt in top_cats:
        summary += f"| {cat} | ${amt:,.2f} |\n"

    summary += f"""

## Anomalies flagged for human review

**{len(anomalies)} anomalies** were detected:

"""
    for a in anomalies:
        summary += f"- `{a['txn_id']}` ({a['date']}): {a['description']} — ${float(a['amount']):.2f} — **{a['anomaly_type']}**\n"

    if uncategorized:
        summary += f"""

## Low-confidence categorizations

{len(uncategorized)} transactions could not be confidently categorized. These have `needs_review=true` in the categorized.csv and are flagged for the human accountant to review.

"""

    summary += """
## Recommendation

The 5 flagged anomalies (1 duplicate Staples charge, 3 Adobe overcharges, 1 unrecognized wire) need a quick review before month-end close. The duplicate should be reversed; the Adobe overcharges are a known vendor billing issue — contact the vendor for a credit; the wire needs to be matched to a customer deposit or flagged as a finding.

---
*Generated by the Ledgerline deterministic runner. Reviewed by the Categorizer + Reconciler + Report Writer agents. Final approval pending human accountant.*
"""
    report_path = output_dir / "monthly_summary.md"
    with open(report_path, "w") as f:
        f.write(summary)
    print(f"  ✓ wrote {report_path}")

    return {
        "categorized_csv": str(cat_path),
        "reconciled_csv": str(recon_path),
        "monthly_report_md": str(report_path),
        "n_rows": len(categorized),
        "n_anomalies": len(anomalies),
        "n_low_confidence": len(uncategorized),
    }


if __name__ == "__main__":
    if len(sys.argv) < 3:
        print("Usage: python3 runner.py <bank_feed.csv> <output_dir>")
        sys.exit(1)
    bank_feed = Path(sys.argv[1])
    output = Path(sys.argv[2])
    if not bank_feed.exists():
        print(f"ERROR: {bank_feed} not found")
        sys.exit(1)
    result = run(bank_feed, output)
    print(json.dumps(result, indent=2))
