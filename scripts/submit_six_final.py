"""Submit the six verification jobs through the real product path.

Path exercised: POST /api/v2/threads -> POST /api/v2/threads/{id}/dispatch
-> legacy company /api/jobs -> CEO -> Sales/CFO -> COO -> worker -> QC.

Every brief is self-contained: it carries the full source material AND
the exact deliverable file name, so no role has to guess.
"""
import json
import sys
import urllib.error
import urllib.request

CP = "http://localhost:8080"

JOBS = [
    {
        "key": "flowsync",
        "title": "Write high-converting landing page for FlowSync (the realtime operations platform)",
        "filename": "flowsync-landing-page.md",
        "brief": (
            "FlowSync is a real-time operations platform for SaaS companies.\n\n"
            "Write a complete 5-section landing page (~350 words body): hero, problem, "
            "solution, features, call to action. Use a confident but honest tone — no fake "
            "statistics, no invented customer logos, no pricing you cannot substantiate. "
            "If you need a number, either omit it or mark it clearly as a placeholder the "
            "owner must fill in — but prefer omitting it.\n\n"
            "Required sections (use these exact markdown headers):\n"
            "## Hero\n## Problem\n## Solution\n## Features\n## Call to Action\n\n"
            "Write the finished file to jobs/<task_id>/flowsync-landing-page.md and report "
            "that exact path to QC."
        ),
    },
    {
        "key": "tico",
        "title": "Design minimalist company logo for Tico Coffee Roasters",
        "filename": "tico-logo.md",
        "brief": (
            "Design a minimalist, modern logo concept for Tico Coffee Roasters — a small "
            "specialty coffee roaster selling single-origin beans.\n\n"
            "Produce a textual logo brief (concept, geometry, negative space, scalability), "
            "an ASCII rendition of the mark, and a color palette with hex codes.\n\n"
            "Required sections (use these exact markdown headers):\n"
            "## Concept\n## Dimensions\n## Palette\n## Typography\n## On-Asset Text\n\n"
            "The palette must list 3-5 concrete hex codes with a note on where each is used. "
            "The on-asset text section must state the exact wordmark spelling and whether it "
            "is set above, below, or inside the mark.\n\n"
            "Write the finished file to jobs/<task_id>/tico-logo.md and report that exact "
            "path to QC."
        ),
    },
    {
        "key": "bolt",
        "title": "Write brand voice and messaging guide for Bolt Bicycle Co.",
        "filename": "bolt-brand-voice.md",
        "brief": (
            "Write a brand voice guide for Bolt Bicycle Co. — a commuter bicycle company "
            "selling direct to city riders.\n\n"
            "Required sections (use these exact markdown headers):\n"
            "## Personality\n## Dos\n## Don'ts\n## Social Copy\n## Email\n\n"
            "Personality: 4 traits, each with a one-line description and a concrete "
            "example. Dos and Don'ts: 5 each, each with a short do-this / not-that example. "
            "Include 3 example social posts and 1 full example email (subject line, body, "
            "CTA). At least 300 words total.\n\n"
            "Write the finished file to jobs/<task_id>/bolt-brand-voice.md and report that "
            "exact path to QC."
        ),
    },
    {
        "key": "miratent",
        "title": "Translate MiraTent user manual excerpt English to Spanish",
        "filename": "miratent-translation.md",
        "brief": (
            "Translate the MiraTent tent setup excerpt below from English to Spanish.\n"
            "Output ONLY the Spanish translation — no English, no commentary, no notes.\n\n"
            "SOURCE (English):\n"
            "Step 1. Unpack the tent and lay the components on a flat surface. You should "
            "find the rainfly, the tent body, eight stakes, and four guy lines. Step 2. "
            "Thread the two main poles through the pole sleeves along the edge of the tent "
            "body. Step 3. Bend each pole until it clicks into place and the tent stands "
            "upright on its own. Step 4. Attach the rainfly over the top of the tent and "
            "clip it to the corners. Step 5. Stake the tent at each corner and extend the "
            "guy lines for extra stability in wind. Step 6. Check that all zippers are "
            "fully closed before you get in.\n\n"
            "Write the finished file to jobs/<task_id>/miratent-translation.md and report "
            "that exact path to QC."
        ),
    },
    {
        "key": "wallet",
        "title": "Write API documentation for reconcile_wallet Python function",
        "filename": "reconcile-wallet-docs.md",
        "brief": (
            "Write API documentation for the following Python function. The signature, "
            "parameters, return shape and fee rule are given below — document them "
            "accurately.\n\n"
            "SOURCE (Python):\n"
            "    def reconcile_wallet(wallet_id: str, expected_balance_cents: int,\n"
            "                            transactions: list[dict], fee_bps: int = 50) -> dict\n\n"
            "PARAMETERS:\n"
            "  wallet_id: str — the wallet being reconciled.\n"
            "  expected_balance_cents: int — the balance the ledger claims the wallet "
            "should have, in cents.\n"
            "  transactions: list[dict] — each dict has keys: txn_id (str), "
            "amount_cents (int, signed), status (str: \"confirmed\" or \"pending\"), and "
            "currency (str, 3-letter).\n"
            "  fee_bps: int = 50 — the platform fee in basis points (50 bps = 0.5%), "
            "deducted per confirmed transaction before summing.\n\n"
            "BEHAVIOUR (50 bps = 0.5% per transaction, deducted before summing; net = "
            "sum(amount_cents - fee) across confirmed transactions only):\n"
            "  Only transactions with status \"confirmed\" are counted. Pending "
            "transactions are ignored entirely.\n"
            "  The fee is applied per transaction, not to the total.\n\n"
            "RETURNS (a dict):\n"
            "  {\"status\": \"ok\" | \"mismatch\" | \"missing_txs\",\n"
            "   \"computed_balance_cents\": int,\n"
            "   \"delta_cents\": int,\n"
            "   \"unmatched\": list[dict]}\n"
            "  status is \"ok\" when delta_cents is 0, \"mismatch\" when the computed "
            "balance differs from expected_balance_cents, and \"missing_txs\" when the "
            "computed balance is short (the wallet is missing transactions the ledger "
            "expects).\n"
            "  delta_cents is computed_balance_cents - expected_balance_cents.\n"
            "  unmatched lists the transaction dicts that could not be reconciled.\n\n"
            "RAISES:\n"
            "  ValueError — if fee_bps is negative, or if a transaction dict is missing a "
            "required key, or if a currency code is not 3 letters.\n\n"
            "REQUIRED SECTIONS (use these exact markdown headers):\n"
            "## Signature\n## Parameters\n## Returns\n## Raises\n## Worked Example\n"
            "## Edge Cases\n\n"
            "Include a worked example with real numbers that shows the fee being applied "
            "per transaction, and at least 4 edge cases (a pending transaction, a zero-fee "
            "call, a currency mismatch, a negative amount). At least 300 words.\n\n"
            "Write the finished file to jobs/<task_id>/reconcile-wallet-docs.md and report "
            "that exact path to QC."
        ),
    },
    {
        "key": "pawpal",
        "title": "Write 3-email re-engagement sequence for PawPal",
        "filename": "pawpal-emails.md",
        "brief": (
            "Write a 3-email re-engagement sequence for inactive PawPal users — pet owners "
            "whose account has been dormant for more than 60 days. PawPal is a pet-care "
            "app for reminders, vet records, and grooming bookings.\n\n"
            "Required sections (use these exact markdown headers):\n"
            "## Email 1\n## Email 2\n## Email 3\n\n"
            "Each email must include a subject line, preheader, body copy, and a single "
            "clear CTA. Email 1 re-engages, Email 2 offers a concrete reason to return "
            "(e.g. a feature they have not used), Email 3 is the last-chance email with a "
            "clear deadline. Do not guilt-trip the reader, do not invent discount codes, "
            "and do not use fake urgency. At least 300 words total across the three "
            "emails.\n\n"
            "Write the finished file to jobs/<task_id>/pawpal-emails.md and report that "
            "exact path to QC."
        ),
    },
]


def post(url: str, payload: dict) -> dict:
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)


def get(url: str) -> dict:
    with urllib.request.urlopen(url, timeout=30) as r:
        return json.load(r)


def main() -> int:
    # --only <key>[,<key>] submits just the named jobs, so a single
    # deliverable can be re-run on a fixed runtime without re-running
    # the whole suite.
    only: list[str] = []
    if "--only" in sys.argv:
        i = sys.argv.index("--only")
        only = [k.strip() for k in sys.argv[i + 1].split(",") if k.strip()]
    jobs = [j for j in JOBS if not only or j["key"] in only]
    results = []
    for job in jobs:
        try:
            thread = post(f"{CP}/api/v2/threads", {
                "title": job["title"],
                "brief": job["brief"],
                "deliverable_filename": job["filename"],
            })
            disp = post(f"{CP}/api/v2/threads/{thread['id']}/dispatch", {})
            results.append({
                "key": job["key"],
                "thread_id": thread["id"],
                "legacy_job_id": disp.get("legacy_job_id"),
                "deliverable_filename": thread.get("deliverable_filename"),
                "ok": True,
            })
            print(f"OK   {job['key']:<10} thread={thread['id']} "
                  f"job={disp.get('legacy_job_id')} file={job['filename']}", flush=True)
        except urllib.error.HTTPError as e:
            body = e.read().decode(errors="replace")[:300]
            results.append({"key": job["key"], "ok": False, "error": body})
            print(f"FAIL {job['key']:<10} HTTP {e.code}: {body}", flush=True)
        except Exception as e:
            results.append({"key": job["key"], "ok": False, "error": str(e)})
            print(f"FAIL {job['key']:<10} {e}", flush=True)
    with open("submitted_jobs.json", "w", encoding="utf-8") as f:
        json.dump(results, f, indent=2)
    ok = sum(1 for r in results if r.get("ok"))
    print(f"\n{ok}/{len(jobs)} submitted")
    return 0 if ok == len(jobs) else 1


if __name__ == "__main__":
    raise SystemExit(main())
