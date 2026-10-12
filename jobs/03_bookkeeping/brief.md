# Bookkeeping firm — transaction categorization and anomaly detection

Categorize 79 bank transactions for a small business client. For each transaction:
  1. Assign a CATEGORY from this list: Materials, Office Supplies, Meals, Contractors, Insurance, Advertising, Travel, Software & Hosting, Utilities, Bank Fees, Owner Draw, Revenue, Refund, Other / Unknown.
  2. Flag any transaction as an ANOMALY if it meets any of: (a) duplicate charge (same vendor, same amount, within 5 days), (b) unrecognized large wire (>$1,000, vendor not recognized), (c) any charge that doesn't match its category.
  3. Note whether a receipt is on file (yes/no).
Output: categorized.md with the category, anomaly flag, and 1-line rationale for each row. End with an 'Anomalies' section calling out the 3 most important ones.

**Input data:** `data/input.csv` (79 rows, 6 columns).
**Deliverable:** `triage.md` (or job-specific name) in the company volume.
