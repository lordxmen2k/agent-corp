# H3 generation lifecycle

Use this reference for a new paid generation task or for querying/recovering an existing provider task. The mcode-tools Connector is the execution path; do not prefer a similarly named native video tool or call raw HTTP APIs.

Load `mcode-tools-master` before Connector execution. In a managed Cloud sandbox, use injected `sandbox_egress` authentication and do not start interactive login. On Desktop, follow that Skill's authentication guidance. Never bypass TLS verification with `NODE_TLS_REJECT_UNAUTHORIZED=0`, `curl -k`, or an equivalent option.

## Discover and validate the live contract

Confirm that both Connector tools exist:

```text
connector__matrix__submit_video_generation
connector__matrix__query_video_generation
```

Inspect the live Connector schema before every paid submission. For an information-only billing or Token Plan eligibility question, inspect the same definition without submitting a task. For example:

```bash
mcode-tools connector tool connector__matrix__submit_video_generation
```

The matrix below records the current contract and guides questions, but live schema validation is authoritative when the contract changes. Schema inspection is read-only; never submit a paid task merely to discover billing eligibility. Do not add raw-provider fields that are absent from the Connector schema.

| Model | Current modes | Current duration and resolution | Audio | Billing |
| --- | --- | --- | --- | --- |
| H3.0, model: `"MiniMax-H3"` | text-to-video, first-frame, last-frame, first+last-frame, multimodal references | required integer 4–15 seconds; `"768P"` or `"2K"` | native synchronized audio from prompt dialogue, ambience, and effects | uses account credits; does not use Token Plan allowance |
| H2.3, model: `"MiniMax-Hailuo-2.3"` | text-to-video, first-frame, legacy subject | 6 or 10 seconds at 768P; 1080P is valid only for 6 seconds; subject is 6 seconds | output is silent; offer a separate speech-synthesis workflow only when the user asks for voiced output | lower-cost and Token Plan-eligible |

H2.3 does not support last-frame, first+last-frame, or multimodal reference collections. For every H2.3 submit, omit `ratio`, `last_frame_image`, `reference_images`, `reference_videos`, and `reference_audios`. Reject an invalid model, mode, duration, resolution, or ratio combination before submit. Never send the legacy model value `Hailuo-3`.

If the user has not chosen a model, recommend H3.0 for quality, disclose that H3 uses account credits and does not use Token Plan allowance, explain that H2.3 is lower-cost, Token Plan-eligible, and silent, and ask the user to choose. If the user says only “H3”, map it to `MiniMax-H3`.

## Map input modes to Connector fields

- **Text-to-video:** no media fields. H3 requires a concrete supported ratio; do not silently choose 16:9 unless the user delegated that choice.
- **First frame:** use `input_image` with `reference_type: "first_frame"`. H3 and H2.3 support this path.
- **Legacy subject:** use `input_image` with `reference_type: "subject"`. This is H2.3 only, requires a 6-second duration, and must omit `ratio` and every unsupported H3-only field.
- **Last frame:** use `input_image` with `reference_type: "last_frame"`. This is MiniMax-H3 only.
- **First and last frames:** use `input_image` as the first frame with `reference_type: "first_frame"`, and use `last_frame_image` as the ending frame. This is MiniMax-H3 only.
- **Multimodal references:** use `reference_images`, `reference_videos`, and `reference_audios`. This is MiniMax-H3 only.

Keyframe fields must not be combined with `reference_images`, `reference_videos`, or `reference_audios`. For first-frame, last-frame, and first+last-frame modes, the generated video's aspect ratio will follow the reference image; use the live schema's adaptive/keyframe behavior instead of forcing a concrete ratio.

Before submission, remind the user in their language. For Chinese, use:

> 当前使用首帧/尾帧参考图模式，生成视频的画面比例将按照参考图片的比例确定。

## Upload valid local media

Only media marked `valid` by [media-preflight.md](media-preflight.md) may be uploaded. Connector arguments accept HTTPS URL objects, never local paths, raw bytes, base64, or data URIs.

- Upload a local image or audio file with `mcode-tools upload-temp-url <path> --mime-type <mime-type>` and use its returned HTTPS `temp_url`.
- Upload each local reference video with its detected container MIME type:

  ```bash
  mcode-tools upload-temp-url <video-path> --video-reference --mime-type <detected-mime-type>
  ```

  MP4 uses `video/mp4`; MOV uses `video/quicktime`. Do not relabel one container as the other. Use the returned `reference_video` object unchanged. Its integer `duration_seconds` is derived with `Math.ceil` only after validating the original duration. Keep the returned object order and reject the batch if the integer total exceeds 15.
- A public media URL still needs trustworthy preflight metadata. Do not infer dimensions, codecs, or duration from its name or the requested output duration.

After all URL objects and options are assembled, serialize the exact submit arguments and enforce the 64 MB UTF-8 request-body limit. Never use inline media to work around URL upload requirements.

## Submit exactly once

The owning conversation submits a new task only after prompt review, media preflight, live-schema validation, parameter confirmation, upload, and request-size validation all pass. Scheduler availability is not part of this pre-submit gate.

Prepare writable local record/output paths and validate shell syntax before the paid call. Prefer the direct Connector CLI call below. If a wrapper is necessary, check its argument construction, parsing, and file writes offline first. On Windows PowerShell 5.1, compose multiple path segments with nested two-argument `Join-Path` calls; do not assume PowerShell 7 positional-argument support.

Call:

```bash
mcode-tools connector call connector__matrix__submit_video_generation --args '<submission JSON>'
```

1. Check this workflow's saved record and conversation for a previous submission attempt. If one exists, follow the recovery section below instead of submitting. Otherwise persist the validated model, reviewed request fingerprint, and `submission_attempted: true` immediately before the call. If that record cannot be saved, stop before submitting. This is local workflow state, not a Connector argument or an idempotency key. Do not depend on the submit response containing a model; if it does contain one, use it only to verify consistency.
2. Make one paid submit call. Pass the reviewed prompt, selected model, confirmed fields, and HTTPS media objects. Capture the CLI's original stdout/stderr into separate, unique local files before any wrapper parsing or post-processing; do not log credentials or authorization headers.
3. Require a non-empty provider `task_id` for query/scheduling, and persist it with the submitted model as soon as it is available, before output-path construction, scheduling, or other post-processing. A missing task ID is a recovery condition, never a reason to repeat submit. This is the only video-task identity used for provider queries.
4. Derive a unique, workspace-relative output path from the task ID, such as `videos/<sanitized-task-id>.mp4`. Never reuse a fixed `videos/result.mp4` path across tasks and never overwrite a user file.
5. Persist this one-to-one record: `provider_task_id -> optional polling_cron_task_id -> optional polling_cron_name -> submitted_model -> output_file_path -> submitted_at_ms -> last_query_at_ms -> next_query_due_at_ms -> terminal_status`. The Cron fields start empty and the timestamps are Unix milliseconds when a clock is available. Also persist the scheduler host, owning conversation, and per-Cron `cleanup_state` plus `cleanup_attempts` for delete, disable, and reconciliation. `polling_cron_task_id` stores the exact scheduler ID returned by that host; it is distinct from `provider_task_id`. One provider task has at most one active recurring Cron and one final asset delivery.

### Recover an interrupted or ambiguous submit

Treat a timeout, disconnect, non-zero shell/wrapper exit, JSON parsing error, `Join-Path` error, or failed local file write after an attempted submit as a possible successful paid submission. A local error does not prove that no provider task was created.

- Inspect the saved record, original CLI output, and existing conversation without submitting again. If they contain a provider `task_id` tied to this request, preserve it with the submitted model and use **Query existing video task**. Even if the wrapper failed, recover the same task rather than rerunning the wrapper or switching to a direct submit.
- If the provider definitively reports that no task was created, report that failure. Otherwise, if no task ID can be recovered, retain the attempted marker and record an `unverified submission state`; tell the user that the request may have been accepted and charged, but its result cannot yet be recovered. Stop without inventing a lookup API, claiming no charge, or clearing the record.
- Never automatically resubmit this workflow after changing parameters, models, tools, scripts, agents, or conversation turns. A script repair or a generic “continue” does not authorize another charge. Because the Connector exposes no idempotency or reconciliation contract, never resubmit an ambiguous request within the same workflow, even after user confirmation. Only an explicit request for an additional paid generation after disclosure of the possible duplicate charge starts a distinct new workflow; retain the original record.

### Test script repairs without paid generation

Use saved responses or local fixtures to test argument construction, parsing, task-ID persistence, and file/path handling. A repair check must not call the submit Connector or another paid generation path, including a smaller, cheaper, or dummy video. Do not assume the CLI supports a `--dry-run` flag. Report offline checks as offline checks; these Skill instructions are not an execution-layer idempotency guarantee.

## Scheduler contract for the current host

Before the first scheduler operation, inspect the native scheduler tool available in this conversation and its live command schema. Reuse that verified contract for subsequent operations unless the tool definition changes; do not repeatedly rediscover it. Use the same host and owning conversation that created the timer. The following `mavis` contracts are host-specific examples, not interchangeable payloads; current tool definitions are authoritative.

| Host | Create a recurring timer in this conversation | Returned scheduler ID | Delete / disable ID argument |
| --- | --- | --- | --- |
| Cloud | `cron create`, `agent_name: "me"`, `session: { mode: "sessionId", session_id: "me" }` | `task_id` | `task_id` |
| Desktop | `cron create`, `session: { mode: "sessionId", session_id: "me" }`; omit `agent_name` for this fixed-session target | `response.task.cronId` | `cron_id` |

Both hosts use `cron delete` to remove a timer and `cron update` with `enabled: false` to disable it. Do not pass the provider task ID to either operation. Desktop may expose `cron once`; the recurring workflow below does not require it. Do not infer host capabilities from the word "Cron" or copy the Cloud example into Desktop unchanged.

Only the owning conversation performs scheduling and cleanup. Do not delegate either operation to `task`, an explore/worker agent, or another session; those surfaces may not expose the scheduler. If the tool or a compatible schema is unavailable, stop scheduler operations and report the limitation with the saved task mapping. For an existing unresolved timer, mark cleanup blocked as described below so later ticks do not repeat discovery. Do not probe guessed tool names, use shell/HTTP substitutes, change permissions, or spawn agents to find a workaround. A valid provider task remains recoverable without a scheduler.

## Schedule main-conversation queries after submit

After a valid provider `task_id` and its mapping have been persisted, use the verified native scheduler contract above to create exactly one recurring Cron targeted to this conversation. Derive a stable unique `cron_name` from the provider task ID and use the standard five-field expression `0/10 * * * *`. Because this expression is aligned to wall-clock minutes rather than the submission time, its first tick may arrive before `submitted_at_ms + 10 minutes`; that turn must make zero provider calls and wait for a later tick after `next_query_due_at_ms`.

For MiniMax-H3-Max, prefer the in-turn fast path instead: generation typically completes in about 20 seconds, so wait about 20–30 seconds in the submitting turn and query once directly; if still non-terminal, query again after 30–60 seconds. Create the Cron only when the current turn must end while the task remains non-terminal, and use the one-minute expression `* * * * *` with the same prompt, cleanup, and terminal rules.

Cloud example only; on Desktop omit `agent_name` and use the Desktop response and ID fields from the table above:

```text
mavis({
  command: "cron create",
  args: {
    agent_name: "me",
    cron_name: "video-result-<unique-task-id-suffix>",
    schedule: "0/10 * * * *",
    prompt: "@video-creater scheduled follow-up. Take the write-h3-prompts existing-provider-task route for provider task_id <task_id>, model <model>, output path <output_path>, and submitted_at_ms <timestamp>. Read the scheduler host, polling_cron_task_id, cleanup_state, cleanup_attempts, and next_query_due_at_ms from its persisted mapping. Never submit, upload, edit media, switch models, call task/task_output, or create a child/new session. If cleanup is done, blocked, or already in progress, stop without further tool calls. If this provider task is already terminal, do not query it; follow Bounded scheduler cleanup in generation-lifecycle.md using the saved host contract and remaining budget. Before next_query_due_at_ms, make no provider call. Otherwise query exactly once. If queued/running or transiently unavailable inside the automatic window, update the timestamps and keep this same Cron. On provider success, download and validate the playable MP4 before marking delivery terminal. On validated delivery success, terminal provider failure, billing/auth error, or cutoff, persist terminal_status, perform bounded cleanup in this owning conversation only, then report or deliver even if cleanup needs manual intervention. Do not create Todo/Progress or a background progress placeholder.",
    session: { mode: "sessionId", session_id: "me" }
  }
})
```

1. Save the host-returned scheduler ID as `polling_cron_task_id` (`task_id` on Cloud, `response.task.cronId` on Desktop), together with the scheduler host, owning conversation, `polling_cron_name`, and `next_query_due_at_ms`. Initialize `cleanup_state: "pending"` and zero delete/disable/reconciliation attempts for this new Cron only. The scheduled prompt must contain the exact provider task ID, submitted model, unique output path, and original submission timestamp. It is query-only and must never contain an instruction to submit.
2. Tell the user once that the task was submitted and this conversation will check it in about 10 minutes (for MiniMax-H3-Max, in well under a minute). Do not describe it as a child, subtask, or background task, and do not create a Task/Todo/Progress record.
3. Do not use `task`, `task_output`, `run_in_background`, a child session, `session.mode: "new"`, `cron self`, or `cron once` for this recurring workflow. Apart from the initial H3-Max fast path, do not keep an Agent turn open, sleep, self-message, or make repeated requests to measure the interval; the scheduler owns the wait.
4. When a scheduled turn begins, reuse the same Cron. Check cleanup state first: if it is `done`, `blocked`, or `running`, make no provider or scheduler call. If `terminal_status` is already set and cleanup is still pending, make no provider call and follow **Bounded scheduler cleanup**. Otherwise query at most once only when `next_query_due_at_ms` has arrived. If the provider remains queued/running, keep the Cron and update `next_query_due_at_ms`; never create a second Cron for the same provider task.
5. Use at least 10 minutes between provider queries for MiniMax-H3 and MiniMax-Hailuo-2.3. For MiniMax-H3-Max use the fast cadence: about 20–30 seconds before the first query and 30–60 seconds between later queries. If the Connector returns a longer `retry_after`, persist the later due time and let intervening Cron turns skip the provider call. Never reduce the interval below 10 minutes for H3/H2.3, or below 20 seconds for H3-Max.
6. On every terminal path, persist `terminal_status` before following **Bounded scheduler cleanup** below. Use the saved host's ID argument, never an unconditional Cloud payload. Cleanup failure must not block delivery of an already validated video or become a recurring cleanup task.

If `cron create` definitively fails after a valid provider task was created, persist the provider mapping and do not treat the provider task as failed. The owner may query it at most once in the current turn. If it remains non-terminal, report the task ID and submitted model so the user can request another query later. If Cron creation has an ambiguous result, do not create a second Cron automatically; reconcile once with `cron list` using the unique name, or report the saved provider task for manual recovery. Never call submit again.

## Bounded scheduler cleanup

Cleanup removes only the timer recorded for this video workflow. It does not delete the provider generation task, video, conversation, or unrelated automations. A user-requested immediate query uses the same procedure to stop its pending timer without marking a still-running provider task terminal.

1. Read the saved host, owner, scheduler ID, cleanup state, and attempt counts. For an older mapping without cleanup fields, reconcile its owner/host and prior cleanup calls from the existing conversation before initializing the remaining budget; do not assume no prior attempts. If that history is unavailable, stop for manual intervention. If no timer was ever created, cleanup is complete. If ownership or the ID is uncertain, use at most one narrowly scoped get/list to reconcile this workflow by its unique name and owner; otherwise report manual intervention. Never enumerate all agents or bulk-delete automations. A missing record is not proof that an ambiguously created timer does not exist.
2. Across all turns for this Cron, allow at most **one delete, one fallback disable, and one read-only reconciliation**. Persist each attempt before issuing it; a timeout, validation error, or unavailable tool is not permission to reset the budget. Set `cleanup_state: "running"` before mutation. Do not start a second cleanup while it is running; after an interrupted attempt, report the unresolved state rather than automatically restarting it.
3. Delete the exact saved scheduler ID through the verified native tool. For the documented Cloud contract use `mavis({ command: "cron delete", args: { task_id: "<polling_cron_task_id>" } })`; for Desktop use `mavis({ command: "cron delete", args: { cron_id: "<polling_cron_task_id>" } })`. On confirmed deletion or confirmed absence, mark cleanup `done` and clear the active Cron mapping, retaining the provider mapping and cleanup history.
4. If deletion definitively fails, disable that same timer once using the host's ID field and `enabled: false`. If deletion is ambiguous, spend the single read-only reconciliation only if still available: confirmed absence finishes cleanup; confirmed presence permits the fallback disable. If the result remains unknown, do not guess or issue more mutations. Confirmed disable marks cleanup `done`; retain its ID as an inactive timer, not as an active mapping.
5. If stopping the timer cannot be confirmed, persist `cleanup_state: "blocked"`, retain the ID and all attempt counts, and tell the user once that automatic cleanup is incomplete and the exact timer needs removal/disable in the host's automation UI. Finish the current result normally, including a validated video if available. Do not claim the timer stopped. Future ticks must make no provider or scheduler calls, create no replacement timer, spawn no agent, and avoid repeating the same alert. Do not reset this state without an explicit manual recovery request and new evidence about the timer.

A prompt cannot prevent the scheduler from invoking a timer whose deletion/disable failed. The blocked state bounds subsequent agent work; host-side removal is still needed to stop those wakeups.

## Query existing video task

`task_id` and `model` are required. Before querying, bootstrap exactly one recovery path:

- **Registered task with an active or unresolved Cron:** reuse its submitted model, output path, host/owner mapping, timestamps, terminal status, and cleanup state. Do not query or schedule concurrently. A scheduled turn must pass the cleanup-state checks above before querying at most once when due. For an explicit immediate query, perform bounded cleanup first; if stopping the timer cannot be confirmed, report that and do not issue a competing query. Only after confirmed cleanup may the owner query once and create one replacement Cron if still non-terminal inside the original window.
- **Registered task without an active Cron:** query once in the current main-conversation turn. If it succeeds, download and deliver atomically. If it remains queued or running inside the automatic window, create one recurring Cron for later queries. Never call submit.
- **Orphan task:** require the exact model supplied by the user, sanitize the task ID and derive `videos/<sanitized-task-id>.mp4`, then persist the mapping. Query it once in the current main conversation. If it is already succeeded, download and deliver it atomically. If it is queued or running, create one recurring Cron in this conversation when scheduling is available. If it is failed or cancelled, report the terminal state and emit no asset.

Query with only the fields accepted by the live schema:

```bash
mcode-tools connector call connector__matrix__query_video_generation --args '{"task_id":"<task_id>","model":"<model>"}'
```

An existing-task or scheduled-query turn must never call `connector__matrix__submit_video_generation` or any other paid video-submission path.

- Always query the same `task_id` and submitted or explicitly provided model.
- H3 generation commonly takes 15–30 minutes. For MiniMax-H3 and MiniMax-Hailuo-2.3, wait at least 10 minutes after `submitted_at_ms` before the first automatic query and at least 10 minutes after `last_query_at_ms` before each later automatic query. If the Connector provides a longer `retry_after`, use that longer delay. Never shorten the cadence below 10 minutes merely because a generic polling default or a shorter `retry_after` is available.
- MiniMax-H3-Max typically completes in about 20 seconds. Wait about 20–30 seconds after `submitted_at_ms` before the first query and at least 30 seconds between later queries; a longer Connector `retry_after` still wins. Do not apply the 10-minute H3 cadence to H3-Max.
- If status is queued or running, keep the same recurring Cron and update `next_query_due_at_ms`. Do not call query again in the current turn, sleep, self-message, or keep the turn open to measure time.
- On a transient query or network failure, including HTTP 503, do not retry in the current turn. Keep the same Cron and set the next provider query no earlier than 10 minutes later for H3/H2.3 (one minute later for MiniMax-H3-Max), or after a longer Connector `retry_after`. A later turn queries the existing task; it never submits.
- On HTTP 402, provider code 2056, insufficient balance, Token Plan denial, or another billing/auth gate, persist the terminal error, perform bounded scheduler cleanup, report the error, and do not issue another automatic provider query, switch models, or submit.
- If status is succeeded, continue to atomic download.
- If status is failed or cancelled, persist the terminal state, perform bounded scheduler cleanup, return the terminal details, and emit no asset.
- Treat an unknown status or a succeeded response without a usable download URL as unverified delivery state. Within the automatic window, keep the same Cron and set one later query due after the same minimum interval; otherwise clean up the Cron and report it. Do not submit again.

Use at most one recurring timer targeted to this owning conversation through the verified host contract. Do not use a child, sub-session, new session, background task, `cron self`, `cron once`, a second Cron, or concurrent main-conversation queries for the same provider task. Do not create a second paid task.

## Scheduled-query cutoff and cleanup

Every provider task must eventually produce a visible terminal outcome for the owning conversation. Do not leave a task in `queued`, `running`, `finalizing`, or blank-output state forever.

- Track elapsed time from `submitted_at_ms` for newly submitted tasks, or from the first recovery query when the original timestamp is unavailable. Update `last_query_at_ms` after every query attempt.
- The automatic scheduled-query window has a hard limit of 2 hours. If the live Connector schema or provider response exposes a stricter expiry, deadline, or retry budget, use the stricter value. A Connector `retry_after` or later provider deadline must not extend the 2-hour window.
- Before every provider query, compute elapsed time from the applicable start timestamp. If the next due time would exceed the 2-hour limit, keep the Cron only until one final query at the limit when representable; otherwise mark the task timed out and clean up immediately. Attempt to stop the Cron during terminal handling using the bounded cleanup procedure; if that cannot be confirmed, mark cleanup blocked and report manual intervention.
- After the final scheduled query, apply its result normally. If the task is still queued/running, a transient query error occurs, the status is unknown, or a succeeded response lacks a usable URL, persist `terminal_status: "timed_out"`, perform bounded scheduler cleanup, report the provider task ID, submitted model, and current state, and emit no asset. The user may later request a manual recovery query.
- For a stale tick after cleanup is done, blocked, or already running, stop without tool calls or a repeated alert; if the host requires non-empty output, use a minimal acknowledgement. Other scheduled turns must finish with a concise response. On a non-terminal due tick, send one concise main-conversation status and the next planned provider-query time. On an early tick caused by a later `retry_after`, make no provider call and keep the response minimal. Do not emit a Task/Todo/Progress record, background progress placeholder, custom fold markup, or `<video-generation-options>` without a delivered asset.
- If an expected Cron is missing or unreachable, first honor terminal and cleanup-state checks; never replace a terminal or cleanup-blocked timer. For an otherwise active workflow, reconcile once with the current host's get/list using the saved ID or unique name. Only after confirming no active Cron may the main conversation query once and create one replacement Cron with the same provider task ID, model, output path, and original timestamps.
- For an orphan task, do not mark it lost merely because its age is unknown. Query it once first; start the 2-hour window from that recovery query if the provider reports a non-terminal state.

## Download and deliver atomically

A successful query returns a temporary download URL. H3 results are currently retained for seven days, but do not assume a fixed URL lifetime or generalize retention to other models. If a URL expires while the task remains retrievable, query the same task again for a fresh URL.

1. Ensure the unique output directory exists.
2. Download with TLS verification and redirect handling to `<output_file_path>.part`, not directly to the final path.
3. Require a successful response, a non-zero file, and a playable MP4 whose contents match the expected media type.
4. Only after validation, atomically rename the temporary file to `output_file_path`.
5. Delete an incomplete temporary file after a failed download or validation. Never deliver a partial file.

When a main-conversation query reports provider success, that same turn performs the atomic download and validation first. After the playable MP4 is ready, persist delivery success, perform bounded scheduler cleanup, and emit the final asset. If cleanup is blocked, include the one-time manual-cleanup notice without withholding the video. Do not schedule another query.

### Shape the terminal owner response for query collapse

Keep internal execution as a prefix and the user result as the final assistant content:

1. Complete every provider query, timer cleanup, download, validation, atomic rename, and other tool call before starting the final user-facing answer.
2. Emit exactly one final non-empty user-facing answer after all tool work. Include the one-time manual-cleanup notice when cleanup is blocked, including the scheduler ID needed for intervention. Otherwise, on success, include only a brief result sentence in the user's language, any result fact the user actually needs, and the single final `<deliver-assets>` video block. Do not repeat polling history, timer IDs, upload or download steps, tool output, or `<video-generation-options>`.
3. Do not call a tool or append another progress, acknowledgement, or status message after the final answer. Later activity is not part of the collapsible execution prefix and would remain visible beside the result.
4. For failed, cancelled, lost, timed-out, or unverified delivery, preserve the same ordering and finish with one concise non-empty outcome in the user's language. Emit no asset and do not claim success.
5. Do not emit custom fold markup or UI control fields such as `queryKey` or `queryCollapseBehavior`. The runtime and client own query identity, completion state, and the expandable execution-process disclosure.

```xml
<deliver-assets>
<media src="videos/<sanitized-task-id>.mp4" name="<sanitized-task-id>.mp4" type="video" />
</deliver-assets>
```

Do not report success without the final local video asset. Do not deliver the temporary provider URL. A downloaded MP4 alone is not complete until the main-conversation query turn emits it once.

When an active recurring Cron exists and the task is queued or running, do not create another Cron or issue a concurrent query. A user-requested immediate query may proceed only after the active Cron is deleted or disabled. Never create or update Todo/Progress records for this lifecycle, and never emit background-task progress UI.
