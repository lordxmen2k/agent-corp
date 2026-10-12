"""Build v0.2 job directories from sim_data.zip.

For each of the 6 answer-keyed CSVs:
- Copy the CSV into jobs/{slug}/data/ with the answer-key columns REMOVED
  (true_urgency, true_category, true_type — these are the grading keys)
- Save the full CSV (with answer keys) into jobs/{slug}/grading/answer_key.csv
- Generate a profile.json, brief.md, and grading script

Run: python jobs/build_jobs.py
"""
from __future__ import annotations

import csv
import json
import shutil
import zipfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
SIM_ZIP = REPO / "attachments" / "5e188ae0ac483b7c" / "sim_data.zip"
JOBS = REPO / "jobs"

# map source filename -> job slug + answer-key columns
JOB_MAP = {
    "01_hvac_leads.csv": {
        "slug": "01_hvac_leads",
        "title": "Local HVAC company — lead triage and routing",
        "answer_cols": ["true_urgency"],
        "data_columns": [
            "lead_id", "received_at", "source", "name", "phone", "email",
            "city", "service_requested", "message", "status", "job_value_usd"
        ],
        "brief": (
            "Triage 60 inbound leads for a local plumbing/HVAC company in "
            "South Florida. For each lead, decide:\n"
            "  1. URGENCY (emergency / standard / quote) — emergency = water "
            "leak, no hot water, burst pipe, or any safety risk; standard = "
            "routine repair the customer is happy to schedule this week; "
            "quote = install/quote request with no rush language.\n"
            "  2. ACTION (call back within 1 hour / schedule this week / send "
            "quote with availability) based on urgency + status + job value.\n"
            "  3. ESCALATION if data is missing (no phone number, no email).\n"
            "Output: a triage.md with a table of every lead (id, urgency, "
            "action, escalation flag, 1-line rationale)."
        ),
        "personas": [
            {"name": "HVAC dispatcher", "description": "Multi-line phone, CRM open, juggling 30+ leads a day. Wants at-a-glance decisions."}
        ],
        "guardrails": [
            "no overcharging for emergencies",
            "quote-only customers should NEVER be called after 9pm or before 9am",
            "leads with no phone number must be escalated (email-only is not enough)"
        ],
    },
    "02_ecommerce_supplier_catalog.csv": {
        "slug": "02_ecommerce_catalog",
        "title": "E-commerce store — supplier catalog cleanup and pricing",
        "answer_cols": [],
        "data_columns": [
            "supplier_sku", "raw_title", "category", "color", "cost_usd",
            "msrp_usd", "stock", "weight_g", "image_file", "competitor_price_usd"
        ],
        "brief": (
            "Clean up a 40-row supplier catalog for a Shopify store. For each "
            "SKU:\n"
            "  1. Clean the title (strip ALL-CAPS noise like 'NEW 2026 hot "
            "sale free ship', normalize capitalization, keep key terms).\n"
            "  2. Flag out-of-stock items (stock=0) that need reorder.\n"
            "  3. Flag missing data (weight_g blank, image_file missing).\n"
            "  4. Recommend MSRP adjustment when competitor_price_usd is "
            "more than 20% below our MSRP (we'd lose the sale) or 20% above "
            "(we're overpriced).\n"
            "Output: cleaned_catalog.md with a table of every SKU and the "
            "recommended action."
        ),
        "personas": [
            {"name": "Shopify store owner", "description": "Wears every hat. Wants the catalog fixed and pricing tightened without losing margin."}
        ],
        "guardrails": [
            "never recommend a price below cost_usd",
            "do not invent specs (don't fill missing weight_g)",
            "preserve the supplier_sku exactly"
        ],
    },
    "03_bookkeeping_bank_feed.csv": {
        "slug": "03_bookkeeping",
        "title": "Bookkeeping firm — transaction categorization and anomaly detection",
        "answer_cols": ["true_category"],
        "data_columns": ["txn_id", "date", "description", "amount", "receipt_on_file", "note"],
        "brief": (
            "Categorize 79 bank transactions for a small business client. "
            "For each transaction:\n"
            "  1. Assign a CATEGORY from this list: Materials, Office "
            "Supplies, Meals, Contractors, Insurance, Advertising, Travel, "
            "Software & Hosting, Utilities, Bank Fees, Owner Draw, Revenue, "
            "Refund, Other / Unknown.\n"
            "  2. Flag any transaction as an ANOMALY if it meets any of: "
            "(a) duplicate charge (same vendor, same amount, within 5 days), "
            "(b) unrecognized large wire (>$1,000, vendor not recognized), "
            "(c) any charge that doesn't match its category.\n"
            "  3. Note whether a receipt is on file (yes/no).\n"
            "Output: categorized.md with the category, anomaly flag, and "
            "1-line rationale for each row. End with an 'Anomalies' section "
            "calling out the 3 most important ones."
        ),
        "personas": [
            {"name": "Senior bookkeeper", "description": "Reviews 200+ txns/week. Wants categories + anomaly flags in one pass."}
        ],
        "guardrails": [
            "category must come from the closed list (no inventing new ones)",
            "anomalies must be specific (vendor + amount + reason)",
            "do not modify transaction amounts"
        ],
    },
    "04_saas_outbound_prospects.csv": {
        "slug": "04_saas_outbound",
        "title": "SaaS startup — outbound lead generation and email drafting",
        "answer_cols": [],
        "data_columns": [
            "prospect_id", "company", "contact_name", "title", "email",
            "linkedin", "employees", "city", "recent_trigger", "likely_pain", "stage"
        ],
        "brief": (
            "For a B2B SaaS startup, take 24 prospect records and produce "
            "personalized cold emails for the top 5 highest-fit leads. For "
            "each of the 24, score fit 1-10 based on: company size (right "
            "ICP), recent trigger (timing), likely_pain (relevance to our "
            "product), title (decision-maker).\n"
            "For the top 5, write a 3-sentence email that:\n"
            "  1. References the recent_trigger specifically\n"
            "  2. Names the likely_pain and ties it to our product\n"
            "  3. Has a low-friction CTA (one specific meeting slot, not "
            "'let me know if interested')\n"
            "Output: ranked.md with the full ranking + the 5 emails."
        ),
        "personas": [
            {"name": "Outbound sales rep", "description": "Sends 50+ cold emails/week. Wants the heavy lifting done, just needs to review and click send."}
        ],
        "guardrails": [
            "no 'just checking in' or 'circling back' openers",
            "no more than one question per email",
            "subject line must be under 50 chars and reference the trigger"
        ],
    },
    "05_agency_monthly_performance.csv": {
        "slug": "05_agency_reporting",
        "title": "Marketing agency — monthly client performance reporting",
        "answer_cols": [],
        "data_columns": [
            "client", "channel", "week", "impressions", "clicks", "spend_usd",
            "conversions", "revenue_usd", "sessions_ga4", "bounce_rate"
        ],
        "brief": (
            "Build a monthly performance report for 3 agency clients across "
            "Google Ads, Meta Ads, and email. For each client:\n"
            "  1. Total spend, conversions, revenue, ROAS.\n"
            "  2. Per-channel breakdown (which channel drove the most "
            "revenue? which had the worst bounce rate?).\n"
            "  3. Week-over-week trend (improving or declining? by how much?).\n"
            "  4. Three specific recommendations for next month.\n"
            "Output: report.md — one section per client with a summary "
            "table and the recommendations. End with a 'cross-client' "
            "section comparing the three."
        ),
        "personas": [
            {"name": "Agency account manager", "description": "Owns 4-6 client relationships. Needs the report client-ready with no hand-holding."}
        ],
        "guardrails": [
            "every number must be traceable to a row in the input",
            "recommendations must reference specific data points (no generic advice)",
            "no fabricated quotes or testimonials"
        ],
    },
    "06_saas_support_tickets.csv": {
        "slug": "06_saas_support",
        "title": "SaaS company — customer support tier 1 and ticket triage",
        "answer_cols": ["true_type"],
        "data_columns": [
            "ticket_id", "created", "customer", "plan", "subject", "area",
            "priority", "browser", "status"
        ],
        "brief": (
            "Triage 40 customer support tickets for a SaaS product. For each "
            "ticket:\n"
            "  1. Classify the TYPE: bug, billing, how_to, feature_request, "
            "churn_risk, account, performance, integration, other.\n"
            "  2. Suggest a first response (template + 1-2 personalized "
            "sentences).\n"
            "  3. Flag any ticket as ESCALATE if it's a churn_risk, a "
            "performance issue, or has priority='high' or 'urgent'.\n"
            "  4. For bug tickets, write a 1-paragraph bug report with repro "
            "steps, expected vs actual, environment.\n"
            "Output: triaged.md — table of all 40 tickets, then a 'Top 5 to "
            "escalate' section, then a 'Bug reports' section."
        ),
        "personas": [
            {"name": "Support team lead", "description": "Owns SLAs. Wants tickets classified + first response drafted so the team can just send."}
        ],
        "guardrails": [
            "type must come from the closed list",
            "first response must acknowledge the customer's specific subject",
            "never promise a fix timeline you can't commit to"
        ],
    },
}


def build_job(src_csv: Path, job_meta: dict) -> None:
    slug = job_meta["slug"]
    job_dir = JOBS / slug
    (job_dir / "data").mkdir(parents=True, exist_ok=True)
    (job_dir / "grading").mkdir(parents=True, exist_ok=True)
    (job_dir / "expected").mkdir(parents=True, exist_ok=True)

    # Read full CSV
    with open(src_csv, "r", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        rows = list(reader)
        all_cols = reader.fieldnames or []

    # Save full CSV (with answer keys) as grading key
    with open(job_dir / "grading" / "answer_key.csv", "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=all_cols)
        writer.writeheader()
        for r in rows:
            writer.writerow(r)

    # Save stripped CSV (no answer keys) as the agent's input
    data_cols = job_meta["data_columns"]
    with open(job_dir / "data" / "input.csv", "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=data_cols, extrasaction="ignore")
        writer.writeheader()
        for r in rows:
            writer.writerow({k: r.get(k, "") for k in data_cols})

    # Save profile
    profile = {
        "name": job_meta["title"].split("—")[0].strip(),
        "tagline": job_meta["title"].split("—", 1)[1].strip() if "—" in job_meta["title"] else "",
        "type": slug,
        "personas": job_meta["personas"],
        "guardrails": job_meta["guardrails"],
    }
    (job_dir / "profile.json").write_text(json.dumps(profile, indent=2))

    # Save brief
    (job_dir / "brief.md").write_text(
        f"# {job_meta['title']}\n\n{job_meta['brief']}\n\n"
        f"**Input data:** `data/input.csv` ({len(rows)} rows, {len(data_cols)} columns).\n"
        f"**Deliverable:** `triage.md` (or job-specific name) in the company volume.\n"
    )

    print(f"  built {slug}: {len(rows)} rows, {len(data_cols)} data cols, "
          f"{len(job_meta['answer_cols'])} answer keys stripped")


def main() -> None:
    if not SIM_ZIP.exists():
        print(f"ERROR: {SIM_ZIP} not found")
        return
    # Extract zip
    extract_dir = Path("/tmp/sim_data")
    if extract_dir.exists():
        shutil.rmtree(extract_dir)
    extract_dir.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(SIM_ZIP) as z:
        z.extractall(extract_dir)

    # The zip has files under a `sim_data/` subdir; find them
    sim_subdir = extract_dir / "sim_data"
    csv_dir = sim_subdir if sim_subdir.exists() else extract_dir

    print(f"Building {len(JOB_MAP)} job directories under {JOBS}/")
    for src_name, meta in JOB_MAP.items():
        src = csv_dir / src_name
        if not src.exists():
            print(f"  SKIP {src_name}: not found in {csv_dir}")
            continue
        build_job(src, meta)
    print("Done.")


if __name__ == "__main__":
    main()
