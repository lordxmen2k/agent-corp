#!/usr/bin/env python3
"""Re-dispatch all 6 Fiverr-style jobs through the v2 orchestrator.

No direct model calls. Each job is:
  1) POST /api/v2/threads (create)
  2) POST /api/v2/threads/{id}/dispatch (orchestrator picks it up)
The control-plane CEO -> Worker pipeline then handles everything.
"""
import json
import os
import sys
import time
import urllib.request
import urllib.error

BASE = "http://localhost:8080"

JOBS = [
    {
        "title": "Write high-converting landing page copy for FlowSync, a project management SaaS for small agencies (5 to 25 people)",
        "brief": """Audience: agency owners (5-25 staff) drowning in Slack/Notion/Linear.
Job: write a high-converting landing page (5 sections: hero w/ headline+sub+CTA, social proof bar, 3-pillar benefits, before/after, pricing w/ 3 tiers).
Tone: confident, plain-English, no buzzwords like 'synergy' or 'unleash'. Numbers where you can.
Required: the page must mention FlowSync is $19/month for the Starter plan (only once). No fake testimonials — use placeholders like [Customer name, Agency]. Length: ~350 words of body copy plus headline + sub + CTAs.""",
    },
    {
        "title": "Design a minimalist company logo for Tico Coffee Roasters",
        "brief": """Brand: Tico Coffee Roasters (Costa Rican single-origin coffee, family-owned since 1987).
Job: design a minimalist logo (PNG, 1024x1024).
Style: serif wordmark 'Tico Coffee Roasters' with a simple coffee bean / mountain / volcano motif. Color palette: warm earth tones (espresso brown, cream, single accent of volcanic red).
Output: one PNG file at jobs/<task_id>/logo.png. Also a 1-line brand-rationale note in jobs/<task_id>/logo-notes.md.""",
    },
    {
        "title": "Write brand voice & messaging guide for Bolt Bicycle Co.",
        "brief": """Brand: Bolt Bicycle Co. (urban commuter e-bikes, premium but approachable).
Job: write a brand voice & messaging guide (~1200 words).
Required: 5 voice principles, 10 do/don't rows with concrete before/after rewrites, a 4-channel tone spectrum (Instagram captions, customer support, product page, investor deck), and a sample paragraph showing the voice in action on the 'commute without sweating' positioning.""",
    },
    {
        "title": "Translate MiraTent user manual excerpt English to Spanish",
        "brief": """Job: translate the MiraTent user-manual excerpt below (English -> neutral Latin-American Spanish, no vos/tú-only formality).
Audience: end consumers setting up a pop-up tent for the first time. Plain language, present indicative, usted is fine but not mandatory.
Output: jobs/<task_id>/translation.md with the Spanish text preserving headings and bullet structure.
Constraint: note the 'Gulfman' / 'Guy' typo in the source — translate as-is but flag it in a 1-line translator's note.

ENGLISH SOURCE (translate this):
# Setting Up Your MiraTent Pop-Up Tent

Welcome to your new MiraTent! This pop-up tent is designed to set up in under 60 seconds with no poles to thread. Follow these steps the first time you use it.

## Before You Start

- Choose a flat spot at least 3 m x 3 m, away from low branches.
- Unzip the carry bag completely. The Gulfman guy-lines are tucked in the side pocket.
- Remove the tent and let it spring into shape. If it doesn't pop open, see Troubleshooting below.

## Setting Up

1. Lay the tent flat with the door facing away from the wind.
2. Pull the front-right and back-left corners apart. The tent will rise as you pull.
3. Stake the four corners. Stake the door last.
4. Attach the rain fly if rain is expected.

## Taking It Down

1. Remove stakes in reverse order (door last).
2. Fold the tent in half, then in half again.
3. Slide it back into the carry bag. Do not force.

## Troubleshooting

If the tent doesn't pop open, check that no Velcro tabs are still holding the frame flat.
""",
    },
    {
        "title": "Write API documentation for reconcile_wallet Python function",
        "brief": """Function signature:
    def reconcile_wallet(wallet_id: str, expected_balance_cents: int,
                        transactions: list[dict], fee_bps: int = 50) -> dict

Job: write Google-style docstring + 3 pytest tests + a 1-paragraph math derivation of the fee math (50 bps = 0.5% per tx, deducted before summing; net = sum(amount_cents - fee) across confirmed txs only). Output: jobs/<task_id>/code-docs.md.

Expected return shape:
    {"status": "ok" | "mismatch" | "missing_txs",
     "computed_balance_cents": int, "delta_cents": int,
     "unmatched": list[dict]}""",
    },
    {
        "title": "Write 3-email re-engagement sequence for PawPal",
        "brief": """Brand: PawPal — direct-to-consumer dog food subscription, US.
Audience: lapsed customers (last order 90-180 days ago).
Goal: 3 emails over 14 days, target 6% reactivation.
Email 1 (Day 0): 'We've missed you + 20% off' — subject + preheader + body + CTA + footer.
Email 2 (Day 4): 'A new recipe your dog might love' — subject + preheader + body + CTA + footer.
Email 3 (Day 10): 'Last chance: subscribe and lock in this price' — subject + preheader + body + CTA + footer.

Output: jobs/<task_id>/email-sequence.md with all 3 emails. Tone: warm, second-person, 1 idea per paragraph. No fake A/B-test results. No fake discount codes — use [CODE] as placeholder.""",
    },
]


def api(method, path, body=None):
    url = f"{BASE}{path}"
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    if body is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()


def main():
    out = []
    for i, job in enumerate(JOBS, 1):
        print(f"=== Job {i}: {job['title'][:60]}", flush=True)
        st, t = api("POST", "/api/v2/threads",
                    {"title": job["title"], "brief": job["brief"]})
        if st != 200:
            print(f"  open_thread failed {st}: {t}", flush=True)
            out.append({"job": i, "error": f"open {st}: {t}"})
            continue
        thread_id = t["id"]
        print(f"  thread_id={thread_id}", flush=True)
        st, d = api("POST", f"/api/v2/threads/{thread_id}/dispatch")
        print(f"  dispatch: {st} {json.dumps(d)[:200]}", flush=True)
        out.append({"job": i, "thread_id": thread_id, "dispatch": d})
    print(json.dumps(out, indent=2))


if __name__ == "__main__":
    main()