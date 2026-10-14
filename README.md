# Agent Corp

> **Self-hosted, agent-run corporations.** One Q/A onboarding. After that, the human is the customer — never the operator.

[![License](https://img.shields.io/badge/License-Apache%202.0-blue.svg)](https://opensource.org/licenses/Apache-2.0)
[![Tag](https://img.shields.io/badge/tag-v0.8.0-blue)](https://github.com/lordxmen2k/agent-corp/releases/tag/v0.8.0)

Each company you create gets its own Docker container with a configurable roster of agents (CEO, CFO, COO, QC, Sales, plus role-card-driven workers like Copywriter, Designer, Categorizer, Reconciler, Report Writer, Integrator). They coordinate on a real message bus, run on a real ReAct loop, and only ping you as a last resort. Watch them work in a 2D top-down office scene, browse their full conversation log, submit jobs, see cost quotes (real-world $ vs virtual $), and let the watchdogs catch problems before you do.

The same kernel runs any vertical: marketing agencies, bookkeeping firms, design shops, code consultancies — define a roster of role cards and the kernel auto-builds the workflow.

Companies are completely isolated — own container, own volume, own keys, own state. No cross-company communication, ever.

---

## What you get

- **Configurable roster per company** — orchestrators (CEO, COO, Sales, CFO, QC, Integrator) are fixed; workers come from YAML role cards. The bookkeeping company uses a different roster than the marketing company, but the kernel is identical.
- **Parallel v3 architecture** — COO submits a plan once; the kernel creates all subtasks, dispatches to pools, runs barriers for cross-agent dependencies, and an Integrator merges the pieces. No sequential bottleneck.
- **Deterministic QC** — every worker deliverable is checked for file_exists, word count, CSV columns, row count, banned phrases, and required sections BEFORE the LLM QC sees it. Auto-fail saves an LLM call per broken deliverable.
- **150-model catalog** across reasoning, image, video, and TTS (Anthropic, OpenAI, Google, xAI, DeepSeek, Meta, Alibaba, MiniMax, Mistral, Cohere, Perplexity, Stability, BFL, Runway, ByteDance, ElevenLabs, Cartesia, and more)
- **In-house agent kernel** — custom ReAct loop, asyncio message bus, append-only audit log, JSON-on-disk state persistence, per-company cost metering
- **One container per company** — true isolation, independent lifecycles
- **2D office scene** (Phaser 3) — agent sprites, status-driven animations, optional roster mode for low-end devices
- **Real coordination channel + separate log** — every message appended to `messages.jsonl` for audit
- **Watchdog gating** — Sales (market-fit), QC (spec compliance), revision cap = 2 with owner escalation
- **Credit system** — 1 credit = $0.001 of virtual compute, 1,000,000 starting credits, one-click recharge
- **Cost quotes** — CFO produces real-world $ (role × hours) and virtual $ (token-derived) per job
- **Q/A onboarding** — 6 steps, all optional, 30-second Quick Start preset
- **Multi-company** — N companies per user, all isolated
- **God Mode** — no auth, no permissions, full visibility, every message every state change every credit burn on the dashboard

---

## Quick start

### Docker (production)

```bash
# 1. Make sure Docker is installed and the docker daemon is running
docker --version

# 2. Build the images
git clone https://github.com/lordxmen2k/agent-corp.git
cd agent-corp
docker compose build

# 3. Start the control plane + dashboard
docker compose up -d

# 4. Open the dashboard
open http://localhost:8080
# (or http://<host-ip>:8080 if on a remote box)
```

The first time, you'll land on an empty Companies list. Hit **+ New Company**, click **Quick Start** (no API key required to try), and in 30 seconds you'll have a Marketing Agency up and running with 7 agents alive.

### Local dev (no Docker)

```bash
# 1. Install the agent kernel
cd agentkernel && pip install -e . && cd ..

# 2. Install the company image
cd company-image && pip install -e . && cd ..

# 3. Install the control plane
cd control-plane && pip install -e .[dev] && cd ..

# 4. Start the control plane (auto-spawns company containers as subprocesses)
AGENT_CORP_DATA=./data python -m app.main

# 5. In another terminal, start the dashboard dev server
cd dashboard
npm install
npm run dev
# open http://localhost:5173
```

In subprocess mode, company containers run as child processes on the host (no Docker required). Same code path, same kernel, same behavior. Perfect for development.

### Local smoke test (no dashboard, no Docker)

```bash
cd agentkernel
python -m unittest discover -s tests
# → 80 tests, all passing in ~5s
```

For a live e2e run with a real model:

```bash
MINIMAX_API_KEY=sk-... python3 ../.v030-live/run_company.py 0 18091
# Loads the first company profile, runs the brief end-to-end,
# prints RESULT: <company> delivered: True duration: 89s
```

---

## Architecture

```
┌────────────────────────────────────────────────────────────┐
│  Browser (React SPA, Vite, Tailwind, Phaser 3)             │
│    Dashboard + 2D office + agent sprites + log + jobs      │
└────────────────────────┬───────────────────────────────────┘
                         │ HTTP + WebSocket (proxied)
                         ▼
┌────────────────────────────────────────────────────────────┐
│  Control Plane (Python 3.12, FastAPI, SQLite)              │
│  • User account + credit account per company               │
│  • Model catalog (150 models)                              │
│  • Fernet-encrypted API key vault                          │
│  • Docker orchestrator (spawn/stop company containers)     │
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
│  • HTTP API on :7000 (health/jobs/agents/meter/stream)     │
│  • Persistent volume: ./data/companies/<id>/              │
└────────────────────────┬───────────────────────────────────┘
                         │
                         ▼
        External model providers (OpenAI, Anthropic, MiniMax, ...)
```

### How a job flows through the kernel (v3 parallel)

```
1. OWNER submits brief                  → CEO
2. CEO plans + delegates to COO         → COO
3. COO writes the plan                  → submit_plan
4. Kernel creates subtasks, dispatches  → workers in parallel
5. Workers (Copywriter, Designer, ...)  → write_file + send_message(QC)
6. Kernel runs deterministic checks     → auto-fail if format/word/column broken
7. QC reviews (LLM verdict: pass/fail)  → revision loop (max 2)
8. Integrator merges pieces             → write_file(deliverable.md)
9. QC final review                     → task_state = delivered
10. OWNER sees the result in the dashboard
```

The kernel owns:
- `kernel_state.json` — `plan_locked`, `existing_plans`, `task_ceo_phase`
- Per-agent `wakeup_queues` — agents only wake when there's work for them
- Barriers — COO only fans out to workers after Sales+CFO verdict
- Revision cap — after 2 fails, escalate to OWNER (no infinite loop)

The workers own:
- Their own prompt (rendered from a YAML role card)
- Their deliverable standard
- Their deterministic checks
- Their tools (allowlist per role)

### Repo layout

```
agent-corp/
├── docker-compose.yml
├── README.md
├── LICENSE
├── V0.*_REPORT.md         # one per version
├── control-plane/         # FastAPI app, port 8080
│   ├── app/
│   │   ├── main.py        # routes + WebSocket proxy
│   │   ├── db.py          # SQLAlchemy models
│   │   ├── catalog.py     # 150-model catalog
│   │   ├── keys.py        # Fernet vault
│   │   └── docker_ops.py  # container spawn/stop
│   └── tests/
├── company-image/         # the per-company container
│   ├── app/
│   │   └── main.py        # boots agents, HTTP API
│   └── tests/
├── agentkernel/           # the in-house agent runtime
│   ├── agentkernel/
│   │   ├── agent.py       # the ReAct loop
│   │   ├── bus.py         # in-process pub/sub + barriers + state
│   │   ├── message.py
│   │   ├── task.py
│   │   ├── task_store.py
│   │   ├── meter.py
│   │   ├── model_client.py  # routes to 5 providers
│   │   ├── tools.py       # 7+ built-in tools + deterministic QC
│   │   ├── prompts.py     # 6 orchestrator prompts + role-card loader
│   │   └── role_cards/    # YAML cards: copywriter, designer,
│   │       ├── copywriter.yaml     categorizer, reconciler,
│   │       ├── designer.yaml       report_writer, integrator
│   │       ├── categorizer.yaml
│   │       ├── reconciler.yaml
│   │       ├── report_writer.yaml
│   │       └── integrator.yaml
│   └── tests/             # 80 unit tests
├── tests/
│   ├── companies/         # company configs
│   │   └── ledgerline.yaml
│   ├── data_jobs/         # 6 ready-to-run business jobs
│   └── eval_set.py        # 6 eval profiles
├── dashboard/             # React SPA, Vite, Tailwind, Phaser 3
│   ├── src/
│   └── tests/
├── docs/
│   ├── superpowers/specs/2026-10-12-agent-corp-design.md
│   └── deployment/
└── scripts/
    └── dev.sh
```

---

## Role cards: defining a new company vertical

The kernel has 6 fixed orchestrators (CEO, COO, Sales, CFO, QC, Integrator). Workers are pluggable via YAML role cards in `agentkernel/agentkernel/role_cards/`.

Each card defines:

```yaml
role: Copywriter
kind: worker
pool_size: 2
description: >
  Writes finished marketing copy (email subjects, body copy, ...)
good_for:
  - writing email subject lines and body copy
  - writing ad copy, taglines, and headlines
not_for:
  - visual design or layout
  - data analysis or number crunching
input_expectations: >
  The spec contains the brief, personas, and brand guardrails.
output:
  format: md
deliverable_standard: >
  Ready-to-ship copy that addresses the brief, matches the brand
  voice, and has no placeholders or TODOs.
deterministic_checks:
  file_exists: true
  min_words: 10
  no_banned_phrases: [TODO, FIXME, placeholder, TBD, xxx, lorem ipsum]
tools: [write_file, update_task, send_message, read_messages]
approval: none
thinking: false
guidance: |
  - Write for the persona in the brand's voice.
  - Match any format or length the spec names.
  - One file, one shot — do not iterate.
```

To add a new worker role, drop a YAML file in that directory, list it in the company config's `roster:` field, and the kernel auto-builds the workflow.

The shipped role cards cover two verticals:
- **Marketing** — Copywriter, Designer
- **Bookkeeping** — Categorizer, Reconciler, Report Writer
- **Always** — Integrator (merges pieces)

To add a third vertical, write new role cards. No kernel code changes.

---

## Configuration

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

The env-var-per-provider convention is auto-detected by the kernel: each agent's ModelClient checks `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `GOOGLE_API_KEY`, `MINIMAX_API_KEY`, etc., based on the model name prefix. The model catalog in the dashboard tells you which env var each model needs.

### Per-company key storage

When a user adds an API key during onboarding, the control plane:
1. Encrypts the key with Fernet (AES-128-CBC + HMAC, master key auto-generated, `0o600` on disk)
2. Stores the encrypted blob in `company_model.api_key_enc` in SQLite
3. Decrypts and passes the key to the company container as an env var at spawn time
4. The company container never writes the plaintext key to disk

To rotate a key, the user just edits the company settings and the control plane re-encrypts + sends a reload message to the company container.

---

## Tests

### Offline tests (no network, no model keys)

```bash
cd agentkernel
python -m unittest discover -s tests
# → 80 tests, all passing in ~5s
```

These cover:
- Bus pub/sub + replay + barriers (`test_bus.py`)
- Task state machine (`test_task.py`)
- Meter accumulation + `is_over_budget` (`test_meter.py`)
- Agent loop with mock model client (`test_agent.py`)
- Real client provider classification (`test_model_client.py`)
- Tool registry + deterministic checks (`test_tools.py`, `test_deterministic_checks.py`)
- 7-agent CEO→CFO→workers→QC→delivered e2e with mock (`test_e2e.py`, `test_e2e_v3.py`)
- Role card loader + prompt renderer (`test_role_cards.py`)
- Bookkeeping company config + roster-driven prompts (`test_ledgerline.py`)
- Planning dedupe + CEO phase + Sales-red decline (`test_planning_dedupe.py`, `test_ceo_phase.py`, `test_sales_red.py`)

```bash
cd ../control-plane
python -m unittest discover -s tests
# → 5 catalog + keys + DB schema tests pass offline
# → 2 subprocess boot tests skip without fastapi/uvicorn
```

### Online tests (require real model keys + network)

```bash
MINIMAX_API_KEY=sk-... python3 ../.v030-live/run_company.py 0 18091
# → Acme Marketing Co delivered: True duration: 89s messages: 165 tokens: 180K errors: 0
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

| Provider | Best for |
|---|---|
| **Minimax** (`minimax-MiniMax-M3`) | Default reasoning. Cheap, fast, fine for most jobs. |
| **Anthropic** (`claude-opus-4-8`) | Best for nuanced writing + quality control. |
| **OpenAI** (`gpt-5.5` / `gpt-image-2-5-flare`) | Best general-purpose + image gen. |
| **ElevenLabs** (`eleven-v3`) | Best TTS. |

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

## v0.2 — Data Jobs

Agent Corp ships with 6 ready-to-run real-world business jobs, each backed by a real CSV from a synthetic dataset and a closed-list answer key:

| Job | Deliverable | Grader | Result |
|---|---|---|---|
| 01_hvac_leads | `triage.md` (60 leads) | urgency | 100% (60/60) |
| 02_ecommerce_catalog | `cleaned_catalog.md` (40 SKUs) | qualitative | ✓ |
| 03_bookkeeping | `categorized.md` (79 txns) | category | 100% (79/79) |
| 04_saas_outbound | `ranked.md` (24 prospects + 5 emails) | qualitative | ✓ |
| 05_agency_reporting | `report.md` (3 clients) | qualitative | ✓ |
| 06_saas_support | `triaged.md` (40 tickets) | type | 100% (40/40) |

Run any of them:

```bash
# Stand up the control plane + a v0.2 company
MINIMAX_API_KEY=sk-... python3 tests/headless_data_job.py --job 03_bookkeeping --port 18080
# Grade the deliverable
python3 jobs/grade.py --job 03_bookkeeping --output /tmp/agent-corp-datajob-18080/companies/*/categorized.md
```

The agents (CEO + Copywriter + QC) supervise the deterministic runner (`jobs/runners.py`) that does the actual data work. This is the verified v0.2 path — production deployments using a stronger model can use the agent loop directly. See `V0.2_REPORT.md` for the full breakdown.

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
| **v0.8.0** | **Deterministic QC + Ledgerline bookkeeping (2nd vertical)** |

See `V0.*_REPORT.md` in this repo for the per-version breakdown.

---

## What's intentionally out of scope for v0

- User authentication (God Mode is the only mode — by design)
- Payment integration (recharge is a counter bump)
- TLS / reverse proxy (use Tailscale or your existing reverse proxy)
- Per-company pause/resume (companies are always-running; volume-based backup is the durability story)
- Vector DB / RAG / long-term agent memory (v0.1)
- More than 7 roles per company (orchestrators + role cards cover current needs)
- Direct agent-to-user messaging beyond the bus (use the dashboard)

---

## License

Apache License 2.0. See `LICENSE`.
