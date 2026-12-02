# Agent Corp

> **Self-hosted, agent-run corporations.** One Q/A onboarding. After that, the human is the customer — never the operator.

[![License](https://img.shields.io/badge/License-Apache%202.0-blue.svg)](https://opensource.org/licenses/Apache-2.0)
[![Tag](https://img.shields.io/badge/tag-v2.0.0-blue)](https://github.com/lordxmen2k/agent-corp/releases/tag/v2.0.0)
[![Python 3.12](https://img.shields.io/badge/python-3.12-blue)](https://www.python.org/downloads/)
[![React 18](https://img.shields.io/badge/React-18-61dafb)](https://react.dev/)

**v2.0 ships the Bot-first surface** — every Bot is its own runtime with its own model
chain, thinking-mode override, and credit balance. The legacy "company" runtime
(CEO + 7 agents per company) is still wired in as the dispatch bridge behind
the v2 Chief of Staff Bot, so v0.8.x workflows keep working unchanged.

**v2.1 (current) adds the Grok-Bot-style features**: **Skills** (reusable
one-click workflows), **Approvals** (the user gates destructive actions
like send_email / post_publicly), and a real **MCP Connections** surface
that lets every Bot call plugins (Notion, GitHub, Slack, etc.) through
the same stdio JSON-RPC 2.0 protocol Cursor and Claude Desktop speak.

Open `http://localhost:8080/v2` for the new dashboard. Open
`http://localhost:8080/` for the legacy v0.8.x dashboard.

---

## Table of contents

- [Quick start (5 min, no API key)](#quick-start-5-min-no-api-key)
- [Quick start with a real model (15 min)](#quick-start-with-a-real-model-15-min)
- [How to run it (3 paths)](#how-to-run-it-3-paths)
  - [Path A — Docker Compose (recommended)](#path-a--docker-compose-recommended)
  - [Path B — Vite dev server + control-plane container (fastest UI iteration)](#path-b--vite-dev-server--control-plane-container-fastest-ui-iteration)
  - [Path C — Fully local (no Docker)](#path-c--fully-local-no-docker)
- [v2.0 Bot-first surface](#v20-bot-first-surface)
  - [Default Bot pack](#default-bot-pack)
  - [Per-Bot model chain + thinking mode](#per-bot-model-chain--thinking-mode)
  - [REST surface at `/api/v2/*`](#rest-surface-at-apiv2)
  - [v2 dashboard at `/v2/*`](#v2-dashboard-at-v2)
- [v2.1 Skills — reusable one-click workflows](#v21-skills--reusable-one-click-workflows)
- [v2.1 Approvals — the user gates destructive actions](#v21-approvals--the-user-gates-destructive-actions)
- [v2.1 Connections — real MCP plugin manager](#v21-connections--real-mcp-plugin-manager)
- [v2.2 Portraits — put a face on your team](#v22-portraits--put-a-face-on-your-team)
- [API keys — one config file, every Bot](#api-keys--one-config-file-every-bot)
- [What you get](#what-you-get)
- [The agent kernel — what actually runs](#the-agent-kernel--what-actually-runs)
- [How a job flows through the kernel](#how-a-job-flows-through-the-kernel)
- [Architecture](#architecture)
- [Repo layout](#repo-layout)
- [Configuration reference](#configuration-reference)
- [Tests](#tests)
- [Production deployment](#production-deployment)
- [Troubleshooting](#troubleshooting)
- [Adding a new company vertical](#adding-a-new-company-vertical)
- [Adding a new v2 Bot](#adding-a-new-v2-bot)
- [What's intentionally out of scope](#whats-intentionally-out-of-scope)
- [Versions](#versions)
- [License](#license)

---

## Quick start (5 min, no API key)

Want to see the UI without burning API credits? The control plane has a Quick Start preset that boots a marketing agency with **mock model output** (a pre-canned script that simulates an agent's tool calls). Good for demos, UI screenshots, and exploring the architecture.

```bash
git clone https://github.com/lordxmen2k/agent-corp.git
cd agent-corp
cp .env.example .env 2>/dev/null || touch .env
docker compose up -d
# Wait ~30 seconds for control-plane + dashboard to come up
# Open http://localhost:8080             (legacy v0.8.x dashboard)
# Open http://localhost:8080/v2/bots     (new v2.0 Bot-first dashboard)
# Click "+ New Company" → "Quick Start" → "Marketing Agency"
# 30 seconds later you have a 7-agent company
```

The v2 dashboard ships with a 10-Bot default pack (Chief of Staff + 9 specialists) already seeded — no setup required.

If you don't have Docker, see [Path C — Fully local (no Docker)](#path-c--fully-local-no-docker).

## Quick start with a real model (15 min)

1. **Get a MiniMax API key** (or any other supported provider). Sign up at <https://www.minimaxi.com>.
2. **Set the env var in `.env`** (or your shell):

   ```bash
   echo "MINIMAX_API_KEY=sk-cp-..." >> .env
   ```

3. **Boot the platform**:

   ```bash
   docker compose up -d --build
   ```

4. **Open** `http://localhost:8080`, click **+ New Company**, choose **Marketing Agency** (or any of the 11 pre-built profiles), paste your API key, submit.
5. **Or open the v2 dashboard** at `http://localhost:8080/v2/bots` and PATCH the Chief of Staff Bot to add `MiniMax-M3` to its model chain (the seed pack ships with placeholders; the Bot Settings view lets you pick the real model + thinking mode).
6. In ~90 seconds your CEO is delivering the first job. Watch the 2D office scene as agents move around.

---

## How to run it (3 paths)

Pick whichever fits your machine and what you want to do.

### Path A — Docker Compose (recommended)

The shipped `docker-compose.yml` runs two containers:

| Container | Image | Internal port | Host port | Purpose |
|---|---|---|---|---|
| `agent-corp-control-plane` | built from `control-plane/Dockerfile` | 8080 | not exposed directly | FastAPI + SQLite + spawner for company runtimes |
| `agent-corp-dashboard` | built from `dashboard/Dockerfile` | 80 (nginx) | **8080** | Vite-built static SPA; proxies `/api/*` to the control plane |

The dashboard container is the only one publishing to host. Hit `http://localhost:8080` (or `http://localhost:8080/v2/bots` for the v2 view).

**Env file (`.env`)** — same file used by both your host and the control plane container:

```bash
# Required for real models
MINIMAX_API_KEY=sk-cp-...

# Optional additional providers
OPENAI_API_KEY=sk-...
ANTHROPIC_API_KEY=sk-ant-...
GOOGLE_API_KEY=...

# Tunables (defaults shown)
AGENT_CORP_DATA=/tmp/agent-corp-data
AGENT_RUN_TOKEN_BUDGET=200000
AGENT_CALL_TIMEOUT=120
AGENT_CALL_RETRIES=3
```

**Make targets** (run from the repo root):

```bash
make build      # build all images
make up         # start control-plane + dashboard
make verify     # hit /api/health, /api/companies, /api/catalog/quickstart
make logs       # tail control-plane logs
make down       # stop containers (keeps volumes)
make down-v     # stop + wipe volumes
```

**Raw `docker compose` (no Makefile)**:

```bash
docker compose build
docker compose up -d
docker compose logs -f control-plane
```

**Rebuild after pulling new code**:

```bash
git pull
docker compose up -d --build
```

### Path B — Vite dev server + control-plane container (fastest UI iteration)

The control plane and company runtimes still need the Docker container (it owns the SQLite DB and the company-spawn subprocess pool), but the **dashboard** can be served by Vite for hot-reload UI work.

```bash
# Terminal 1: control plane in Docker
docker compose up -d control-plane

# Terminal 2: Vite dev server for the dashboard
cd dashboard
npm install        # only the first time
npm run dev
# Vite serves on http://localhost:5173 and proxies /api/* → http://localhost:8080
```

Now edit `dashboard/src/v2/views/BotsView.tsx` (or any other view) — the page hot-reloads in <1s. The control plane's API is reachable through the same Vite proxy.

This is the recommended path for working on the v2 dashboard or the legacy dashboard.

### Path C — Fully local (no Docker)

Use this for offline development, CI tests, or when Docker is unavailable.

```bash
# Terminal 1: control plane in a local Python process
cd control-plane
pip install -r requirements.txt  # see control-plane/Dockerfile for the full list
MINIMAX_API_KEY=sk-cp-... \
  AGENT_CORP_DATA=/tmp/agent-corp-data-local \
  AGENT_CORP_PORT=8080 \
  uvicorn app.main:app --host 0.0.0.0 --port 8080

# Terminal 2: Vite dev server for the dashboard
cd dashboard
npm install
npm run dev
# Vite dev proxies /api/* → http://localhost:8080 → control plane process
```

In this mode, the control plane falls back to **subprocess mode** for companies: each company runs as `python -m app.main` in its own cwd on the host (no Docker). All the API endpoints, the v0.8.x dashboard, and the v2 dashboard work identically.

---

## v2.0 Bot-first surface

The v2 surface replaces "Companies" with **Bots** — each Bot is its own runtime
with its own model chain, thinking-mode override, capabilities, and credit
balance. The legacy "company" runtime is still wired in as the dispatch bridge
behind the v2 Chief of Staff Bot, so v0.8.x workflows keep working unchanged.

### Default Bot pack

The seed (`migrate_to_v2.py` runs on first boot, idempotent) creates one Chief of
Staff plus 9 specialist Bots:

| # | Bot | Kind | Sector |
|---|-----|------|--------|
| 1 | Chief of Staff | `chief_of_staff` | orchestrator (routes to specialists) |
| 2 | Writer | `worker` | long-form text, brand voice, blog posts |
| 3 | Designer | `worker` | asset briefs, image pipelines |
| 4 | Engineer | `worker` | code, scripts, tests, technical docs |
| 5 | Researcher | `worker` | lookup, classification, summarization |
| 6 | Finance | `worker` | cost quotes, expense reviews, budgets |
| 7 | Marketer | `worker` | outreach, persona checks, funnels |
| 8 | Integrator | `worker` | stitch deliverables, finalize |
| 9 | QA | `worker` | verify against spec, run deterministic checks |
| 10 | Ops | `worker` | scheduling, routine execution, monitoring |

Each Bot is a row in the `bot` table; the Chief of Staff has `kind=chief_of_staff` and is the orchestrator. Specialists have `kind=worker`.

### Per-Bot model chain + thinking mode

Each Bot has:

- `preferred_model` — the single-string default used by the legacy runtime bridge
- `model_chain` — an **ordered list** of `{model_id, prefer, max_thinking_tokens}` entries. The kernel tries `preferred_model` first, then iterates the chain on transient or hard failures
- `thinking_mode_override` — top-level `auto | always | off`

The kernel maps `thinking_mode` to the MiniMax wire format:

| `thinking_mode` | Wire format (sent to MiniMax) | Applied to |
|---|---|---|
| `auto` (default) | `thinking: {type: "adaptive"}` | Only when the model has `reasoning_supported=true` |
| `always` | `thinking: {type: "enabled"}` | Only when the model has `reasoning_supported=true` |
| `off` | (no `extra_body` sent) | Always |

`auto` defers to the model's `reasoning_default` flag in the catalog — currently:

- `MiniMax-M3` → `reasoning_default=true` (so `auto` → enabled)
- `MiniMax-M2.7` / `MiniMax-M2.5` / `MiniMax-M2.1` / `MiniMax-M2` → `reasoning_default=false` (so `auto` → off)

This means each Bot's chain entry's `prefer` field can override per-model. Example:

```json
{
  "preferred_model": "minimax-MiniMax-M3",
  "thinking_mode_override": "auto",
  "model_chain": [
    {"model_id": "MiniMax-M3", "prefer": "auto"},
    {"model_id": "MiniMax-M2.7", "prefer": "off"},
    {"model_id": "claude-sonnet-4-6", "prefer": "auto"}
  ]
}
```

In this setup: M3 first with adaptive reasoning → if M3 fails, M2.7 (no reasoning, cheap & fast) → if M2.7 fails, Claude (only if `ANTHROPIC_API_KEY` is set).

### REST surface at `/api/v2/*`

```text
GET    /api/v2/users/me                # whoami + per-user budget + accent
PATCH  /api/v2/users/me                # change settings

GET    /api/v2/bots                    # list all bots (10 default pack)
GET    /api/v2/bots/active             # bots with running runtimes
GET    /api/v2/bots/{bot_id}
POST   /api/v2/bots                    # create a new bot
PATCH  /api/v2/bots/{bot_id}           # update name / tagline / model_chain / thinking_mode_override / system_prompt / cost cap
POST   /api/v2/bots/{bot_id}/toggle    # pause / resume
DELETE /api/v2/bots/{bot_id}

GET    /api/v2/threads                 # list threads — ?limit= &offset= → {threads,total,limit,offset}, ordered pinned DESC, updated_at DESC
POST   /api/v2/threads                 # open new thread (title, assigned_bots, thinking_mode_override)
GET    /api/v2/threads/{thread_id}
PATCH  /api/v2/threads/{thread_id}     # set { pinned: true } to float a job to the top of the list
POST   /api/v2/threads/{thread_id}/dispatch   # send to a legacy company runtime
GET    /api/v2/threads/{thread_id}/live       # poll latest task event
GET    /api/v2/threads/{thread_id}/activity  # the crew + the inter-agent conversation for this job
# v2.2.390: POST /api/v2/threads/{thread_id}/release is GONE. A person may
# not decide whether a job ships -- the CEO is the decider, and the job runs
# to completion on its own.

GET    /api/v2/routines                # list cron + interval routines
POST   /api/v2/routines                # create (name, schedule_kind, schedule_expr, instruction, assigned_bots)
PATCH  /api/v2/routines/{routine_id}
DELETE /api/v2/routines/{routine_id}
POST   /api/v2/routines/{routine_id}/run-now

GET    /api/v2/plugins                 # installed internal + MCP plugins
POST   /api/v2/plugins/install         # install by manifest URL or inline
DELETE /api/v2/plugins/{plugin_id}

POST   /api/v2/events                  # telemetry: thinking / calling_tool / talking / idle / error
```

Open a thread and dispatch to a legacy company:

```bash
# Open a new thread
THREAD=$(curl -s -X POST http://localhost:8080/api/v2/threads \
  -H "Content-Type: application/json" \
  -d '{"title":"Write a hello world Python CLI","assigned_bots":["178678e8d7c9","legacy:e3d2bce6f446"]}' \
  | jq -r .id)

# Dispatch (forwards to the legacy company runtime via /api/jobs)
curl -s -X POST "http://localhost:8080/api/v2/threads/$THREAD/dispatch" | jq .

# Poll for live state
curl -s "http://localhost:8080/api/v2/threads/$THREAD/live" | jq .
```

### v2 dashboard at `/v2/*`

The v2 dashboard is the **cohesive product surface** — sidebar labels are
human-readable, every page has a friendly default and an Advanced toggle,
no raw JSON is shown unless you open Advanced.

| Route | Sidebar label | What it shows |
|---|---|---|
| `/v2` or `/v2/home` | **Home** | Big "What would you like done?" submit box, quick-prompt chips, Balanced/Thorough/Quick thinking chips, **pending approvals banner** (one-click Approve/Deny), **Skills section** (one-click runs of any starter skill), active + recent work, ⌘+↵ to send. |
| `/v2/team` | **Team** | Bot roster cards (left) + detail panel (right). Each Bot shows `What I do` chips (capabilities), `What I won't do` (guardrails), editable system prompt, thinking chips, Recent work (latest threads assigned to that Bot). **Advanced** reveals model chain with per-model catalog pricing, last heartbeat, container port, base URL. Click a Bot's portrait to upload a picture for it, or use the **Portraits** panel to change any role's face at once. |
| `/v2/work` | **Work** | The job list shows **20 jobs** and archives the rest in pages of 20 ("Showing 20 of 233 jobs", "Latest 20" / "Archive 2"). **Any job can be pinned** — the star in the row, or the Pin button in the detail — and a pinned job floats to the top of the list. Filter tabs (all / active / waiting / done) and **human state labels** ("Working on it" / "Waiting on you" / "Done" / "Failed" / "Declined"). The detail panel opens with a **Live work** panel: the whole crew on that job with a portrait, a state dot and what each agent is doing, plus the **inter-agent conversation** as a timeline — who said what to whom, newest first, read from the bus itself. A job parked for a human gets an **Approve & ship** button, so the last mile is one click instead of an API call against the company runtime. Advanced reveals raw state + full live payload. Click a thread from anywhere with `/v2/work?thread=<id>` to deep-link. |
| `/v2/schedules` | **Schedules** | Routines with natural-language cadence ("Cron: 0 9 * * *" or "Every 30m"), next-run pill, success rate, Run now / Pause / Edit. New schedule dialog uses cadence buttons (hourly/daily/weekdays/weekly/monthly/custom cron) + at-hour picker — no raw cron until the user opts in. |
| `/v2/connections` | **Connections** | Real MCP plugin manager with four tabs. **Connect**: friendly preset cards (Notion, GitHub, Slack, Google Calendar, Linear, Filesystem, Fetch, Postgres) — one-click install opens an env-var modal per preset. **Installed**: every plugin with status badge (Running/Starting/Unhealthy/Crashed), call count, avg latency, tool list, Test/Manage. **Library**: built-in plugins (web_search, datetime_now, safe_read_file, safe_run_python, echo) with one-click "Add to Library". **Create**: full form for custom MCP server (name, command, args, env, cwd, description, icon). Manage modal exposes enable/disable, tool list, **per-Bot enablement grid**, and an advanced tool-call debug panel. |
| `/v2/settings` | **Settings** | Display name, per-user thinking-tokens budget per hour, force-thinking-everywhere toggle, accent color, master API key indicator. |

The dashboard uses a Geist-inspired dark theme scoped under `.v2-scope` to
avoid colliding with the legacy v0.8.x Tailwind tokens. Form controls
(input/select/textarea) are light-on-dark — white background, black text,
`#4B5563` placeholder — so they're easy to read against the dark canvas.

Legacy URLs still work: `/v2/bots` → Team, `/v2/threads` → Work,
`/v2/routines` → Schedules, `/v2/plugins` → Connections. New (2026) link
from the legacy App goes straight to `/v2` (Home).

---

## v2.1 Skills — reusable one-click workflows

A **Skill** is a named, reviewable workflow a Bot can run on demand. It
differs from a Routine in three ways:

1. **Skills are runnable on demand AND schedulable.** A Routine binds a
   schedule to one or more Skills.
2. **Skills have explicit verifications.** A Skill that produces output
   without verification is half a Skill.
3. **Skills can be shared across Bots.** Assign a Skill to one Bot, a
   few, or leave it unassigned so any Bot can pick it up.

Each Skill has:

- `name`, `description`, `outcome` (one-sentence definition of done)
- `steps` — ordered list of what the Bot does
- `verifications` — predicates the Bot must satisfy before declaring done
- `allowed_tools` — empty = inherit from Bot
- `requires_approval_for` — tool names that gate on the user
  (e.g. `send_email`, `post_publicly`, `run_shell`)
- `assigned_bots` — list of Bot ids, or empty for any-Bot

Running a Skill opens a Thread with the Skill's outcome + steps +
verifications baked into the brief, then auto-dispatches to the assigned
Bot(s). The Thread carries `skill_id` so the Work page can show
"Run by skill: Morning brief" in the detail panel.

### Starter Skills (auto-seeded)

The first time you call `POST /api/v2/bots/reseed-defaults` (or boot a
fresh install), five starter Skills are seeded for the local user:

| Skill | Outcome |
|---|---|
| Morning brief | The user has a single-screen brief they can act on in under 60 seconds. |
| Triage inbox | Every item has a category and a one-line reason. Nothing is dropped silently. |
| Draft and send (approval) | A confirmed message is delivered to the recipient the user named. Requires user approval before `send_email`/`send_message`/`post_publicly`. |
| Research and report | A one-page report with cited sources and a clear recommendation. |
| Verify and ship | The deliverable passes every verification, or the gaps are listed explicitly. |

On the Home page each Skill is a one-click card. Click → instant run.

### Skill REST endpoints

```
GET    /api/v2/skills                  list all (or ?bot_id=X)
GET    /api/v2/skills/{id}             full detail
POST   /api/v2/skills                  create
PATCH  /api/v2/skills/{id}             edit (steps/verifications/etc.)
DELETE /api/v2/skills/{id}             remove
POST   /api/v2/skills/{id}/run         open a Thread with the Skill's brief
```

---

## v2.1 Approvals — the user gates destructive actions

Bots don't run destructive actions without explicit user approval. When
a Bot wants to do something in `requires_approval_for` (e.g. `send_email`,
`post_publicly`, `run_shell`), it creates an `ApprovalRequest` and pauses.
The dashboard surfaces pending requests on the Home page banner and the
user clicks Approve / Deny.

Each request has:

- `action` — the tool name the Bot wants to invoke
- `summary` — human-readable sentence: "send email to alice@..."
- `payload` — the args Bot intended to send (for transparency)
- `risk` — `low` / `medium` / `high`
- `status` — `pending` / `approved` / `denied` / `expired`
- `expires_at` — optional auto-deny deadline

### Approval REST endpoints

```
GET    /api/v2/approvals?status=pending   list pending (default)
GET    /api/v2/approvals?status=approved  history
POST   /api/v2/approvals/{id}/approve     user says go
POST   /api/v2/approvals/{id}/deny        user says no
```

In the Home page UI the banner shows up to four pending requests inline
with Approve/Deny buttons; anything beyond is summarized. Clicking
"open thread" deep-links to the Work page so you can see what the Bot
was trying to do before deciding.

---

## v2.1 Connections — real MCP plugin manager

Connections is a real **MCP** (Model Context Protocol) client + plugin
manager. Every installed plugin speaks the stdio JSON-RPC 2.0 protocol
Cursor and Claude Desktop use; the plugin manager handles subprocess
lifecycle, the `initialize` handshake, `tools/list`, and `tools/call`.

The dashboard exposes four tabs:

### Connect — service presets

8 presets ship in the box: **Notion, GitHub, Slack, Google Calendar,
Linear, Filesystem (local), Fetch (HTTP), PostgreSQL**. Each preset card
shows the icon, a one-line summary, a friendly install hint ("Provide a
GitHub personal access token with repo + read:user scopes"), and a
"Setup guide ↗" link to the official docs. Clicking Connect opens a
modal with the right env-var fields per preset (with help text), so a
non-technical user never sees raw JSON or `--transport stdio` flags.

### Installed — what you've wired up

Each installed plugin shows:

- Status badge — Running (cyan dot, pulsing) / Starting / Unhealthy / Crashed / Off
- Call count + avg latency
- Tool list (cached from `tools/list` on first enable)
- Test button — spawns the subprocess and runs the handshake
- Manage — full status detail, enable/disable, per-Bot enablement grid,
  advanced tool-call debug panel

### Library — built-in plugins

Five zero-setup tools that run in-process (no subprocess, no API key):

| Tool | What it does |
|---|---|
| `web_search` | DuckDuckGo HTML search → returns `{title, url, snippet}[]` |
| `datetime_now` | Returns ISO 8601 with timezone (IANA name) |
| `safe_read_file` | Reads from `/data/workspaces` only (sandboxed) |
| `safe_run_python` | Runs short Python snippets, blocks `os`/`sys`/`subprocess`/`shutil`/`pathlib`/`socket`/`ctypes`/`multiprocessing` imports, 30s timeout |
| `echo` | Test plugin plumbing |

Click **Add to Library** and they're immediately usable by any Bot.

### Create — bring your own MCP server

Full form for a custom MCP server:

- Name + icon
- Command (e.g. `npx`, `uvx`, `python`)
- Arguments (space-separated; quoted strings OK)
- Environment variables (`KEY=value` per line)
- Working directory, description

The manager spawns the subprocess on first enable, runs the
`initialize` handshake, and surfaces the discovered tools back to the UI.

### Per-Bot enablement

Every plugin (built-in or external) has a per-Bot enablement grid in its
Manage modal. Default: on for Chief of Staff, off for workers — flip the
checkbox to override. The Bot's system prompt construction reads this
table so a Bot only sees tools it actually has access to.

### Plugin REST endpoints

```
GET    /api/v2/plugins                       list installed (with live status)
GET    /api/v2/plugins/presets               list service presets
GET    /api/v2/plugins/library               list built-in plugins
POST   /api/v2/plugins/install-library       add a built-in plugin
POST   /api/v2/plugins/install-preset        add from preset (with env)
POST   /api/v2/plugins/install-custom        add custom MCP server
PATCH  /api/v2/plugins/{id}                  edit env / enabled / per-Bot
POST   /api/v2/plugins/{id}/enable           start subprocess
POST   /api/v2/plugins/{id}/disable          stop subprocess
POST   /api/v2/plugins/{id}/test             spawn + run handshake
GET    /api/v2/plugins/{id}/tools            list discovered tools
POST   /api/v2/plugins/{id}/call             invoke a tool (admin/debug)
GET    /api/v2/plugins/{id}/logs             recent call ring buffer
DELETE /api/v2/plugins/{id}                  uninstall
```

Per-plugin runtime state is mirrored to `/data/plugin_state.json` on
every successful spawn/test/call so the dashboard can show real status
even if the subprocess is currently down.

---

## v2.2 Portraits — put a face on your team

Every agent has a drawn portrait today. You can replace any of them with a
picture you upload, and it shows up **everywhere that role appears** — the
team list, a job's crew strip, the conversation feed.

**Where.** `/v2/team` → the **Portraits** panel, at the bottom of the page.
It lists every role the product draws, plus every Bot you have added. Click
a portrait in a Bot's own detail panel to change that one.

**How it is keyed.** A portrait is stored under a *portrait key* — the name
the product draws the role by ("Copywriter", "Finance", "CEO"). The v2 Bots
("Finance") and the legacy crew ("CFO") are the same job under two names,
so they share one picture: upload a face for Finance and the CFO in a job's
crew wears it too. That is the same alias table the drawn portraits use,
kept in one place (`dashboard/src/v2/roles.ts`).

**Where the files live.** Beside the control plane's data, on the same
volume as the database (`$AGENT_CORP_DATA/avatars/`), so an avatar survives
a container rebuild. The filesystem is the only source of truth — there is
no database table, because a row saying "Copywriter → Copywriter.png"
next to the file itself is a second copy of the same list, and second
copies are where the drift starts.

### Avatar REST endpoints

```
GET    /api/v2/avatars                 the whole map: portrait key -> image URL
GET    /api/v2/avatars/{key}/image     the image bytes
POST   /api/v2/avatars/{key}           upload (the raw image bytes)
DELETE /api/v2/avatars/{key}           reset to the drawn portrait
```

The client fetches the whole map **once** and shares it through context, so
a conversation with a dozen portraits costs one request, not a dozen.

### What is refused, and why

The image is served back from the dashboard's own origin, so an upload is
treated as untrusted input:

- the format is decided by the file's **magic bytes**, never by the content
  type the client claims — a file that says it is a PNG but is really HTML
  is not an image;
- **SVG is refused**: it is a scriptable document, and this is the same
  origin as the dashboard;
- the key is restricted to a safe filename alphabet, so it can never escape
  the avatars directory, and the path is checked again at the point of use;
- uploads are capped at 4 MB;
- what is served back carries `X-Content-Type-Options: nosniff` and a
  sandboxing content security policy.

---

## API keys — one config file, every Bot

Provider API keys live in **`config/secrets.env`**, a single file at the
repo root that's bind-mounted into both the control-plane container AND
every Bot container the control plane spawns. So adding or rotating a
key in this one file reaches every Bot automatically — no per-Bot key
tracking, no docker-compose env interpolation, no manual restarts.

```bash
# 1. Copy the template
cp config/secrets.example.env config/secrets.env

# 2. Fill in your real keys
$EDITOR config/secrets.env
#   MINIMAX_API_KEY=sk-cp-...
#   ANTHROPIC_API_KEY=...
#   OPENAI_API_KEY=...

# 3. Restart so the control plane picks it up
docker compose restart control-plane
```

`config/secrets.env` is gitignored; only `config/secrets.example.env`
(the template) is committed.

The control plane reads this file on startup via
`agentkernel/agentkernel/secrets_loader.py`. Anything ending in `_API_KEY`
is auto-forwarded to the Bot containers as both an inline env var AND a
bind-mount of the file itself — so a Bot can also re-read the file
later if it needs to.

If you prefer to keep keys in your shell (or a secret manager), the
inline env vars still win over the file. Either way works; both reach
the same Bots.

---

## What you get

- **Bot-first architecture (v2.0)** — each Bot is an independent row with its own model chain, thinking mode, capabilities, and credit balance. The legacy "company" runtime is wired in as the dispatch bridge behind the Chief of Staff Bot.
- **Configurable roster per company** (v0.8.x legacy) — orchestrators (CEO, COO, Sales, CFO, QC, Integrator) are fixed; workers come from YAML role cards. The bookkeeping company uses a different roster than the marketing company, but the kernel is identical.
- **Parallel v3 architecture** — COO submits a plan once; the kernel creates all subtasks, dispatches to pools, runs barriers for cross-agent dependencies, and an Integrator merges the pieces. No sequential bottleneck.
- **Deterministic QC** — every worker deliverable is checked for `file_exists`, word count, CSV columns, row count, banned phrases, and required sections BEFORE the LLM QC sees it. Auto-fail saves an LLM call per broken deliverable.
- **Batch auto-deliver watchdog** — if the model produces the deliverable file but the CEO is too slow to call `update_task(delivered)`, the kernel notices the file on disk and marks the task DELIVERED automatically. Recovered 4 of the 6 marketing timeouts in the v0.8.1 batch.
- **~150-model catalog** across reasoning, image, video, TTS, and MCP server-tools (Anthropic, OpenAI, Google, xAI, DeepSeek, Meta, Alibaba, **MiniMax** (35 entries), Mistral, Cohere, Perplexity, Stability, BFL, Runway, ByteDance, ElevenLabs, Cartesia, and more). Real per-token + per-image + per-second pricing applied to all MiniMax models.
- **In-house agent kernel** — custom ReAct loop, asyncio message bus, append-only audit log, JSON-on-disk state persistence, per-company cost metering.
- **Per-Bot runtimes** (v2.0 design; the legacy bridge uses a single process per company today) — each Bot can have its own subprocess with its own model chain and credit balance.
- **2D office scene** (Phaser 3) — agent sprites, status-driven animations, optional roster mode for low-end devices.
- **Real coordination channel + separate log** — every message every agent sends, append-only.
- **Watchdog gating** — Sales (market-fit), QC (spec compliance), revision cap = 2 with owner escalation.
- **Credit system** — 1 credit = $0.001 of virtual compute, 1,000,000 starting credits, one-click recharge.
- **Cost quotes** — CFO produces real-world $ (role × hours) and virtual $ (token-derived) per job.
- **Multi-company + Multi-Bot** — N companies and N Bots per user, all isolated.
- **God Mode** — no auth, no permissions, full visibility, every message every state change every credit burn on the dashboard.

---

## The agent kernel — what actually runs

Every agent in every company runs the same `Agent.run()` loop in `agentkernel/agent.py`. The loop is a ReAct cycle:

1. **Wait for event** — either a wake-up from the message bus or a timeout.
2. **Call the model** — send the agent's history (system prompt + all prior messages + the wake-up context). Get back a `ModelResponse` (text or tool calls). The call site is:
   ```python
   resp = await self.model_client.call(
       model=self.config.preferred_model,
       messages=ctx,
       tools=tools_schema if tools_schema else None,
       thinking_mode=self.config.thinking_mode_override,  # v2.0
       model_chain=self.config.model_chain or None,        # v2.0
   )
   ```
3. **Stuck detection** — if the model called the same tool with the same args 3x in a row (excluding `read_file` and `run_python` which are legitimately re-callable), abort the turn.
4. **Hard cap** — max 12 tool calls per turn. Max 40 iterations. Max 200K tokens per run (configurable via `AGENT_RUN_TOKEN_BUDGET`).
5. **Execute tool calls** — each tool runs in sequence, mutates state, and produces a tool result message.
6. **Turn stop** — the turn ends when: `submit_plan` succeeds, the COO sends a `response` to the CEO, the tool cap hits, or `_turn_stopped` is set.
7. **Loop back** to step 1.

### Per-task state tracking

`Agent.current_task_id` is set from the first inbox event's `task_id` and **switched** whenever a new event arrives with a different `task_id`. This stops the CEO from re-declining a stale task whose deadline expired while it was processing other work. (v2.0.0 fix — see [`docs/v2-live-test-2026-10-18.md`](docs/v2-live-test-2026-10-18.md).)

### What the model sees

Each agent's system prompt is built from the **company context** + the agent's **role**. Orchestrators (CEO, COO, Sales, CFO, QC, Integrator) get fixed prompts in `agentkernel/prompts.py`. Workers get a generic prompt rendered from a YAML role card via `agentkernel/role_cards/__init__.py`.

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
examples:
  - brief: "..."
    shipped: "..."
```

Shipped cards: `Copywriter`, `Designer`, `Categorizer`, `Reconciler`, `Report Writer`, `Integrator`, **`Programmer`** (v0.8.20). Add more by dropping YAML files in this directory and listing the role name in your company profile's `roster:` field. The v0.8.20 `Programmer` card is the first one explicitly tuned for code: it has a `thinking: required` setting and a tools list that includes `shell` and `apply_patch`.

**One rule is always on, whatever the card says**: a deliverable may not
contain an **unfilled template slot** — a bracketed field name such as
`[EMAIL]`, `[FOUNDING YEAR]` or `[WHAT THEY DO: a hint]`. A note to a
human in prose (`[pending client confirmation: …]`) is not a slot, and
neither is a markdown link, a citation, a checkbox, or anything inside a
code span. The check lives in `agentkernel.drafts.check_text`, which the
QC path, the keep-the-best scorer and the eval rubric all call, so the
three cannot disagree. A role that legitimately writes *about* templates
can set `allow_template_slots: true` in `deterministic_checks` to opt
out.

This is not a style preference. A press kit with twenty-two unfilled
fields shipped once, the QC passed it, and the eval scored it 1.000 on
every dimension — because "no placeholders" was enforced by a list of
five words, and none of them was in `[EMAIL]`.

**Parser note (v2.0.0 fix)**: the YAML parser in `agentkernel/role_cards/__init__.py` had an infinite loop on multi-key dict items in lists (e.g. the `examples:` block with `- brief:` and `- shipped:` on wrapped lines). The fix scans forward through indented continuation lines after the first key. If you write new role cards, multi-key list items are now safe.

### Crutch counters

The kernel logs how often it has to "cover for the model" — i.e. situations where the prompts aren't carrying their share and the kernel has to step in. All persisted in `kernel_state.json`. High counts = prompts need work.

| Counter | Fires when | Healthy range |
|---------|------------|---------------|
| `auto_delegate` | Kernel auto-sent CEO→COO (because the model didn't) | 0-1 per job |
| `planning_dedupe_block` | Kernel blocked a second delegation (plan already locked) | 0 |
| `sales_red_decline` | Kernel auto-declined a job because Sales returned `verdict=red` | 0-1 per job |
| `deterministic_qc_fail` | A deterministic check failed | 0 (or rare) |
| `deterministic_qc_check` | A deterministic check was run | All jobs |
| `max_tool_calls_cap` | Model hit 12 tool calls in one turn | 0-2 per job |
| `turn_stopped_forced` | Kernel forced `_turn_stopped` after `submit_plan` or COO reply | 1-2 per job |
| `revision_cap_escalation` | A subtask hit 2 fails, pinged OWNER | 0 |
| `parent_id_normalized` | COO used a subtask id as parent, kernel coerced | 0 |
| `auto_delivered_slow_ceo` | Watchdog auto-delivered because CEO was too slow to call `update_task(delivered)` | 0 (if you see > 0, the CEO prompt needs to nudge the model earlier) |
| `stall_detection_force_stop` | Same tool called 3x in a row; turn stopped | 0 |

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
- **Per-agent-run token budget**: 200K tokens (configurable via `AGENT_RUN_TOKEN_BUDGET`)
- **Per-model-call timeout**: 420s (configurable via `AGENT_CALL_TIMEOUT`)
- **Per-turn model budget**: 900s total (configurable via `AGENT_TURN_MODEL_BUDGET`) — one turn can never spend more than this in model calls, no matter how the retries fall
- **Stall watchdog**: 1080s in the same phase (configurable via `AGENT_STALL_SECONDS`; defaults to the turn budget + 180s so a healthy slow turn is never interrupted)
- **Job-level timeout**: 1800s default (30 min)
- **Auto-deliver watchdog**: scans every 15s. If all final subtasks have `output_path` files on disk + task is 60s+ old, auto-deliver.

---

## Architecture

```text
┌──────────────────────────────────────────────────────────────────┐
│  Browser (React SPA, Vite, Tailwind, Phaser 3)                   │
│    /                legacy v0.8.x: CompaniesList / Onboarding     │
│                     / CompanyDetail (with 2D Phaser office)      │
│    /v2/*            v2.0: Bots / Threads / Routines / Plugins    │
│                     / Settings (Geist dark, .v2-scope)           │
└────────────────────────┬─────────────────────────────────────────┘
                         │ HTTP + WebSocket (nginx-proxied)
                         ▼
┌──────────────────────────────────────────────────────────────────┐
│  Control Plane (Python 3.12, FastAPI, SQLite)                    │
│  • Legacy v0.8.x surface at /api/*  (companies, jobs, log, ...)   │
│  • v2.0 surface at /api/v2/*         (bots, threads, routines,    │
│    plugins, users/me)                                            │
│  • ~150-model catalog with real MiniMax pricing                   │
│  • Fernet-encrypted API key vault                                 │
│  • Supervisor: every 30s, respawns dead company subprocesses     │
│    (subprocess mode in dev / sandbox; Docker mode in compose)     │
│  • Routine scheduler (v2.0) tick_routine_scheduler()              │
│  • v2 migration: migrate_to_v2.py seeds 10-Bot default pack      │
└────────────────────────┬─────────────────────────────────────────┘
                         │  subprocess (dev) or Docker API (compose)
                         ▼
┌──────────────────────────────────────────────────────────────────┐
│  Company subprocess (one per legacy company, fully isolated)      │
│  • 6 orchestrators (CEO/CFO/COO/Sales/QC/Integrator)              │
│  • N workers from role cards (Copywriter, Designer,              │
│    Categorizer, Reconciler, Report Writer, Programmer, ...)      │
│  • asyncio message bus + append-only messages.jsonl log          │
│  • Per-agent state files (agents/<role>/state.json)              │
│  • Deterministic QC + LLM QC                                      │
│  • Auto-deliver watchdog (every 15s)                             │
│  • kernel_state.json (crutch counters + plan lock + ...)          │
│  • HTTP API on :7000 (health/jobs/agents/meter/stream)            │
│  • Persistent volume: ./data/companies/<id>/                     │
└────────────────────────┬─────────────────────────────────────────┘
                         │
                         ▼
        External model providers (MiniMax, OpenAI, Anthropic, Google, ...)
```

### Repo layout

```
agent-corp/
├── docker-compose.yml            # control-plane + dashboard
├── Dockerfile                    # (legacy) single-image build
├── Makefile                      # make build / up / verify / logs / down
├── .env                          # your keys (gitignored; .env.example as template)
├── README.md                     # this file
├── LICENSE                       # Apache 2.0
├── V0.*_REPORT.md                # one per version
├── docs/
│   ├── superpowers/specs/
│   │   ├── 2026-10-12-agent-corp-design.md
│   │   └── 2026-10-18-agent-corp-v2-design.md
│   ├── deployment/
│   ├── multicompany-live-test-v0.8.19.md
│   └── v2-live-test-2026-10-18.md            # v2.0 end-to-end test report
├── control-plane/                # FastAPI app
│   ├── Dockerfile
│   ├── app/
│   │   ├── main.py               # v0.8.x legacy routes
│   │   ├── v2_api.py             # v2 Bot-first routes
│   │   ├── bot_models.py         # Bot / Thread / Routine / Plugin / UserAccount
│   │   ├── thread_dispatch.py    # v2 Thread → legacy /api/jobs bridge
│   │   ├── routine_runner.py     # v2 cron/interval scheduler
│   │   ├── migrate_to_v2.py      # v1 → v2 schema migration + 10-Bot seed
│   │   ├── catalog.py            # ~150-model catalog (real MiniMax pricing)
│   │   ├── keys.py               # Fernet vault
│   │   ├── docker_ops.py         # container spawn/stop + supervisor respawn_all_dead
│   │   └── quickstart.py
│   └── tests/
├── company-image/                # the per-company container
│   ├── app/
│   │   └── main.py               # boots agents, HTTP API
│   ├── Dockerfile
│   └── tests/
├── agentkernel/                  # the in-house agent runtime
│   ├── agentkernel/
│   │   ├── agent.py              # the ReAct loop (now with thinking_mode + model_chain)
│   │   ├── model_client.py       # RealModelClient (OpenAI-compat for MiniMax)
│   │   ├── _catalog_compat.py    # lazy import of control-plane catalog helpers
│   │   ├── bus.py                # message bus + barriers + crutch counters
│   │   ├── message.py
│   │   ├── task.py
│   │   ├── task_store.py
│   │   ├── meter.py
│   │   ├── tools.py              # 7+ tools + deterministic QC + dependency resolution
│   │   ├── prompts.py            # orchestrator prompts + role-card loader
│   │   ├── role_cards/           # YAML cards (copywriter, designer, categorizer,
│   │   │                         #   reconciler, report_writer, integrator, programmer)
│   │   └── triage.py             # fast-path heuristic
│   └── tests/                    # 11+ unit tests (parseval, norm overflow,
│                                 #   embedder determinism, stopword extractor, ...)
├── tests/
│   ├── companies/                # company configs
│   ├── data_jobs/                # data jobs (hvac_leads, ecommerce_catalog,
│   │                             #   bookkeeping, saas_outbound, agency_reporting,
│   │                             #   saas_support, ledgerline_live)
│   ├── headless_onboarding.py    # boot control plane + 11 company profiles
│   ├── run_chunk.py
│   ├── run_all_data_jobs.py
│   └── eval_set.py
├── dashboard/                    # React SPA
│   ├── package.json
│   ├── tailwind.config.js        # legacy tokens + v2 tokens (non-conflicting keys)
│   ├── vite.config.ts            # dev server :5173, proxies /api → :8080
│   ├── Dockerfile                # multi-stage: build → nginx
│   ├── nginx.conf                # /api/* proxy to control-plane:8080
│   ├── src/
│   │   ├── App.tsx               # top-level routes (/, /onboarding, /c/:id, /v2/*)
│   │   ├── index.css
│   │   ├── main.tsx
│   │   ├── views/
│   │   │   ├── CompaniesList.tsx
│   │   │   ├── Onboarding.tsx
│   │   │   └── CompanyDetail.tsx
│   │   ├── components/
│   │   │   ├── OfficeScene.tsx   # 2D office (Phaser)
│   │   │   └── AgentRoster.tsx
│   │   ├── lib/api.ts
│   │   └── v2/                   # v2.0 Bot-first surface
│   │       ├── App.tsx           # /v2/* routes (Layout, BotsView, ...)
│   │       ├── theme.css         # Geist dark, scoped under .v2-scope
│   │       ├── BotPortrait.tsx   # 10 SVG portraits (one per Bot)
│   │       ├── components/Layout.tsx
│   │       ├── lib/api.ts        # typed v2 API client
│   │       └── views/
│   │           ├── BotsView.tsx
│   │           ├── ThreadsView.tsx
│   │           ├── RoutinesView.tsx
│   │           ├── PluginsView.tsx
│   │           └── SettingsView.tsx
│   └── tests/
├── .v030-live/                   # CLI drivers + batch results (legacy)
│   ├── run_company.py            # run one company
│   ├── batch_all_companies.py    # run all 11
│   ├── build_flow_diagram.py     # messages.jsonl -> Mermaid
│   ├── build_zip.py              # per-company -> deliverables ZIP
│   ├── batch/                    # per-company dirs (gitignored)
│   ├── company-*.json            # saved run results
│   └── *.log
└── scripts/
    └── dev.sh
```

---

## Configuration reference

### Environment variables

| Var | Default | Description |
|---|---|---|
| `AGENT_CORP_DATA` | `/tmp/agent-corp-data/control-plane` | Where the control plane stores its DB + company volumes |
| `AGENT_CORP_PORT` | `8080` | Control plane HTTP port (internal) |
| `COMPANY_PORT` | `7000` | Per-company HTTP port (auto-picked if busy) |
| `MINIMAX_API_KEY` | — | Set on the host so the kernel can call MiniMax-M3 / H3 / image-01 / speech-2.8 |
| `MINIMAX_BASE_URL` | `https://api.minimax.io/v1` | Override the MiniMax endpoint |
| `OPENAI_API_KEY` | — | Same for OpenAI (gpt-5.5, gpt-image, dall-e, sora) |
| `ANTHROPIC_API_KEY` | — | Same for Anthropic (claude-opus, claude-sonnet) |
| `GOOGLE_API_KEY` | — | Same for Google (gemini, imagen, veo) |
| `CUSTOM_API_KEY` | — | Same for custom OpenAI-compat endpoints |
| `AGENT_RUN_TOKEN_BUDGET` | `200000` | Per-agent-run token cap (kernel aborts if exceeded) |
| `AGENT_CALL_TIMEOUT` | `420` | Per-model-call timeout in seconds (clamped to the turn's remaining model budget) |
| `AGENT_CALL_RETRIES` | `4` | Number of retries on transient HTTP errors (429/5xx) |
| `AGENT_TURN_MODEL_BUDGET` | `900` | Total seconds one turn may spend in model calls — across every iteration, retry and backoff |
| `AGENT_STALL_SECONDS` | `1080` | Stall watchdog threshold. Defaults to `AGENT_TURN_MODEL_BUDGET + 180` so it never interrupts a healthy slow turn |
| `AGENT_MAX_DRAFT_ATTEMPTS` | `3` | Rewrites of one deliverable per turn, allowed only after keep-the-best rejected the previous draft |
| `WORKER_CONCURRENCY` | `3` | Instances per worker role (Copywriter, Designer, ...) |
| `QC_CONCURRENCY` | `2` | Instances of the QC. Reviews are independent per subtask, so they run in parallel. The other orchestrators stay at 1 — their chain is serial |
| `AGENT_CRUTCH_BUDGET` | `16` | Kernel interventions one job may accumulate before it is refused *unattended* delivery. The owner is pinged and can release it |

The env-var-per-provider convention is auto-detected by the kernel: each agent's ModelClient checks `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `GOOGLE_API_KEY`, `MINIMAX_API_KEY`, etc., based on the model name prefix. The model catalog in the dashboard tells you which env var each model needs.

### `.env` file

The repo ships without an `.env` (it's gitignored). Create one at the repo root before `docker compose up`:

```bash
# .env
MINIMAX_API_KEY=sk-cp-...
# OPENAI_API_KEY=sk-...
# ANTHROPIC_API_KEY=sk-ant-...
```

The control plane's `docker-compose.yml` reads this file and passes the keys to the spawned company subprocesses (v0.8.3 root-cause fix). The Vite dev server reads the same `.env` if you set it up in `dashboard/.env`.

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

### v2 Bot config (the JSON passed to `POST /api/v2/bots` or `PATCH /api/v2/bots/{id}`)

```json
{
  "name": "Chief of Staff",
  "tagline": "Routes your requests to the right specialists.",
  "kind": "chief_of_staff",
  "sector": "orchestrator",
  "enabled": true,
  "system_prompt": "You are the Chief of Staff...",
  "preferred_model": "minimax-MiniMax-M3",
  "thinking_mode_override": "auto",
  "model_chain": [
    {"model_id": "MiniMax-M3", "prefer": "auto", "max_thinking_tokens": 8192},
    {"model_id": "MiniMax-M2.7", "prefer": "off"},
    {"model_id": "claude-sonnet-4-6", "prefer": "auto"}
  ],
  "capabilities": ["reasoning", "triage"],
  "guardrails": ["no competitor logos", "factual claims must be sourced"],
  "persona": "Decisive, brief, routes to the right specialist",
  "max_cost_usd_per_run": 2.0
}
```

- `kind` — `chief_of_staff` (one per fleet) or `worker`
- `sector` — free-form, used for routing hints and the v2 dashboard's filter
- `enabled` — false to pause without deleting
- `preferred_model` — single-string default
- `thinking_mode_override` — `auto` | `always` | `off` (per-Bot)
- `model_chain` — ordered list of fallback models; see [Per-Bot model chain + thinking mode](#per-bot-model-chain--thinking-mode)
- `max_cost_usd_per_run` — soft cap; the watchdog checks `meter.credits` per turn
- Thread-level override: when opening a thread, set `thinking_mode_override` to one of `inherit_from_bot` / `auto` / `always` / `off`

### Per-company key storage

When a user adds an API key during onboarding, the control plane:
1. Encrypts the key with Fernet (AES-128-CBC + HMAC, master key auto-generated, `0o600` on disk)
2. Stores the encrypted blob in `company_model.api_key_enc` in SQLite
3. Decrypts and passes the key to the company container as an env var at spawn time
4. The company container never writes the plaintext key to disk

To rotate a key, the user just edits the company settings and the control plane re-encrypts + sends a reload message to the company container.

### Subprocess mode (dev/sandbox)

If Docker isn't available, the control plane falls back to subprocess mode: each company runs as `python -m app.main` in its own cwd. The cwd is the company volume, so all relative paths land in `volume/workspace/`. The PYTHONPATH is set to the company-image parent so the `app.main` module is importable. This is what the `.v030-live/` scripts use and what the v2 thread dispatcher bridges into.

---

## Tests

### Offline tests (no network, no model keys)

```bash
cd agentkernel
python3 -m pytest tests -q
# → 598 passed, 5 skipped

cd ../control-plane
python3 -m pytest tests -q \
  --ignore=tests/test_smoke.py \
  --ignore=tests/test_control_plane_boot.py
# → 84 passed
```

The kernel is pure standard library. The only test dependencies are
`pytest` and `pytest-asyncio`.

The two control-plane boot tests are excluded because they start a real
control plane and a real company — the container stack, not a unit test.
Run them by hand when the stack is what you are changing:

```bash
cd control-plane
python3 -m pytest tests/test_smoke.py tests/test_control_plane_boot.py -v
# → 18 passed
```

They pass on Windows and Linux. They did not, once: the company writes
~4 KB of boot log and a Windows pipe buffer is 4 KB, so a subprocess
started with `stdout=PIPE` blocks on write before it finishes starting.
The boot tests now give the child a file for its output. See
`docs/specs/mvp-hardening.md` §10.6.

### The eval set (20 briefs, a rubric, CI)

```bash
python evals/run_eval.py --mode fixture
# → all 20 reference deliverables pass their own rubric
```

The eval set gives "did the company do the job well?" an objective
answer. Each brief carries a rubric that is checkable without a model:
the right file, the required sections, the minimum word count, no
unfilled template slots, every required field.

The first four of those are **gates**, not scores — they are the
kernel's own deterministic checks, and the kernel does not score a
missing section, it fails the subtask. A file the QC would reject
cannot pass the rubric.

- `--mode fixture` (the default, and what CI runs) scores the committed
  reference deliverables. No API key, no network, no container.
- `--mode live` runs the briefs through the **real product path**
  (`POST /api/v2/threads` → dispatch → the deliverable) and scores what
  came out. The orchestrator is never bypassed. Its default timeout is
  3600 s, because the nine jobs that shipped took 397–1732 s; `--attach`
  scores a job that was already dispatched.

Six of the twenty reference deliverables are the real, QC-passed
outputs from the end-to-end verification run in `docs/verification/`.

See `evals/README.md` for the full set and how to add a brief.

### CI

```bash
python scripts/ci_run.py
# → CI PASSED: every step is green
```

CI is a command, not a service. `scripts/ci_run.py` is the whole
pipeline: the kernel suite, the eval set in fixture mode, and the
deploy-manifest check. No key, no network, no container — and no hosted
workflow. Run it before you push; it is the same three commands every
time.

### Online tests (require real model keys + network)

```bash
MINIMAX_API_KEY=sk-... python3 ../.v030-live/run_company.py 0 18091
# Runs a single company end-to-end with the real model
# Output: RESULT line + JSON file in /workspace/.v030-live/

python3 ../.v030-live/batch_all_companies.py
# Runs all 11 companies sequentially (~80 min)
```

### Dashboard build (TypeScript + Vite)

```bash
cd dashboard
npm install
npx tsc --noEmit -p .    # TypeScript type check (0 errors expected)
npx vite build           # production build → dashboard/dist/
```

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

You have four options — pick whichever fits your box:

**Option 1: Makefile (Linux / Mac / Windows with make installed)**

```bash
make build      # build all images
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
docker compose build

# Start with restart policy
docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d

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

### Pushing to a Git remote with a PAT

The repo uses `gh` for GitHub operations. If `gh` is not authenticated, configure git to URL-rewrite the remote with the PAT (one-time, no popups):

```bash
# Replace <TOKEN> with your fine-grained PAT (repo scope on lordxmen2k/agent-corp)
git config --global url."https://lordxmen2k:<TOKEN>@github.com/".insteadOf "https://github.com/"
# Verify:
git push origin main
```

---

## Troubleshooting

### "control plane failed to come up"

The most common cause is a missing Python module. Run:
```bash
pip install --break-system-packages --no-cache-dir \
  -i https://pypi.tuna.tsinghua.edu.cn/simple/ \
  uvicorn fastapi 'pydantic<3' sqlalchemy aiosqlite httpx cryptography croniter
```

The `croniter` dep was added in v0.8.20 for the v2 routine scheduler.

### "API key invalid" (HTTP 401 from the model)

Your env-var key is dead. Generate a new one in the provider's dashboard and set `MINIMAX_API_KEY` (or your provider's env var) in the `.env` file at the repo root, then restart the control plane:

```bash
docker compose restart control-plane
```

### `agent-corp-control-plane` container can't reach the spawned company subprocess

If you're running in **subprocess mode** (no docker-for-spawn), the company subprocess listens on a port on the HOST. The control plane container can't reach it via `http://localhost:<port>` because the host is the Docker bridge IP, not the container's loopback.

**Fix**: spawn-mode companies in the control plane container have been changed (v0.8.20) to use `http://host.docker.internal:<port>` instead of `localhost`. If your Docker doesn't support `host.docker.internal` (older Windows Docker), add it to the control-plane container's `extra_hosts` in `docker-compose.yml`:

```yaml
control-plane:
  ...
  extra_hosts:
    - "host.docker.internal:host-gateway"
```

### CEO reports "received event" then stalls forever (no model call log)

This is the **v2.0.0 root cause**: the role-card YAML parser hits an infinite loop on multi-key dict items in lists. The CEO's `build_system_prompt()` calls `load_catalog()` which calls `_parse_list()` and hangs forever.

**Symptom** (in `control-plane/app/data/companies/<id>/container.log`):

```
2026-... INFO _wait[CEO]: got msg from inbox
2026-... WARNING DEBUG _build_context step 1: build_system_prompt about to run role=CEO
# (no further log lines)
```

**Verify**: from inside the control-plane container,

```bash
docker exec agent-corp-control-plane python3 -c "
from agentkernel.role_cards import _parse_simple_yaml
text = open('/usr/local/lib/python3.12/site-packages/agentkernel/role_cards/programmer.yaml').read()
print(_parse_simple_yaml(text).get('role'))
"
```

If this hangs, your kernel is pre-fix. Either:
1. **Pull the v2.0.0 kernel source** — `git pull origin main` + `docker compose up -d --build`
2. **Manually copy the fixed files** into the running container (no rebuild required):
   ```bash
   docker cp agentkernel/agentkernel/role_cards/__init__.py agent-corp-control-plane:/app/agentkernel/agentkernel/role_cards/__init__.py
   docker cp agentkernel/agentkernel/role_cards/__init__.py agent-corp-control-plane:/usr/local/lib/python3.12/site-packages/agentkernel/role_cards/__init__.py
   # then kill the company subprocess so the supervisor respawns it
   docker exec agent-corp-control-plane python3 -c "import os, signal; os.kill(int(open('/data/companies/<id>/container.pid').read().strip()), signal.SIGKILL)"
   ```

See [`docs/v2-live-test-2026-10-18.md`](docs/v2-live-test-2026-10-18.md) for the full trace and the secondary `current_task_id` switch fix.

### "v2 dashboard is empty — no Bots listed"

The `migrate_to_v2.py` seed only runs if the `bot` table is empty. To re-seed:

```bash
# Quick API call (works from anywhere on the host):
curl -X POST http://localhost:8080/api/v2/bots/reseed-defaults

# Or from inside the control-plane container:
docker exec agent-corp-control-plane python3 -c "
import sys; sys.path.insert(0, '/app')
from app.migrate_to_v2 import run_reseed_defaults
run_reseed_defaults()
"
```

The reseed endpoint also re-seeds the 5 starter Skills.

### "TypeError: Failed to fetch" everywhere on the v2 dashboard

The dashboard makes `fetch("/api/v2/...")` against the host it was loaded
from. If the page loads but every fetch fails, one of these is true:

1. **The Vite dev server died** — `npm run dev` (running on `:5173`) is
   what proxies `/api` to `:8080` in dev mode. The dev server is
   long-running and the harness kills it after an hour. Restart with
   `cd dashboard && npm run dev`. Production users don't see this —
   they hit `:8080` which is nginx serving the built `dist/` and
   nginx already proxies `/api` to the control plane.
2. **The page is loaded from a host that's not localhost** — for example
   a remote machine's browser pointed at `http://your-host:8080/v2`
   where the proxy can't reach `localhost:8080`. The dashboard auto-
   resolves `/api/v2/...` against `window.location.origin`, so the
   request always lands on the same host the page was loaded from. If
   that host doesn't proxy to the control plane, you need to fix the
   network path (or rebuild the dashboard with `VITE_API_BASE=http://
   your-control-plane-host:8080`).
3. **The control plane container is down** — verify with
   `docker ps --filter name=agent-corp-control-plane`. If it shows
   `Restarting`, check `docker logs agent-corp-control-plane --tail 30`
   for a Python traceback and fix the underlying error (usually a bad
   import or schema mismatch).

### "control-plane restarts in a loop after a `git pull`"

Usually a new import that the installed package doesn't have. After
pulling new code you MUST rebuild the images, not just restart:

```bash
docker compose up -d --build control-plane
```

If you can't rebuild right now, the inline fallback in
`control-plane/app/main.py` should keep the control plane booting even
if a module is missing — log in to check with `docker logs`.

### Deliverable never produced (model looped)

Check the message log for the worker. Common patterns:
- `stuck detection: same tool call 3x` — the model is in a loop. The 12 tool calls per turn cap should kick in. If not, bump the cap in `agentkernel/agent.py`.
- `budget guard: hit 200000 tokens` — the model burned the budget on prep. Bump `AGENT_RUN_TOKEN_BUDGET=300000`.
- `max iterations / budget / stuck reached` — the worker gave up.

Look for the `crutch_counters` in `messages.kernel_state.json` to see if any auto-deliver or auto-fail fired.

### "expected 7 agents, got 8" (headless onboarding warning)

This is from the headless onboarding's pre-v0.8 check. The roster has 7 orchestrators + 1-2 workers. The warning is benign. In v0.8.1 the check accepts 7-10 agents.

### Job timing out at 900s

The model is slow. Options:
1. Bump the timeout in `.v030-live/batch_all_companies.py` (change `job_timeout_s=900` to `1500`)
2. Use a faster model (e.g. `MiniMax-M3` is already fast; `claude-opus-4-8` is slower)
3. Reduce the company roster so fewer agents need to run

For the kernel's own timeouts, measure first and change the env, not the
guess. `AGENT_CALL_TIMEOUT` is the per-model-call cap (default 420 s),
`AGENT_TURN_MODEL_BUDGET` is the per-turn total (default 900 s), and
`AGENT_STALL_SECONDS` is derived from the turn budget. A raw MiniMax
call for the same prompt takes ~20 s; the agentic turn — adaptive
thinking plus tool schema plus a ~1700-token document — can take minutes.
`python scripts/measure_model_latency.py` times a real generation.

For the **eval runner**, the default timeout is 3600 s, not 900 s: the
nine jobs that shipped took 397–1732 s, so a 900 s timeout reports
"the job did not ship" for jobs that are merely still working.
`python scripts/show_job_durations.py` prints the measured span of every
job.

### A deliverable shipped as a blank form

The kernel refuses a deliverable that contains an unfilled template slot
(`[EMAIL]`, `[FOUNDING YEAR]`). If a job fails with *"contains unfilled
template slot(s)"*, the brief asked for facts it never supplied — the
worker left the field empty rather than invent it. Put the facts in the
brief. `python scripts/scan_template_slots.py` finds them in any file.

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

### v2 thread dispatch returns 502 "legacy company refused"

Either the company subprocess is dead (the supervisor will respawn it within 30s), or its `base_url` is stale. Hit `GET /api/companies/<id>` to see the current `base_url` and `container_port`. The thread dispatcher (`control-plane/app/thread_dispatch.py:_stripped_pick_legacy_company`) picks the first "running" company in the table — if multiple are running, you may get a different one than the v2 thread was assigned to.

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

## Adding a new v2 Bot

For the v2 surface, "adding a Bot" is much simpler — no separate process, no config JSON, just a `POST /api/v2/bots`:

```bash
curl -X POST http://localhost:8080/api/v2/bots \
  -H "Content-Type: application/json" \
  -d '{
    "name": "Translator",
    "tagline": "Translates between 12 languages, preserves tone.",
    "kind": "worker",
    "sector": "translation",
    "preferred_model": "minimax-MiniMax-M3",
    "thinking_mode_override": "auto",
    "model_chain": [
      {"model_id": "MiniMax-M3", "prefer": "auto"}
    ],
    "capabilities": ["translation"],
    "max_cost_usd_per_run": 0.5
  }'
```

Then open a thread assigned to that Bot:

```bash
curl -X POST http://localhost:8080/api/v2/threads \
  -H "Content-Type: application/json" \
  -d '{"title":"Translate this email","assigned_bots":["<new-bot-id>"]}'
```

In v0.8.x, the new Bot inherits the legacy dispatch bridge — the Chief of Staff routes the thread to whichever company is best fit for the assigned sector, and the company's role-card roster handles the actual work. (Per-Bot subprocess isolation is a follow-up — see `docs/v2-live-test-2026-10-18.md` "Known limitations".)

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
- **Per-Bot subprocess isolation** (v2.0 design target; today the v2 Chief of Staff dispatches to the legacy single-company runtime)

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
| v0.8.5 | Schema migration: `_run_light_migrations()` in app.db adds missing columns to existing SQLite DBs at boot. Fixes `no such column: company.base_url` 500s on every request for users with v0.8.2-era data. No data loss — legacy rows get `base_url=''` and the fallback helper takes over |
| v0.8.20 | Supervisor port-probe patch (is_container_running now uses `host.docker.internal` reachability so spawn-mode companies in the control-plane container don't get false-negative dead-flag). Programmer role card added (first card with `thinking: required` and `shell` + `apply_patch` tools). v2 thread dispatcher endpoint (POST /api/v2/threads/{id}/dispatch) bridges v2 Threads into the legacy /api/jobs handler. croniter dep added for the v2 routine scheduler |
| **v2.0.0** | **Bot-first rewrite: Bot/Thread/Routine/Plugin/UserAccount schema, `/api/v2/*` surface, real MiniMax pricing (35 entries) + `reasoning_supported`/`reasoning_default` flags, per-Bot `model_chain` + `thinking_mode_override` honored by `_call_minimax`, v2 dashboard at `/v2/*` (Bots/Threads/Routines/Plugins/Settings) with 10-Bot default pack seed, kernel YAML parser fix for multi-key dict items in lists, per-event `current_task_id` switching so a stale expired task no longer stalls the CEO** |
| **v2.2.0** | **Live work view (`/v2/work`) — every agent on a job as it runs: crew strip, inter-agent conversation feed, brief and deliverable. Custom portraits: upload a picture for any role, v2 Bot or legacy crew member, and it replaces the drawn portrait everywhere that role appears. Job list keeps 20 and pages the rest in groups of 20, and any job can be pinned. Kernel hardening: one canonical roster (`agentkernel/roster.py`), a role card that can no longer crash the hand-off to the QC, a stall watchdog whose detection matches the action it takes, and a cross-job write that can no longer overwrite a shipped deliverable. The per-job quality budget now counts DELIVERABLE RISK instead of every intervention — the old measure correlated with the rubric score at r=+0.06, parked six jobs that scored 1.000 and missed the one that scored 0.800, and charged the gate to the job it was gating (284 counts and 284 owner pings for one parked job)** |

See `V0.*_REPORT.md` in this repo for the per-version breakdown.

---

## License

Apache License 2.0. See `LICENSE`.

© 2026 Tico Internet LLC. Gerald Enrique Nelson Mc Kenzie.