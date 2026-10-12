# Agent Corp — Design Spec

**Date:** 2026-10-12
**Status:** v0 design, approved
**Repo (target):** `lordxmen2k/agent-corp`

---

## 1. Vision

A self-hosted platform where users create fully autonomous, agent-run corporations. After a one-time Q/A onboarding, the human is the customer — never the operator. The corporation owns its own CEO, CFO, COO, sales, designers, copywriters, QC, and customer-simulation agents. Agents coordinate on a real message bus, run on a real agent loop, and only ping the user as a last resort.

The system is "share nothing" at the container level: every company is its own Docker container with its own volume, its own keys, its own state. Companies are walled gardens — no cross-company communication, ever.

The user is God Mode: every message, every state change, every credit burn, every deliverable is visible on the dashboard. No permissions, no role gates.

---

## 2. Architecture

### 2.1 Two-tier container layout

```
Browser (React SPA)
   │ HTTP + WebSocket
   ▼
┌────────────────────────────────────────────────────────────┐
│  CONTROL PLANE CONTAINER                                   │
│  • User account, credits, model catalog, key vault          │
│  • Company registry (metadata only)                        │
│  • Docker orchestrator (spawns/stops company containers)    │
│  • HTTP router: /companies/<id>/* → company container      │
│  • Persistent volume: /data/control-plane/                 │
│  • Exposes: 0.0.0.0:8080                                   │
└────────────────────────┬───────────────────────────────────┘
                         │ Docker API on private network
                         ▼
┌────────────────────────────────────────────────────────────┐
│  COMPANY CONTAINER (one per company, fully isolated)       │
│  • 7 agents (same kernel, different YAML configs)          │
│  • In-process asyncio message bus                          │
│  • Append-only message log (messages.jsonl)                │
│  • Task store (tasks.json)                                 │
│  • Per-agent state files (agents/<role>/state.json)        │
│  • Encrypted provider keys (providers.json.enc)            │
│  • WebSocket endpoint for dashboard updates                │
│  • Internal port: 7000, network alias: company-<id>        │
│  • Persistent volume: /data/company-<id>/                  │
└────────────────────────────────────────────────────────────┘
                         │
                         ▼
        External model providers (OpenAI, Anthropic, MiniMax, ...)
```

### 2.2 Why one container per company

- True isolation: a bug or runaway loop in one company cannot affect another.
- Independent lifecycle: paused, restarted, deleted without touching siblings.
- Independent volume = independent backup unit.
- Shares nothing at the process level: no shared memory, no shared Python interpreter, no shared API key.

### 2.3 Key handling

- User enters keys in the dashboard during onboarding.
- Control plane encrypts each key with Fernet (AES-128-CBC + HMAC) using a per-company data key.
- The encrypted blob is passed to the company container at spawn time.
- The company container decrypts on boot, stores decrypted in memory only (never written to disk in plaintext).
- Key rotation: control plane re-encrypts and pushes a "reload" message to the company container, which re-reads from disk and refreshes in-memory state.
- The control plane never sees decrypted keys at runtime — only the company container does.

### 2.4 Communication

- Browser ↔ Control Plane: REST + WebSocket. The control plane proxies the WebSocket connection to the right company container by company id.
- Control Plane ↔ Company Container: REST (control plane → company for "submit job," "fetch state") and WebSocket (company → control plane for "agent state changed," "ping user," "deliverable ready").
- All inter-agent communication happens in-process inside the company container via the asyncio bus.

---

## 3. Agent Kernel

### 3.1 Core concepts

- **Agent** — a long-lived asyncio task with: `role`, `system_prompt`, `tools`, `inbox` (asyncio.Queue), `state` (current task, memory, recent context), `model_client` (shared, metered).
- **Message** — typed communication on the bus. Fields: `id`, `timestamp`, `from_role`, `to_role` (or `OWNER`), `kind` (request, response, broadcast, status, ping_user, tool_call, task_event), `body` (JSON), `task_id` (optional).
- **Task** — unit of work. Fields: `id`, `parent_id`, `created_at`, `created_by`, `assigned_to`, `state` (queued, in_progress, blocked, done, failed, retired), `spec` (JSON), `artifacts` (list of produced file paths), `cost` (real + virtual).

### 3.2 The agent loop

```
async def run(agent):
    while not shutdown:
        event = await wait_for_event(agent)
        agent.state.update(event)
        if should_act(event):
            result = await think_and_act(agent)
            if result.new_messages:
                bus.publish_many(result.new_messages)
            if result.task_complete:
                task_store.mark(result.task_id, result.status)
            checkpoint(agent)
```

### 3.3 The think-and-act loop (ReAct)

```
async def think_and_act(agent):
    context = build_context(agent)
    while True:
        response = await model_client.call(
            model=agent.preferred_model,
            messages=context,
            tools=agent.tools,
        )
        meter.record(agent.role, response.usage)
        if response.has_tool_calls:
            for call in response.tool_calls:
                if call.name in INTERNAL_TOOLS:
                    result = await execute_internal_tool(call, agent)
                else:
                    result = await execute_capability_tool(call, agent)
                context.append(tool_result(call, result))
            continue
        return response.parsed
```

### 3.4 Built-in tools (available to every agent)

- `send_message(to, kind, body)` — put a message on the bus
- `read_messages(since=None, from_role=None, kind=None)` — query the log
- `update_task(task_id, status, notes)`
- `create_subtask(parent_id, assigned_to, spec)`
- `read_file(path)` / `write_file(path, content)`
- `ping_user(reason, suggested_action)` — only fires after kernel determines recovery was attempted
- `request_more_credits(amount, reason)` — CFO only
- `submit_quote(real_cost, virtual_cost, breakdown)` — CFO only
- `approve_deliverable(task_id, notes)` / `reject_deliverable(task_id, issues)` — watchdogs only

### 3.5 Capability tools (per-agent, per-company)

- `text_generate(prompt, model, max_tokens)` — Copywriter, QC, Customer Sim
- `image_generate(prompt, model, size)` — Designer
- `video_generate(prompt, model, duration)` — Designer
- `tts_generate(text, voice, model)` — Copywriter (for voiceover copy jobs)
- `embed(text, model)` — QC, Customer Sim (for similarity checks)

Tools are registered per-agent based on what models the company has access to. If the company has no image model, the Designer agent's tool list is empty for image gen — and the kernel surfaces a clear error if the agent tries to use it.

### 3.6 Message bus

In-process pub/sub, no external broker. `MessageBus.publish` appends to `messages.jsonl` (the audit log) and fans out to the right `inbox` queue based on `to_role`. Broadcasts go to all subscribed inboxes. The `OWNER` pseudo-role's inbox is special — it's a control-plane-bound WebSocket out, not an in-process queue.

### 3.7 State persistence

- Every agent's `state.json` is rewritten after every `checkpoint()` call (after each significant event).
- The bus writes to `messages.jsonl` continuously (append-only).
- The task store writes to `tasks.json` on every mutation.
- On container restart, agents load their state from disk and resume. No in-flight decision is lost.

### 3.8 Metering

Every model call goes through `ModelClient.call()`. The client tracks per-company totals: `input_tokens`, `output_tokens`, `cost_credits` (1 credit = $0.001 of virtual cost). CFO reads these to build quotes and to ping the user when credits get low.

---

## 4. The Seven Roles (v0)

| # | Role | Type | Responsibility |
|---|---|---|---|
| 1 | **CEO** | Operator | Receives user jobs, plans, dispatches, monitors, final report. Owns viability report at company creation. |
| 2 | **CFO** | Operator | Quotes every job (real $ vs virtual $), tracks burn, pings user on low credits. |
| 3 | **COO** | Operator | Schedules and assigns workers, manages parallel jobs, owns the company calendar. |
| 4 | **Designer** | Operator | Produces visual deliverables using image/video models. |
| 5 | **Copywriter** | Operator | Produces text/voice deliverables using text/TTS models. |
| 6 | **QC** | Watchdog (gate) | Reviews every deliverable against the original spec. Returns PASS or LIST_OF_ISSUES. |
| 7 | **Sales** | Watchdog (gate) | Market-fit check on every job before it starts. Green/Yellow/Red with reasoning. |

**Customer Simulation** is a watchdog owned by QC's spawn chain in v0 — the QC agent, on PASS, spawns a `customer_sim` subtask for each defined persona. Personas come from the company config. The simulation is a sub-agent with a persona-specific system prompt, not a full-time role.

---

## 5. Job Lifecycle

```
SUBMITTED
   ↓
QUOTING (CFO)
   ↓
QUOTED → AWAITING_USER_APPROVAL
   ↓ approved
SALES_REVIEW
   ↓ green/yellow
COO_ASSIGNED → IN_PROGRESS (workers)
   ↓ deliverable produced
QC_REVIEW
   ↓ pass
CUSTOMER_SIM (per persona, subtask)
   ↓ pass
CEO_REVIEW → DELIVERED
```

**Revision loop:** if any gate (Sales, QC, Customer Sim) returns a non-pass verdict, the task is bumped back to `COO_ASSIGNED` with the issues appended to the spec. After 3 failed revisions, CEO pings the user.

**Retired jobs:** delivered jobs can be marked `retired` by the user. They become read-only and move out of the active job board, but are still retrievable from the log and can be "un-retired" for follow-up work.

---

## 6. Cost Accounting

### 6.1 Quote formula

```
virtual_cost = Σ(worker_model_cost) + Σ(watchdog_model_cost) + overhead_credits
  where model_cost = (input_tokens × input_rate + output_tokens × output_rate) × credit_multiplier

real_cost_estimate = Σ(role_hour_rate × estimated_hours)
  role_hour_rates (defaults, editable in company config):
    CEO        = $150/hr
    CFO        = $120/hr
    COO        = $100/hr
    Designer   = $85/hr
    Copywriter = $75/hr
    QC         = $70/hr
    Sales      = $90/hr

savings = real_cost_estimate - virtual_cost
savings_pct = savings / real_cost_estimate
```

### 6.2 Credits

- 1 credit = $0.001 of virtual compute
- New user starts with 1,000,000 credits (≈ $1,000 of virtual compute)
- CFO tracks per-company burn
- When burn hits 80% of the starting balance, CFO pings the user with a one-click "Recharge" button
- Recharge is a counter bump — no payment integration in v0 (self-hosted, the user is the only source of new credits)
- The control plane never auto-charges; the user is the only source of new credits

---

## 7. Model Catalog (v0)

Top 5 most-recently-used models per provider, per capability. Total ≈ 150 models. Each entry: `provider`, `model_id`, `capability`, `pricing_per_unit`, `required_env_var`, `docs_url`, `enabled` (boolean).

### 7.1 Reasoning / Text
- **Anthropic:** Claude Opus 4.8, Sonnet 4.6, Haiku 4.5, Fable 5.1, Opus 5
- **OpenAI:** GPT-5.5, GPT-5.6 Sol, GPT-5.6 Terra, GPT-5.6 Luna, GPT-4o
- **Google:** Gemini 3.1 Pro, 3.5 Flash, 2.5 Pro, 3.8 Flash, 3 Pro
- **xAI:** Grok 4.3, 4.5, 4, 3, 2
- **DeepSeek:** V4, V4 Flash, V4 Pro, R1, V3
- **Meta:** Llama 4 Behemoth, 4 Maverick, 4 Scout, Muse Spark 1.3, Llama 3.3 70B
- **Alibaba:** Qwen 3.5, Qwen3.8 Max, Qwen3.7-Max, Qwen 3, Qwen 2.5
- **Z.AI:** GLM-5.1, 5.3, 5.3 Flash, 4.6, 4.5
- **Mistral:** Large 2, Medium 3, Small 3, Mixtral 8x22B, Ministral 8B
- **Moonshot:** Kimi K2.6, K2, K3, v1 128K, v1 32K
- **Microsoft:** Phi-4, Phi-3.5, MAI-1, Phi-3 Medium, Phi-3 Small
- **Cohere:** Command A+, R+, R, Light, original
- **Perplexity:** Sonar Pro, Sonar, Sonar Reasoning Pro, Sonar Reasoning, Sonar Deep Research
- **MiniMax:** MiniMax-M3 (Quick Start default)
- **Custom** slot (user-provided endpoint + key)

### 7.2 Image generation
- **OpenAI:** GPT Image 2.5 Sunburst, 2.5 Flare, 2, 1.5, DALL·E 3
- **Google:** Nano Banana 2, Pro, 2 Lite, original, Imagen 3
- **Black Forest Labs:** FLUX.2 [max], [pro], [flex], [klein], 1.1 Pro
- **Meta:** Muse Image, 1.5, 1.0, + open Llama-based
- **Stability:** SD 3.5 Large, 3.5, SDXL, SD 3, SD 2.1
- **xAI:** Grok Imagine Image Pro, 2.0, original, Aurora, Aurora Lite
- **ByteDance:** Seedream 5, 4.5, 4, 3, 2
- **Alibaba:** Qwen-Image 3.0 Pro, 2.0, Wan 2.6, Z-Image Turbo, Tongyi
- **Ideogram:** 3, 2, 1
- **Recraft:** V4 Pro, V4, V3, V2, V1
- **Adobe:** Firefly Image 4 Ultra, 4, 3, Vector, Design
- **Microsoft:** MAI-Image-2.5, 2.5 Flash, 2, Bing 3, Bing 2
- **Midjourney:** V8.2, V8.1, V8, V7, V6
- **KlingAI:** Kolors 2.1, 2, 1.5, Kling Image, Kling Portrait
- **Custom** slot

### 7.3 Video generation
- **OpenAI:** Sora 2, Sora, Sora Turbo, Sora Mini
- **Google:** Veo 3.1, 3, 2, 1.5, 1
- **Runway:** Gen-4.5, 4, 3 Alpha, 3, 2
- **xAI:** Grok Imagine Video Pro, original, Aurora Video, Aurora Lite, Aurora HD
- **ByteDance:** Seedance 2.0, 1.5, 1.0, OmniHuman, OmniHuman Lite
- **KlingAI:** Kling 3.0, 2.5, 2.1, 2.0, 1.6
- **Pika:** 2.0, 1.5, 1.0, Scenes, Effects
- **Luma:** Dream Machine 1.5, Ray 2, 1.6, 1.5, Ray
- **Alibaba:** Wan 2.6, 2.5, 2.0, EMO 2, EMO
- **MiniMax:** MiniMax-Video, HD, Turbo, Lite, Hailuo 02
- **Custom** slot

### 7.4 Text-to-speech
- **ElevenLabs:** Eleven v4, v3, Multilingual v2, Turbo v2.5, Flash v2.5
- **Cartesia:** Sonic 3.6, 3.0, 2.0, 1.5, 1.0
- **Google:** Gemini 3.8 Flash TTS, Flash-Lite TTS, Chirp 3 HD, Studio Voice, Neural2
- **Microsoft/Azure:** MAI-Voice-2, 1, Neural, WaveNet, Standard
- **Inworld:** Realtime TTS-2, Flash, 1, Voice 2, Voice 1
- **Alibaba:** Qwen-Audio-3.0-TTS-Plus, 3.0-TTS, Qwen-TTS, CosyVoice 2, Sambert
- **OpenAI:** gpt-4o-mini-tts, gpt-4o-tts, tts-1-hd, tts-1, gpt-realtime audio out
- **Speechify:** Simba 3.2, 3, 2, 1
- **MiniMax:** Speech 2.8 HD, 2.8 Turbo, 2.6, 02, 01
- **Hume:** Voice 2, 1, Octave, Emotion, Default
- **Custom** slot

### 7.5 Quick Start preset
`MiniMax-M3` (reasoning) + `GPT Image 2.5 Flare` (image) + `Eleven v3` (TTS). One click → 30-second path to a live marketing company.

---

## 8. Onboarding Wizard

6 steps, all Q/A, all skippable. The Quick Start button on step 1 fills steps 2-6 with defaults.

1. **Company type** — Marketing Agency, Design Studio, Content House, Software Shop, Custom. v0 fully implements Marketing Agency; others get a clearly-marked "limited" default config.
2. **Name + tagline** — two text inputs.
3. **Model selection** — multi-select checklist by capability. Each checked model reveals an API key field.
4. **Personas (1-5)** — name + one-line description. Used by Customer Sim. Optional; default is "Skeptical SMB owner."
5. **Brand guardrails** — freeform text. Read by QC on every deliverable. Optional; default is `["no competitor logos", "no AI provider watermarks", "factual claims must be sourced"]`.
6. **Confirm + create** — summary card, "Create" button. Control plane spawns the company container, CEO generates viability report, dashboard shows it.

After onboarding, the human is the customer. The only subsequent touches are: job submission, pings from agents (last resort), credit top-up, job retirement, company deletion.

---

## 9. Dashboard

### 9.1 Three views

- **Companies List** (home) — grid of company cards. Top-right: "+ New Company." Top-left: total credits, total active jobs.
- **Company Detail** (the main view) — 2D office scene on the left, tabbed panel on the right (Job Board, Log, Team, Catalog), new-job input on the bottom. Office view toggle in the header (On/Off; Off replaces the Phaser canvas with a compact Agent Roster panel).
- **Onboarding Wizard** (modal) — the 6-step flow.

### 9.2 Office scene

Phaser 3, 2D top-down. 7 sprites with 5 states: `idle`, `thinking`, `calling_tool`, `talking`, `waiting`. Agents walk between named "rooms" (CEO office, CFO office, Sales floor, Design studio, etc.) based on what they're doing. When two agents exchange a message, they walk toward each other, a bubble appears, they walk back. This is the "watch them work" magic.

### 9.3 Real-time updates

WebSocket per company. Events: `agent_state_changed`, `message_posted`, `task_state_changed`, `meter_updated`, `ping_user` (high-priority toast), `deliverable_ready`.

---

## 10. Tech Stack

| Layer | Choice |
|---|---|
| Container runtime | Docker + docker-compose |
| Control plane | Python 3.12 + FastAPI + uvicorn |
| Control plane DB | SQLite (WAL mode) |
| Agent kernel | Python 3.12 + asyncio |
| Message bus | In-process asyncio.Queue + dispatcher |
| Model client | Provider SDKs (OpenAI, Anthropic, Google, MiniMax) + custom HTTP for the rest |
| Frontend | React 18 + Vite + TypeScript + Tailwind + shadcn/ui |
| 2D scene | Phaser 3 |
| WebSocket | Native FastAPI WS + `websockets` lib |
| State on disk | JSON + SQLite for indexed queries |
| Encryption | `cryptography` lib (Fernet) for at-rest keys |
| Testing | pytest (backend), vitest + playwright (frontend) |

---

## 11. Repo Layout

```
agent-corp/
├── docker-compose.yml
├── README.md
├── LICENSE
├── control-plane/
│   ├── Dockerfile
│   ├── pyproject.toml
│   ├── app/...
│   └── tests/
├── agentkernel/
│   ├── pyproject.toml
│   ├── agentkernel/...
│   └── tests/
├── company-image/
│   ├── Dockerfile
│   ├── pyproject.toml
│   ├── app/...
│   ├── roles/*.yaml
│   └── tests/
├── dashboard/
│   ├── package.json
│   ├── vite.config.ts
│   ├── src/...
│   └── tests/
├── scripts/
│   ├── seed_catalog.py
│   └── dev.sh
└── docs/
    ├── superpowers/specs/  (this file)
    └── deployment/...
```

---

## 12. Build Phases

- **Phase 1 — Skeleton:** control plane boots, lists companies; company image builds; one company spawns with hardcoded config; 7 agents start, exchange one canned message. *Proof: 7 agents come alive, log a message.*
- **Phase 2 — Real kernel + MiniMax:** ReAct loop is real, calls MiniMax-M3, state persistence works. *Proof: kill container mid-conversation, agents resume.*
- **Phase 3 — Onboarding + catalog + keys:** 6-step wizard, model selection, encrypted key handoff. *Proof: complete wizard with MiniMax, get a working company with 1 model.*
- **Phase 4 — Job lifecycle + cost accounting:** state machine, CFO quotes, watchdogs, meter. *Proof: submit a job, watch it flow end-to-end with cost quote.*
- **Phase 5 — Dashboard polish:** Phaser office scene, agent roster mode, real-time WS. *Proof: the system is fun to look at.*
- **Phase 6 — Hardening:** backups, retire-job, delete-company, recharge, pings. *Proof: ship v0.*

---

## 13. v0 Success Criteria

- `docker compose up` brings up the whole system in < 60s
- Onboarding completes in < 5 min (or 30s with Quick Start)
- A user can submit a job, watch it through 7 agents, get a delivered artifact in < 10 min
- Credit burn is visible live and matches actual model usage
- Viability report is generated and saved
- Killing the host and restarting preserves all company state

---

## 14. Out of Scope for v0

- User authentication (God Mode is the only mode)
- Payment integration (recharge is a counter bump)
- Reverse proxy / TLS (deploy docs cover Tailscale / Cloudflare Tunnel)
- Multi-user support
- Company-to-company communication (explicitly forbidden by design)
- Per-company pause/resume (companies are always-running in v0; volume-based backup is the durability story)
- Vector DB / RAG / long-term agent memory (v0.1)
- More than 7 roles per company (v0.1)

---

## 15. Testing Strategy

### 15.1 What we can test without a live API key

- All offline logic: agent loop with mock model client, message bus, state persistence (kill mid-conversation, restart, resume), task state machine, cost calculations, model catalog, watchdog flow with mock verdicts, persona simulation
- Integration: control plane ↔ company container handshake, WebSocket event flow, docker-compose bring-up, dashboard build (vite build + vitest)
- Failure paths: model call failure recovery, credit exhaustion, watchdog rejection loop, ping-user escalation after 3 revisions

### 15.2 What requires a live API key

- Real model responses from MiniMax-M3 (the default Quick Start model)
- Real image generation from any image model
- Real TTS from any TTS model
- Real cost numbers (the offline meter is correct given the configured pricing, but live validation needs a real call)

### 15.3 LIVE_TEST.md

A 5-minute smoke test script that:
- Spins up the stack
- Completes onboarding with one MiniMax key
- Submits a simple job ("write a 100-word product description for X")
- Watches it flow through 7 agents
- Verifies the cost quote matches actual meter burn
- Captures the viability report

Documented but not runnable in v0 because it requires a real key. The user runs it once on their first deploy.

---

## 16. Open Questions for v0.1

- Vector DB integration for long-term agent memory
- RAG over past jobs and brand assets
- Per-company pause/resume (start/stop containers, keep volumes)
- More than 7 roles
- Custom role definition via the wizard
- Multiple users with per-user credit pools

---

**Approved by user:** 2026-10-12 (in-conversation, see session log)
**Status:** v0 in active build
