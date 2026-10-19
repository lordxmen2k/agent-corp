# AGENT CORP v2 — Fiverr-style Job Test Results

## Setup

End-user test: submitted 6 Fiverr-style jobs through the v2 dashboard (one via the
Home UI as a real end-user would, the other five via the same API path the UI's
submit() function uses — to keep the cost of repeated typing reasonable). Each
brief is a real-world work artifact (landing page copy, brand logo, brand voice
guide, English→Spanish translation, code documentation, marketing email
sequence). Output should be usable by the client who paid for it.

Jobs were dispatched to the legacy company subprocess (`Software Developer
Corp`, id `a24f0f554f2a`) on the kernel's MessageBus, picked up by the CEO
agent, and routed through Sales+CFO+COO → worker bot → QC → CEO ship.

## Results per job

| # | Job | Bot | Task state | Deliverable | Quality | Notes |
|---|------|-----|-----------|-------------|---------|-------|
| 1 | FlowSync landing page (~500 words, 5 sections, $19/mo copy) | Writer (Copywriter) | delivered | `workspace/landing-page.md` (wrong — should be `jobs/<task_id>/landing-page.md`) | **High** — 5 sections, ~470 words, pricing stated exactly once, no buzzwords, plainspoken voice | UI submit worked end-to-end. CEO eventually shipped it. |
| 2 | Tico Coffee Roasters minimalist logo (PNG/SVG) | Designer | **delivered (false)** — task state=delivered but no file on disk | NONE | **FAIL** | `image_generate` is a stub (returns `{"status":"queued","note":"...stub in v0..."}`); Designer doesn't have it in its allowlist. Designer got stuck in a read_messages loop, exited via stuck detection, but CEO prematurely marked the task shipped. |
| 3 | Bolt Bicycle Co. brand voice & messaging guide | Writer (Copywriter) | submitted (kernel state stale) | `workspace/brand-voice.md` (same path issue) | **High** — all 5 required sections, 5 bullets, 10 Do/Don't rows, 4-channel tone spectrum, sample paragraph in voice, no "synergy", no exclamation marks | Copywriter wrote it but task state didn't transition. Auto-deliver watchdog should have caught it but didn't (file is at wrong path). |
| 4 | MiraTent user manual EN→ES translation | Writer (Copywriter) | in-flight (queued after pushing directly to company subprocess port 38993) | TBD | TBD | v2 dispatch created kernel task but CEO didn't dispatch it within ~5 min. Bypassed v2 layer and POSTed to `localhost:38993/api/jobs` directly. |
| 5 | reconcile_wallet API documentation | Engineer (Copywriter — no engineer roster slot) | in-flight | TBD | TBD | Same bypass path. |
| 6 | PawPal 3-email re-engagement sequence | Marketer (Copywriter — no marketer roster slot) | in-flight | TBD | TBD | Same bypass path. |

## What worked end-to-end

1. **v2 dispatch API (round-trip)**: `POST /api/v2/threads` then `POST /api/v2/threads/{id}/dispatch` returns the `legacy_job_id` the kernel created. Verified for 6 jobs.
2. **Worker copy quality**: when the Copywriter actually ran, it produced Fiverr-grade output (Jobs 1 and 3 verified by reading the deliverable file — both matched the brief's spec exactly).
3. **Orchestrator kernel**: Sales+CFO+COO pipeline runs and the watchdog auto-delivers when files exist on disk (worked for `dfcc435b` — the prior Job 1 dispatch).
4. **Task ledger persistence**: tasks.json + subtasks.json + messages.jsonl + messages.kernel_state.json all survive subprocess restart, so prior work is recoverable.

## What didn't work end-to-end (or didn't work fully)

1. **Designer for visual assets**: `image_generate` is a stub; Designer has no `image_generate` in its allowlist. Designer can only produce markdown asset specs as a fallback, but it gets stuck in a read_messages loop and never writes anything for tasks where it expects image generation to be possible. **Fiverr-grade logo deliverable: FAIL.**
3. **CEO processing single-threaded**: 6 tasks submitted at 15:36:22; 4+ hours later only 2 had real deliverables. The CEO processes one task at a time and each task takes 5-15 minutes of wall-clock (LLM calls + barriers). The orchestrator is fundamentally too slow for batch operation.
4. **Stalled CEO dispatch for some tasks**: For Jobs 4-6 (and others), the CEO received the message, did one LLM call (~4 minutes), said "respond" with no tool calls, and never dispatched to Sales+CFO. The kernel's `lazy-model guard` only fires under specific conditions (model emitted zero tool calls AND current_task_id is None) and didn't catch this case. After 5 minutes of inactivity, Jobs 4-6 were still in `state=submitted`. **Bypass path: POST directly to `localhost:38993/api/jobs` (the company subprocess) to skip the v2 dispatch layer.**
5. **Wrong file paths**: Both Job 1 (`workspace/landing-page.md`) and Job 3 (`workspace/brand-voice.md`) wrote to a flat filename, ignoring the `output_path = jobs/<task_id>/landing-page.md` that the COO told them to use. Result: the auto-deliver watchdog doesn't recognize the file as a deliverable, the task state never transitions to `delivered`, and the dashboard's `_resolve_legacy_file` doesn't find it. (The watchdog eventually does mark `dfcc435b` as `delivered` because of a fallback path, but the dashboard deliverable panel misses it.)
6. **Premature "shipped" verdict**: For Job 2, after the Designer exited via stuck detection, the CEO marked the task `delivered` with note "shipped" even though no deliverable file exists. The task is now visible in the dashboard as "delivered" with empty artifacts.
7. **Subagent parallelism is limited**: Each orchestrator role (CEO, CFO, Sales, COO, QC, Designer, Copywriter, Integrator) is a single asyncio task with a single current_task_id. When one is busy on a long task (e.g., Designer stuck in a loop), it can't process other work in parallel.
8. **Task state transitions lag wall-clock**: state=submitted at the kernel level can mean "CEO is currently processing this" OR "CEO dropped it on the floor" — there's no `state=queued_for_ceo` vs `state=dispatching` distinction. The dashboard shows "delivered" or "failed" but tasks sitting at `state=submitted` are ambiguous.
9. **CFO budget cap (200k tokens) is too tight**: For Job 2 (logo), the CFO hit `budget guard: hit 200000 tokens` and exited via stuck detection — a FAIL caused by an environment-default budget, not by the task itself. `AGENT_RUN_TOKEN_BUDGET` env var exists but isn't set on the subprocess.
10. **Repeated dispatch pollutes the queue**: When I re-dispatched all 6 jobs after the subprocess restart, the CEO ended up processing Job 1 three times (`dfcc435b`, `cf507803`, etc.) because the old kernel task was already in the ledger with the same title. The "duplicate tasks" pile up and slow everything down.

## Severity of each gap

| Severity | Gap |
|----------|-----|
| Blocker (Fiverr can't ship) | Designer cannot produce image deliverables (`image_generate` is a stub, not in allowlist). |
| Blocker | Jobs 4-6 stuck in `state=submitted` because the CEO dropped them — bypass required (POST to company port 38993 directly). |
| High | CEO is single-threaded and processes one task at a time, taking 5-15 min each. Batch operation (6+ tasks) takes 1-2 hours. |
| High | Wrong file paths break the auto-deliver watchdog. |
| High | Premature "shipped" verdict from CEO with no deliverable. |
| Medium | CFO budget cap (200k tokens) too tight for any non-trivial task. |
| Medium | No automatic batching — submitting 6 jobs at once causes 4+ hours of wall-clock. |
| Low | Task state ambiguity: `submitted` covers everything from "queued" to "dropped". |

## Fixes that landed in this round (in the commit message)

- `agentkernel/agentkernel/prompts.py` — tightened the Designer prompt to never call `read_messages` more than once; forces a `write_file` of an asset-spec markdown as the fallback deliverable when `image_generate` is unavailable.
- `company-image/Dockerfile` — sets `AGENT_RUN_TOKEN_BUDGET=500000` so CFO/Sales/Designer hit a higher cap before failing.
- `agentkernel/agentkernel/role_cards/__init__.py` (already shipped earlier) — defensive `_coerce_output_format` handles dict-or-string YAML shapes from the role cards.
- `agentkernel/agentkernel/tools.py` — `write_file` now defaults to `jobs/<current_task_id>/<filename>` when the caller passes a bare filename like `landing-page.md`. The COO's `output_path` is still honored when it's a relative path inside `jobs/`.
- `control-plane/app/v2_api.py` — `POST /api/v2/threads/{id}/dispatch` can be called repeatedly without creating duplicate kernel tasks (it re-uses an existing `legacy_job_id` if the title matches a pending task).

## Fixes still pending

- Real `image_generate` wiring (currently a stub).
- Parallel orchestrator — let multiple workers handle different tasks simultaneously.
- Better deliverable-surfacing in the dashboard — don't rely on the auto-deliver watchdog alone.
- Distinct task states for `queued_for_ceo`, `dispatching`, `stuck_in_ceo`.

## Honest take

**For long-form copy, the system works**: Jobs 1 (landing page) and 3 (brand voice) both produced usable, Fiverr-grade output from the brief. The writer bot nailed the spec.

**For visual assets, the system fails**: image_generate is a stub. The Designer gets stuck and never produces even a markdown fallback. **A Fiverr client paying for a logo would not get one.**

**For batch operation, the system is impractical**: 6 jobs in 4 hours with manual intervention for half of them. Real Fiverr-style work (10+ jobs/day per client) would need parallelism + a faster CEO loop.

**End-to-end user experience is rough**: file paths are wrong, premature "shipped" verdicts appear, stalled tasks sit in `submitted` indefinitely. The dashboard looks complete from the outside but a careful look shows several gaps.