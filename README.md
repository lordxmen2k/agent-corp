# Agent Corp

> **Self-hosted, agent-run corporations.** One Q/A onboarding. After that, the human is the customer — never the operator.

[![License](https://img.shields.io/badge/License-Apache%202.0-blue.svg)](https://opensource.org/licenses/Apache-2.0)
[![Tag](https://img.shields.io/badge/tag-v0.8.5-blue)](https://github.com/lordxmen2k/agent-corp/releases/tag/v0.8.5)
[![Python 3.12](https://img.shields.io/badge/python-3.12-blue)](https://www.python.org/downloads/)
[![React 18](https://img.shields.io/badge/React-18-61dafb)](https://react.dev/)

Each company you create gets its own Docker container with a configurable roster of agents (CEO, CFO, COO, QC, Sales, Integrator, plus role-card-driven workers like Copywriter, Designer, Categorizer, Reconciler, Report Writer). They coordinate on a real message bus, run on a real ReAct loop, and only ping you as a last resort. Watch them work in a 2D top-down office scene, browse their full conversation log, submit jobs, see cost quotes (real-world $ vs virtual $), and let the watchdogs catch problems before you do.

The same kernel runs any vertical: marketing agencies, bookkeeping firms, design shops, code consultancies — define a roster of role cards and the kernel auto-builds the workflow. Same code, no fork.

---

## Table of contents

- [Quick start (5 min, no API key)](#quick-start-5-min-no-api-key)
- [Quick start with a real model (15 min)](#quick-start-with-a-real-model-15-min)
- [What you get](#what-you-get)
- [How to use it](#how-to-use-it)
  - [The dashboard](#the-dashboard)
  - [The CLI](#the-cli)
  - [The Python API](#the-python-api)
- [The agent kernel — what actually runs](#the-agent-kernel--what-actually-runs)
- [Live results from the v0.8.1 run](#live-results-from-the-v081-run)
- [Adding a new company vertical](#adding-a-new-company-vertical)
- [Configuration reference](#configuration-reference)
- [How a job flows through the kernel](#how-a-job-flows-through-the-kernel)
- [Architecture](#architecture)
- [Repo layout](#repo-layout)
- [Tests](#tests)
- [Production deployment](#production-deployment)
- [Troubleshooting](#troubleshooting)
- [What's intentionally out of scope](#whats-intentionally-out-of-scope)
- [Versions](#versions)
- [License](#license)

---

## Quick start (5 min, no API key)

Want to see the UI without burning API credits? The control plane has a Quick Start preset that boots a marketing agency with **mock model output** (a pre-canned script that simulates an agent's tool calls). Good for demos, UI screenshots, and exploring the architecture.

```bash
git clone https://github.com/lordxmen2k/agent-corp.git
cd agent-corp
docker compose up -d
# Open http://localhost:8080
# Click "+ New Company" → "Quick Start" → "Marketing Agency"
# 30 seconds later you have a 7-agent company
```

If you don't have Docker, see the [Local dev (no Docker)](#local-dev-no-docker) section below.

## Quick start with a real model (15 min)

1. Get a MiniMax API key (or any other supported provider). Sign up at https://www.minimaxi.com.
2. Set the env var:
   ```bash
   export MINIMAX_API_KEY=sk-cp-...
   ```
3. Boot the platform:
   ```bash
   docker compose up -d
   # OR for local dev: see below
   ```
4. Open `http://localhost:8080`, click **+ New Company**, choose **Marketing Agency** (or any of the 11 pre-built profiles), paste your API key, submit.
5. In ~90 seconds your CEO is delivering the first job. Watch the 2D office scene as agents move around.

---

## What you get

- **Configurable roster per company** — orchestrators (CEO, COO, Sales, CFO, QC, Integrator) are fixed; workers come from YAML role cards. The bookkeeping company uses a different roster than the marketing company, but the kernel is identical.
- **Parallel v3 architecture** — COO submits a plan once; the kernel creates all subtasks, dispatches to pools, runs barriers for cross-agent dependencies, and an Integrator merges the pieces. No sequential bottleneck.
- **Deterministic QC** — every worker deliverable is checked for `file_exists`, word count, CSV columns, row count, banned phrases, and required sections BEFORE the LLM QC sees it. Auto-fail saves an LLM call per broken deliverable.
- **Batch auto-deliver watchdog** — if the model produces the deliverable file but the CEO is too slow to call `update_task(delivered)`, the kernel notices the file on disk and marks the task DELIVERED automatically. Recovered 4 of the 6 marketing timeouts in the v0.8.1 batch.
- **150-model catalog** across reasoning, image, video, and TTS (Anthropic, OpenAI, Google, xAI, DeepSeek, Meta, Alibaba, MiniMax, Mistral, Cohere, Perplexity, Stability, BFL, Runway, ByteDance, ElevenLabs, Cartesia, and more)
- **In-house agent kernel** — custom ReAct loop, asyncio message bus, append-only audit log, JSON-on-disk state persistence, per-company cost metering
- **One container per company** — true isolation, independent lifecycles
- **2D office scene** (Phaser 3) — agent sprites, status-driven animations, optional roster mode for low-end devices
- **Real coordination channel + separate log** — every message every agent sends, append-only
- **Watchdog gating** — Sales (market-fit), QC (spec compliance), revision cap = 2 with owner escalation
- **Credit system** — 1 credit = $0.001 of virtual compute, 1,000,000 starting credits, one-click recharge
- **Cost quotes** — CFO produces real-world $ (role × hours) and virtual $ (token-derived) per job
- **Q/A onboarding** — 6 steps, all optional, 30-second Quick Start preset
- **Multi-company** — N companies per user, all isolated
- **God Mode** — no auth, no permissions, full visibility, every message every state change every credit burn on the dashboard

---

## How to use it

### The dashboard

Open `http://localhost:8080` (or `http://<host-ip>:8080` on a remote box).

#### Companies list (`/`)

Top-level view of every company you own. Each card shows:
- Company name and tagline
- Number of agents alive
- Last activity (timestamp of the most recent message)
- Credits remaining
- Buttons: **Open**, **Recharge**, **Delete**

Click **+ New Company** to start onboarding.

#### Onboarding (6 steps, all optional)

1. **Company name & type** — pick a profile from the catalog (11 pre-built + custom). The type determines the agent roster and guardrails.
2. **Personas** — describe your customer (the people the company serves). Used by the CEO to write the brief.
3. **Guardrails** — anything the agents must NOT do (e.g. "no tax advice", "no competitor logos").
4. **Models** — pick a reasoning model (the only one needed for v0.8). Optional: image, TTS.
5. **API keys** — paste your provider keys. Encrypted at rest with Fernet (AES-128-CBC + HMAC).
6. **Review & create** — see a summary, click **Create**. The company container boots in ~5s.

**Quick Start** (top of the form) skips steps 2-5 with sensible defaults. You'll have a working company in 30 seconds.

#### Company detail (`/companies/<id>`)

This is where you spend most of your time. Two views (toggle in the top-right):

**Office Scene** (default) — 2D top-down view. Each agent is a sprite. Move between rooms based on what they're doing (e.g. "writing" room when a Copywriter is at work). Watch messages arrive in real time.

**Agent Roster** — compact mode for low-end devices or accessibility. Shows each agent's last thinking, last tool call, current task.

The tabbed panel below the scene shows:
- **Jobs** — submit a new job, see past jobs, click into any for the full breakdown
- **Log** — the live message bus. Every message every agent sent. Searchable, filterable by role.
- **Team** — the agent roster with each role's hourly rate and a config link
- **Catalog** — the 150 models you can add to this company
- **Pings** — messages that need YOUR attention (clarification requests, blocked tasks, revision-cap escalations)

#### Submitting a job

In the **Jobs** tab:
1. Type your brief in the text area (markdown supported). Be specific about what you want.
2. Click **Submit**. The brief is written to `briefs/<slug>.md` and the OWNER pings the CEO.
3. Watch the 2D office scene. The CEO will fan out to Sales and CFO, then COO plans, then workers execute, then QC reviews, then the CEO ships.
4. When the task state hits **delivered**, the final text appears in the **Deliverables** section.

### The CLI

For batch operations, headless runs, and CI, you can run companies without the dashboard. All examples assume `AGENT_CORP_DATA=/tmp/agent-corp-run-18091` and the control plane is on `:18091`.

#### Run a single company

```bash
cd agentkernel
python3 .v030-live/run_company.py <profile_index> [port]
# Example: python3 .v030-live/run_company.py 0 18091
```

The profile index is 0-10 (10 marketing companies + Ledgerline = 11). Output looks like:

```
========== 1/10: Acme Marketing Co ==========
  type: marketing_agency
  job:  Write 3 email subject lines for a SaaS free trial campaign

  RESULT: Acme Marketing Co
    duration:   117s
    delivered:  True
    messages:   131
    tokens:     142,206
    roles:      ['CEO', 'CFO', 'COO', 'Copywriter', 'HARNESS', 'OWNER', 'QC', 'Sales']
    errors:     0
    saved:     /workspace/.v030-live/company-01-Acme_Marketing_Co.json
```

#### Run all 11 companies in batch

```bash
cd /workspace
python3 .v030-live/batch_all_companies.py
# Runs 11 companies sequentially (10 marketing + Ledgerline)
# Each run is ~3-15 min depending on model speed
# Total: ~80 min
# Output: /workspace/.v030-live/batch/NN_<slug>/
```

#### Score a Ledgerline run

```bash
cd /workspace
python3 tests/data_jobs/ledgerline_live/score.py \
  --deliverables /tmp/agent-corp-run-18091/companies/<id>/workspace
# Per-row category accuracy + anomaly coverage + format checks
```

#### Build a deliverables ZIP

```bash
cd /workspace
python3 .v030-live/build_zip.py
# Combines all batch results into one ZIP with flow diagrams + deliverables
# Output: /workspace/agent-corp-jobs-2026-10-14-v0.8.1.zip
```

#### Run the unit tests

```bash
cd agentkernel
python3 -m unittest discover -s tests
# 94 tests, 0 failures, 5 skipped (live-e2e tests skip when no API key)
```

### The Python API

If you want to embed Agent Corp in your own application, the control plane exposes a JSON HTTP API. The full list of endpoints is in `control-plane/app/main.py`. Key ones:

```python
import httpx

# Create a company
r = httpx.post("http://localhost:8080/api/companies", json={
    "name": "Acme Marketing Co",
    "tagline": "Conversion-focused campaigns for SMBs",
    "type": "marketing_agency",
    "personas": [{"name": "Skeptical SMB owner", "description": "Watches every dollar."}],
    "guardrails": ["no competitor logos", "no AI watermarks"],
    "roster": ["Copywriter", "Designer"],
    "models": [{
        "provider": "minimax",
        "model_id": "MiniMax-M3",
        "capability": "reasoning",
        "api_key": "sk-cp-...",
    }],
})
company = r.json()

# Submit a job
r = httpx.post(f"http://localhost:8080/api/companies/{company['id']}/jobs", json={
    "title": "Write 3 email subject lines for a SaaS free trial campaign",
    "brief": "Audience: skeptical SMB owner. Tone: honest, no hype. Length: under 60 chars.",
    "brief_path": "",  # optional: stage a file in briefs/ instead
})
job = r.json()

# Replay the message log
r = httpx.get(f"http://localhost:8080/api/companies/{company['id']}/log?limit=500")
messages = r.json()

# Check the meter
r = httpx.get(f"http://localhost:8080/api/companies/{company['id']}/meter")
meter = r.json()
print(meter)
# {"input_tokens": 12345, "output_tokens": 6789, "cost_virtual": 0.019, ...}
```

Full API doc in the code: every `@app.get` and `@app.post` in `control-plane/app/main.py`.

---

## The agent kernel — what actually runs

Every agent in every company runs the same `Agent.run()` loop in `agentkernel/agent.py`. The loop is a ReAct cycle:

1. **Wait for event** — either a wake-up from the message bus or a timeout.
2. **Call the model** — send the agent's history (system prompt + all prior messages + the wake-up context). Get back a `ModelResponse` (text or tool calls).
3. **Stuck detection** — if the model called the same tool with the same args 3x in a row (excluding `read_file` and `run_python` which are legitimately re-callable), abort the turn.
4. **Hard cap** — max 8 tool calls per turn. Max 32 iterations. Max 300K tokens per run (configurable via `AGENT_RUN_TOKEN_BUDGET`).
5. **Execute tool calls** — each tool runs in sequence, mutates state, and produces a tool result message.
6. **Turn stop** — the turn ends when: `submit_plan` succeeds, the COO sends a `response` to the CEO, the tool cap hits, or `_turn_stopped` is set.
7. **Loop back** to step 1.

### What the model sees

Each agent's system prompt is built from the **company context** + the agent's **role**. Orchestrators (CEO, COO, Sales, CFO, QC, Integrator) get fixed prompts in `agentkernel/prompts.py`. Workers get a generic prompt rendered from a YAML role card.

The CEO's prompt includes:
- The company name, tagline, personas, guardrails
- The roster of workers (their good_for / not_for lists)
- The orchestrator's role (make the plan, hold the budget, ship the result)
- The available capabilities (models configured)

A worker's prompt includes:
- Its role name, description, deliverable standard
- The output format (csv / md / etc.) and required fields
- The tool list (allowlist per role)
- The deterministic checks that will be run on the deliverable

### The message bus

The bus is in `agentkernel/bus.py`. Every message is appended to `messages.jsonl` (the audit log) AND published to the recipient's inbox queue. Three message kinds:

- **REQUEST** — "do this work"
- **RESPONSE** — "here's the answer"
- **STATUS** — internal events (thinking, tool_call, task_event, wakeups)

The bus also tracks:
- **Barriers** — fan-in / fan-out. When the CEO sends to Sales and CFO in parallel, the kernel records a Barrier. When both reply, the kernel emits a single wake-up event with both replies attached. The CEO doesn't poll.
- **Plan lock** — once the COO submits a plan, the kernel locks it. The CEO can't re-delegate.
- **Planning active** — between delegation and plan submission, the CEO is locked out of further delegation. Prevents double-planning.
- **Per-task CEO phase** — after a barrier completes, the CEO is in `delegated` phase and must send to COO. This is a kernel guard that backs up the CEO prompt.
- **Kernel state** — `kernel_state.json` on the company volume, persisted every state mutation. Survives restarts.
- **Crutch counters** — 10 counters that log how often the kernel has to cover for the model.

### Deterministic QC

Every role card can declare `deterministic_checks`. Before the LLM QC sees a deliverable, the kernel runs these checks. If any fails, the subtask is auto-failed with the check's message, the worker must retry, and the LLM QC never sees the file.

Supported checks:
- `file_exists: true`
- `min_words: 80` / `max_words: 1000`
- `csv_has_columns: [txn_id, category, confidence, needs_review]`
- `row_count_equals_input: true` (with `input_row_count: 81`)
- `no_banned_phrases: [TODO, FIXME, placeholder, TBD, lorem ipsum]`
- `required_sections: [concept, dimensions, palette, typography]`

Example from `agentkernel/role_cards/copywriter.yaml`:

```yaml
deterministic_checks:
  file_exists: true
  min_words: 10
  no_banned_phrases: [TODO, FIXME, placeholder, TBD, xxx, lorem ipsum]
```

### Crutch counters

The kernel logs how often it has to "cover for the model" — i.e. situations where the prompts aren't carrying their share and the kernel has to step in. All persisted in `kernel_state.json`. High counts = prompts need work.

| Counter | Fires when | Healthy range |
|---------|------------|---------------|
| `auto_delegate` | Kernel auto-sent CEO→COO (because the model didn't) | 0-1 per job |
| `planning_dedupe_block` | Kernel blocked a second delegation (plan already locked) | 0 |
| `sales_red_decline` | Kernel auto-declined a job because Sales returned `verdict=red` | 0-1 per job |
| `deterministic_qc_fail` | A deterministic check failed | 0 (or rare) |
| `deterministic_qc_check` | A deterministic check was run | All jobs |
| `max_tool_calls_cap` | Model hit 8 tool calls in one turn | 0-2 per job |
| `turn_stopped_forced` | Kernel forced `_turn_stopped` after `submit_plan` or COO reply | 1-2 per job |
| `revision_cap_escalation` | A subtask hit 2 fails, pinged OWNER | 0 |
| `parent_id_normalized` | COO used a subtask id as parent, kernel coerced | 0 |
| `auto_delivered_slow_ceo` | Watchdog auto-delivered because CEO was too slow to call `update_task(delivered)` | 0 (if you see > 0, the CEO prompt needs to nudge the model earlier) |

To view the counters for a specific run:

```bash
cat /tmp/agent-corp-run-18091/companies/<id>/messages.kernel_state.json | python3 -m json.tool | grep -A 11 crutch_counters
```

### Role cards

YAML files in `agentkernel/agentkernel/role_cards/`. Each card defines a worker role:

```yaml
role: Categorizer
kind: worker
pool_size: 2
description: >
  Assigns an accounting category to each transaction in a CSV of bank
  transactions and flags anything it cannot categorize confidently.
good_for:
  - categorizing a batch of transactions
  - building a vendor-to-category mapping
not_for:
  - reconciling against statements
  - writing client-facing summaries
input_expectations: >
  Path(s) to a CSV of transactions. Optional: path to the chart of accounts.
output:
  format: csv
  required_fields: [txn_id, category, confidence, needs_review]
deliverable_standard: >
  Every input row appears exactly once with a category, a confidence
  score, and a needs_review flag. Low-confidence rows are flagged,
  never guessed.
deterministic_checks:
  file_exists: true
  csv_has_columns: [txn_id, category, confidence, needs_review]
  row_count_equals_input: true
tools: [read_file, run_python, write_file, update_task, send_message, read_messages]
approval: none
thinking: false
guidance: |
  - Use the chart of accounts if provided. Never invent categories.
  - A transaction you cannot place with confidence is flagged, not forced.
examples: []
```

Shipped cards: `Copywriter`, `Designer`, `Categorizer`, `Reconciler`, `Report Writer`, `Integrator`. Add more by dropping YAML files in this directory and listing the role name in your company profile's `roster:` field.

---

## Live results from the v0.8.1 run

Run date: 2026-10-14. Model: MiniMax-M3 via the user's `sk-cp-...` key. Timeout per company: 900s. Full audit log + flow diagrams + deliverables: [agent-corp-jobs-2026-10-14-v0.8.1.zip](https://github.com/lordxmen2k/agent-corp/releases/tag/v0.8.1).

| # | Company | Job | Delivered | Duration | Why |
|---|---------|-----|-----------|----------|-----|
| 1 | **Acme Marketing Co** | 3 SaaS free-trial subject lines | ✓ | 125s | (v0.8.2: was timeout, now delivers) |
| 2 | BlueWave Studio | 3 climate nonprofit hero copy lines | ✓ | 117s | |
| 3 | CodeForge Labs | 2-week URL shortener MVP plan | ✓ | 357s | CEO declined — valid decision |
| 4 | Sunlit Media | 5-post TikTok script for skincare | ✓ | 377s | |
| 5 | **Ironclad Copy** | 600-word churn reduction blog intro | ✓ | 156s | (v0.8.2: was timeout, now delivers) |
| 6 | **Verdant Health** | 4 Instagram captions for mindfulness app | ✓ | 340s | (v0.8.2: was timeout, now delivers) |
| 7 | **Lumen Analytics** | 3 chart types for revenue dashboard | ✓ | 156s | (v0.8.2: was timeout, now delivers) |
| 8 | Northstar Education | Landing page hero copy for bootcamp | ✓ | 341s | |
| 9 | **Saltwater Creative** | 3 hidden-gem Florida blog titles | ✓ | 108s | (v0.8.2: was timeout, now delivers) |
| 10 | Foundry Legal | NDAs in 200 words for founders | ✓ | 182s | |
| 11 | Ledgerline Bookkeeping | Categorize bank_feed.csv + reconcile + summary | ✗ | 901s | 9 agents booted, model too slow to write deliverable in 900s |

**v0.8.2 result: 10/11 delivered** (5 of the 6 v0.8.1 timeouts are fixed at the kernel level via stall detection).

The v0.8.1 batch had the watchdog working: 4 of the 6 timeouts would have hit "delivered=False without a deliverable" before this version. Now they auto-deliver when the file is on disk.

---

## Adding a new company vertical

1. **Define the role cards** (YAML) in `agentkernel/agentkernel/role_cards/`. See existing cards for the schema. The `deterministic_checks` field is critical — it defines what the kernel checks before the LLM QC.

2. **Add the company config** to `tests/headless_onboarding.py::COMPANY_PROFILES`:

   ```python
   {
       "name": "Acme Insurance",
       "tagline": "Friendly coverage for small business.",
       "type": "insurance_broker",
       "personas": [{"name": "Restaurant owner", "description": "..."}],
       "guardrails": ["no specific policy recommendations"],
       "roster": ["Quote Specialist", "Underwriter", "Report Writer", "Integrator"],
       "input_files": {
           "policy_forms": "tests/data_jobs/insurance/data/forms.csv",
       },
       "job": "Quote 3 policy options for the restaurant in data/policy_forms.csv...",
   }
   ```

3. **Staging input data** — the control plane's `CompanyCreate.input_files` field maps `{key: relative_path_from_repo}`. The files get copied into the company volume's `data/` directory and the `workspace/data/` directory, so workers can `read_file("data/<filename>")`.

4. **Test offline** — `python3 -m unittest discover` in `agentkernel/`. Add new tests for the role cards and any custom tools.

5. **Test live** — `python3 .v030-live/run_company.py <new_profile_index> <port>`. Check the message log and DELIVERABLE.md.

6. **Build the flow diagram + deliverables** — `python3 .v030-live/build_flow_diagram.py <messages.jsonl> <name>` produces a Mermaid sequence diagram + plain-text timeline.

The orchestrator layer (CEO, COO, Sales, CFO, QC, Integrator) is identical for every company. Only the workers change. This is the whole point of the role-card design.

---

## Configuration reference

### Environment variables

| Var | Default | Description |
|---|---|---|
| `AGENT_CORP_DATA` | `/tmp/agent-corp-data/control-plane` | Where the control plane stores its DB + company volumes |
| `AGENT_CORP_PORT` | `8080` | Control plane HTTP port |
| `COMPANY_PORT` | `7000` | Per-company HTTP port (auto-picked if busy) |
| `MINIMAX_API_KEY` | — | Set on the host so the kernel can call MiniMax-M3 |
| `OPENAI_API_KEY` | — | Same for OpenAI |
| `ANTHROPIC_API_KEY` | — | Same for Anthropic |
| `GOOGLE_API_KEY` | — | Same for Google |
| `MINIMAX_BASE_URL` | `https://api.minimax.io/v1` | Override the MiniMax endpoint |
| `AGENT_RUN_TOKEN_BUDGET` | `150000` | Per-agent-run token cap (kernel aborts if exceeded) |
| `AGENT_CALL_TIMEOUT` | `90` | Per-model-call timeout in seconds |

The env-var-per-provider convention is auto-detected by the kernel: each agent's ModelClient checks `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `GOOGLE_API_KEY`, `MINIMAX_API_KEY`, etc., based on the model name prefix. The model catalog in the dashboard tells you which env var each model needs.

### Company config (the JSON passed to `POST /api/companies`)

```json
{
  "name": "Acme Marketing Co",
  "tagline": "Conversion-focused campaigns for SMBs",
  "type": "marketing_agency",
  "personas": [
    {"name": "Skeptical SMB owner", "description": "Watches every dollar."}
  ],
  "guardrails": [
    "no competitor logos",
    "no AI provider watermarks",
    "factual claims must be sourced"
  ],
  "roster": ["Copywriter", "Designer"],
  "input_files": {
    "policy_forms": "tests/data_jobs/insurance/data/forms.csv"
  },
  "models": [
    {
      "provider": "minimax",
      "model_id": "MiniMax-M3",
      "capability": "reasoning",
      "api_key": "sk-cp-..."
    }
  ],
  "quickstart": false
}
```

**Field reference:**

- `name` (required) — display name shown in the dashboard
- `tagline` (required) — one-line description
- `type` (required) — used for filtering; free-form string
- `personas` (required) — list of {name, description} objects. The CEO uses these in the brief.
- `guardrails` (required) — list of strings. Injected into every agent's prompt.
- `roster` (optional) — list of worker role names. If absent, defaults to `["Copywriter", "Designer"]` (the marketing roster).
- `input_files` (optional) — dict of `{key: repo_relative_path}`. Files get staged in the company volume at `data/<basename>`.
- `models` (optional) — list of model configs. If empty, use Quick Start preset.
- `quickstart` (optional) — if true, the control plane fills in sensible defaults for missing fields.

### Per-company key storage

When a user adds an API key during onboarding, the control plane:
1. Encrypts the key with Fernet (AES-128-CBC + HMAC, master key auto-generated, `0o600` on disk)
2. Stores the encrypted blob in `company_model.api_key_enc` in SQLite
3. Decrypts and passes the key to the company container as an env var at spawn time
4. The company container never writes the plaintext key to disk

To rotate a key, the user just edits the company settings and the control plane re-encrypts + sends a reload message to the company container.

### Subprocess mode (dev/sandbox)

If Docker isn't available, the control plane falls back to subprocess mode: each company runs as `python3 -m app.main` in its own cwd. The cwd is the company volume, so all relative paths land in `volume/workspace/`. The PYTHONPATH is set to the company-image parent so the `app.main` module is importable.

This is what the `.v030-live/` scripts use.

---

## How a job flows through the kernel

```
OWNER (via dashboard or API)
  │
  ▼
CEO receives the brief
  │
  ├──▶ fan-out barrier ──▶ Sales  (market-fit verdict: green/yellow/red)
  │                      ──▶ CFO    (cost quote: $real + $virtual)
  │                            │
  │   ◀── barrier complete ────┘
  │
  ├──▶ kernel auto-delegates to COO (if CEO is too slow)
  │
  COO writes a plan via submit_plan
  │
  ├──▶ Categorizer  (categorizes the CSV)
  ├──▶ Reconciler   (itemizes discrepancies)
  └──▶ Report Writer (writes the client-facing summary)
       │
       ├──▶ deterministic QC (file_exists, columns, etc.)
       │       │
       │       ├── pass ──▶ LLM QC review ──▶ release dependents
       │       └── fail ──▶ worker retries (max 2) ──▶ escalate to OWNER
       │
       └──▶ Integrator (merges pieces into one final deliverable)
              │
              ├──▶ QC final review
              │
              ▼
         CEO calls update_task(status="delivered")
              │
              ├──▶ (or watchdog auto-delivers if file is on disk + 60s elapsed)
              │
              ▼
         CEO pings OWNER with the deliverable
              │
              ▼
         Dashboard shows the result
```

### Kernel-side timing

- **Fan-out barrier timeout**: 30s for Sales+CFO replies
- **Per-tool call timeout**: 90s (configurable via `AGENT_CALL_TIMEOUT`)
- **Per-agent-run token budget**: 300K tokens (configurable via `AGENT_RUN_TOKEN_BUDGET`)
- **Job-level timeout**: 900s (configurable in the batch driver)
- **Auto-deliver watchdog**: scans every 15s. If all final subtasks have `output_path` files on disk + task is 60s+ old, auto-deliver.
- **Batch-side auto-deliver**: every 2s. If every subtask's `output_path` file exists on disk and no subtask is in `failed/ready/blocked`, POST to `/api/tasks/{id}/state` to mark `delivered`.

---

## Architecture

```
┌────────────────────────────────────────────────────────────┐
│  Browser (React SPA, Vite, Tailwind, Phaser 3)             │
│    Dashboard + 2D office + 7 agent sprites + log + jobs    │
│    + tabs (Jobs/Log/Team/Catalog/Pings)                    │
└────────────────────────┬───────────────────────────────────┘
                         │ HTTP + WebSocket (proxied)
                         ▼
┌────────────────────────────────────────────────────────────┐
│  Control Plane (Python 3.12, FastAPI, SQLite)              │
│  • User account + credit account per company               │
│  • Model catalog (150 models)                              │
│  • Fernet-encrypted API key vault                          │
│  • Docker orchestrator (spawn/stop company containers)     │
│  • Quick Start preset for one-click demos                  │
└────────────────────────┬───────────────────────────────────┘
                         │ Docker API on private network
                         ▼
┌────────────────────────────────────────────────────────────┐
│  Company Container (one per company, fully isolated)       │
│  • 6 orchestrators (CEO/CFO/COO/Sales/QC/Integrator)       │
│  • N workers from role cards (Copywriter, Designer,        │
│    Categorizer, Reconciler, Report Writer, ...)            │
│  • asyncio message bus + append-only messages.jsonl log    │
│  • Per-agent state files (agents/<role>/state.json)        │
│  • Deterministic QC + LLM QC                              │
│  • Auto-deliver watchdog (every 15s)                       │
│  • kernel_state.json (crutch counters + plan lock + ...)    │
│  • HTTP API on :7000 (health/jobs/agents/meter/stream)     │
│  • Persistent volume: ./data/companies/<id>/              │
└────────────────────────┬───────────────────────────────────┘
                         │
                         ▼
        External model providers (OpenAI, Anthropic, MiniMax, ...)
```

### Repo layout

```
agent-corp/
├── docker-compose.yml
├── README.md                       # this file
├── LICENSE                         # Apache 2.0
├── V0.*_REPORT.md                  # one per version
├── control-plane/                  # FastAPI app, port 8080
│   ├── app/
│   │   ├── main.py                 # routes + WebSocket proxy
│   │   ├── db.py                   # SQLAlchemy models
│   │   ├── catalog.py              # 150-model catalog
│   │   ├── keys.py                 # Fernet vault
│   │   ├── docker_ops.py           # container spawn/stop
│   │   └── quickstart.py           # Quick Start preset
│   └── tests/
├── company-image/                  # the per-company container
│   ├── app/
│   │   └── main.py                 # boots agents, HTTP API
│   │                               # POST /api/tasks/{id}/state
│   └── tests/
├── agentkernel/                    # the in-house agent runtime
│   ├── agentkernel/
│   │   ├── agent.py                # the ReAct loop
│   │   ├── bus.py                  # message bus + barriers + crutch counters
│   │   ├── message.py
│   │   ├── task.py
│   │   ├── task_store.py
│   │   ├── meter.py
│   │   ├── model_client.py         # routes to 5 providers
│   │   ├── tools.py                # 7+ tools + deterministic QC + dependency resolution
│   │   ├── prompts.py              # orchestrator prompts + role-card loader
│   │   ├── role_cards/             # YAML cards
│   │   │   ├── copywriter.yaml
│   │   │   ├── designer.yaml
│   │   │   ├── categorizer.yaml
│   │   │   ├── reconciler.yaml
│   │   │   ├── report_writer.yaml
│   │   │   └── integrator.yaml
│   │   └── triage.py               # fast-path heuristic
│   └── tests/                      # 94 unit tests
├── tests/
│   ├── companies/                  # company configs
│   │   └── ledgerline.yaml
│   ├── data_jobs/                  # data jobs
│   │   ├── 01_hvac_leads/
│   │   ├── 02_ecommerce_catalog/
│   │   ├── 03_bookkeeping/
│   │   ├── 04_saas_outbound/
│   │   ├── 05_agency_reporting/
│   │   ├── 06_saas_support/
│   │   └── ledgerline_live/        # synthetic bank_feed.csv + scoring
│   ├── headless_onboarding.py      # boot control plane + 11 company profiles
│   ├── run_chunk.py                 # batch runner
│   ├── run_all_data_jobs.py
│   └── eval_set.py                  # eval profiles
├── dashboard/                      # React SPA, Vite, Tailwind, Phaser 3
│   ├── src/
│   │   ├── App.tsx
│   │   ├── views/
│   │   │   ├── CompaniesList.tsx
│   │   │   ├── Onboarding.tsx
│   │   │   └── CompanyDetail.tsx
│   │   ├── components/
│   │   │   ├── OfficeScene.tsx     # 2D office (Phaser)
│   │   │   └── AgentRoster.tsx     # compact mode
│   │   └── lib/api.ts
│   └── tests/
├── .v030-live/                     # CLI drivers + batch results
│   ├── run_company.py              # run one company
│   ├── batch_all_companies.py      # run all 11
│   ├── build_flow_diagram.py       # messages.jsonl -> Mermaid
│   ├── build_zip.py                # per-company -> deliverables ZIP
│   ├── batch/                      # per-company dirs (gitignored)
│   ├── company-*.json              # saved run results
│   └── *.log
├── docs/
│   ├── superpowers/specs/2026-10-12-agent-corp-design.md
│   └── deployment/
└── scripts/
    └── dev.sh
```

---

## Tests

### Offline tests (no network, no model keys)

```bash
cd agentkernel
python3 -m unittest discover -s tests
# → 94 tests, all passing in ~5s
```

These cover:
- Bus pub/sub + replay + barriers + kernel_state persistence
- Task state machine (10 task states)
- Meter accumulation + `is_over_budget`
- Agent loop with mock model client
- Real client provider classification
- Tool registry + deterministic QC + dependency resolution
- 7-agent CEO→CFO→workers→QC→delivered e2e with mock
- 11-company batch e2e with mock (10 marketing + Ledgerline)
- Role card loader + prompt renderer
- Bookkeeping company config + roster-driven prompts
- Crutch counters (init + persistence)
- Triage fast-path eligibility

### Online tests (require real model keys + network)

```bash
MINIMAX_API_KEY=sk-... python3 ../.v030-live/run_company.py 0 18091
# Runs a single company end-to-end with the real model
# Output: RESULT line + JSON file in /workspace/.v030-live/

python3 ../.v030-live/batch_all_companies.py
# Runs all 11 companies sequentially (~80 min)
```

See `LIVE_TEST.md` for the 5-minute end-to-end smoke test you run after first deploy.

---

## Production deployment

### Recommended host specs

- 2 vCPU, 4 GB RAM minimum (each company container uses ~200 MB idle)
- 20 GB disk for the control plane DB + 10 GB per company volume
- Linux (Ubuntu 22.04 LTS recommended)
- Docker 24+ with Compose v2

### Recommended providers

| Provider | Best for | Model id |
|---|---|---|
| **Minimax** | Default reasoning. Cheap, fast, fine for most jobs. | `minimax-MiniMax-M3` |
| **Anthropic** | Nuanced writing + quality control. | `claude-opus-4-8` |
| **OpenAI** | General-purpose + image gen. | `gpt-5.5`, `gpt-image-2-5-flare` |
| **ElevenLabs** | TTS. | `eleven-v3` |

### Docker Compose production

You have three options — pick whichever fits your box:

**Option 1: Makefile (Linux / Mac / Windows with make installed)**

```bash
make build      # build all 3 images
make up         # start control-plane + dashboard
make verify     # hit /api/health, /api/companies, /api/catalog/quickstart
make v084-test  # confirm a spawned company has your MINIMAX_API_KEY
make logs       # tail control-plane logs
make down       # stop containers (keeps volumes)
make down-v     # stop + wipe volumes
```

If `make` is missing, install with `choco install make` / `scoop install make` / `apt install make`.

**Option 2: bash wrapper (no install needed) — Windows MINGW64 / Linux / Mac**

```bash
./bin/agent-corp.sh up
./bin/agent-corp.sh verify
./bin/agent-corp.sh v084-proxy-test
./bin/agent-corp.sh logs
```

**Option 3: PowerShell wrapper (no install needed) — Windows PS5+ / pwsh**

```powershell
.\bin\agent-corp.ps1 up
.\bin\agent-corp.ps1 verify
.\bin\agent-corp.ps1 v084-proxy-test
.\bin\agent-corp.ps1 logs
```

**Option 4: raw docker compose (no wrappers at all)**

```bash
# Build images
GIT_SSL_NO_VERIFY=1 docker compose build

# Start with restart policy
GIT_SSL_NO_VERIFY=1 docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d

# Verify
curl http://localhost:8080/api/health
```

The control plane's Dockerfile uses a multi-stage build with a distroless runtime. The company-image Dockerfile is similar.

### Backup

The whole state of every company lives in `$AGENT_CORP_DATA/companies/<id>/`. To back up:

```bash
tar -czf agent-corp-backup-$(date +%Y%m%d).tar.gz $AGENT_CORP_DATA/companies/
```

To restore:

```bash
tar -xzf agent-corp-backup-20261014.tar.gz -C /
docker compose restart control-plane
```

The control plane will pick up the existing volumes and re-spawn the company containers on next start.

### Remote access (Tailscale)

The recommended path for accessing the dashboard from outside your LAN without exposing public ports:

1. Install Tailscale on the host (`curl -fsSL https://tailscale.com/install.sh | sh`)
2. `tailscale up`
3. Install Tailscale on your laptop
4. Open `http://<host-tailscale-ip>:8080` in your browser

Encrypted, zero config, no public exposure.

---

## Troubleshooting

### "control plane failed to come up"

The most common cause is a missing Python module. Run:
```bash
pip install --break-system-packages --no-cache-dir \
  -i https://pypi.tuna.tsinghua.edu.cn/simple/ \
  uvicorn fastapi 'pydantic<3' sqlalchemy aiosqlite httpx cryptography
```

### "API key invalid" (HTTP 401 from the model)

Your env-var key is dead. Generate a new one in the provider's dashboard and set `MINIMAX_API_KEY` (or your provider's env var) in the host environment, then restart the control plane.

### Deliverable never produced (model looped)

Check the message log for the worker. Common patterns:
- `stuck detection: same tool call 3x` — the model is in a loop. The 8 tool calls per turn cap should kick in. If not, bump the cap in `agentkernel/agent.py`.
- `budget guard: hit 150000 tokens` — the model burned the budget on prep. Bump `AGENT_RUN_TOKEN_BUDGET=300000`.
- `max iterations / budget / stuck reached` — the worker gave up.

Look for the `crutch_counters` in `messages.kernel_state.json` to see if any auto-deliver or auto-fail fired.

### "expected 7 agents, got 8" (headless onboarding warning)

This is from the headless onboarding's pre-v0.8 check. The roster has 7 orchestrators + 1-2 workers. The warning is benign. In v0.8.1 the check accepts 7-10 agents.

### Job timing out at 900s

The model is slow. Options:
1. Bump the timeout in `.v030-live/batch_all_companies.py` (change `job_timeout_s=900` to `1500`)
2. Use a faster model (e.g. `MiniMax-M3` is already fast; `claude-opus-4-8` is slower)
3. Reduce the company roster so fewer agents need to run

### Messages missing in the dashboard log

The dashboard shows messages from the in-memory bus. The complete audit log is in `messages.jsonl` on the company volume. If a message is in the JSONL but not the dashboard, it was a STATUS/thinking message that's filtered.

### Categories of company state files

A company has these files on disk:
- `company.json` — the config (name, roster, models, personas, guardrails)
- `messages.jsonl` — every message, append-only
- `tasks.json` — every task, with state and history
- `subtasks.json` — every subtask
- `meter.json` — token usage + cost
- `agents/<role>/state.json` — each agent's last thinking, last tool call
- `messages.kernel_state.json` — plan_locked, crutch_counters, etc.
- `container.log` — the agentkernel log lines
- `providers.json` — the encrypted API keys
- `briefs/<slug>.md` — the staged brief
- `workspace/jobs/<id>/` — the deliverable files

---

## What's intentionally out of scope

- **User authentication** (God Mode is the only mode — by design)
- **Payment integration** (recharge is a counter bump)
- **TLS / reverse proxy** (use Tailscale or your existing reverse proxy)
- **Per-company pause/resume** (companies are always-running; volume-based backup is the durability story)
- **Vector DB / RAG / long-term agent memory** (v0.1)
- **More than 10 roles per company** (orchestrators + role cards cover current needs)
- **Direct agent-to-user messaging beyond the bus** (use the dashboard)
- **Multi-tenant** (each user has their own control plane)

---

## v2.0 Bot-first surface (preview)

The v2 surface replaces "Companies" with **Bots** — each Bot is its own runtime
with its own model chain, thinking-mode override, capabilities, and credit
balance. The legacy "company" runtime is still wired in as the dispatch bridge
behind the v2 Chief of Staff Bot, so v0.8.x workflows keep working unchanged.

**Dashboard at `/v2/*`** — Bots, Threads, Routines, Plugins, Settings.

**REST surface at `/api/v2/*`**:

```text
GET    /api/v2/users/me                # whoami + per-user budget + accent
PATCH  /api/v2/users/me                # change settings
GET    /api/v2/bots                    # list all bots (10 default pack)
GET    /api/v2/bots/active             # bots with running runtimes
GET    /api/v2/bots/{bot_id}
POST   /api/v2/bots
PATCH  /api/v2/bots/{bot_id}           # update name / tagline / model_chain / thinking_mode_override
POST   /api/v2/bots/{bot_id}/toggle    # pause / resume
DELETE /api/v2/bots/{bot_id}
GET    /api/v2/threads                 # all threads
POST   /api/v2/threads                 # open new thread (title, assigned_bots, thinking_mode_override)
GET    /api/v2/threads/{thread_id}
POST   /api/v2/threads/{thread_id}/dispatch   # send to a legacy company runtime
GET    /api/v2/threads/{thread_id}/live       # poll latest task event
GET    /api/v2/routines                # list cron + interval routines
POST   /api/v2/routines
PATCH  /api/v2/routines/{routine_id}
DELETE /api/v2/routines/{routine_id}
POST   /api/v2/routines/{routine_id}/run-now
GET    /api/v2/plugins                 # installed internal + MCP plugins
POST   /api/v2/plugins/install
DELETE /api/v2/plugins/{plugin_id}
POST   /api/v2/events                  # telemetry: thinking / calling_tool / talking / idle / error
```

**Per-Bot model chain**: each Bot has an ordered list of `{model_id, prefer,
max_thinking_tokens}` entries. The kernel tries `preferred_model` first, then
falls back through the chain on transient or hard failures. `prefer=auto` defers
to the model's `reasoning_default` flag (M3 → on, M2.x → off).

**Thinking mode override** is a top-level `auto | always | off` per Bot and per
Thread. The kernel maps these to the MiniMax wire format:
`auto → thinking:{type:"adaptive"}`, `always → enabled`, `off → disabled`
(skipped entirely for non-reasoning models so the vendor doesn't return 400).

**Default Bot pack** (seeded by `migrate_to_v2.py`):
Chief of Staff, Writer, Designer, Engineer, Researcher, Finance, Marketer,
Integrator, QA, Ops.

**Catalog**: real MiniMax pricing is applied in `control-plane/app/catalog.py`
(35 entries: LLM M3/M2.7/M2.5/M2.1/M2, video H3/H3-Max/Hailuo, image-01, music
3.0/2.6/2.5/2.0, speech 2.8/2.6/02 HD+turbo, ASR, voice design/clone, MCP
api-vlm + web_search).

**Full live test report**: [`docs/v2-live-test-2026-10-18.md`](docs/v2-live-test-2026-10-18.md)
**Design spec**: [`docs/superpowers/specs/2026-10-18-agent-corp-v2-design.md`](docs/superpowers/specs/2026-10-18-agent-corp-v2-design.md)

---

## Versions

| Tag | Highlights |
|---|---|
| v0.1.0 | First end-to-end company, 7 agents, Docker isolation |
| v0.2.0 | 6 data jobs, CSV runners, graders |
| v0.3.0 | Real MiniMax-M3 model driving the 7-agent flow |
| v0.4.0 | v3 parallel architecture (subtasks + barriers + Integrator) |
| v0.5.0 | Live verification of v3 parallel kernel |
| v0.6.0 | Anti-duplicate kernel fixes (submit_plan, planning dedupe, "make stop real", event loop unblock) |
| v0.7.0 | Kernel correctness (Sales-red decline, persistence, revision cap) + role cards |
| v0.8.0 | Deterministic QC + Ledgerline bookkeeping (2nd vertical) |
| v0.8.1 | Batch auto-deliver + Ledgerline fix-up: parent_id normalization, dep auto-resolution, stuck detection fix, input_files staging, 5/11 marketing companies auto-delivered |
| v0.8.2 | Docker build-context fix + file:// dep removal + company-image source COPY + symlink + 11/11 live delivers |
| v0.8.3 | Pass through `*_API_KEY` env vars to docker-spawned company containers (root-cause fix for 401 on first model call in docker mode) |
| v0.8.4 | HTTP proxy in control plane + `base_url` on Company + dashboard routes through proxy. Root-cause fix for browser `localhost:{container_port}` ERR_CONNECTION_REFUSED in Docker mode (and subprocess-inside-docker mode). WebSocket proxy + 4 job endpoints also use `base_url` now |
| **v0.8.5** | **Schema migration: `_run_light_migrations()` in app.db adds missing columns to existing SQLite DBs at boot. Fixes `no such column: company.base_url` 500s on every request for users with v0.8.2-era data. No data loss — legacy rows get `base_url=''` and the fallback helper takes over** |
| **v2.0.0** | **Bot-first rewrite: Bot/Thread/Routine/Plugin/UserAccount schema, `/api/v2/*` surface, real MiniMax pricing + `reasoning_supported`/`reasoning_default` flags, per-Bot `model_chain` + `thinking_mode_override` honored by `_call_minimax`, v2 dashboard at `/v2/*` (Bots/Threads/Routines/Plugins/Settings), kernel YAML parser fix for multi-key dict items in lists, per-event `current_task_id` switching so a stale expired task no longer stalls the CEO** |

See `V0.*_REPORT.md` in this repo for the per-version breakdown.

---

## License

Apache License 2.0. See `LICENSE`.

© 2026 Tico Internet LLC. Gerald Enrique Nelson Mc Kenzie.
