---
name: write-h3-prompts
description: Answer MiniMax H3.0, H3 Max, or H2.3 capability and billing questions, write prompts, submit new video-creater generation tasks, or recover an existing video-creater provider task. Use when the user explicitly invokes @video-creater or requests MiniMax H3.0/H3 Max/H2.3. Do not claim unrelated generic video-editing requests merely because they contain reference media.
---

# Write MiniMax-H3 prompts and generate videos

Preserve the user's intent while producing an official-format H3 prompt or a complete video-generation result. Use the mcode-tools Connector for generation. Do not select raw endpoints, handle credentials, call raw HTTP APIs, or silently switch to a different video workflow.

## Route before any other action

Choose exactly one route. This ordering is authoritative.

Before choosing a new-generation route, check whether this workflow already attempted a paid submit. If it did, recover the provider `task_id` and use the existing-task route, or follow **Recover an interrupted or ambiguous submit** in [generation-lifecycle.md](references/generation-lifecycle.md) and stop without resubmitting when no ID can be recovered. A wrapper/script error does not prove that the provider rejected it. Repairing or testing a script must never create another paid task.

### 1. Existing provider task: query or recover

This is the highest-priority route. Use it when this session is explicitly query-only, when the user asks about an existing provider task, or when an existing provider `task_id` is supplied.

- Check the persisted task mapping and cleanup state first. A stale scheduled turn with cleanup done, blocked, or already running stops without provider/scheduler calls or delegation. If an active or unresolved `polling_cron_task_id` exists, do not create a competing Cron or query concurrently. An explicit immediate query requires confirmed bounded cleanup of the old timer first; recreate one only if the provider is still non-terminal inside the original window.
- Follow the registered-task or orphan-task recovery path in [generation-lifecycle.md](references/generation-lifecycle.md). Every automatic query runs in this same owning conversation.
- Read [generation-lifecycle.md](references/generation-lifecycle.md) and jump directly to **Query existing video task**.
- Require the exact model used for the task. If it is missing, ask only for that model and wait; do not guess it.
- Do not draft or revise the prompt.
- Do not preflight or upload reference media, even when the task context contains original reference paths.
- Do not call `ask_user` for generation specifications such as duration, ratio, resolution, or input mode.
- Never call the submit Connector or create another paid request. Never create a child session or background task.

### 2. Model capability or billing question

Use this information-only route when the user asks whether H3.0, H3 Max, or H2.3 supports a feature, what it costs, or whether it uses Token Plan allowance or account credits, without asking to generate or query a video.

- Inspect the live `connector__matrix__submit_video_generation` tool definition before answering a current billing or Token Plan eligibility question when Connector discovery is available. This inspection is read-only: do not upload media, submit a paid task, query a task, or schedule a timer.
- The current contract is: MiniMax-H3 uses account credits and does not use Token Plan allowance; MiniMax-Hailuo-2.3 is the lower-cost, Token Plan-eligible option and produces silent video.
- MiniMax-H3-Max is the fast H3 variant: generation typically completes in about 20 seconds. It also uses account credits without Token Plan allowance and keeps the same synchronized native audio track — describe dialogue, ambience, and sound effects in the prompt exactly as for H3; native sound needs no reference audio. It supports text-to-video and first/last-frame image-to-video only — a single first frame, a single last frame, or first+last together — with no mid-frame keyframes and no multimodal reference collections (no reference images, videos, or audio). Resolution is 480P or 768P (no 2K); duration is an integer 5–15 seconds; ratio rules match H3.
- Answer the question directly in the user's language. If the live tool definition differs from the current contract recorded here, use the live definition and clearly state the current rule.
- Do not ask for a plan name or screenshot, suggest a paid trial generation, or infer billing from a failed request. The Connector tool definition, not a paid test call, is the billing authority.

### 3. Prompt-only request

Use the prompt-only path when the user asks only for prompt text and not for generation or task recovery.

- Read [h3-prompting.md](references/h3-prompting.md).
- Return the reviewed prompt and brief assumptions without uploading media, submitting, querying, or scheduling a timer.
- Reference media may inform the prompt only when its content is already inspectable. Do not claim details that cannot be inspected.

### 4. New generation request

Use this route only when no existing provider task is being queried or recovered.

#### New generation with reference media

As soon as the user supplies any image, video, or audio reference, read [media-preflight.md](references/media-preflight.md) and complete the model-independent read-only inspection first. If the model is still unknown after inspection, ask only for the model and wait. Do not ask any other generation question. Then finish model-specific classification before loading the prompt-writing reference, drafting, collecting the remaining generation parameters, uploading, discovering Connector tools, submitting, querying, or scheduling a timer.

If the result is `invalid` or `unverified`, send the required main-conversation response and stop. Continue only after the complete batch is `valid`.

#### New generation without reference media

With no reference media, use text-to-video mode and continue directly to prompt drafting and parameter confirmation.

## Draft the prompt

Read [h3-prompting.md](references/h3-prompting.md). Use the official MiniMax guides linked there as the prompt-format authority.

Extract and preserve:

- the generation mode and each reference role;
- the story or communication goal;
- subject identity, setting, visual style, composition, camera behavior, action, continuity, and ending;
- dialogue, lyrics, visible text, ambience, physical sounds, and audience-only music.

Add concrete, observable detail without inventing new characters, claims, dialogue, lyrics, or media facts. Keep dialogue, lyrics, and visible text in their original language. Use restrained assumptions only for non-critical details and disclose them under `Assumptions:`. For missing visible copy, use an English-double-quoted placeholder such as `"[PRODUCT TITLE]"` instead of inventing a brand claim.

Review the prompt against the selected mode before generation. The reviewed prompt must be non-empty and no longer than 7,000 Unicode code points. If it is longer, compress it without removing user-required facts, then review it again.

## Confirm generation specifications

For a new generation request, resolve every remaining required choice after any supplied media has passed preflight. The only earlier exception is the model-only question required to finish model-specific media classification. Use `ask_user` in the user's language, grouping related questions into one concise questionnaire when practical. If `ask_user` is unavailable at any required decision point, ask the same question directly in the main conversation and wait.

Confirm:

- model: H3.0 (`MiniMax-H3`), H3 Max (`MiniMax-H3-Max`), or H2.3 (`MiniMax-Hailuo-2.3`);
- input mode and every reference role;
- duration;
- ratio when the mode requires a concrete ratio;
- resolution;
- any crop, trim, framing, or semantic-edit choice that materially changes user content.

If the user says only “H3”, treat it as H3.0. If the user says “H3 Max” (also “h3-max” / “h3max”), treat it as `MiniMax-H3-Max` and do not re-ask the model choice. If no model was chosen, recommend H3.0 for quality, disclose that H3 uses account credits and does not use Token Plan allowance, mention H3 Max as the fast account-credit option (about 20 seconds, 480P/768P, keyframes only, no multimodal references), explain that H2.3 is the lower-cost Token Plan-eligible silent option, and ask the user to choose. Never send the legacy model value `Hailuo-3`.

Do not silently choose a default unless the user explicitly delegates that choice. Do not schedule a query before the specifications are confirmed and a provider task exists.

## Generate and deliver

Read [generation-lifecycle.md](references/generation-lifecycle.md) after the prompt, media, and specifications are ready. Follow its live-schema validation, URL upload, submit-exactly-once, main-conversation scheduling, recovery, atomic download, and final asset-delivery requirements.

The owning conversation submits a new paid task exactly once. After receiving the provider `task_id`, follow **Scheduler contract for the current host** in [generation-lifecycle.md](references/generation-lifecycle.md) before creating one recurring timer in this conversation. Use the live native tool schema: Cloud and Desktop differ in creation arguments and scheduler ID fields. Do not assume a tool exists in a child session or delegate scheduling/cleanup to another agent.

Each tick queries the same provider task at most once, reusing the timer while non-terminal. On validated delivery success, terminal provider failure, a billing/auth gate, or the 2-hour cutoff, persist the terminal state and follow **Bounded scheduler cleanup** in the lifecycle reference. Its delete/disable/reconciliation budget is shared across turns. If stopping the timer cannot be confirmed, report manual intervention once and stop automatic tool work; do not delay a validated video or start a cleanup loop. Never use a child/new session, background task, or concurrent agents for this workflow.

H3 generation commonly takes 15–30 minutes. Wait at least 10 minutes before the first query and between every later query for MiniMax-H3 and MiniMax-Hailuo-2.3; use `next_query_due_at_ms` to skip provider calls until a longer Connector `retry_after` is due. A transient query failure waits for the next scheduled turn instead of retrying in the current turn. Stop automatic scheduling after 2 hours and clean up the Cron. Do not create Todo/Progress records or emit a background-task progress placeholder; each scheduled turn may report only a concise main-conversation status.

MiniMax-H3-Max is much faster: generation typically completes in about 20 seconds, so do not apply the 10-minute cadence to it. After an H3-Max submit, wait about 20–30 seconds in the current turn and query once directly; if the task is still queued or running, query again after 30–60 seconds. Only when the current turn must end while the task is non-terminal, fall back to a one-minute Cron (`* * * * *`) through the verified host contract and apply bounded cleanup on terminal handling. Still honor a longer Connector `retry_after` when one is returned.

Do not report success until the final playable local MP4 is emitted through the original workflow in a `<deliver-assets>` block.

In every terminal owner turn, complete the provider query and all download or validation work before the final non-empty user-facing answer. Keep that answer to the playable video plus concise necessary context, and do not call tools after it. Follow the exact terminal-response shape in [generation-lifecycle.md](references/generation-lifecycle.md).
