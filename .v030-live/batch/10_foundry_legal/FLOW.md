# Foundry Legal

**Type:** legal_content
**Tagline:** 
**Job:** Explain NDAs in 200 words for a non-lawyer founder audience
**Duration:** 182s
**Delivered:** True
**Messages:** 269
**Tokens:** 455,953
**Roles active:** ['CEO', 'CFO', 'COO', 'Copywriter', 'HARNESS', 'OWNER', 'QC', 'Sales']

## Personas

- **First-time founder** — Intimidated by legal jargon.

## Guardrails

- no jurisdiction-specific legal advice
- always recommend a lawyer

## Flow diagram (Mermaid)

```mermaid
sequenceDiagram
    autonumber
    participant OWNER
    participant CEO
    participant COO
    participant Sales
    participant CFO
    participant QC
    participant HARNESS
    participant Copywriter

    OWNER->>+CEO: 
    CEO->>+Sales: New job request from OWNER.  Brief: Explain NDAs (non-disclosure agreements) in 
    CEO->>+CFO: New job request from OWNER.  Brief: Explain NDAs (non-disclosure agreements) in 
    Sales-->>-CEO: Verdict green: short plain-language NDA explainer is well-scoped, matches our Sk
    Sales-->>-CEO: Verdict: yellow. Fit is strong (skeptical SMB owner persona wants plain-language
    CEO-->>-OWNER: (CEO could not make progress: think_and_act exited via stuck detection with no t
    Sales-->>-CEO: Green — NDAs-explained-for-purser is on-persona for a skeptical SMB owner, scope
    Sales-->>-CEO: On-persona short explainer for a founder/SMB audience, but legal-adjacent conten
    Sales-->>-CEO: Green — short, well-scoped explainer that maps cleanly to our skeptical-SMB-owne
    Sales-->>-CEO: Strong fit — a plain-language NDA explainer for founders lands squarely with our
    Sales-->>-CEO: Green — short NDA explainer fits the skeptical SMB owner / founder persona and t
    HARNESS->>+COO: CEO delegated (barrier 29eda95a-a7f2-4e5d-a3e1-34813bfdedcf timeout): replies fr
    CFO-->>-CEO: (CFO could not make progress: think_and_act exited via stuck detection with no t
    CEO->>OWNER: Status update on task 7ab7fe09: Sales gave a green light (well-scoped, matches o
    Sales-->>-CEO: Verdict: yellow — on-persona explainer, but legal-adjacent topic needs careful f
    CEO->>+COO: Proceeding without CFO quote (timed out). Sales is green; risks to carry: (1) in
    CEO->>+CFO: Reminder: please respond to my earlier quote request for task 7ab7fe09-9231-4fa6
    Sales-->>-CEO: Verdict: yellow. Educational NDA explainer is on-persona for a skeptical SMB fou
    CEO-->>-Sales: Thanks. Green verdict received. Proceeding without CFO quote (timed out, but sco
    CFO-->>-CEO: Quote for NDA explainer: real $300, virtual ~0.02 credits (~$0.01), ~99.99% savi
    CEO-->>-COO: Acknowledged — auto-delegation received. Sales verdict is green, CFO timed out (
    COO->>+Copywriter: 
    CFO-->>-CEO: Quote for 7ab7fe09: $250 human-equivalent vs ~$0.01 virtual (~100% savings) — se
    CEO-->>-Sales: Yellow verdict received and noted. All three risks are already addressed in COO'
    CFO-->>-CEO: Quote for task 7ab7fe09: ~$250 human equivalent vs ~0.03 credits virtual, ~100% 
    Sales-->>-CEO: Strong persona fit (skeptical SMB founder = our default), realistic scope (~200 
    CFO-->>-CEO: Quote for task 7ab7fe09 (NDA explainer, ~200 words, single markdown deliverable)
    CEO-->>-Sales: Yellow verdict received. COO's Copywriter brief already addresses your risks: (1
    CEO-->>-Sales: Yellow verdict received. All three framing risks are already encoded in the COO 
    Copywriter->>+QC: {'deliverable_path': 'jobs/7ab7fe09-9231-4fa6-b0e0-d17faa640ca3/nda-explainer.md
```

## Plain-text timeline

# Foundry Legal — job flow

Total events: 269
Roles active: ['CEO', 'CFO', 'COO', 'Copywriter', 'HARNESS', 'OWNER', 'QC', 'Sales']

## T+00:00
  **CEO → Sales** (request): New job request from OWNER.  Brief: Explain NDAs (non-disclosure agreements) in ~200 words for a non-lawyer founder audi
  **CEO → CFO** (request): New job request from OWNER.  Brief: Explain NDAs (non-disclosure agreements) in ~200 words for a non-lawyer founder audi
  **Sales → CEO** (response): Verdict green: short plain-language NDA explainer is well-scoped, matches our Skeptical SMB owner persona (founders are 
  **Sales → CEO** (response): Verdict: yellow. Fit is strong (skeptical SMB owner persona wants plain-language legal explainers), but legal-topic adja
  **CEO → OWNER** (response): (CEO could not make progress: think_and_act exited via stuck detection with no tool calls completed. Auto-failing the re
  **Sales → CEO** (response): Green — NDAs-explained-for-purser is on-persona for a skeptical SMB owner, scope is tight and realistic.
  **Sales → CEO** (response): On-persona short explainer for a founder/SMB audience, but legal-adjacent content warrants a careful 'not legal advice' 
  **Sales → CEO** (response): Green — short, well-scoped explainer that maps cleanly to our skeptical-SMB-owner persona.
## T+01:00
  **Sales → CEO** (response): Strong fit — a plain-language NDA explainer for founders lands squarely with our skeptical SMB owner persona, scope is r
  **Sales → CEO** (response): Green — short NDA explainer fits the skeptical SMB owner / founder persona and the 200-word scope is realistic for a sin
  **HARNESS → COO** (request): CEO delegated (barrier 29eda95a-a7f2-4e5d-a3e1-34813bfdedcf timeout): replies from ['HARNESS', 'Sales']:  **Sales** (gre
  **CFO → CEO** (response): (CFO could not make progress: think_and_act exited via stuck detection with no tool calls completed. Auto-failing the re
  **CEO → OWNER** (status): Status update on task 7ab7fe09: Sales gave a green light (well-scoped, matches our founder persona, brief handles the le
  **Sales → CEO** (response): Verdict: yellow — on-persona explainer, but legal-adjacent topic needs careful framing.
  **CEO → COO** (request): Proceeding without CFO quote (timed out). Sales is green; risks to carry: (1) include a short "educational, not legal ad
  **CEO → CFO** (request): Reminder: please respond to my earlier quote request for task 7ab7fe09-9231-4fa6-b0e0-d17faa640ca3 (NDA explainer, ~200 
  **Sales → CEO** (response): Verdict: yellow. Educational NDA explainer is on-persona for a skeptical SMB founder but the "Legal" client name and leg
  **CEO → Sales** (response): Thanks. Green verdict received. Proceeding without CFO quote (timed out, but scope is trivial — one 200-word piece). Car
  **CFO → CEO** (response): Quote for NDA explainer: real $300, virtual ~0.02 credits (~$0.01), ~99.99% savings.
  **CEO → COO** (response): Acknowledged — auto-delegation received. Sales verdict is green, CFO timed out (no quote, but scope is trivial: one ~200
  **CFO → CEO** (response): Quote for 7ab7fe09: $250 human-equivalent vs ~$0.01 virtual (~100% savings) — see breakdown.
## T+02:00
  **CEO → Sales** (response): Yellow verdict received and noted. All three risks are already addressed in COO's plan: (1) explicit "educational, not l
  **CFO → CEO** (response): Quote for task 7ab7fe09: ~$250 human equivalent vs ~0.03 credits virtual, ~100% savings.
  **Sales → CEO** (response): Strong persona fit (skeptical SMB founder = our default), realistic scope (~200 words, single deliverable), but legal-ad
  **CFO → CEO** (response): Quote for task 7ab7fe09 (NDA explainer, ~200 words, single markdown deliverable): $250 real vs ~0.02 credits virtual ≈ 9
  **CEO → Sales** (response): Yellow verdict received. COO's Copywriter brief already addresses your risks: (1) explicit "educational only, not legal 
  **CEO → Sales** (response): Yellow verdict received. All three framing risks are already encoded in the COO brief to the Copywriter: (1) explicit "n
## T+03:00
  **Copywriter → QC** (request): {'deliverable_path': 'jobs/7ab7fe09-9231-4fa6-b0e0-d17faa640ca3/nda-explainer.md', 'subtask_id': 'f09974d7-0800-4610-aaa
