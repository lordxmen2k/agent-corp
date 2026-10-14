"""Generate a synthetic 03_bookkeeping_bank_feed.csv with a
true_category answer key and 3 planted anomalies."""
import csv
import random
from collections import Counter
from datetime import date, timedelta
from pathlib import Path

random.seed(42)
OUT = Path(__file__).parent / "data"
ROWS = []

NORMAL = [
    ("HOME DEPOT #3417", 875.96, "Office Supplies"),
    ("STAPLES #5542", 208.57, "Office Supplies"),
    ("CHIPOTLE #5106", 53.52, "Meals & Entertainment"),
    ("UPWORK #1422", 489.97, "Contract Labor"),
    ("STATE FARM #6304", 310.03, "Insurance"),
    ("STAPLES #3076", 182.66, "Office Supplies"),
    ("FACEBOOK ADS #2041", 507.18, "Advertising"),
    ("DELTA AIR #9254", 344.07, "Travel"),
    ("LYFT *RIDE TUE", 24.30, "Travel"),
    ("UBER *TRIP HELP", 18.45, "Travel"),
    ("ADOBE *CREATIVE CLOUD", 54.99, "Software & Subscriptions"),
    ("DROPBOX*PLUS PLAN", 11.99, "Software & Subscriptions"),
    ("SLACK-STD-USAGE", 12.50, "Software & Subscriptions"),
    ("ZOOM.US 888-799", 14.99, "Software & Subscriptions"),
    ("INTUIT *QUICKBOOKS", 85.00, "Software & Subscriptions"),
    ("AMAZON.COM*MKTPLACE", 127.83, "Office Supplies"),
    ("OFFICE DEPOT #2114", 67.21, "Office Supplies"),
    ("SHELL OIL #12907", 58.40, "Vehicle & Fuel"),
    ("CHEVRON #9221", 62.15, "Vehicle & Fuel"),
    ("COMCAST CABLE 800", 159.99, "Utilities"),
    ("PG&E PAYMENT", 287.43, "Utilities"),
    ("VERIZON WIRELESS", 245.18, "Utilities"),
    ("USPS POSTAGE", 16.50, "Office Supplies"),
    ("COSTCO WHSE #0481", 312.74, "Office Supplies"),
    ("WELLS FARGO MONTHLY FEE", 14.00, "Bank Fees"),
    ("STRIPE TRANSFER 8802", 4230.00, "Customer Payments"),
    ("SHOPIFY PAYOUT 4401", 2840.55, "Customer Payments"),
    ("PAYPAL TRANSFER 6602", 1287.21, "Customer Payments"),
]

NUM_NORMAL = 76
pool = NORMAL * 3
random.shuffle(pool)

for i, (desc, amt, cat) in enumerate(pool[:NUM_NORMAL]):
    tx_date = (date(2026, 9, 1) + timedelta(days=i % 28)).isoformat()
    amount = f"-{amt:.2f}" if not desc.startswith(("STRIPE", "SHOPIFY", "PAYPAL")) else f"{amt:.2f}"
    ROWS.append({
        "txn_id": "",  # will renumber later
        "date": tx_date,
        "description": desc,
        "amount": amount,
        "true_category": cat,
        "anomaly_flag": "",
    })

# Plant anomaly 1: duplicate STAPLES
staples_row = next(r for r in ROWS if "STAPLES" in r["description"])
ROWS.append({
    "txn_id": "", "date": staples_row["date"],
    "description": "STAPLES #5542", "amount": "-208.57",
    "true_category": "Office Supplies", "anomaly_flag": "DUPLICATE_CHARGE",
})

# Plant anomaly 2: unrecognized $4,875 wire
ROWS.append({
    "txn_id": "", "date": "2026-09-12",
    "description": "WIRE TRANSFER INCOMING REF 8847120",
    "amount": "4875.00",
    "true_category": "UNKNOWN", "anomaly_flag": "UNRECOGNIZED_WIRE",
})

# Plant anomaly 3: Adobe x3 in 11 days
for d in ["2026-09-03", "2026-09-09", "2026-09-14"]:
    ROWS.append({
        "txn_id": "", "date": d,
        "description": "ADOBE *CREATIVE CLOUD", "amount": "-54.99",
        "true_category": "Software & Subscriptions",
        "anomaly_flag": "ADOBE_OVERCHARGE",
    })

ROWS.sort(key=lambda r: (r["date"], r["description"]))
for i, r in enumerate(ROWS, 1):
    r["txn_id"] = f"T{i:04d}"

OUT.mkdir(parents=True, exist_ok=True)
with open(OUT / "bank_feed.csv", "w", newline="") as f:
    w = csv.DictWriter(f, fieldnames=["txn_id", "date", "description", "amount"])
    w.writeheader()
    for r in ROWS:
        w.writerow({k: r[k] for k in ["txn_id", "date", "description", "amount"]})

with open(OUT / "bank_feed_answer_key.csv", "w", newline="") as f:
    w = csv.DictWriter(f, fieldnames=["txn_id", "date", "description", "amount", "true_category", "anomaly_flag"])
    w.writeheader()
    for r in ROWS:
        w.writerow(r)

print(f"Wrote {len(ROWS)} rows to bank_feed.csv")
print(f"Anomalies: {sum(1 for r in ROWS if r['anomaly_flag'])}")
c = Counter(r["anomaly_flag"] for r in ROWS if r["anomaly_flag"])
for k, v in c.items():
    print(f"  {k}: {v}")
