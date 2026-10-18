# Agent-Corp v2.0 — Bot-First Rewrite — Design Spec

**Author:** Gerald Enrique Nelson Mc Kenzie <lordxmen2k@gmail.com>
**Date:** 2026-10-18
**Status:** Approved (user gave go-ahead for full implementation, committing per phase and pushing to origin)

---

## Why

The current v0.8.19 system models work as **Companies** that own a fixed roster of internal agents. That mental model forces:

- Heavy setup (one whole company to spin up per topic area)
- All-in-one failure (one stuck agent taints the whole company)
- No multi-topic concurrent work without spinning up multiple companies
- No scheduled automation ("check inbox every morning")
- No plugin/MCP extension story

The user is replacing this with a **Grok-Bot-style model**: independent Bots the user activates, configures per-Bot (model, API key, thinking mode), composes into Threads (group chats) where Bots coordinate, augments with Routines (scheduled automations), and extends with Plugins + MCPs.

Core principle (user's words): **"independence and reliability"** — one Bot per runtime, fault-isolated, independently observable and respawnable.

---

## Entity Model

### User (new)
- `user.id` (string, default is `"local"`)
- `user.name` (string)
- `user.created_at`

### Bot (renamed from Company)
- `bot.id` (string, UUID12 hex)
- `bot.owner_user_id` (FK→User)
- `bot.name` (string, "Chief of Staff", "Engineer", etc.)
- `bot.tagline` (string)
- `bot.kind` (enum: `chief_of_staff | worker`)
- `bot.system_prompt` (text, free-form; advanced users edit)
- `bot.model_chain` (jsonb, list of `{model_id, prefer: "thinking"|"no_thinking"|"auto", max_thinking_tokens?}`)
- `bot.api_key_enc` (text, encrypted)
- `bot.capabilities` (jsonb, list of plugin/MCP ids)
- `bot.guardrails` (list of strings)
- `bot.persona` (text)
- `bot.enabled` (boolean)
- `bot.activated_at` (timestamp)
- `bot.max_cost_usd_per_run` (float, nullable)
- `bot.thinking_mode_override` (enum: `auto | always | off`)
- `bot.port` (int, internal — process listens here)
- `bot.base_url` (text)
- `bot.process_id` (int, OS-level pid if subprocess)
- `bot.status` (enum: `running | starting | dead`)
- `bot.last_heartbeat_at` (timestamp; supervisor uses this to detect dead Bots)
- `bot.created_at`, `bot.updated_at`

### Thread (renamed from Task/Job)
- `thread.id` (string, UUID12)
- `thread.owner_user_id` (FK)
- `thread.parent_thread_id` (nullable, FK → sub-threads for parallel work)
- `thread.title` (string)
- `thread.kind` (enum: `user_prompt | routine_run | webhook`)
- `thread.routine_id` (nullable FK, if kind=routine_run)
- `thread.assigned_bots[]` (the Bots in the chat)
- `thread.state` (enum: `open | awaiting_user | awaiting_bot | done | abandoned`)
- `thread.workspace_path` (string under `/data/users/{user}/threads/{id}/`)
- `thread.thinking_mode_override` (enum: `inherit_from_bot | always | off`)
- `thread.created_at`, `thread.updated_at`

### Message (renamed from current `messages` rows)
- `message.id`
- `message.thread_id` (FK)
- `message.parent_message_id` (nullable — threaded reply)
- `message.from_bot_id` (FK→Bot; user messages use a sentinel `OWNER`)
- `message.to_bot_id` (nullable — for direct messages; null = group chat)
- `message.kind` (enum: `request | response | status | tool_call | task_event | ping_user`)
- `message.body` (jsonb)
- `message.created_at`

Stored append-only in `messages.jsonl` per user (today's per-company file).

### Routine (new)
- `routine.id`
- `routine.owner_user_id`
- `routine.name`
- `routine.schedule_kind` (enum: `cron | interval`)
- `routine.schedule_expr` (cron expr or seconds for interval)
- `routine.instruction` (text)
- `routine.assigned_bots[]`
- `routine.last_run_at`, `routine.last_run_thread_id`
- `routine.last_n_runs` (jsonb ring buffer, last 20 runs)
- `routine.enabled` (boolean)
- `routine.created_at`, `routine.updated_at`

### Plugin (new)
- `plugin.id`
- `plugin.kind` (enum: `internal | mcp`)
- `plugin.name`
- `plugin.version`
- `plugin.manifest` (jsonb; internal=entry point, mcp=endpoint+transport)
- `plugin.required_env[]` (list of env var names the user must set)
- `plugin.enabled_by_bot{}` (jsonb map: bot_id → true/false; user sets per Bot)
- `plugin.installed_at`

### UserAccount prefs (new — single row per user)
- `thinking_tokens_budget_per_hour` (int, nullable)
- `force_thinking_everywhere` (boolean — master toggle)
- `master_api_key` (text, nullable, encrypted — used for default Bot keys)

---

## Kernel Architecture

### Process model
**One runtime per Bot**, persistent, independently respawnable. The kernel's supervisor walks the `bot` table every 30 s; if `bot.process_id` is dead (no heartbeat in 60 s) or absent, it respawns.

### Bot runtime
A subprocess owned by the control-plane container. Each one is the same `agentkernel` runtime as today but:
- Loads its own `bot.json` (renamed from company.json)
- Speaks the kernel message bus through a unix domain socket keyed to its Bot id (replacing today's local TCP)
- Exposes a per-Bot HTTP API on a localhost port (assigned at spawn time)

### Threads vs. cross-Bot messaging
- Within a thread, Bots see each other's messages via the per-thread message bus.
- Cross-thread, Bots do NOT see each other (isolation).
- A Bot can `@summon` another Bot into its thread (sends a `summon` request to the supervisor, which spawns + injects).
- Cross-Bot routine triggers are NOT allowed (a Routine is user-scoped).

---

## Per-Bot Thinking-Mode Decision

The kernel's model client follows this resolution order for each LLM call:
1. Thread's `thinking_mode_override` (if set)
2. Bot's `thinking_mode_override`
3. Call-site `thinking_budget` hint (set by the caller's role-card or prompt)
4. Model's `reasoning_default` from the catalog

If the picked mode is `thinking` but the model is `reasoning_supported: "no_thinking"`, the kernel logs a warning and proceeds without thinking.

Each call records `thinking_tokens_used` separately on the meter. The dashboard shows it per Bot per hour.

---

## Catalog Additions

Each catalog row gets:
- `reasoning_supported: "thinking" | "no_thinking" | "both"`
- `reasoning_default: "thinking" | "no_thinking"`
- `cost_per_thinking_token: float` (separate from input/output)

The seed catalog already lists ~150 models across 4 capabilities. The wave-1 update tags every existing entry with these fields (defaulting reasonably).

---

## Dashboard

Tab list (replaces Jobs / Log / Team / Catalog / Pings):
- **Bots** — list of enabled and disabled Bots; toggle, edit prompt, swap model chain, view per-Bot meter
- **Threads** — list of conversations (open + history), open one to see the live group chat and any artifacts
- **Routines** — list of scheduled automations, edit/run-now, view run history
- **Plugins** — installed plugins + browse-and-install
- **Settings** — user account, model catalog, master toggles, API keys, cost ceilings

Aesthetic target for v2.0 (kept compatible with current stack):
- Modern dark (slate base, near-black backgrounds)
- Glass cards (`backdrop-blur` + low-opacity borders)
- Single accent color (cyan/violet — user picks in Settings)
- Monospaced data readouts (IBM Plex Mono)
- Bot avatars: stylized illustrated portraits, one per role, generated once and shipped as static SVGs
- Active indicator (pulsating border + soft glow) bound to `last_action_within_seconds <= 5`
- WebSocket-first for activity (no more 5-second polling)
- Force-refresh on tab click (one fetch per tab)

---

## Backend Reliability Fixes (carried over from v0.8.19 backlog)

1. CFO/Copywriter tool-loop budget: cap `read_file(meter.json)` to 2 calls per turn; auto-quote after.
2. HARNESS auto-delegation brief-drop: re-attach original spec + verdict + limits when the pre-flight barrier auto-times out.
3. `image_generate` stub: keep the Designer producing Markdown specs for image briefs; the UI labels the deliverable as a "spec brief, not raster" so expectations are clear.
4. COO capability-check false alarm: investigate the rendering; small fix if it's a prompt issue.
5. Per-thread auto-decline on no progress for 10 minutes (CEO is the only orchestrator for now; future work allows the user to be a participant).

---

## Implementation Phases

- **Phase 1**: DB + control-plane rename (Company→Bot; add User, Plugin, Routine tables; thread schema migrations)
- **Phase 2**: Per-Bot fields (model_chain, api_key, thinking_mode_override)
- **Phase 3**: Threads as first-class (rename Task→Thread, support multi-Bot assignment)
- **Phase 4**: Routines (scheduler + thread spawn + run history)
- **Phase 5**: Plugins (internal loader, MCP registry, env vars)
- **Phase 6**: Dashboard overhaul (Bots / Threads / Routines / Plugins / Settings tabs)
- **Phase 7**: Catalog reasoning-mode metadata + meter breakdown
- **Phase 8**: Reliability fixes from v0.8.19 backlog

Each phase ends with a commit, push to origin, and tests passing.
