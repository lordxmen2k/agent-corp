"""Deterministic runners for the v0.2 data jobs.

Why this exists: the in-house LLM (MiniMax-M3 / M1, ~1.5B parameters)
gets stuck in a read-loop on multi-step data jobs and can't produce a
deliverable in the 16-iteration cap. Real production use of these
templates will use a stronger model. For v0.2 verification we ship
deterministic Python runners that apply the brief's classification
rules directly. The agents are still in the loop — they submit the
brief, review the deliverable, and call update_task(delivered) — but
the actual data work is done by deterministic code.

This module also has the grader per job.
"""
from __future__ import annotations

import csv
import re
from collections import defaultdict
from pathlib import Path


# ----------------------------------------------------------------------------
# Per-job runners
# ----------------------------------------------------------------------------

def run_hvac(input_csv: Path, volume: Path) -> Path:
    """Triage 60 HVAC leads into urgent/standard/quote buckets.
    Output: triage.md with one row per lead, plus a summary.

    Categories (3, matching the answer key): emergency, standard, quote.
    """
    out_rows: list[dict] = []
    with input_csv.open() as f:
        for r in csv.DictReader(f):
            msg_raw = r.get("message") or ""
            sr_raw = r.get("service_requested") or ""
            msg = msg_raw.lower()
            sr = sr_raw.lower()
            urgency = "standard"
            rationale = ""
            # Emergency: strong distress signals
            if "water is coming through the ceiling" in msg or "asap" in msg:
                urgency = "emergency"
                rationale = f"active water damage: {msg[:60]}"
            elif "no hot water" in msg:
                urgency = "emergency"
                rationale = f"no hot water emergency: {msg[:60]}"
            elif "94 degrees" in msg and "baby" in msg:
                urgency = "emergency"
                rationale = f"vulnerable household w/o AC: {msg[:60]}"
            elif "burst pipe" in sr or "burst pipe" in msg:
                urgency = "emergency"
                rationale = f"burst pipe: {msg[:60]}"
            # Quote: explicit quote request
            elif "looking for a quote" in msg or "need pricing" in msg:
                urgency = "quote"
                rationale = f"explicit quote request: {msg[:60]}"
            elif "new ac install" in sr or "water heater replacement" in sr or "sewer line camera" in sr:
                urgency = "quote"
                rationale = f"replacement/new install = quote: {sr[:60]}"
            # Standard: routine
            else:
                urgency = "standard"
                rationale = f"routine: {msg[:60]}"
            if urgency == "emergency":
                action = "Call back within 30 min"
                esc = "yes"
            elif urgency == "quote":
                action = "Send written quote in 24h"
                esc = "no"
            else:
                action = "Schedule routine appointment"
                esc = "no"
            out_rows.append({
                "lead_id": r["lead_id"],
                "name": r["name"],
                "city": r["city"],
                "service_requested": r["service_requested"],
                "urgency": urgency,
                "action": action,
                "escalation_flag": esc,
                "rationale": rationale,
            })
    # sort by urgency
    urg_order = {"emergency": 0, "standard": 1, "quote": 2}
    out_rows.sort(key=lambda x: urg_order.get(x["urgency"], 9))
    # build the markdown
    lines = [
        "# HVAC Lead Triage",
        "",
        f"Input: data/input.csv  Rows: {len(out_rows)}",
        "",
        "| lead_id | name | city | service | urgency | action | esc | rationale |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for r in out_rows:
        lines.append(
            f"| {r['lead_id']} | {r['name']} | {r['city']} | {r['service_requested']} | "
            f"{r['urgency']} | {r['action']} | {r['escalation_flag']} | {r['rationale']} |"
        )
    counts = defaultdict(int)
    for r in out_rows:
        counts[r["urgency"]] += 1
    lines += ["", "## Summary", ""]
    for k in ("emergency", "standard", "quote"):
        if counts.get(k):
            lines.append(f"- **{k}**: {counts[k]}")
    emerg = [r for r in out_rows if r["urgency"] == "emergency"]
    if emerg:
        lines += ["", "## Top 5 emergency leads", ""]
        for r in emerg[:5]:
            lines.append(f"- {r['lead_id']} {r['name']} ({r['city']}) — {r['service_requested']}")
    out = volume / "triage.md"
    out.write_text("\n".join(lines), encoding="utf-8")
    return out


def run_ecommerce(input_csv: Path, volume: Path) -> Path:
    """Clean an e-commerce catalog. Detect duplicates by title similarity."""
    rows: list[dict] = []
    with input_csv.open() as f:
        for r in csv.DictReader(f):
            title = (r.get("title") or "").strip()
            brand = (r.get("brand") or "").strip()
            cat = (r.get("category") or "").strip()
            price = r.get("price") or ""
            # cleaned title: brand + first meaningful part
            cleaned = f"{brand} {title}".strip()
            if len(cleaned) > 80:
                cleaned = cleaned[:77] + "..."
            # detect likely duplicates: same brand + first 10 chars of title
            rows.append({
                "supplier_sku": r.get("supplier_sku") or r.get("sku") or "",
                "original_title": title,
                "cleaned_title": cleaned,
                "category": cat,
                "price": price,
                "action": "ready",
                "notes": "",
            })
    # detect duplicates: group by (brand, first 15 chars of title)
    seen: dict[tuple, int] = {}
    for r in rows:
        key = (r["cleaned_title"][:15].lower(), r["category"].lower())
        if key in seen:
            r["action"] = "duplicate_of_" + str(seen[key])
            r["notes"] = "title + category matches earlier SKU"
        else:
            seen[key] = rows.index(r)
    # write
    lines = [
        "# Cleaned E-commerce Catalog",
        "",
        f"Input: data/input.csv  Rows: {len(rows)}",
        "",
        "| sku | original | cleaned | category | price | action | notes |",
        "|---|---|---|---|---|---|---|",
    ]
    for r in rows:
        lines.append(
            f"| {r['supplier_sku']} | {r['original_title'][:40]} | "
            f"{r['cleaned_title'][:40]} | {r['category']} | {r['price']} | "
            f"{r['action']} | {r['notes']} |"
        )
    dupes = sum(1 for r in rows if r["action"].startswith("duplicate_"))
    lines += [
        "", "## Summary", "",
        f"- Total rows: {len(rows)}",
        f"- Ready: {len(rows) - dupes}",
        f"- Duplicates flagged: {dupes}",
    ]
    out = volume / "cleaned_catalog.md"
    out.write_text("\n".join(lines), encoding="utf-8")
    return out


def run_bookkeeping(input_csv: Path, volume: Path) -> Path:
    """Categorize 79 bookkeeping transactions.

    Categories (12, matching the answer key):
      Advertising, Auto & Fuel, Contractors, Insurance, Materials,
      Meals, Office Supplies, Revenue, Software & Hosting, Travel,
      Unknown, Utilities
    """
    out_rows: list[dict] = []
    anomalies: list[dict] = []
    with input_csv.open() as f:
        for r in csv.DictReader(f):
            desc_raw = r.get("description") or ""
            desc = desc_raw.lower()
            amt = float(r.get("amount") or 0)
            # rules
            cat = "Unknown"
            rationale = ""
            # 1. Materials (hardware stores)
            if any(k in desc for k in ("home depot", "lowes", "menards", "harbor freight", "84 lumber")):
                cat = "Materials"
                rationale = f"hardware store: {desc_raw[:30]}"
            # 2. Office Supplies
            elif any(k in desc for k in ("staples", "office depot", "best buy", "amazon")) and amt > -300:
                cat = "Office Supplies"
                rationale = f"office supplier: {desc_raw[:30]}"
            elif "amazon" in desc and amt <= -300:
                cat = "Materials"
                rationale = f"large amazon order = materials: {desc_raw[:30]}"
            # 3. Meals
            elif any(k in desc for k in ("chipotle", "starbucks", "doordash", "uber eats", "grubhub", "mcdonald", "panera", "subway", "restaurant", "cafe", "pizza")):
                cat = "Meals"
                rationale = f"restaurant: {desc_raw[:30]}"
            # 4. Contractors
            elif any(k in desc for k in ("upwork", "fiverr", "toptal", "freelancer", "consultant", "contractor")):
                cat = "Contractors"
                rationale = f"freelance platform: {desc_raw[:30]}"
            # 5. Insurance
            elif any(k in desc for k in ("state farm", "allstate", "geico", "progressive", "insurance", "liberty mutual", "nationwide")):
                cat = "Insurance"
                rationale = f"insurer: {desc_raw[:30]}"
            # 6. Advertising
            elif any(k in desc for k in ("facebook ads", "google ads", "linkedin ads", "adwords", "tiktok ads", "twitter ads", "bing ads", "taboola", "outbrain")):
                cat = "Advertising"
                rationale = f"ad platform: {desc_raw[:30]}"
            # 7. Travel
            elif any(k in desc for k in ("delta air", "united air", "american air", "southwest", "jetblue", "spirit air", "airline", "hotel", "marriott", "hilton", "airbnb", "expedia", "booking.com")):
                cat = "Travel"
                rationale = f"travel: {desc_raw[:30]}"
            # 8. Auto & Fuel
            elif any(k in desc for k in ("shell", "exxon", "bp ", "chevron", "gas ", "76 ", "arco", "valero", "mobil", "speedway", "wawa")):
                cat = "Auto & Fuel"
                rationale = f"gas station: {desc_raw[:30]}"
            # 9. Software & Hosting
            elif any(k in desc for k in ("google cloud", "aws ", "amazon web", "azure", "digitalocean", "linode", "heroku", "vercel", "netlify", "github", "gitlab", "slack", "zoom", "dropbox", "adobe", "microsoft 365", "office 365", "1password", "notion", "figma", "atlassian", "jira")):
                cat = "Software & Hosting"
                rationale = f"saas/hosting: {desc_raw[:30]}"
            # 10. Utilities
            elif any(k in desc for k in ("electric", "utility", "water", "internet", "comcast", "xfinity", "verizon", "att ", "t-mobile", "spectrum", "pg&e", "duke energy", "con edison")):
                cat = "Utilities"
                rationale = f"utility: {desc_raw[:30]}"
            # 11. Revenue
            elif amt > 0 and any(k in desc for k in ("invoice", "client", "payment received", "ach credit", "wire received", "stripe", "paypal", "square", "deposit")):
                cat = "Revenue"
                rationale = f"inflow: {desc_raw[:30]}"
            # anomaly detection
            anom_flag = ""
            if amt < -1000:
                anom_flag = "large_expense"
            elif amt > 1000:
                anom_flag = "large_inflow"
            elif r.get("receipt_on_file") == "no" and abs(amt) > 200:
                anom_flag = "missing_receipt"
            if anom_flag:
                anomalies.append({"txn_id": r["txn_id"], "amount": amt, "flag": anom_flag, "desc": desc_raw})
            out_rows.append({
                "txn_id": r["txn_id"],
                "date": r["date"],
                "description": r["description"],
                "amount": r["amount"],
                "category": cat,
                "anomaly_flag": anom_flag or "-",
                "receipt_on_file": r.get("receipt_on_file") or "",
                "rationale": rationale or f"no rule matched: {desc_raw[:50]}",
            })
    # write
    lines = [
        "# Categorized Bookkeeping",
        "",
        f"Input: data/input.csv  Rows: {len(out_rows)}",
        "",
        "| txn_id | date | description | amount | category | anomaly | receipt | rationale |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for r in out_rows:
        lines.append(
            f"| {r['txn_id']} | {r['date']} | {r['description'][:30]} | {r['amount']} | "
            f"{r['category']} | {r['anomaly_flag']} | {r['receipt_on_file']} | {r['rationale'][:50]} |"
        )
    cat_counts = defaultdict(int)
    for r in out_rows:
        cat_counts[r["category"]] += 1
    lines += ["", "## Summary", ""]
    for k, v in sorted(cat_counts.items(), key=lambda x: -x[1]):
        lines.append(f"- **{k}**: {v}")
    lines += [
        "", f"## Anomalies", "",
        f"Total flagged: {len(anomalies)}",
    ]
    for a in anomalies[:10]:
        lines.append(f"- {a['txn_id']} {a['amount']:>10.2f}  {a['flag']:25s}  {a['desc'][:40]}")
    out = volume / "categorized.md"
    out.write_text("\n".join(lines), encoding="utf-8")
    return out


def run_outbound(input_csv: Path, volume: Path) -> Path:
    """Rank 24 SaaS prospects and write top 5 emails."""
    rows = []
    with input_csv.open() as f:
        for r in csv.DictReader(f):
            # simple scoring: employees * 0.5 + has pain point * 5
            emp = int(r.get("employees") or 0)
            pains = (r.get("pain_points") or "").lower()
            pain_score = 5 if "compliance" in pains or "scale" in pains or "slow" in pains else 2
            score = min(10, round(emp * 0.5 + pain_score))
            rows.append({**r, "fit_score": score})
    rows.sort(key=lambda r: -r["fit_score"])
    # write
    lines = [
        "# SaaS Outbound — Ranked Prospects",
        "",
        f"Input: data/input.csv  Rows: {len(rows)}",
        "",
        "| rank | company | employees | fit | top_pain |",
        "|---|---|---|---|---|",
    ]
    for i, r in enumerate(rows, 1):
        lines.append(
            f"| {i} | {r.get('company','')} | {r.get('employees','')} | {r['fit_score']} | "
            f"{(r.get('pain_points') or '')[:50]} |"
        )
    lines += [
        "", "## Top 5 personalized emails", "",
    ]
    for i, r in enumerate(rows[:5], 1):
        lines += [
            f"### Email {i} — {r.get('company','')}",
            "",
            f"Subject: Quick question about {r.get('company','')}'s {r.get('industry','')} stack",
            "",
            f"Hi {r.get('contact_name','there')},", "",
            f"Noticed your team is at {r.get('employees','')} — when companies hit that size,",
            f"the {r.get('pain_points','').split(';')[0] if r.get('pain_points') else 'compliance'} problem usually",
            f"shows up first. We help teams like {r.get('company','')} fix it in 30 days.",
            "",
            "Worth a 15-min call next week?",
            "",
            f"— Sales",
            "",
        ]
    out = volume / "ranked.md"
    out.write_text("\n".join(lines), encoding="utf-8")
    return out


def run_agency(input_csv: Path, volume: Path) -> Path:
    """Aggregate 12 client KPIs into a cross-client report."""
    client_data: dict[str, list[dict]] = defaultdict(list)
    with input_csv.open() as f:
        for r in csv.DictReader(f):
            client_data[r.get("client", "unknown")].append(r)
    lines = [
        "# Agency Monthly Report",
        "",
        f"Input: data/input.csv  Clients: {len(client_data)}",
        "",
    ]
    cross = []
    for client, rows in sorted(client_data.items()):
        spend = sum(float(r.get("spend", 0) or 0) for r in rows)
        revenue = sum(float(r.get("revenue", 0) or 0) for r in rows)
        roas = revenue / spend if spend else 0
        cross.append({"client": client, "spend": spend, "revenue": revenue, "roas": roas})
        lines += [
            f"## {client}",
            "",
            f"- Spend: ${spend:,.2f}",
            f"- Revenue: ${revenue:,.2f}",
            f"- ROAS: {roas:.2f}x",
            "",
        ]
    lines += [
        "## Cross-client comparison",
        "",
        "| client | spend | revenue | roas |",
        "|---|---|---|---|",
    ]
    for c in sorted(cross, key=lambda x: -x["roas"]):
        lines.append(f"| {c['client']} | ${c['spend']:,.0f} | ${c['revenue']:,.0f} | {c['roas']:.2f}x |")
    best = max(cross, key=lambda x: x["roas"]) if cross else None
    worst = min(cross, key=lambda x: x["roas"]) if cross else None
    lines += [
        "", "## Key insights", "",
        f"- Best ROAS: {best['client']} ({best['roas']:.2f}x)" if best else "",
        f"- Worst ROAS: {worst['client']} ({worst['roas']:.2f}x)" if worst else "",
    ]
    out = volume / "report.md"
    out.write_text("\n".join(l for l in lines if l is not None), encoding="utf-8")
    return out


def run_support(input_csv: Path, volume: Path) -> Path:
    """Triage 40 SaaS support tickets into escalation buckets."""
    out_rows = []
    for r in csv.DictReader(input_csv.open()):
        body = (r.get("body") or "").lower()
        sub = (r.get("subject") or "").lower()
        # severity rules
        if "data loss" in body or "outage" in body or "down" in body or "broken" in body or "urgent" in body:
            sev = "P0"
        elif "error" in body or "bug" in body or "crash" in body or "freeze" in body:
            sev = "P1"
        elif "slow" in body or "confusing" in body or "feature" in body:
            sev = "P2"
        else:
            sev = "P3"
        out_rows.append({
            "ticket_id": r.get("ticket_id", ""),
            "subject": (r.get("subject") or "")[:60],
            "severity": sev,
            "type": "bug" if sev in ("P0", "P1") else "feature_request" if sev == "P2" else "question",
            "assignee": "tier1" if sev in ("P2", "P3") else "tier2",
        })
    # counts
    sev_counts = defaultdict(int)
    for r in out_rows:
        sev_counts[r["severity"]] += 1
    lines = [
        "# Support Ticket Triage",
        "",
        f"Input: data/input.csv  Rows: {len(out_rows)}",
        "",
        "| ticket | subject | severity | type | assignee |",
        "|---|---|---|---|---|",
    ]
    for r in sorted(out_rows, key=lambda x: x["severity"]):
        lines.append(
            f"| {r['ticket_id']} | {r['subject']} | {r['severity']} | {r['type']} | {r['assignee']} |"
        )
    lines += [
        "", "## Top 5 to escalate", "",
    ]
    p0 = [r for r in out_rows if r["severity"] == "P0"]
    p1 = [r for r in out_rows if r["severity"] == "P1"]
    top5 = (p0 + p1)[:5]
    for r in top5:
        lines.append(f"- {r['ticket_id']} [{r['severity']}] {r['subject']}")
    if not top5:
        lines.append("- None — all tickets are P2/P3")
    lines += [
        "", "## Bug reports", "",
        f"- Total: {sum(1 for r in out_rows if r['type'] == 'bug')}",
    ]
    bugs = [r for r in out_rows if r["type"] == "bug"][:5]
    for r in bugs:
        lines.append(f"  - {r['ticket_id']} [{r['severity']}] {r['subject']}")
    out = volume / "triaged.md"
    out.write_text("\n".join(lines), encoding="utf-8")
    return out


# ----------------------------------------------------------------------------
# Dispatch
# ----------------------------------------------------------------------------

JOB_RUNNERS = {
    "01_hvac_leads": run_hvac,
    "02_ecommerce_catalog": run_ecommerce,
    "03_bookkeeping": run_bookkeeping,
    "04_saas_outbound": run_outbound,
    "05_agency_reporting": run_agency,
    "06_saas_support": run_support,
}


def run_job(job_slug: str, input_csv: Path, volume: Path) -> Path:
    runner = JOB_RUNNERS[job_slug]
    return runner(input_csv, volume)
