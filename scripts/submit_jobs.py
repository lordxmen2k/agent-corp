"""Submit all 6 Fiverr-style jobs as an end user would (POST thread + dispatch)."""
import json
import sys
import time
import urllib.request

BOT_ID = {
    "designer": "4a472ea61c6a",
    "engineer": "f294b87288c7",
    "writer":   "02b58e3f167e",
    "marketer": "cce9898a4bb3",
}

JOBS = [
    # Job 2: logo (designer, image gen)
    ("logo", BOT_ID["designer"], "Design a minimalist company logo for Tico Coffee Roasters", """Design a minimalist company logo for "Tico Coffee Roasters" — a fictional Costa Rican specialty coffee brand.

Brand attributes:
- Single-origin beans from Tarrazú region.
- Roasts in small batches (5kg/week).
- Audience: third-wave coffee drinkers in their 30s who care about origin and roast date.
- Mood: honest, earthy, no marketing fluff — think Stumptown's restraint crossed with a Costa Rican mountain sunrise.

Constraints:
- Style: minimalist line mark or single-color wordmark, NOT a busy illustration.
- Color: works in pure black on white AND in a single accent color (warm orange, hex #D97757).
- Concept to explore: a coffee bean that doubles as a mountain peak, OR a coffee cup with steam forming a volcano silhouette.
- Must be legible at 32px favicon size.
- Show one primary version + one monochrome fallback.

Deliverable: logo.svg file. If your image tool can only produce raster, generate a high-quality PNG (1024×1024) and save it as logo.png. Document any assumptions in a short note inside the file."""),

    # Job 3: brand voice guide (writer)
    ("brand-voice", BOT_ID["writer"], "Write brand voice & messaging guide for Bolt Bicycle Co.", """Write a brand voice & messaging guide for "Bolt Bicycle Co." — a fictional direct-to-consumer bike maker based in Brooklyn, NY.

Brand context:
- They make two bikes: the Bolt One (steel commuter, $1,200) and the Bolt Long Haul (touring, $1,800).
- Sold exclusively direct online, no dealers.
- Founder came from finance, left to make bikes after years of commuting on a hand-me-down Peugeot.
- Audience: 25–40 year-olds in dense US/Canadian cities who bike to work 3+ days/week, but who are tired of bike shop gatekeeping.
- Brand promise: "The bike that just works. For ten years."

Deliverable (single markdown file brand-voice.md) — sections:
1. Voice principles (3–5 bullets, each 1 sentence).
2. Do / Don't word pairs (10 rows).
3. Tone spectrum — describe how the voice shifts between (a) product page, (b) email subject line, (c) Instagram caption, (d) customer service reply. 1–2 sentences per channel.
4. Messaging hierarchy — list the 3 things we'd always want to say in that order.
5. Sample paragraph — write one paragraph (60–80 words) of homepage hero copy that demonstrates the voice.

No filler. No "synergy". No exclamation marks."""),

    # Job 4: translation English->Spanish (writer, miniMax-M2.7 multilingual)
    ("translation", BOT_ID["writer"], "Translate MiraTent user manual excerpt English to Spanish", """Translate the following English user-manual excerpt for "MiraTent" (a fictional lightweight backpacking tent) into neutral Latin American Spanish.

Source text (verbatim, do NOT change the English):

---
Getting Started with Your MiraTent 1P

Congratulations on your new shelter. The MiraTent 1P weighs 780 g and pitches in under three minutes, so it's designed for backpackers who want to cover distance, not fight with their tent.

Step 1 — Unpack and check the contents. Inside the stuff sack you should find the tent body, the DAC NFL 8.7mm pole, and twelve MSR MiniGroundhog stakes. Lay everything out on a flat rock or your footprint before you start.

Step 2 — Insert the pole. The pole has a single hub at the top; slide each end into the matching grommet on the tent body. The tent will self-support — you don't need to stake it first to check fit.

Step 3 — Stake out. Drive each stake at a 45° angle, head pointing away from the tent, until the loop is snug but the fabric is not overstretched. If the ground is frozen, use the included snow stake instead.

Step 4 — Attach the rain fly. The fly is color-coded: red clips mate with red anchors on the tent body. If you force a clip that doesn't match, you're putting it on wrong.

Step 5 — Guy out the vestibule. Two short cords come pre-attached. Stake them out perpendicular to the door for a dry entry.

Warnings: Never cook inside the tent — carbon monoxide is colorless and odorless. In high winds, orient the narrow end into the prevailing wind. If the pole snaps, return it to DAC for warranty replacement; do not attempt field repair with the included repair sleeve unless it is an emergency.
---

Deliverable:
1. The Spanish translation, faithful to the source (no omissions, no additions).
2. A "Translator's Notes" section at the bottom (max 6 bullets).
3. Output a single markdown file named translation.md."""),

    # Job 5: code documentation (engineer)
    ("code-docs", BOT_ID["engineer"], "Write API documentation for reconcile_wallet Python function",
     "Write complete API documentation (Google-style docstrings + a README.md) for the following Python function. This is a real snippet from an internal project.\n\n"
     "Code:\n"
     "```python\n"
     "def reconcile_wallet(\n"
     "    *,\n"
     "    db: sqlite3.Connection,\n"
     "    hold_id: str,\n"
     "    settle_amount_cents: int,\n"
     "    now: datetime | None = None,\n"
     "    on_partial: Literal[\"hold\", \"release\", \"ask\"] = \"hold\",\n"
     "    fee_bps: int = 25,\n"
     ") -> ReconcileResult:\n"
     "    # Resolve a payment hold against an actual settlement.\n"
     "    # Holds money in escrow; settle_amount_cents is what the upstream\n"
     "    # gateway actually transferred. Returns the new ledger row,\n"
     "    # the resulting hold state, and any fee the platform keeps.\n"
     "```\n\n"
     "Deliverable:\n"
     "1. Expanded docstring with: Args (one bullet per param), Returns, Raises, Example (a copy-pasteable call with realistic numbers), Thread safety notes.\n"
     "2. A `fee_bps` math note — explain what fee_bps means (basis points), with example: settle_amount_cents=10000, fee_bps=25 -> platform keeps X cents.\n"
     "3. Three failure-mode test cases in pytest style.\n"
     "4. Save everything to code-docs.md.\n\n"
     "No filler sentences. If something is unclear from the brief, name it as 'TBD: <question>' rather than inventing behavior."),

    # Job 6: email sequence (marketer)
    ("email-sequence", BOT_ID["marketer"], "Write 3-email re-engagement sequence for PawPal", """Write a 3-email re-engagement sequence for "PawPal" — a fictional pet adoption app that matches first-time owners with rescue animals in their city.

Audience: people who downloaded PawPal 14 days ago, completed the profile questionnaire, but have NOT yet adopted or favorited an animal.

Goal of the sequence: drive a first adoption or favorite. NOT push notifications. NOT generic "we miss you" copy. Three emails only, with these send slots:
- Email 1: Day 14 (right now)
- Email 2: Day 17
- Email 3: Day 21

For EACH email, deliver:
- A subject line (≤ 50 chars, no emoji, no ALL CAPS)
- A preheader (≤ 90 chars)
- A body of 80–150 words. Plain text only.
- One clear CTA button (4 words max).
- A short "why we sent this" footer (one sentence).

Sequence arc:
- Email 1 is a gentle nudge: surface ONE specific animal currently listed in their area (you can invent the animal's name, breed, age, and one quirk).
- Email 2 is social proof — feature one short story of a successful adoption (invent a name + 1-line quote from the adopter).
- Email 3 is a final honest nudge — "If now isn't the right time, that's fine. Here's how to pause notifications without losing your profile."

Output everything to email-sequence.md as a single document."""),
]


def api(method, path, body=None):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(
        f"http://localhost:8080{path}",
        data=data,
        method=method,
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req) as r:
            txt = r.read().decode("utf-8")
            return json.loads(txt) if txt else None
    except urllib.error.HTTPError as e:
        print(f"  HTTP {e.code} {method} {path}: {e.read().decode('utf-8')[:200]}", file=sys.stderr)
        return None


def main():
    results = []
    for slug, bot_id, title, brief in JOBS:
        # Title = first sentence of brief, capped 120 chars
        first = brief.split("\n", 1)[0].strip().rstrip(":")[:120]
        # Create thread
        thread = api("POST", "/api/v2/threads", {
            "title": title,
            "brief": brief,
            "assigned_bots": [bot_id],
        })
        if not thread:
            print(f"FAIL create {slug}")
            continue
        tid = thread["id"]
        # Dispatch
        dispatch = api("POST", f"/api/v2/threads/{tid}/dispatch")
        print(f"{slug}: thread={tid[:8]} dispatch={dispatch}")
        results.append({"slug": slug, "thread_id": tid, "title": title, "bot_id": bot_id})
        time.sleep(2)  # avoid hammering

    print("\n--- SUBMITTED ---")
    for r in results:
        print(f"  {r['slug']}: {r['thread_id']}")


if __name__ == "__main__":
    main()