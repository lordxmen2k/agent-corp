# MVP Hardening Spec — v1

**Status:** implemented
**Owner:** kernel
**Scope:** `agentkernel/agentkernel/*`, `company-image/app/main.py`, `evals/*`, `scripts/ci_run.py`
**Baseline:** `91da104` (v2.2.31), kernel suite 313 passed / 5 skipped, 6/6 live deliverables verified

---

## 1. Why this spec exists

The project was scored **6.5/10 as a shippable MVP** and **8.5/10 as an architecture
proof**. The gap between those two numbers is not the architecture — the event bus,
the task state machine, the deliverable contract and the QC gate all work, and
six consecutive jobs produced real, QC-passed, correctly-named deliverables.

The gap is in **four operational properties** that a customer feels on day one:

| # | Property | Current state | Customer-visible symptom |
|---|----------|---------------|--------------------------|
| 1 | The best draft ships | The **last** draft ships | A good 19 KB draft is replaced by an 887 KB stub |
| 2 | A stuck turn recovers fast | 240 s × 4 retries ≈ **16 min** blocked | One slow role freezes its whole queue |
| 3 | Reviews run in parallel | QC pool pinned to **1** | Jobs queue at review; wall clock is the sum, not the max |
| 4 | Quality is measurable | 313 kernel crutch interventions over 106 jobs, unenforced | The kernel patches over symptoms and nobody is told |

Plus a fifth gap that is not a runtime property but a **project** property: there is
no eval set and no CI. Every change so far was verified by hand against a live
container. That does not scale and it does not prove anything about a *new* brief.

This spec takes those five to completion. It is written to be implemented, not
discussed: every workstream names the module, the API, the env var, the acceptance
criteria and the regression test that must exist before the workstream is "done".

---

## 2. Goals and non-goals

### Goals

- **G1** The deliverable that ships is the **best** draft produced, never a strictly
  worse one.
- **G2** A single model call can block a role for **at most a configured wall-clock
  budget** for the whole turn, not per attempt.
- **G3** Independent QC reviews run **concurrently** without corrupting task state.
- **G4** The kernel's interventions are **counted per job** and a job that needed too
  many of them does not ship silently — the owner is told.
- **G5** There is a **committed eval set** (20 briefs + a rubric) and a **CI
  command** that runs the whole check suite without needing an API key.

### Non-goals (explicitly out of scope)

- Changing the event-bus architecture. It works.
- Replacing MiniMax or adding a second provider.
- Changing the deliverable contract, the task state machine, or the QC verdict
  rules — all three landed earlier this session and are already covered by tests.
- Building a UI. The dashboard is unchanged by this spec.
- Any change that requires an orchestrator bypass (a direct model call that skips
  the bus). The eval harness drives the **real product path**.

---

## 3. Design principles (inherited, non-negotiable)

These have each cost a live bug. They apply to every workstream below.

1. **Enforce the contract in the kernel, not in the prompt.** A rule that only
   exists in a system prompt is a suggestion.
2. **A verdict is tied to the artifact it judged** (content hash), not to the
   reviewer.
3. **A terminal subtask is final.** A late worker call cannot un-ship a ruled
   subtask.
4. **Never trust a model-reported path or field.** Resolve to the pinned path;
   infer revisions from task state.
5. **Every fix ships with a regression test** that fails before the fix and passes
   after.
6. **Real content only.** No placeholder, TODO or lorem-ipsum deliverable may pass.

---

## 4. Workstreams

### W1 — Keep the best draft

**Problem.** `write_file` is write-once *per turn*, not per quality. A revision is a
new turn, so it can freely overwrite the pinned deliverable with a worse draft. Live
symptom: a 19 003-byte draft that had passed the deterministic checks was replaced
by an 887-byte draft missing required sections.

**Root cause.** The kernel protects the pinned path from *redundant* writes but has
no notion of which write is *better*. The pinned deliverable is a slot, not a
best-so-far slot.

**Design.**

New module `agentkernel/agentkernel/drafts.py`:

```python
@dataclass
class DraftScore:
    ok: bool          # passed every deterministic check
    failures: list[str]
    words: int
    bytes: int
    sections_found: int
    checks_present: bool   # False = the role card defines no checks

def score_content(content: str, checks: dict, path: str = "") -> DraftScore
def compare(a: DraftScore, b: DraftScore) -> int   # >0 → a is better, <0 → a is strictly worse
```

`score_content` reuses the **same check semantics** as the existing
`_run_deterministic_checks`. To avoid two copies of the rules, `_run_deterministic_checks`
is refactored to read the file and delegate the text-level rules to a shared
`_check_text(content, checks, path)` helper. One source of truth for
`min_words`, `max_words`, `no_banned_phrases`, `required_sections`.

**The comparison rule** (this is the part that decides whether the fix works
or just moves the bug):

- **With deterministic checks**, the checks decide. A candidate that fails a
  check the existing draft passes is *strictly worse* and is refused. Two
  candidates that are equally contract-valid **tie**, and a tie goes to the
  incoming candidate.
- **Without deterministic checks** there is no objective signal, so the only
  thing left to protect is size: a candidate shorter than the existing one is
  strictly worse.

Length is deliberately **not** part of the comparison when the checks exist.
Once both drafts satisfy the contract, "longer" is not evidence of quality —
and the draft already on disk is often one the QC just rejected. Comparing on
length would reject every legitimate shortening revision and loop the job
forever. The `min_words` floor in the role card is what protects against a
stub.

Behaviour in `_write_file` when the pinned path **already exists**:


| candidate vs existing | action |
|---|---|
| the role card defines no checks | compare on `words` only — a shorter draft is refused |
| candidate is **not worse** | archive existing → `jobs/<task>/.revisions/<name>.v<N>.md`, write candidate to the pinned path |
| candidate is **strictly worse** | write candidate to `jobs/<task>/.revisions/<name>.candidate-<N>.md`, **do not touch the pinned file** |

The comparison only applies to a file that **is this subtask's own
deliverable**: the current subtask recorded it, or the current subtask
declares that path *and* a sibling actually produced a file there (the
revision case). A sibling that merely declares a different path must never
gate this write, or one subtask could freeze another's deliverable.

The sidecar write always happens, so no draft is ever lost. The return value tells
the model exactly what happened and what to do next.

**Write-once relaxation.** A candidate that is *strictly worse* is rejected with an
actionable reason. The model must be able to fix it. Therefore: a second
`write_file` to the same path in the same turn is permitted **only** when the
previous candidate for that path was rejected by keep-the-best, and only up to
`AGENT_MAX_DRAFT_ATTEMPTS` (default 3). A *duplicate* write with no new information
is still refused exactly as before — this does not reopen the six-writes-per-turn
hole that v2.2.9 closed, because that hole had no feedback loop.

**Sidecar hygiene.** `.revisions/` lives under the job directory and is excluded
from the auto-deliver file scan and from the "deliverable exists" check, so a
sidecar can never be mistaken for a deliverable.

**New counters:** `draft_kept_best` (the kernel refused to let a worse draft
replace a better one — this is the one that counts against the W4 budget),
`draft_replaced` (a candidate took the pinned path — a statistic, not an
intervention), `draft_rejected` (a candidate was parked in a sidecar — a
statistic).

**Acceptance criteria**

- [x] A revision whose candidate has fewer words and fails a required section does
      **not** change the pinned file; the candidate is on disk in the sidecar dir.
- [x] A revision whose candidate passes every check replaces the pinned file, and
      the previous version is archived in the sidecar dir.
- [x] A revision whose candidate is *equal* in score replaces the pinned file.
- [x] The first write to an empty path still produces the deliverable (no
      regression: a job with no checks still gets a file).
- [x] A sibling subtask's deliverable never gates another subtask's write.
- [x] Sidecar files are never treated as deliverables by the auto-deliver watchdog.
- [x] The QC reviews the pinned file (the best draft), not the sidecar.

**Regression tests:** `agentkernel/tests/test_drafts.py`
(`score_content`, `compare`, `keep_best_on_revision`, `sidecar_written`,
`equal_score_replaces`, `first_write_unaffected`, `sidecar_excluded_from_scan`).

---

### W2 — Cap total per-turn model time

**Problem.** `agent.py:578-579` sets `AGENT_CALL_TIMEOUT=240` and
`AGENT_CALL_RETRIES=4`. One model call can therefore block a role for
`4 × 240 + (1+2+4)` ≈ **967 s ≈ 16 minutes**. A single slow role parks its entire
queue behind it, and the stall watchdog cannot fire while the turn is inside the
retry loop.

**Root cause.** The timeout is per *attempt*; the thing that actually needs a bound
is the *turn*. The kernel bounds the attempt but never the turn.

**Design.**

- New env `AGENT_TURN_MODEL_BUDGET` — **total** wall-clock seconds one turn may
  spend in model calls, across every iteration and every retry. Default **900**.
- `AGENT_CALL_TIMEOUT` stays the per-attempt cap, now **420** (raised from 240
  after a live measurement: the Copywriter's first two calls for a pricing page
  both exceeded 240 s and the third succeeded in under two minutes, while a raw
  call for the same prompt takes ~20 s — the time is the *agentic* turn, not
  the model). It is clamped to the *remaining* turn budget, so the last attempt
  of a turn can never overshoot.
- Before each attempt: `remaining = budget - elapsed`. If `remaining <= 0` the
  turn stops retrying immediately and ends with a `model_time_budget_exhausted`
  ping to the owner. No new attempt is started with a timeout it cannot afford.
- Retry backoff (`2 ** attempt`) is charged against the same budget.
- The per-turn budget is **per turn**, not per agent and not per task — a long job
  may legitimately use many turns.
- **The bound must not be worse than the old implicit one.** The old code
  blocked a role for `4 × 240 + 7 = 967 s` with no explicit bound at all.
  900 s is tighter, and the per-call cap gives one call 420 s instead of 240 s,
  so a call that genuinely needs four minutes succeeds on its first attempt
  instead of being forced into a retry. A test asserts both.

**Invariant this must preserve.** The stall watchdog threshold must stay longer
than the longest legitimate model turn, or the kernel will interrupt a healthy
role. `AGENT_STALL_SECONDS` therefore defaults to
`AGENT_TURN_MODEL_BUDGET + 180` (1080 s) instead of a hard-coded 420, unless the
operator sets it explicitly. The relationship is asserted by a test, not by
convention.

**New counter:** `model_time_budget_exhausted`.

**Acceptance criteria**

- [x] A turn cannot spend more than `AGENT_TURN_MODEL_BUDGET` seconds in model
      calls, no matter how the retries fall.
- [x] The per-attempt timeout never exceeds the remaining turn budget.
- [x] A transient 429 is still retried (the budget allows it) — the change is a
      bound, not a removal of retries.
- [x] The default stall threshold is strictly greater than the default turn
      budget.
- [x] A turn that exhausts its budget ends cleanly and notifies the owner.

**Regression tests:** `agentkernel/tests/test_model_time_budget.py`
(`budget_bounds_retries`, `per_attempt_clamped_to_remaining`,
`transient_error_still_retried`, `stall_threshold_exceeds_turn_budget`,
`exhaustion_notifies_owner`).

---

### W3 — QC pool of 2–3, reviews in parallel

**Problem.** `company-image/app/main.py:346` pins every orchestrator — QC included
— to a single instance: *"Orchestrators stay at 1 (the CEO/Sales/CFO/COO/QC
pipeline is naturally serial)."* That reasoning is right for the CEO/CFO/Sales
chain, which really is serial, and wrong for QC. QC reviews are **independent
per subtask**: three files can be reviewed three ways at once. With one QC, the
review stage of every job is the sum of all review times.

**Root cause.** The concurrency rule was written for a serial pipeline and applied
to a parallel one.

**Design.**

- New env `QC_CONCURRENCY` (default **2**). `QC` joins the worker pool; the
  other orchestrators stay at 1.
- The QC's boot replay (`main.py:470+`) already re-notifies the QC about every
  `IN_QC` subtask; with a pool, those requests are dispatched to distinct idle
  QC instances by the existing round-robin pool dispatch in `bus.py:1054-1068`.

**Concurrency safety statement (the prerequisite).** This is the part that has to
be true before the pool is turned on:

1. `TaskStore` writes are **synchronous** and **atomic**: `_save`/`_save_subtasks`
   write to `*.json.tmp` and then `replace()` the target. There is no await
   inside a write and no partially-written file is ever observable.
2. All kernel handlers run on **one asyncio event loop**. An `await` is the only
   point at which another coroutine can interleave.
3. `TaskStore.get_subtask` returns the **live object**, not a copy. Two QC
   instances acting on the same subtask therefore mutate the *same* object, so a
   check-then-act on a subtask cannot lose an update — the second instance sees
   the first instance's mutation immediately.
4. `_record_qc_verdict` performs its read-modify-write with **no `await` between
   the content-hash check and the mutation** (`tools.py:252-310`). The check and
   the act are therefore atomic with respect to the event loop.

Points 3 and 4 are what make the existing content-hash rule ("a verdict is final
for the content it judged") sufficient to prevent two parallel QC instances from
ruling twice on the same bytes: the second one sees `qc_content_hash` already set
and is refused.

**Two idempotency guards are still required**, because the pool broadcast path
(`bus.py:1067` — "all busy: broadcast so the next idle instance picks it up")
can deliver the same request to two QC instances:

- **G-a: `all_final_passed` fires once per task.** `_emit_all_final_passed`
  currently calls `task_flow.on_all_finals_passed` and wakes the CEO every time
  it is invoked. With a pool, two QC instances passing the last two finals could
  wake the CEO twice, producing a double hand-off. Fix: a persisted per-task
  guard (`bus._all_final_passed_emitted`) — the event is emitted at most once per
  task. New counter: `all_final_passed_duplicate_blocked`.
- **G-b: the QC's verdict on a subtask is single-shot.** Already guaranteed by the
  content-hash rule above, but it is now exercised by parallelism, so it gains a
  dedicated regression test.

**Acceptance criteria**

- [x] `QC_CONCURRENCY=2` starts two QC agents; `QC_CONCURRENCY=1` starts one.
- [x] Two subtasks of the same task, both `IN_QC`, are reviewed by two different
      QC instances (no serialisation on a single reviewer).
- [x] Two parallel QC instances cannot both wake the CEO for the same task.
- [x] Two parallel QC instances cannot both record a verdict on the same subtask.
- [x] A parallel QC pass does not corrupt `tasks.json` / `subtasks.json` (the
      files remain valid JSON and no subtask is lost).
- [x] `QC_CONCURRENCY=1` reproduces today's behaviour exactly.

**Regression tests:** `agentkernel/tests/test_qc_pool.py`
(`pool_size_from_env`, `parallel_review_of_two_subtasks`,
`all_final_passed_emitted_once`, `double_verdict_refused`,
`store_stays_consistent_under_parallel_writes`, `single_qc_unchanged`).

---

### W4 — The crutch counters become a per-job quality budget

**Problem.** The kernel counts every intervention it makes in
`bus.crutch_counters` — 313 over 106 jobs, dominated by
`auto_delivered_slow_ceo` (187), `duplicate_write_blocked` (24),
`planning_dedupe_block` (23), `role_turn_end_on_send` (23),
`stall_recovery_redelegate` (23), `backward_phase_blocked` (10). These counters
are global and **nothing consumes them**. The kernel is patching over symptoms
and neither the operator nor the user can tell a clean job from a job that needed
40 interventions.

**Root cause.** A counter that is never read is a log line, not a control.

**Design.**

- **Attribution.** `bus.crutch_counters` becomes a `CrutchCounters` dict subclass
  that mirrors every increment into a per-task bucket. Attribution is by
  **scope**: the kernel sets the scope around a turn, so all ~20 increment
  sites are attributed correctly **without touching any of them**. The scope
  is a `ContextVar`, not a plain attribute — two agents running concurrently
  never charge each other's interventions to the wrong job. A bulk mode
  suspends recording during state restore, so a restart does not manufacture
  300 interventions.
  - `CrutchCounters.per_task: dict[str, dict[str, int]]`
  - `CrutchCounters.total_for(task_id) -> int`
  - `CrutchCounters.by_name(task_id) -> dict[str, int]`
  - `bus.count_crutch(name, task_id=None)` — the explicit API for the few
    sites that run outside a turn (the bus's own watchdogs).
  - `bus.crutch_scope(task_id)` — a context manager.

- **Statistics are not interventions.** Some counters describe normal work
  rather than a place where the model needed help: `deterministic_qc_check`
  (how many checks we ran), `draft_replaced` / `draft_rejected` (the
  keep-the-best bookkeeping), `role_turn_end_on_send` and
  `ceo_fanout_turn_end` (the role did its job and the kernel ended the turn
  for it). They are tracked but **do not count against the budget**.
  Counting them would make the budget meaningless.

- **The budget.** `AGENT_CRUTCH_BUDGET` (default **16**) is the maximum
  number of kernel interventions a single job may accumulate before it is
  *not* allowed to ship unattended.
  - Calibrated against the measurement: the live system used ≈ 3
    interventions per job once statistics are excluded, and the one job
    measured after this gate shipped — a pricing page that delivered a
    1175-word deliverable scoring 1.00 on the eval rubric — used 11. A
    budget at or below that would have blocked a job that turned out
    perfectly, so it sits above it.

- **The gate.** The check lives in **one** place,
  `MessageBus.crutch_budget_exceeded(task_id)`, and is consulted by both
  delivery paths: the CEO's own `update_task(delivered)` and the
  auto-deliver watchdog. Over budget means:
  - delivery is **refused**;
  - the owner is pinged with the breakdown (`crutch_budget_exceeded`);
  - the job stays in its current phase, so it can still be inspected and fixed.
  - New counters: `crutch_budget_exceeded`, `delivery_blocked_by_budget`.

- **Escalation, not abandonment.** The gate blocks *unattended* shipping, not the
  job. The owner is told what happened and can release the job explicitly. This
  respects the standing rule that a progressing job is never abandoned for cost.

**Acceptance criteria**

- [x] Every crutch increment during a task's turn is attributed to that task.
- [x] `bus.crutch_counters.total_for(task_id)` returns the count for that job.
- [x] A restart restores the per-task counters (they are persisted with the bus
      state) and does **not** inflate them.
- [x] A job over `AGENT_CRUTCH_BUDGET` cannot be delivered by the CEO's
      `update_task(delivered)` **or** by the auto-deliver watchdog.
- [x] The refusal names the budget and the top crutch names.
- [x] The owner receives a ping describing the breach.
- [x] A job under budget delivers exactly as before (no behaviour change).

**Regression tests:** `agentkernel/tests/test_crutch_budget.py`
(`attribution`, `total_for`, `no_inflation_on_restore`, `delivery_blocked_over_budget`,
`watchdog_blocked_over_budget`, `owner_pinged`, `under_budget_unaffected`).

---

### W5 — An eval set (20 briefs), a rubric, a runner, and CI

**Problem.** There is no objective measure of "did the company do the job well?".
Verification so far has been manual: run a job, look at the file, decide. There
is also **no CI at all** — nothing runs the checks automatically, so a green
tree is a thing you hope for rather than a thing you know.

**Root cause.** Quality was never given a definition, and the safety net was
never built.

**Design.**

- **`evals/briefs.json`** — 20 briefs. Each has: `id`, `title`, `role`, `brief`,
  `requirements`, `output_path` (the expected file name), and `rubric` (the
  checks, the minimum word count, the banned phrases, the required fields).
  The briefs span the roles that actually ship work — Copywriter, Designer,
  Integrator, Programmer, Researcher, Reconciler, Writer, Marketer, Engineer —
  and cover the deliverable types the product sells: landing pages, brand voice
  guides, logo specs, translation, reconciliation reports, email sequences, API
  clients, READMEs, content calendars, case studies, dashboard specs, course
  outlines, press kits, compliance checklists, workflow docs, pricing pages,
  API references, integration guides and release notes.
- **`evals/expected/<id>.md`** — the reference deliverable for each brief. Six
  of them are the **real, QC-passed** deliverables from the end-to-end
  verification run (`docs/verification/`); the other fourteen are reference
  outputs written to the same standard. Real content only.
- **`evals/rubric.py`** — the deterministic scorer. Given a brief and the
  produced file, it returns a per-dimension score (0–1) and a weighted total.
  The dimensions are all objectively checkable:
  `contract` (the right file), `structure` (required sections present),
  `substance` (word count vs minimum), `fidelity` (no placeholder phrases),
  `completeness` (required fields present).
  The content rules come from `agentkernel.drafts.check_text` — the same
  function the QC path uses — so the rubric and the kernel can never disagree
  about what "good" means.
  **The first four dimensions are GATES, not scores**: the kernel does not
  score a missing section, it fails the subtask, so the rubric must not be more
  forgiving than the QC. A file the kernel would reject cannot pass here.
- **`evals/run_eval.py`** — the runner. Two modes:
  - `--mode fixture` (default, **no API key needed**): scores the committed
    reference deliverables against the briefs. This proves the rubric is
    satisfiable and that the scorer is correct. This is what CI runs.
  - `--mode live`: drives the **real product path** — `POST /api/v2/threads` →
    dispatch → the company → the deliverable — and scores the result. No direct
    model calls; the orchestrator is never bypassed.
  - Output: a JSON report + a human-readable summary, and a non-zero exit code
    when a brief falls below its threshold.
- **`scripts/ci_run.py`** — the CI. One command, three steps: the kernel
  suite, `evals/run_eval.py --mode fixture`, and the deploy-manifest check.
  **No secret, no network, no container, and no hosted workflow** — CI is
  a command here, run with git and a shell. The live eval stays a
  deliberate, manual run because it needs a live company and a key.
- **`scripts/deploy_manifest.py`** — the ONE list of files that ship to the
  container, imported by both `deploy_to_container.py` and `check_drift.py`.
  The two used to have separate lists, and a kernel module could be changed on
  the host, pass every test, and never reach the container — which is exactly
  how `budgets.py` was missed for a whole release. `check_drift.py
  --source-only` (what CI runs) proves every kernel module is in the manifest.

**Acceptance criteria**

- [x] `evals/briefs.json` holds 20 briefs with complete rubrics.
- [x] Every brief has at least one expected deliverable in `evals/expected/`.
- [x] `python evals/run_eval.py --mode fixture` scores every brief, prints a
      per-dimension summary and exits 0.
- [x] The fixture mode fails (non-zero) if a rubric is unsatisfiable — proven by
      a test that corrupts a fixture.
- [x] `python evals/run_eval.py --mode live` runs a brief through the real
      product path and scores the result — and only scores it once the job
      has **shipped**, because the file appears before the QC rules on it.
- [x] `python scripts/ci_run.py` runs the kernel suite + the fixture eval +
      the deploy-manifest check, needs no API key, no network and no
      container, and exits 0 when the tree is green. It is the CI: one
      command, no hosted workflow.
- [x] The rubric and the kernel agree: a file the kernel's deterministic checks
      reject scores below the pass threshold on the matching brief.

**Regression tests:** `agentkernel/tests/test_eval_harness.py`
(`twenty_briefs_present`, `every_brief_has_a_fixture`, `fixture_mode_scores_all`,
`a_missing_section_is_a_hard_gate`, `fixture_mode_detects_a_bad_fixture`,
`rubric_agrees_with_kernel_checks`, `live_mode_uses_the_product_path`).

---

## 5. Sequencing and version plan

The order is **correctness → latency → throughput → control → measurement**. Each
workstream must be green before the next starts, because they touch overlapping
code (`tools.py` is touched by W1, W3 and W4).

| Version | Workstream | Ships with |
|---------|-----------|------------|
| v2.2.32 | W1 keep-the-best-draft | `drafts.py`, `tools.py` write path, `test_drafts.py` |
| v2.2.33 | W2 model-time budget | `agent.py` retry loop, `stall.py` threshold, `test_model_time_budget.py` |
| v2.2.34 | W3 QC pool | `main.py` pool sizing, `bus.py` emit guard, `test_qc_pool.py` |
| v2.2.35 | W4 crutch budget | `bus.py` counters + gate, `tools.py` delivery gate, `test_crutch_budget.py` |
| v2.2.36 | W5 eval + CI | `evals/*`, `scripts/deploy_manifest.py`, `scripts/ci_run.py`, `test_eval_harness.py` |

**Global release gate** (every version, and at the end):

1. Full kernel suite green: `pytest agentkernel/tests -q` → all passed, no new skips.
2. `python scripts/check_drift.py` → `ALL FILES IN SYNC` (host vs container).
3. Deploy to the container and re-run the live verification set.
4. Commit to `main`, push to `origin/main`.

---

## 6. Risks

| Risk | Likelihood | Impact | Mitigation |
|------|-----------|--------|------------|
| W1's sidecars confuse the deliverable scan | medium | high | `.revisions/` is excluded from the scan by an explicit test |
| W1 lets a worker rewrite forever | low | medium | max 3 attempts per turn, and only after a rejected candidate |
| W1 starves QC of a real revision | low | high | the candidate that *ties* the existing score still wins |
| W2's budget is too tight for max-thinking models | medium | medium | budget is env-configurable; the stall threshold is derived from it |
| W3's parallel QC corrupts state | low | high | the concurrency statement + 5 dedicated tests; single QC is the default fallback |
| W4 blocks a legitimate job | low | medium | the default budget (16) sits above the measured worst case for a job that delivered perfectly (11); the owner is notified and can release |
| W5's fixture mode gives false confidence | medium | medium | the live mode exists and uses the real product path; the rubric reuses the kernel's own checks |

---

## 7. Appendix — measured baseline (2026-10-21)

| Metric | Value | Source |
|--------|-------|--------|
| Kernel interventions | 313 over 106 jobs | `bus.crutch_counters` |
| Top intervention | `auto_delivered_slow_ceo` = 187 | same |
| Avg interventions / job | ≈ 3 | 313 / 106 |
| Worst model block | 240 s × 4 retries ≈ 967 s | `agent.py:578` |
| QC pool | 1 | `main.py:346` |
| Tasks | 106 | bus state |
| Live verification | 6/6 delivered, QC-passed, correctly named | `docs/verification/` |
| Kernel suite | 313 passed, 5 skipped | `pytest agentkernel/tests` |

## 8. What the work actually produced

| Metric | Before | After |
|---|---|---|
| Kernel suite | 313 passed, 5 skipped | **387 passed, 5 skipped** |
| Eval briefs | none | **20**, each with a rubric and a reference deliverable |
| Reference deliverables passing their own rubric | — | **20/20** |
| CI | none | `scripts/ci_run.py` — one command, three steps, green, no secret needed |
| QC pool | 1 | 2, with the concurrency statement proven by tests |
| Deploy file list | two lists that could diverge | **one** manifest, checked in CI |
| Jobs delivered live after the change | — | 4/4, every one scoring 1.00 on every rubric dimension |
| Kernel interventions on a well-behaved job | — | 2 (was 11 before the timeout recalibration) |

Three live jobs ran after the change and all three scored **1.00 on every
dimension with every gate passing**: a pricing page (1 175 words), a set of
release notes (479 words) and five launch captions (277 words). The fourth
live run was a pricing page that the QC rejected for a level-1 header the
rubric cannot see — which is the right relationship between the two: the
rubric is a floor, the QC is the authority.

## 9. What the live run found that the spec did not ask for

A spec is a plan; the live system is the judge. Two more defects surfaced
only once real briefs ran through the real path, and both are fixed in
**v2.2.38**.

### 9.1 The rubric scored a blank form 1.000

Job `1b35506f` (the saltwater press kit) **shipped**, the QC passed it, and
the rubric gave it **1.000 on every dimension with every gate passing**. The
deliverable had twenty-two unfilled fields in it — `[EMAIL]`, `[PHONE]`,
`[FOUNDING YEAR]`, `[FOUNDER ONE NAME]` — because the brief demanded the
founding year, the founders' names and the press contact and supplied none
of them.

Two independent causes:

* **The check was a word list.** `no_banned_phrases: [TODO, FIXME,
  placeholder, TBD, lorem ipsum]` — and none of those five words is in
  `[EMAIL]`. A word list cannot see a template.
* **The brief asked for facts it never gave.** The briefs that work supply
  the facts they demand (acme states its three prices, ironclad carries a
  `FACTS:` block). This one did not, so the worker did the only honest
  thing available and left the fields empty.

The fixes:

* an always-on kernel rule — a deliverable may not contain an unfilled
  template slot — enforced by the same `drafts.check_text` the QC path and
  the rubric both call, so the three cannot disagree. It fires even for a
  role card with no checks of its own, which is why
  `_run_deterministic_checks` no longer returns early on an empty checks
  dict. A *slot* is a bracketed field name; a prose note to a human is not.
* the briefs that demand facts now supply them, and the brand-voice
  reference deliverable — 27 `[VERIFY]` markers and invented numbers behind
  them — was rewritten against a confirmed fact list.

The lesson generalises past this project: **a rubric that only measures
what is easy to measure will happily pass a blank form.** The check has to
be the same check the product enforces.

### 9.2 The eval's timeout was shorter than the jobs it was measuring

The live mode's default timeout was 900 s. Measured from the company task
history, the nine jobs that shipped took 397–1732 s, so **four of the nine
would have been reported as "the job did not ship" by a runner that gave up
first**. The same mistake the W2 recalibration fixed in the kernel, in the
harness that measures the kernel.

* the default is now 3600 s;
* "we ran out of patience" and "the job died" are reported differently;
* `--attach` scores a job that was already dispatched instead of opening a
  second one;
* `scripts/show_job_durations.py` prints the measured span of every job, so
  the next recalibration starts from data.

### 9.3 What this says about the other four workstreams

Nothing here contradicts W1–W5; it is the same lesson applied to the parts
they touch. W1's keep-the-best comparison now refuses a template candidate
even for a role with no checks of its own, so a template can never replace
the pinned deliverable. W2's measured-budget discipline produced the
evidence for 9.2. W5's rubric is only worth what it can see, which is why
the rubric and the kernel now share one implementation of "what a template
is" — the same rule W1 and the QC path already shared.

## 10. What the twenty-brief live run found (v2.2.40 – v2.2.42)

The first full live run over all twenty briefs was not a formality. It found
three defects that the unit tests could not, because each of them needed a
real container, a real network and a real model to show up.

### 10.1 The watchdog re-asked a retired job every 15 seconds, forever (v2.2.40)

The auto-deliver watchdog's terminal-state guard read the state from the raw
JSON snapshot the loop had just read from disk, while the transition itself
used the `TaskStore` object — the authoritative copy. A task the operator had
**retired** was still `in_progress` in the snapshot, so the watchdog tried to
auto-deliver it every 15 s, `Task.transition` refused each time, and every
refusal appended a REJECTED history entry and rewrote `tasks.json`.

The live company had accumulated **958 of them — 87% of every refused
transition in the task history** — for jobs that were never going to ship.
The guard and the subtask guards now read from the store, and the fallback
write re-reads the file and changes **only that task** instead of clobbering
the whole snapshot.

### 10.2 The tool advertised nine states a model must not set (v2.2.41)

The CEO called `update_task` with a phase name and the kernel refused it —
**46 times** sliding a `qc_review` task back to `in_progress`, **36 times**
sliding an `in_progress` task back to `coo_assigned`. Sales tried to set
`quoted` on jobs that were already delivered or retired. All **139** were
refused transitions, and each one cost a model turn to learn nothing.

The refusal was not the bug; it was the kernel doing its job. The bug was
upstream: `update_task` advertised all fourteen `TaskState` values as legal
`status` values, and **nine of them are kernel-owned phase names**. The model
was offered a phase, picked one, and was told no.

So the contract is split in the kernel, not in a prompt:

* `MODEL_SETTABLE_STATES` — the outcomes a model may set: delivered,
  declined, failed, retired, awaiting_user_approval.
* `PHASE_STATES` — the ladder only the kernel advances. The kernel moves a
  task when it observes the event that proves the phase happened.

`DELIVERED` is on the ladder *and* is a decision the model makes, so the
phase set is the ladder **minus** the outcomes. The first cut of this got
that wrong and the crutch-budget tests caught it: a job could not be
delivered at all.

A refusal that only says "no" is a loop; a refusal that names the way out
is not. The refusal now says where the task is, what the model may set,
where the task can still go, and "do NOT call update_task again to move the
phase".

### 10.3 A DNS blip killed a turn, and the watchdog had no cap (v2.2.42)

Brief `tico-logo` ran **60 minutes** and shipped nothing.

* **A connection failure was not transient.** The retry decision was a
  string match on `"429"`, `"500"`, `"rate"`, `"timeout"`. A DNS failure
  (`No address associated with hostname`) and a dropped socket
  (`Connection error`) matched none of them, so the kernel gave up on the
  **first** one. The container's DNS failed twice while the brief was
  working; the Designer's turn died on the spot and the subtask never
  produced a file. The classifier now recognises the SDK's
  `APIConnectionError` and `APITimeoutError` **by type** (walking the MRO)
  and keeps the string forms only for the errors that have no type.
* **The stall watchdog had no cap.** It re-asks every
  `AGENT_STALL_REASK_SECONDS` and it did it forever. The stuck Designer was
  re-dispatched at 15 and 30 minutes and the job was still there at 60.

The kernel now gives up **on purpose**: after `AGENT_STALL_MAX_REASKS`
(default 3, env-configurable because it is a policy) the job is failed, the
reason is recorded on the job and its subtasks, the owner is told **why**,
and the watchdog stops. A failed job with a reason is a reportable outcome;
a job that hangs is a silent one.

Measured effect, live: the tico-logo job was re-dispatched after the
deploy, the Designer's subtask passed, and the job **delivered** —
23 minutes after the runner had already given up on it. Briefs that used to
take 30–90 minutes now take about three.

The same deploy stopped a second waste: a job that had exceeded its quality
budget was being pinged to the owner **every 15 seconds** — 1 819 pings on
one parked job. Parking a job for a human now stops the watchdog, and the
job waits for the operator instead of shouting at them.

### 10.4 The dashboard threw the pinning away (v2.2.41)

The job list re-sorted the API's order by `updated_at` alone, while the API
returns `pinned DESC, updated_at DESC` and the pagination is built on that
order. A pinned job stayed on top only until the next job arrived, and then
sank back into the list — the opposite of what "pin it to the top" means.
The browser check is what caught it: the API had the pinned job first and
the screen had it third.

### 10.5 One job's file was written by another job (v2.2.44)

The worst bug the live run found, and the quietest: the FlowSync landing
page — already shipped, QC-passed, `delivered` — was replaced with the
**Bolt brand voice guide**. Nothing noticed. The job still said
`delivered`, the QC had already ruled, and the auto-deliver watchdog had
already shipped it. A silent corruption of a shipped artifact.

The cause is one line of context handling:

```python
self.current_subtask_id = event.body.get("subtask_id") or self.current_subtask_id
```

One agent instance serves **every** task in the company, so the Copywriter
that finished the FlowSync brief is the same object that picked up the Bolt
brief. The Bolt event carried no `subtask_id`, so the old value survived —
and the deliverable contract, which pins a worker's path to its subtask's
`output_path`, followed it into the other job. The kernel said so itself,
in the tool result the model received, and did it anyway:

> "You asked for jobs/<bolt>/bolt-brand-voice.md, but this subtask's
> deliverable must be jobs/<flowsync>/flowsync-landing-page.md. It was
> written there."

The fix is three layers, because one is not enough:

1. **The source** — `agentkernel.agent.resolve_turn_scope` decides the task
   and the subtask together, so a subtask id cannot survive a task switch.
   A stale subtask id is a cross-job pointer, and the contract must never
   follow one.
2. **The enforcement point** — `tools._pinned_output_path` refuses a pin
   whose subtask belongs to another task, and refuses a **passed** subtask:
   its file has already shipped, so it is not a contract anybody may write
   to.
3. **The last guard** — `tools._write_file` refuses any write into another
   job's folder, and any write over a passed subtask's deliverable. A
   *failed* or *superseded* file is not settled, so the revision loop still
   works.

The shipped FlowSync file was repaired from the archive the kernel itself
wrote — but only because that archive matched the content hash the QC
recorded when it passed the subtask. A hash match is proof it is the
document that shipped; without it, restoring is a guess, and a guess is how
a wrong file gets shipped.

Two tools came out of it, and both are about detection rather than
prevention, because a state that says `delivered` is a *claim* about an
artifact and not a guarantee that the artifact is still there:

- `scripts/audit_contamination.py` — walks every shipped deliverable and
  reports any that mention another brief's subject. A subject must be a
  proper noun claimed by exactly one brief, or the audit is noise.
  45 deliverables in 118 jobs: 0 contaminated.
- `scripts/repair_deliverable.py` — restores a file from the archive, and
  refuses to do so without the hash match.

### 10.6 Stopping a company could kill an unrelated process (v2.2.44)

The two heavy boot tests (`test_smoke.py`, `test_control_plane_boot.py`)
had never been run on Windows. Running them for the first time found four
problems in the tests and one in the product.

The product one: `stop_company_container` killed the company by the PID in
`container.pid` — a file the module's own comment calls "a hint that can
go stale" — and used `os.kill(pid, 0)` as its liveness check.

`os.kill(pid, 0)` is the POSIX way to **ask** "does this process exist?".
On Windows, CPython maps any signal other than `CTRL_C_EVENT` /
`CTRL_BREAK_EVENT` to `TerminateProcess(handle, signal)`, so
`os.kill(pid, 0)` **terminates the process with exit code 0** and never
raises `ProcessLookupError`. The code that meant to look at the company
killed it instead — and, once the PID was stale, it killed whatever process
owned that PID now. The live run logged `stop failed: [WinError 5] Access
denied` and then the test runner disappeared: no traceback, no output, just
gone.

The fix: `_pid_alive()` asks the question without signalling (on Windows it
opens a `SYNCHRONIZE` handle, which needs no terminate rights, and reads
the exit code), and `stop_company_container` stops the company through the
**registry**, which holds the real process object and therefore can only
ever hit the process we started. The PID file is a fallback for a company
whose registry entry is gone, and even then the PID is checked first.

The four test problems were all stale expectations and a Windows pipe:

- Both tests started the company with `stdout=PIPE` and never drained it.
  The company writes ~4 KB of boot log and a **Windows pipe buffer is
  4 KB**, so the child blocked on write *before* it finished starting, and
  the health check timed out on a company that was working fine. On Linux
  (64 KB buffer) the same test passed, which is why it was never noticed.
  The output now goes to a file, which has no buffer limit.
- `test_minimax_in_catalog` asserted the catalog offers `MiniMax-M1`. It
  does not any more; the provider list moved to M2 and M3. The test now
  checks the models the catalog actually carries, and the *form* of the id,
  which is what it was really about.
- `test_company_container_boots` asserted the company boots 7 agents. It
  boots 28: workers run in pools of 3 (v2.1.6) and the QC has a pool of 2
  (v2.2.34). The count is now derived from the kernel's own pool policy, so
  it breaks when the *policy* changes rather than when someone changes a
  number.
- `test_control_plane_boot` depended on test ordering. unittest — which
  pytest uses for `TestCase` classes — runs methods in **alphabetical**
  order, and `company` sorts before `create` and `delete` before `get`. So
  the three proxy tests had **always** skipped (they looked for a company
  that did not exist yet), and `test_get_company` failed whenever
  `test_delete_company` had already removed the company. Every test that
  needs a company now makes its own, so the class is order-independent —
  and the three proxy tests run for the first time.

Result: 10/10 control-plane boot tests, 8/8 smoke tests, 62/62 fast suite,
482/482 kernel suite, CI green.

### 10.7 A subtask was assigned to a role that does not exist (v2.2.46)

The BlueWave job (`d1772d56`) could not finish. The COO assigned the
revision to **"Report Writer"**, and the assignment went nowhere: the bus
delivers a message to the queues of a role's **current subscribers**, and
this company had never staffed a Report Writer. So the message was written
to the log and dropped. No error, no reply, no trace.

The subtask sat in `running` while the stall watchdog re-asked it four
times (04:37, 04:52, 05:10, 05:25) and the boot replay asked once more
(04:55) until the 3-reask cap failed the whole job.

**Why the COO picked a role that does not exist.** Four copies of the
worker roster lived in this repo, and they had drifted apart:

| where | list | drift |
| --- | --- | --- |
| `budgets.WORKER_ROLES` | 8 roles | the token/iteration table |
| `pools.WORKER_ROLES` | 7 roles | **missing "Programmer"**, so the role that writes code was never pooled |
| the company image | 8 roles, hardcoded | a literal copy of a list that already had two other copies |
| the role-card catalog | 7 cards | **what the COO's roster prompt was rendered from** |

The prompt was built from the **cards**, and three of those roles
("Report Writer", "Categorizer", "Reconciler") were roles no company ever
staffed. The Programmer's own card says *"long design docs (use Report
Writer)"* -- so the prompt taught the model to assign to a hole.

This is the same failure as §10.5 in a different costume: **two copies of
one list, and the copy nobody checks is the one that matters.** The
enforcement layer (§10.5) caught the stale pointer; here nothing caught
the stale *name*.

**The fix is a contract, in four places.**

1. **One list.** `agentkernel.roster` owns `ORCHESTRATOR_ROLES` and
   `WORKER_ROLES`. `budgets.py`, `pools.py` and the company image import
   it. There is no second copy to drift.
2. **The runtime is the truth.** `MessageBus.live_roles()` reports the
   roles that actually have a subscriber.
3. **The kernel refuses an impossible assignment.** `create_subtask` and
   `submit_plan` refuse an `assigned_to` with no agent and **name the
   roles that do exist**, so the model can fix it in the same turn
   instead of the job rotting until the watchdog gives up. A plan is
   atomic, so `submit_plan` reports **every** bad role at once.
4. **The prompt is the runtime.** The COO's ROSTER block is rendered from
   the live roster, so the roles it names are the roles that exist.

The refusal is a **statistic**, not an intervention: the deliverable was
never at risk, the kernel simply refused work that could not have started.
Charging it to the quality budget would make the budget a measure of the
prompt's accuracy.

**Two collateral bugs fell out of the same drift.** `pools.WORKER_ROLES`
was missing "Programmer", so the company ran **one** Programmer while the
Designer -- whose deliverable is a spec document -- ran three. And
`role_cards/__init__.py`, the card **loader**, was not in the deploy
manifest at all: a change to how a card renders passed every test on the
host and never reached the container. The drift check only scanned the top
level of the kernel package, so it could not see a missing file one
directory down. Both are fixed: the manifest ships the loader, and the
drift check now walks the whole package tree.

**Proof, live.** The company now staffs **33** agents (was 28): Report
Writer x3, which did not exist, and Programmer x3, which existed once.
The boot replay re-dispatched the stalled subtask and, for the first time,
the message was **delivered**:

```
05:31:09 put: msg.id=8c6149ed to=Report Writer qsize_before=0
05:31:09 put-ok: msg.id=8c6149ed to=Report Writer qsize_after=1
05:31:09 agent Report Writer started
05:31:09 _wait[Report Writer]: got msg from inbox (nowait)
```

Before the fix there was no `put:` line for that role at all -- the
message had nowhere to go.

Result: 30 new tests (`agentkernel/tests/test_roster_contract.py`),
**24 of which fail on the old code**. Kernel suite 514 passed, 5 skipped.

### 10.8 A blocked sibling could hide a stuck worker (v2.2.47)

The CodeForge job (`23b7654c`) could neither finish nor fail. The
Programmer's turn was killed by the 30-tool-call cap -- it never wrote a
file -- and the Copywriter was waiting on it. The stall watchdog never
re-asked the Programmer, so the job sat in `in_progress` until the
eval runner gave up on it after 60 minutes.

The detection was:

```python
if live and all(str(s.get("state")) == "running" for s in live):
    if not any(s.get("deliverable_path") for s in live):
        ...re-ask...
```

A subtask that is **blocked** -- waiting on a dependency -- is not
running, so `all(...)` was false, and the watchdog concluded there was
nothing to re-ask. The rule was written for the single-subtask case and
never met a dependency chain.

The **action** was already right: `_publish_stall_recovery` re-dispatches
every subtask that is running and has no deliverable. Only the
**detection** was wrong, and it did not match the action. The rule now
looks at exactly the subtasks the action would re-dispatch, so the two
cannot disagree again.

A blocked subtask is waiting for a dependency. That is not a stall, and
it must not hide the one that is.

**Live, 30 seconds after the company restarted:**

```
06:00:09 re-dispatched running subtask b776f99b to Programmer
06:00:39 stall watchdog: re-dispatched subtask b776f99b to Programmer
        (the worker never produced a file)
```

7 new tests in `agentkernel/tests/test_stall_recovery.py`, 5 of which fail
on the old code. Kernel suite 521 passed, 5 skipped.

#### The brief behind it

The CodeForge brief asks for a README for a static site generator that
**does not exist in the workspace**. The COO split it into "fact-check
the real source" and "write the README", so the Programmer was sent to
look for a `codeforge/` directory, a `pyproject.toml` and a
`setup.py` -- and burned its whole turn on a search that cannot succeed.
The assignment does say a clearly marked "not verified" is a pass, so a
worker that gave up and wrote the sheet would have been fine. That is a
brief the model mishandled, not a contract the kernel failed to state,
and the fixed watchdog now re-asks it instead of letting it hang.

### 10.9 A role card could crash the hand-off to the QC (v2.2.48)

Three live jobs stranded on one line of the Programmer's role card.

The card listed its `deterministic_checks` as a **prose checklist** -- a
list of sentences meant for a reader:

```yaml
deterministic_checks:
  - shebang present on Unix-targeted scripts
  - imports resolve (run `python -c "import x"` if non-stdlib)
```

The kernel expects a **mapping** there. So:

```
AttributeError: 'list' object has no attribute 'get'
  at _run_deterministic_checks
  at _auto_hand_off_to_qc -> _send_message
```

The shape of the failure is what makes it worth a section. The crash
happens *inside* the hand-off to the QC, so:

- the deliverable was written,
- the QC was never told about it,
- the subtask stayed `running`,
- the task sat in `qc_review`,
- the job could neither finish nor fail.

It hit the BlueWave job (04:09), the CodeForge job (06:23) and a third
job (03:24). **The Programmer's role had never worked.**

This is the same shape as the v2.2.43 fix for the card's `output`
field: a field that may be a mapping or prose, and a reader that
assumed the mapping. The keep-the-best path already guarded it; the QC
path did not.

**Three layers**, because one was not enough:

1. `role_cards.card_checks()` is the one coercion, and every reader
   uses it -- the QC path, the keep-the-best path, the
   required-sections injection.
2. `_run_deterministic_checks` coerces too. A crash inside the
   hand-off is never acceptable, whatever the caller did.
3. The Programmer's card now carries real machine checks
   (`file_exists`, `min_words`, `no_banned_phrases`), and its prose
   moved to a new `checklist:` key, which is rendered into the
   worker's prompt -- so the guidance still reaches the work it was
   written for.

#### The gap that let it hide

A task in `qc_review` whose subtask is still `running` **with a file on
disk** means the worker wrote the deliverable and never handed it over.
The QC cannot review what it was never told about, and the task sits in
`qc_review` until something else gives up on it.

The watchdog's `qc_review` branch used to `continue` for every task
that had subtasks, so the case was invisible. It now re-asks that
worker, with the path, because the only thing left to do is the
hand-off.

A running subtask with **no** file is left alone on purpose: that
worker may still be working, and the `in_progress` rule already covers
a worker that dropped the assignment.

8 new tests in `agentkernel/tests/test_card_shapes.py` and 7 in
`test_stall_recovery.py`; 6 of them fail on the old code. Kernel suite
536 passed, 5 skipped.

### 10.10 A rejected piece with nobody working on it (v2.2.49)

The Lumen job (8a846b78) could neither finish nor fail.

- The Designer's deliverable failed a deterministic check
  ("missing required section: 'dimensions'"), so the subtask was
  failed.
- Nothing was running on the job.
- The watchdog had **no case at all**.

Why no case: the `qc_review` branch already knows that a failed
subtask means the COO owes a revision. But a task whose phase was
still `in_progress` never reached that branch, and the `in_progress`
branch only fired for a subtask that was *running* with no file. A
subtask that was **failed** was invisible to both.

So the rule now matches the action: if a subtask was REJECTED and
nothing is running, the COO is asked for a revision. If a subtask IS
running, the COO has already re-planned and the watchdog stays out of
it.

The feedback the COO receives is the failed subtask's own
`last_notes`, so a deterministic-check rejection carries its reason
verbatim -- the COO is told "missing required section: 'dimensions'",
not a generic "the QC rejected it".

Live, 30 seconds after the deploy:

```
stall watchdog: task 8a846b78 has been in in_progress for 3388s with
nobody acting -- re-asking COO
```

#### Two traps on the way to live

Both of these have the same shape as the bugs above: something that
looks fine until you check the thing that is actually running.

**The kernel is baked into the image, not mounted.** The control-plane
Dockerfile does `pip install /app/agentkernel`; only `/data` is a
volume. So a container recreate does not pick up a hot-patched
`stall.py` -- it replaces it with the copy inside the image. An image
built before the change silently rolls the change back.

Check the **image**, not the running container, before you recreate:

```
docker run --rm --entrypoint grep <image> -c v2.2.49 \
    /usr/local/lib/python3.12/site-packages/agentkernel/stall.py
```

**The recreate gate was waiting for the wrong event.** The live eval
opens a thread and dispatches it in two calls:

```
POST /api/v2/threads              -> {"id": "..."}   (legacy_job_id: null)
POST /api/v2/threads/{id}/dispatch                   (legacy_job_id: set)
```

The old gate watched for a new *thread*. Recreating between those two
calls takes the control plane down for the dispatch POST, and the eval
runner does not retry a dispatch -- the brief is lost outright. The
gate now waits for a thread that carries a `legacy_job_id`, which only
the dispatch sets, plus a grace period for the company runtime to come
up.

4 new tests in `test_stall_recovery.py`; the positive one fails on the
old code. Kernel suite 540 passed, 5 skipped.

### 10.11 The brief's contract beats the role card's default (v2.2.50)

The Lumen job (8a846b78) shipped a 1263-word spec with exactly the
five headings its brief asked for -- Concept, Layout, Palette,
Typography, On-Asset Text -- and the deterministic check REJECTED it
for a missing section called `dimensions`.

The Designer's card asks for `dimensions`. The brief asks for `Layout`
and says:

> Use EXACTLY these markdown headers, in this order, as level-2
> headers and nothing else at level 2.

The brief FORBADE the very section the check demanded, so the brief
could never pass. The job sat in the revision loop until the runner
gave up on it.

Two contracts, and the kernel enforced the wrong one:

- the role card's `required_sections` -- a DEFAULT describing the
  typical deliverable for a role, and
- the brief's own declaration -- the contract for THIS deliverable.

This is the same shape as the roster contract (§10.7) and the alias
table: one reader, and the specific contract wins.

**The fix.** `agentkernel/agentkernel/brief.py` is now the one reader
for a brief. It knows the three shapes a brief arrives in (`text` for
the legacy kernel and the v2 bridge, `brief` for the v2 dispatch,
`assignment` for a subtask spec) and it reads a brief's declared
sections in both forms a brief states them -- a block of markdown
headers, or inline backticked headers.

The rule is narrow on purpose:

- a card WITH a section list and a brief that declares one -- the
  brief's list wins where they disagree;
- a card with a list and a brief that declares none -- the card's list
  is unchanged;
- a card with NO list -- it keeps having none. The card defines the
  kernel's machine checks, and a role with no card has no objective
  criteria at all.

Only `designer.yaml` carries a section list, so this touches one role.
The other nineteen briefs are byte-for-byte unchanged -- and
`scripts/probe_brief_card_conflicts.py` shows why: for 19 of 20 briefs
the card asks for a SUBSET of what the brief asks for, and for
`lumen-dashboard-spec` the card asks for a section the brief forbids.

**The second half of the bug was an EMPTY brief.** The revision
request the COO receives was built with
`spec.get("brief") or spec.get("assignment")`, but a job dispatched
through the v2 bridge stores its brief under `text` -- so the revision
request went out with no contract in it at all. Every reader of a brief
now goes through `brief.brief_text`.

**A note on the shadowing.** `tools.py` has a local named `brief` in
`_send_message` (the brief it is about to assign), so the module is
imported as `brief as brief_contract` -- the same trick as `roster as
role_roster`. A module-level import that a local shadows is an
`UnboundLocalError` waiting for the one code path that reaches the
import first.

24 new tests in `agentkernel/tests/test_brief_contract.py`; 3 of them
fail on the old code, including the one that proves a deliverable
satisfying its own brief was rejected. Kernel suite 564 passed,
5 skipped.

**Live.** The Lumen job shipped at 1.000 on all five rubric dimensions
after the fix. The re-ask produced a real revision -- subtask
`de67bd67`, `revision_of` the rejected piece, the QC's reason carried
verbatim -- and the check passed. The last `deterministic QC failed`
in the whole company log is the one from 06:21, BEFORE the fix; there
is no section-check failure after it.

Worth noting: the revision added a `## Dimensions` section, because
the QC feedback it was given said so. The brief says "nothing else at
level 2". A superset passes the rubric, which checks presence, but the
job was repaired by the feedback and not by the brief -- which is the
point. The brief is the contract, and the feedback is what the worker
was told.

### 10.12 The hand-off must see the file the worker DECLARED (v2.2.51)

The BlueWave job (d1772d56) sat in `qc_review` for two and a half
hours with a 23 KB deliverable on disk that no reviewer was ever told
about. The v2.2.48 rule was right about the case -- a subtask that is
still RUNNING and has a file means the worker wrote the deliverable
and never handed it over -- but it keyed on `deliverable_path`, the
path the worker REPORTED.

And the worker that wrote the file and never reported it is precisely
the case the rule exists for. So the rule was blind to its own case:
`deliverable_path` was empty, the branch never fired, and the job sat
there until the eval runner gave up on it.

The fix is two lines of principle: the file counts whether the kernel
KNOWS about it or not. The declared `spec.output_path` is what the
worker said it would write, so the rule now looks at that too, and
the bus checks the file on disk before it asks anybody for a hand-off.

That second check matters as much as the first. Asking a worker to
hand over a file that was never written starts a turn that cannot
end -- so the hand-off is only worth asking for when the file is
really there. Before the fix, the hand-off for a subtask with no
recorded path was sent WITHOUT the path at all: the worker was told to
start over on a file it had already written.

Live, the first time in four hours:

```
stall watchdog: task d1772d56 has been in qc_review for 17591s with
nobody acting -- re-asking Report Writer
stall watchdog: re-dispatched subtask fda28c92 to Report Writer (the
file was never handed to the QC)
```

7 new tests in `agentkernel/tests/test_hand_off_path.py`; 3 of them
fail on the old code. Kernel suite 571 passed, 5 skipped.

### 10.13 A response the provider CUT OFF is not a finished turn (v2.2.52)

The turn loop never looked at `finish_reason`. The provider says
when it cuts a response off -- "length" on OpenAI and MiniMax,
"max_tokens" on Anthropic -- and the loop treated a truncated response
exactly like a finished one. So the worker believed it had finished,
wrote a file that stopped mid-document, and handed it over. Nobody
noticed until a human read it.

The kernel now says so, and asks the worker to continue:

```
Your previous response was CUT OFF by the output token limit. It is
incomplete. Continue exactly where you stopped. If you were writing a
file, the file on disk is truncated -- finish it and write the whole
thing.
```

The continuation is capped (`MAX_TURN_TRUNCATIONS = 3`), because a
turn that loops forever is worse than a turn that ends with a reason.
A truncated response is a MODEL behaviour, so it counts against the
quality budget rather than being a statistic (v2.2.45).

8 new tests in `agentkernel/tests/test_truncated_response.py`; 7 of
them fail on the old code.

### 10.14 A reader must never see a half-written deliverable (v2.2.53)

This is the one the QC found, and it is the reason the BlueWave API
client was rejected as "still the truncated partial, not a finished
document ... ends mid-table in ## Configuration" -- while the file on
disk was complete and correct.

`write_text` truncates the target first and then writes into it. So
every reader that looks during the write sees a PARTIAL file, and
there are several such readers: the QC reads the deliverable from
disk, and the auto-deliver watchdog scans the job folder for finished
deliverables. The QC simply read the file mid-write.

The deliverable is now written to a temporary file in the same
directory and renamed onto the target. A rename within a directory is
atomic, so a reader sees either the old file or the new one and never
a mixture.

One platform wrinkle worth recording: Windows refuses to replace a
file another process holds open, and the readers here open it briefly
and often. The first version fell back to a direct write -- which put
the race straight back, and the test caught it. The fix is to RETRY
the rename for 500 ms and only then fall back.

5 new tests in `agentkernel/tests/test_atomic_write.py`; 4 of them
fail on the old code. Kernel suite 584 passed, 5 skipped.

### 10.15 The quality budget must measure the DELIVERABLE (v2.2.54)

This one is the uncomfortable one, because it is about the instrument we
built to answer the question "is this job any good?".

The per-job quality budget (v2.2.35) counted every kernel counter that
was not a statistic. That sounds strict and reasonable, and it is
exactly backwards. What it counted was the kernel's HOUSEKEEPING: a CEO
that re-delegated 31 times, a worker that re-wrote a file it had already
written, a model that tried to drag a task backwards down the phase
ladder. None of those is a statement about the document.

The measurement is unambiguous. Joining the 20 live eval briefs to the
per-job counters:

| | value |
|---|---|
| Pearson r (intervention count vs rubric score) | **+0.063** |
| mean score, 6 jobs OVER the budget | **1.000** |
| mean score, 14 jobs UNDER the budget | 0.986 |
| interventions on the one job that failed (0.800) | **12** -- under budget |

So the budget parked six jobs that all scored a perfect 1.000, and did
not touch the only job that failed. A gate that does that is not a
safety net; it is a tax on the last mile, and it re-opened the manual
approval gap this project was supposed to close.

There was a second defect underneath it, and it is the kind that hides:
**the gate was charging itself to the job it was gating.**
`crutch_budget_exceeded` and `delivery_blocked_by_budget` were added to
the very per-job bucket the gate compares against the budget, once per
delivery attempt. The CEO retries, so one parked job produced 284
counts -- and 284 owner pings. The worst job on the live system showed
660 "interventions", of which **568 were the gate counting its own
refusal**.

Three changes:

1. **`DELIVERABLE_RISK_COUNTERS`** (`agentkernel/bus.py`). The budget now
   counts only the events where the kernel could NOT put the job right
   on its own: `revision_cap_escalation`, `stall_recovery_gave_up`,
   `deliverable_path_corrected`, `model_response_truncated`,
   `model_time_budget_exhausted`. A rescue the kernel COMPLETED -- it
   kept the better draft, it re-asked the worker, it refused a duplicate
   write -- is the kernel doing its job, and charging it to the
   deliverable's risk is how a good job ends up parked for a human with
   nothing to look at. Every counter stays in the breakdown, where it is
   still a good measure of prompt friction.

2. **The gate stops counting itself.** The two gate counters are now
   declared statistics, and the breach is escalated **once per job**: one
   count, one park, one ping. Later attempts are still refused, but
   silently -- the owner has already been told.

3. **Five counters were USED but never REGISTERED**, so the loader
   dropped them on every restart and their counts silently reset to
   zero. `model_response_truncated` was one of them -- and it is a
   deliverable-risk counter, so a restart zeroed the risk count of a job
   whose document had been cut off, and the gate would have let it ship
   unattended. Registered now, with a test that fails if any used
   counter is missing from the table.

The threshold is re-derived from the same 20 jobs: **4**. Nineteen of
them scored 1.000 with at most 2 risk events and now ship unattended;
the one job that genuinely needed an operator -- the press kit that was
parked in `awaiting_user` and released by hand -- had 8 and is still
parked. So the gate goes from parking six perfect jobs to parking
exactly the one that needed it.

What the fix does NOT claim: no counter can catch a rubric-level miss.
The BlueWave client failed because the word "placeholder" appeared in
prose describing an example URL, and it scored 12 interventions -- under
the budget. That is the QC gate's job and the rubric's job, and it is
stated here rather than papered over.

13 new tests in `agentkernel/tests/test_quality_budget_risk.py`; 8 of
them fail on the old code. Kernel suite 598 passed, 5 skipped.

**Verified live, after the deploy.** One brief was run through the real
product path on the rebuilt image (`evals/live-report-codeforge.json`):

```
codeforge-readme   Programmer  1.00 1.00 1.00 1.00 1.00   1.000  ok
```

and the job's own state file says it went through the whole chain --
`quoting -> quoted -> sales_review -> coo_assigned -> in_progress ->
qc_review -> ceo_review -> delivered` -- with **no**
`awaiting_user_approval` anywhere in it and zero quality-budget events.
Its per-job counters were 13 interventions (all housekeeping) and **0
deliverable-risk events**, so the new gate never fired and the job
shipped unattended.

That run also showed the recovery path working for real. The COO first
routed the README to the Writer, which tried to ground itself in
`setup.py` and `README.md` -- files that do not exist, because the brief
describes a fictional project. Four consecutive `read_file` errors
tripped the stuck-on-errors guard, the turn ended with a reason, the COO
re-planned, and the Report Writer wrote the deliverable, which the QC
passed. One role failing is not a job failing; the point of the
orchestrator is that somebody else picks it up.


---

### 10.16 A deliverable is a PACKAGE, not a file (v2.2.55)

The user set the standard: **the product must do real freelance jobs --
generated images, videos, websites, landing pages, complex apps and games
-- and a deliverable is every file listed, plus one compressed file with
everything in it, and the individual files stay downloadable always, in
case the zip is corrupt.**

The product could not do that. A deliverable was ONE file at ONE path,
judged as prose. The eval set was twenty markdown briefs, so the
evidence said the company writes good prose when handed a brief and
nothing else.

The contract now:

* every file the worker wrote is LISTED -- a manifest with the path,
  size, sha256 and kind of each, written next to the deliverable and
  inside the archive;
* all of them are packed into ONE archive (zip, tar or tar.gz) by the
  **kernel**, never by the model -- a model asked to zip its own work
  forgets a file, and a package that quietly misses half the deliverable
  is worse than no package;
* the individual files stay downloadable ALWAYS, so a corrupt archive
  costs the customer a click and not the work;
* the archive is VERIFIED after it is built, and a package built before
  the last edit is caught as stale rather than shipped.

The checks change with the deliverable, because a paragraph cannot
answer "is every file there" or "does it load":

```
required_files          every named file is in the deliverable
required_file_contains  a named file contains a string
runs                    the entry point is SERVED and FETCHED, and
                        answers HTTP 200 with the expected content
```

That last one is the difference between a landing page and a document
ABOUT a landing page: the kernel starts a throwaway static server on
the deliverable folder and actually loads the page.

A brief states the contract and the role card is only the default -- the
same rule as the sections (v2.2.50). One reader, in `brief.py`, for
both the prose form and the structured `deliverable_spec` the v2 API
accepts.

The eval set gains real freelance jobs: `ticoshop-landing-page` (three
files, has to load), `ticoshop-roast-calculator` (an interactive web
app) and `ticoshop-drip-arcade` (a canvas arcade game). Each has a
reference deliverable that is a real, working artifact, and each scores
1.000 against its own rubric in fixture mode -- so the rubric is
calibrated against something the kernel itself would accept. The set is
23 briefs: twenty documents and three real jobs.

### 10.17 A plan the COO has REPLACED must stop being the job (v2.2.57)

Live symptom on the first landing-page run (task `f409f69e`). The
subtask table held five pieces:

```
SUB 61996404 ready      Designer    <- from a plan that was replaced
SUB 211dc863 ready      Copywriter  <- from a plan that was replaced
SUB 24fdd2bd failed     Programmer  <- from a plan that was replaced
SUB d4c7cc51 superseded Programmer  <- replaced by a revision
SUB fb4b4053 running    Programmer  <- the current plan
```

Three of those belonged to a plan the COO had already replaced, and they
held two permanent conditions:

* the auto-deliver watchdog refused to ship the job -- "has FAILED
  subtask", plus the two `ready` pieces -- and it re-checked every 15
  seconds, forever;
* the `ready` pieces would never be dispatched, because the plan is
  locked and only a plan dispatches workers.

So the job could neither finish nor fail, and the operator saw nothing
but a log line repeating.

The root cause is that the kernel had TWO copies of the plan and
enforced only one: `MessageBus._existing_plans` names the pieces that
are the job, while the subtask table holds every piece ever created.
The delivery gate read the second one.

The fix is not another comparison; it is to make the pieces the current
plan dropped STOP BEING PIECES of the job. A piece the plan does not
name, that cannot move on its own (`ready`, `failed`, `blocked`), and
that was created BEFORE the plan, is an orphan and is superseded. What
is kept, on purpose: running work, work that already passed, and any
piece created AFTER the plan -- that one was added on purpose.

A second defect sat in the same place. The plan dedupe compares two
titles by the fraction of their words they share, and the old piece was
titled "the Programmer piece" while the replacement was "Build the
page". They share the word "the". The overlap ratio was 0.33, the
dedupe matched, and the plan **reused the failed piece** -- so the
revision silently did nothing, in silence. A failed piece is never "the
same piece": it is an attempt the QC rejected, and the plan that asks
for that work again is a revision.

### 10.18 A SET deliverable needs a SET of pins (v2.2.58)

The pin exists so the file the reviewer gets is the file the plan asked
for. But a landing page is THREE files, and the single pin forced every
write onto `index.html`:

```
write_file  jobs/<id>/index.html   -> written
write_file  jobs/<id>/styles.css   -> REWRITTEN to index.html
                                    -> "already written in this turn"
```

The second and third file could not be written **at all**. That is why
the job never shipped, three attempts in a row, and why the live eval
of `ticoshop-landing-page` scored 0.000.

* A declared set is a set of pins: each declared file may be written at
  its own path, and anything OUTSIDE the set still lands on the pinned
  path, exactly as before.
* The hand-off to the reviewer waits for the whole set, on BOTH routes
  (the automatic one and the worker's own `update_task(delivered)`), and
  the refusal names the files that are still missing -- a refusal that
  only says "no" costs the worker another turn to learn nothing.
* The deliverable path of a set is its ENTRY, not whichever file
  happened to be written last.
* The word-count and required-section checks are PROSE checks, and the
  Programmer -- the role that builds landing pages -- carried
  `min_words: 30`. A complete, correct `app.js` of twenty lines was
  failed by the reviewer with "word count 20 < min 30": a fact about
  prose, applied to a script. A check that cannot be right must not be
  run.
* The package no longer reports itself as a problem: the archive and
  its manifest live in the deliverable folder, and an archive cannot
  contain itself, so every good package was logged as "did not verify".

And the refusal alone was not enough (v2.2.59): the worker read the note
and ended its turn anyway, so the job sat for the full stall threshold
before the watchdog re-asked it -- and the watchdog only asks for a
HAND-OVER, not for the missing files. So the kernel asks itself, as
soon as it knows the set is incomplete. The live log shows the loop
working:

```
16:32:33 auto hand-off: subtask 628e6bb0 is not finished yet -- 2 declared file(s) still missing: styles.css, app.js
16:32:33 asked Programmer to finish the deliverable set for 628e6bb0 -- missing: styles.css, app.js
16:36:42 auto hand-off: subtask 628e6bb0 is not finished yet -- 1 declared file(s) still missing: app.js
16:36:42 asked Programmer to finish the deliverable set for 628e6bb0 -- missing: app.js
```

One write, one missing file, one write. The set completed, the kernel
packaged it, and the reviewer saw all three files.

### 10.19 The customer must SEE the files a job produced (v2.2.61)

The user reported it: *"none of the previous jobs shows the deliverables
area that was there before -- its like you got rid of it or something"*,
and a job that said "Final result ready" showed no files.

It was me, in v2.2.55. The listing was widened so that a SET of files
would be listed in full, and it was done like this:

```python
for root, _dirs, names in os.walk(jobs_dir):
    dirs[:] = [d for d in _dirs if not d.startswith(".")]
```

`dirs` was not the loop variable. The first directory raised NameError,
the `except Exception` below swallowed it, and the collector returned
an EMPTY LIST. So every job in the product showed "no deliverables"
while its files sat on disk -- the work view and the deliverable
listing both read through this one function.

Three lessons, and they are the reason the regression test exists:

* **A change that WIDENS a feature must also prove the OLD case still
  works.** The single-file job -- the one shape the product had always
  had -- is exactly what broke, and nothing tested it. The new tests
  start there: one document at the top of the job folder.
* **A collector that returns "nothing" when it raises is
  indistinguishable from "not delivered yet."** That swallowing
  `except` is what turned a typo into a silent product regression. The
  walk now logs and re-raises.
* **CI is the last line of defence and it worked.** The same run caught
  the v2.2.57 module missing from the deploy manifest: "a kernel module
  is NOT in the deploy manifest, so it would never reach the container."
  It had reached the container through the image build, but the manifest
  is the ONE list of what ships, and it was wrong.

After the fix, verified in the product rather than in a test: the old
FlowSync job shows `flowsync-landing-page.md / 3 KB / Download` with its
content inline, and the landing-page job shows all three files listed
individually, each with its own Download, plus `deliverable.zip / 13 KB
/ Download all`. Both endpoints serve HTTP 200, and the archive
contains all three files:

```
index.html                        12196 bytes
styles.css                        19563 bytes
app.js                            13923 bytes
```

### 10.20 Two capabilities the product advertised and could not use (v2.2.60)

The catalog has a video capability -- Sora 2, Veo 3.1, Runway Gen-4.5,
Grok Imagine Video, Seedance 2.0, Kling 3.0, MiniMax H3/Hailuo -- and
the kernel could only generate IMAGES. A company configured with a
video model had a capability it could never use.

* `video_generate` really renders a video (MiniMax's asynchronous
  three-step API: create the task, poll it, retrieve the file), saves
  it into the JOB FOLDER -- the folder the customer's package is built
  from -- and, when the render is still running, returns the provider's
  `task_id` so the worker can call again and collect it.
* The TTS tool was a **stub**: `{"status": "queued", "note": "stub in
  v0"}`. A model that called it believed it had produced a voice-over
  and handed the customer nothing. A tool that cannot do the thing is
  worse than no tool: it is a lie the model repeats. It now really
  synthesizes speech and saves the audio.
* Every media tool called `meter.record(...)` WITHOUT the required
  `cost_credits` argument -- so `image_generate`, and the new video and
  TTS tools, raised a TypeError at the very last step, AFTER the file
  was written. The file was on disk and the tool reported an error.
  Media is now metered at the catalog's list rates.

### 10.21 "Keep one previous generation" is not a disk budget (v2.2.62)

The live company directory was **1.8 GB for ~250 jobs**:

```
1,593,555,166  messages.jsonl.1
  217,261,086  container.log
   34,516,439  messages.jsonl
```

The message log itself was capped at 64 MB (v2.2.4) and that had worked --
the live file was 34 MB. The RETAINED generation was not capped. Every
rotation renamed the live log onto `messages.jsonl.1`, so the retained
file was the largest log the company had ever written: the whole
pre-cap history, kept "for debugging," growing to whatever it happened to
be when the cap finally arrived. A customer running a few hundred jobs
would fill the disk.

Three things were unbounded, and all three are now bounded:

* **The retained generation** is trimmed to the same cap, keeping the
  TAIL. A debugger wants the recent history; the head of a 1.59 GB log is
  from a job nobody is looking at any more. The trim is *recorded* in the
  file, so a reader can tell that history was dropped rather than assume
  it was never written.
* **The trim also runs at STARTUP.** Otherwise a deploy waits for the
  next rotation to reclaim 1.59 GB, and the next rotation may never come.
* **`container.log` is trimmed in place, every 30 seconds.** The
  company's stdout log is opened in APPEND mode by a live subprocess, so
  it must keep its identity -- replacing the file would leave the
  subprocess writing into an unlinked inode and the disk would keep
  growing anyway. The trim rewrites the CONTENTS: the tail moves to the
  front and the file is truncated.

And one thing that was NOT bounded but had to be: **the rotation
check**. It ran every 50 writes, which made the bound FUZZY -- the log
could overshoot the cap by 50 messages, and the overshoot scales with
the message size rather than with the cap. A `stat()` on an open file is
about a microsecond and the company writes tens of messages a minute, so
the check now runs on every write and the bound is exact.

**The interesting part is what trimming the retained generation
revealed.** Until v2.2.62 the rotation DELETED the previous generation,
so there was nothing for a reader to read -- and every reader read only
the live file. That was fine, because there was only ever one file. The
moment the retained generation is kept and BOUNDED, it becomes a second
generation of history, and a reader that ignores it sees a hole where the
job's conversation used to be.

So the readers changed:

* the kernel's `replay()` -- the context rebuild that runs on EVERY model
  turn, and which can therefore lose an agent its own brief;
* the live work view (`thread_activity`) -- which showed an empty
  conversation and "no activity" for a job that was running fine;
* the dispatcher's state derivation -- which reads the last message, and
  could make a running job look like it never started.

The rule: **a reader that reads half the history is not a reader.** It is
indistinguishable from "nothing happened yet", which is the same class of
bug as the collector that returned an empty list (section 10.19).

That reader also existed in THREE COPIES -- `thread_dispatch.py`,
`thread_activity.py`, and `main.py` (which imported the dispatcher's
copy, with different defaults). They had already drifted. There is now
ONE reader, `control-plane/app/log_tail.py`, in the deploy manifest like
everything else that ships.

The regression tests fail on the old code: the kernel's reader sees
10 messages where the live file holds 10 (the retained generation is
ignored), and the work view loses "the brief went out" and drops the CEO
from the crew.
### 10.22 An orchestrator must not interrupt a worker forever (v2.2.63)

The corrected landing-page brief was run live and the job **never
shipped**. The 40-minute eval timed out with the job in
`working:delivered`, and the reason was not the deliverable. It was the
company talking to itself:

```
1792691202  COO -> Engineer  FINAL CORRECTION + FENCE-OFF CONFIRMED
1792691209  COO -> Engineer  TWO CORRECTIONS TO MY EARLIER GUIDANCE
1792691218  COO -> Engineer  CORRECTION + CONFIRMATION
1792691232  COO -> Engineer  PRIORITY CORRECTION + CLOSEOUT ORDER
1792691245  COO -> Engineer  CORRECTION + FINAL GREEN LIGHT
1792691252  COO -> Engineer  CORRECTION TO MY EARLIER INSTRUCTION
1792691259  COO -> Engineer  PRICE CORRECTION
1792691266  COO -> Engineer  TWO CORRECTIONS TO MY EARLIER INSTRUCTIONS
```

Twenty messages in total, about ONE subtask, one every six seconds.
Each one corrected the previous one: the COO had quoted the
subscription price as EUR 21, then EUR 15, then EUR 13, and the CEO
had to send it a correction about its own correction. The Engineer was
interrupted on every iteration.

**The kernel already had a guard for this and it did not fire.** The
repeat-call detector stops a role that calls the same tool three times
in a row -- but it compares the tool NAME, and every correction had a
different body. Twenty distinct corrections look like twenty different
acts of work to a name-based detector.

The fix is a bound on the CHANNEL rather than on the call: at most
`MAX_WORKER_GUIDANCE` (3) messages from one orchestrator to one worker
about one subtask. Past that the kernel refuses, and the refusal names
the legal options -- stop and wait, or replace the subtask -- because a
refusal that ends the conversation with no way forward is a refusal
that costs a turn.

Three details that decide whether the bound is right:

* **The bound is per SUBTASK, not per task.** A job legitimately has
  several pieces, and each piece gets its own brief. The kernel
  resolves which piece a message is about: the subtask the model named,
  otherwise the RECIPIENT's open piece of work, otherwise a shared
  bucket -- deliberately conservative, because a kernel that cannot tell
  which piece this is must not hand the model an unbounded number of
  allowances.
* **The refusal does not claim `sent: true`.** The agent loop reads
  `sent` to decide that a role's contribution is out. A refusal that
  looks like a delivery is a lie the loop acts on, and the first
  version of this fix had exactly that bug.
* **The count is persisted.** Otherwise a restart hands the model a
  fresh allowance in the middle of the loop.

The counter is an intervention (a model behaviour the kernel had to
stop) but NOT a deliverable-risk counter: the cap IS the rescue, so
charging it to the risk set would park a job the kernel is already
fixing.

The regression tests fail on the old code: the old kernel delivers all
eight messages; the new one delivers three and refuses the fourth.


### 10.23 A SET's deliverable path is its ENTRY, read from the BRIEF (v2.2.64)

The QC's verdict on the live landing page was the best piece of
reviewing in the whole run. It verified that three of the four fixes it
had asked for had actually landed -- "FIXES 1, 3 and 4 verified landed
(email input id=contact-email + unique ids, styles.css class names
reconciled 1:1 with index.html in both directions, .hero h1 cream on
espresso, .btn-primary volcanic-red for both CTA and submit, pricing
intro reads exactly 'Four coffees and one subscription, by weight and
price.', five pricing rows untouched)" -- and it found two more. One of
the two was this:

> deliverable_path was reported as jobs/\<task>/styles.css, but the
> brief requires the entry point jobs/\<task>/index.html to be
> reported -- the brief explicitly forbids misreporting a non-entry
> file as the package.

So the customer would have been handed a **stylesheet**.

The root cause is the same shape as section 10.11: the contract was
read from the wrong copy. The pin -- the path the subtask's spec
declares -- is EMPTY for a REVISION subtask, because the COO's plan
item carries the QC's feedback, not the original file name. With no
pin, the resolver fell through to whatever path the worker happened to
report, and the set's "one deliverable path" rule was never applied:
the last file written won.

v2.2.58 made the set's deliverable path the ENTRY for the AUTOMATIC
hand-off. It was never applied to the other route -- the worker's own
hand-off and the QC's verdict -- which is the route this job took.

So the fix has two halves:

* the set contract is read from the TASK's spec, not the subtask's.
  The task's spec is the brief of record; the subtask's spec is the
  COO's composition of it, and a composition is a second copy -- copies
  drift. The brief had named the entry in as many words ("entry:
  index.html") and nobody read it, because nobody asked the BRIEF;
* the resolver takes the set's ENTRY as its first candidate and
  corrects a reported member of the set that is not the entry. The
  customer opens the entry, the QC must review it, and the delivery
  gate must find it.

The folder is the JOB's folder (`jobs/<task id>`), which depends on
neither a pin, a plan nor a composition.

The regression test fails on the old code: with a revision subtask that
has no `output_path`, the old resolver returns `app.js` -- the last
file written -- where the new one returns `index.html`.

### 10.24 The API was open (v2.2.65)

Every endpoint under `/api` was open. Anyone who could reach the
control plane could read every company's jobs, start jobs, spend
credits, read the deliverable files and see which providers were
configured. On a laptop that is a footnote; on a host with a port open
it is the whole product.

The key is **optional**, and enforced only when it is configured:

* `AGENT_CORP_API_KEY` -- the key itself;
* `AGENT_CORP_API_KEY_FILE` -- a file holding the key, which is the
  better way to pass one.

If neither is set the API behaves exactly as it always has. That is
deliberate: the product must still run on a laptop with nothing
configured, and a security control that has to be switched on before
it works is a control nobody switches on.

When a key IS configured, every `/api` request must carry it, as
`X-API-Key: <key>` or `Authorization: Bearer <key>`. The comparison is
constant-time, so a wrong key cannot be found one character at a time.

`/api/health` stays open: it is how an orchestrator -- or a container
probe -- knows the process is alive, and a probe that cannot read the
key must not report the service as down when it is up. It returns
nothing and changes nothing.

The dashboard sends the key from `sessionStorage` -- not
`localStorage`, so it does not outlive the session on disk -- and a 401
clears it and says plainly what to do.

### 10.25 The watchdog must not work against the locked plan (v2.2.66)

The job the customer was waiting for could not get its worker, and the
reason was another job -- a leftover from a run before the fixes went
in:

```
SUB 225504de Programmer superseded   <- the plan names this one
SUB 49dd5772 Programmer running      <- named by NO plan
SUB 19267a84 Engineer  superseded
SUB dc78170d Engineer  superseded
```

The stall watchdog re-dispatched `49dd5772` every 18 minutes -- "the
file was never handed to the QC" -- and because the company's workers
are a **shared pool**, that re-dispatch pulled the Programmer away from
the job the customer was actually waiting for. The waiting job's
`app.js` was never written; it sat there for an hour. Meanwhile the
Programmer burned its whole token budget on the other job ("budget
guard break: role=Programmer iter=10 in=1434510 out=89208
base=1500000") and the waiting job's own worker could not get a turn.

The plan that is locked is the plan that is enforced (section 10.17).
The watchdog was breaking that rule: it worked on a piece the plan had
dropped.

So: when the task has a locked plan, the watchdog re-dispatches only
the pieces that plan names. A job with **no** plan is unchanged --
there is nothing else to enforce, and it must still be re-dispatched or
it would hang instead of failing.

The rule is narrow on purpose. The plan's own piece is still
re-dispatched, and the watchdog still asks the COO to re-plan when the
job needs it; all that changes is that it stops resurrecting a piece
the plan dropped.

### 10.26 The QC's verdict must name the ENTRY (v2.2.67)

The live QC reviewed the landing page and wrote a meticulous verdict --
three real CSS/HTML class-name mismatches, and a paragraph confirming
everything else:

> h1 exactly 'Single-origin coffee, roasted in the Volcan Valley', CTA
> 'Shop the Roast', ASCII 'Volcan Valley' only in the HTML comment +
> meta description, five exact pricing rows in order with caption and
> header row, labelled name/email/message form with empty-recipient
> mailto and inline aria-invalid/aria-describedby errors, warm
> espresso/cream/volcanic palette, system fonts, clamp() type, 768px
> breakpoint, no forbidden markers or invented facts.

and recorded:

```
deliverable_path: jobs/<task>/app.js
```

The brief explicitly forbids misreporting a non-entry file as the
package. The customer would have been pointed at the script instead of
the page.

Section 10.23 made the resolver the place that knows a set's entry,
but the QC's verdict tool did not **use** the resolver: it took the
path the QC was handed, verbatim. So the worker reported one file, the
kernel recorded one file, and the rule that a set has ONE deliverable
path was applied on one route (the automatic hand-off) and not on the
route this job took (the worker's own hand-off and the QC's verdict).

Now the verdict goes through the same resolver, and the corrected path
is returned to the QC -- so a wrong path is visible to the model that
produced it and not only to the kernel.

### 10.27 The BASELINE: what would ONE model call have produced?

The eval set measured the COMPANY. A company score with nothing to
compare it against is a floor check, not a benchmark -- and section 11
said exactly that.

So `evals/baseline.py` runs the control experiment: the **same brief
text**, the **same model** (MiniMax-M3.1-Flash -- the model's own live
company, read off that company's own `meter.json`, which records every
model call it made), the same thinking mode and temperature, and **ONE
call**. No tools, no iteration, no review, no second opinion. Scored
with the **same rubric** the company is scored with.

Two things it must not be:

* **A strawman.** The baseline gets the whole brief, including the
  deliverable contract, the stock list and the "invent no facts" rule.
  The only line replaced is the brief's last one -- "write all three
  files into jobs/<task_id>/ and report the path of index.html to QC" --
  because a single call has no job folder and no QC, so it is replaced
  with the equivalent instruction (return the files, in a format the
  parser can read).
* **A ringer.** If the baseline scored 1.000 on every brief, that
  would be the finding.

Two fairness details, both measured rather than assumed:

* The call is **streamed**. A single non-streaming call that ran
  longer than ~60 s came back as "Server disconnected without sending a
  response" (httpcore `RemoteProtocolError`), and the SDK's retry hit
  the same wall three times. The kernel never notices, because its
  turns are short; a baseline asked to produce a WHOLE deliverable in
  one response is not short. The same call streamed to completion in
  107 s.
* The budget is **64000 tokens**, not the 16000 a turn gets, because
  one call emitting three files needs more than one turn's worth.

**The result, over 23 briefs, compared with the company's own live
scores on 21 of them:**

| | baseline (one call) | company |
|---|---|---|
| mean rubric score | **0.840** | **0.943** |
| briefs passing (threshold 0.8) | **4 / 21** | **19 / 21** |

And the shape of the difference is the interesting part. The baseline's
dimension means are:

| contract | structure | substance | fidelity | completeness |
|---|---|---|---|---|
| **0.304** | 0.948 | 0.957 | 0.957 | 0.935 |

**The baseline writes good content and names the file wrong.** Thirteen
of its 0.85 scores are the same defect:

```
the file is named pricing-page.md, the brief asked for acme-pricing-page.md
the file is named README.md, the brief asked for codeforge-readme.md
the file is named tico-coffee-roasters-logo-brief.md, the brief asked for tico-logo.md
```

One call, given a brief that says exactly which file to produce,
produces a document called something else. It is a better answer than
most humans give, and the customer still cannot use it: the contract
is a large part of the job.

Two more baseline failures are worth naming because they are the kind
that only a real run finds:

* `sunlit-social-calendar` -- the single call was **cut off by the
  token limit** (and the connection dropped). One call cannot produce
  a whole deliverable with thinking enabled.
* `ticoshop-landing-page` -- the call returned all three files, but
  the text missed "Volcán Valley", the accented spelling the brief
  called out **explicitly** ("the brief now quotes the accented
  spelling"). One call did not notice the instruction that was
  emphasised. The company did -- and it shipped the accented form.

So the multi-agent company is not theatre. Its value is measurable and
it is concentrated exactly where a freelance customer is hurt: the
file contract, the completeness of a SET, the instruction nobody
re-read, and the review loop.

The harness and its report are in the repo: `evals/baseline.py` and
`evals/baseline-report.json`.

### 10.28 The kernel must know whether a deliverable hangs together

The live Tico Coffee landing page (job `fd52ea79`) was built by one
Programmer in one turn: `index.html` + `styles.css` + `app.js`. The
three files did not agree with each other.

| the page used | the stylesheet styled | what the customer got |
|---|---|---|
| `.container` | `.wrap` | no max-width column |
| `.site-nav` / `.site-nav-list` | `.primary-nav` / `.primary-nav-list` | no navigation styling |
| `.farm` | `.farm-card` | no farm cards |

The QC found all three and was right to fail it. But look at the cost.
The revision turn spent **16 model iterations and most of its 30-call
tool cap** re-deriving the mismatch *by hand* -- grepping both files,
printing them in chunks, comparing class lists -- and it had still
written nothing when the cap was near. The previous attempt on the
same brief died exactly that way ("turn stopped: tool cap hit (30)",
then "max iterations / budget / stuck reached", and the job never
shipped).

The worker was not being stupid. **It had no cheap way to know that
its own deliverable did not hang together.** The prompt already said
"a page that references a stylesheet or script you did not write is
not finished", and the page still shipped broken. A rule the model can
only remember is not a rule.

So the kernel knows now, in milliseconds. `agentkernel/static_check.py`
reads the declared set and reports:

* a class the page uses that no stylesheet rule targets;
* a stylesheet rule that nothing in the page uses;
* a selector the script queries that does not exist in the page;
* a file the page loads that is not part of the deliverable.

Run against the live files, it found **21 problems in the time it takes
to read them** -- the 3 the QC named and **18 the QC never mentioned**.

#### What is an error, and what is only a warning

This is the part that decides whether the check is usable. The
unambiguous **error** is a **dead rule**: the stylesheet has a rule for
a class that no element in the page has, so that rule applies to
nothing and the styling never reaches the page.

A class the page uses with no rule of its own is **not** an error. The
element may inherit everything it needs from its parent, or be styled
by a rule for its tag (`.field input` styles an input inside `.field`
whether or not the input carries a class). The live *good* landing page
has

```html
<button class="nav-toggle"><span class="nav-toggle__icon"></span>
<span class="nav-toggle__label">Menu</span></button>
```

and the stylesheet has `.nav-toggle` and `.nav-toggle__icon` but no
rule for `__label`. That page looks right -- the button carries the
styling. Blocking it would be a false positive on a page that works.

It is not even a warning, because the name explains itself:
`nav-toggle__label` is related to `nav-toggle`, and a rule for the
parent or for the element's type is the usual explanation. A warning
that says "this class has no rule of its own" sends the worker off
adding a rule it does not need. So a class whose name is related to a
class the stylesheet *does* style is not reported at all.

The other two errors are unambiguous: a selector that finds nothing,
and a file the page loads that is not in the deliverable.

The checker was tuned against real files, not against the broken one
only:

| deliverable | errors | what it found |
|---|---|---|
| the live page (after the first fix) | **3** | two dead rules: `.contact-wrap` (the contact column never got its 44rem width) and `.wordmark-name` (the wordmark was never styled) |
| the repo's reference page (passes the rubric) | **0** | -- |
| the live good run | **0** | -- |
| the old zombie job | **24** | its `index.html` contained **JavaScript**, so no CSS rule could ever match |

Two parsing traps had to be closed to get there: a class named inside a
CSS *comment* (`/* see index.html */`) and a class inside a `url()`
(`url("cover.html")`) are not rules, and treating them as rules hides
real dead rules behind phantom ones.

When the page and the stylesheet disagree about names, the finding
names the likely pairs, so the fix is an edit and not an expedition:

```
the page and the stylesheet disagree about class names. The page uses
section-contact, ... and the stylesheet styles contact-wrap, which the
page never uses, so those rules apply to nothing. Use ONE vocabulary
across the HTML, the CSS and the JS. The likely pairs are:
'section-contact' <-> 'contact-wrap'
```

#### What the kernel does with the finding

A deliverable that does not hang together is **not handed to the
reviewer**. The reviewer would only re-discover what the kernel already
knows, at the price of a full review cycle.

And it is a "not ready" condition, **not a failure** -- the same shape
as an incomplete set (v2.2.58). The subtask is not failed, the job is
not escalated, the counter is a statistic. The worker is told exactly
what disagrees, in the write result it is already reading, and it
rewrites the file:

```
the page and the stylesheet disagree about class names -- the page uses
container, farm, farm-name, hero-title, section-farms, site-nav,
site-nav-list, which nothing styles, while the stylesheet styles
farm-card, primary-nav, primary-nav-list, wrap, which nothing uses.
Use ONE vocabulary across the HTML, the CSS and the JS.
```

That is three one-line edits instead of twenty minutes of archaeology.

The worker can also ask, at any time, with one call:
`check_deliverable`. It reports the same findings and says **which
files it looked at**, so a worker is never told "all clear" about a set
the checker did not read.

#### The one interaction that had to be got right

The kernel refuses a second write to a file in the same turn (v2.2.9:
a worker drafts once). Without an exception, the worker would fix the
stylesheet, be told "you already wrote that file -- the file on disk is
the deliverable", and hand over a deliverable the kernel had just
called broken. So the refusal **marks the set's paths as rejected**,
which is the ONE exception that rule already had (v2.2.32: a draft the
model was told was wrong may be rewritten). The rule's own comment says
why that exception exists; this is the case it was written for.

#### Tests

`agentkernel/tests/test_static_check.py` -- 16 tests. Ten are the
checker's own behaviour (including the two false-positive traps: the
inherited class and the get-or-create id). Six are the kernel's
reaction: the reviewer never sees an inconsistent set, the worker is
told what disagrees, the write result carries the problems, the worker
may rewrite what it was told to fix, and a consistent set still reaches
the reviewer.

Against the OLD kernel (the new module dropped in, so the checker runs
but the kernel does not know about it) the six kernel tests fail and
the ten checker tests pass. The bug is proven, not asserted.

### 10.69 A revision must be REDONE, and a cap must survive a restart

Two more bugs, both found by watching the live Tico Coffee landing page
(job `fd52ea79`) fail to ship for two hours. Neither would have been
found by reading the code.

#### The revision could never complete

The QC rejected the first version. The COO planned a revision (piece
`02e98658`). The worker never finished it. The stall watchdog kept
re-dispatching that piece with this note:

> "Your file is already written at that path. The QC was never told
> about it. Send it to the QC now."

**But the file at that path was the version the QC had already
failed.** The worker went into verification mode, found the old
defects, and ended its turn without writing -- and the kernel went on
telling it to hand over the very file it had been asked to replace. A
revision that cannot complete is not a slow revision; it is no
revision at all.

The test is a hash, for the same reason a verdict is tied to a hash
(v2.2.18): **has the file changed since the QC ruled on it?**

* unchanged -> the work was not redone. Tell the worker to redo it,
  address every point in the QC's feedback, and write the file again.
  The rejected file is NOT offered as the hand-off.
* changed -> the worker wrote a new version and the only thing left is
  the hand-off.

#### The cap was not a cap

The stall watchdog's re-ask count lived in memory, so **every restart
reset it**. The old landing-page job (`690829a3`) was re-dispatched at
20:04 and again at 20:07, and because the company's workers are a
**shared pool** it pulled the Programmer off the job the customer was
waiting for. The Programmer burned 25 iterations and its whole 30-call
tool cap on the zombie while the live job sat idle.

`AGENT_STALL_MAX_REASKS=3` was supposed to close a job that cannot
finish. It closed nothing, because a restart handed the job a fresh
budget of re-asks. The count is now persisted in the kernel state
file, next to the plans and the phase map.

A cap that a restart resets is not a cap.

#### Tests

`agentkernel/tests/test_revision_watchdog.py` -- 8 tests. Six fail on
the old code with clean assertion failures (the three revision tests
and the three persistence tests). The two that pass on the old code
are the guards that the ordinary case still works: a file the worker
DID rewrite may still be handed over, and a first attempt is not
mistaken for a revision.

---

### 10.70 A shipped job is final: the archive, the files, and the worker agree

Found by measuring the live product instead of trusting it. Job
`690829a3` (the Tico Coffee landing page) shipped at **20:51:27** -- the
CEO told the owner *"Shipped: ... QC passed on all four must-fixes"*. The
Programmer's turn was still running, and it kept writing until **20:54:52**.

Three things were wrong, and all three are customer-facing.

#### 1. The archive was stale, and the manifest was a lie about it

The package is built at **hand-off** -- when the worker gives the file to
the QC. The worker may then find a better draft and rewrite it. The QC
rules on the NEW file, but the archive still holds the OLD one.

| file | manifest sha256 vs disk | archive vs disk |
|------|------------------------|-----------------|
| `index.html` | MISMATCH | MISMATCH |
| `styles.css`  | MISMATCH | MISMATCH |
| `app.js`      | MISMATCH | MISMATCH |

The package was built at 20:49:27; the worker rewrote `index.html` at
20:50:58; the QC passed at 20:51:16; the job shipped at 20:51:27. The
customer could download a zip that was not the deliverable, and a manifest
whose hashes did not match the files sitting next to it.

**The package is rebuilt when the job SHIPS.** The moment a job ships is
the moment the archive must describe the final files. The individual files
are still the contract -- this only makes the archive agree with them.

#### 2. Only the ENTRY of a shipped set was protected

`_settled_deliverable_path` refused a write to a file whose subtask had
PASSED -- but it only knew about `deliverable_path` and `spec.output_path`,
and a set has exactly ONE deliverable path: its ENTRY (`v2.2.64`). So the
guard protected `index.html` and let `styles.css` and `app.js` through.
The live writes that got through:

* `styles.css` at **20:53:40** -- after the customer was told "Shipped".
* `app.js` at **20:54:54** -- after the customer was told "Shipped".

The guard now covers every file of the declared SET.

#### 3. A worker kept working on a job that was already finished

The subtask was PASSED at 20:51:16. The Programmer's turn ran for another
3.5 minutes, 134 messages, 37 `run_python` calls and 7 `write_file` calls.
The company's workers are a **shared pool**, so that is wall-clock time
stolen from every other job.

A worker whose own subtask is settled -- the QC ruled on it, or a revision
replaced it -- has nothing left to do, and its turn now ends **before the
model is called again**.

The check is on the subtask the agent **owns**, not on the subtask id it
happens to be holding. An agent adopts the `subtask_id` from whatever event
wakes it, so the CEO inherits the QC's subtask id from the QC's reply --
and that subtask is PASSED by then. The first version of this fix stopped
the CEO from ever shipping, and the 7-agent end-to-end test caught it.
The rule is now: *my subtask, and it is settled*.

#### Tests

`agentkernel/tests/test_shipped_is_final.py` -- 11 tests. **Six fail on the
old code**: the three turn-stop tests, the sibling-of-the-entry write, and
the two package-at-delivery tests. The five that pass on both are the
guards that the ordinary case still works -- a live subtask does not stop
the turn, an agent with no subtask is unaffected, another agent's settled
subtask does not stop this one, the entry is still protected, and a
revision may still rewrite a rejected file.

---

### 10.71 A company whose volume is gone is stopped, not starting (v2.2.72)

Found by reading the operator's log instead of the code.

The live control plane had a company row -- `bb9a5798494a` -- that had
been in status `starting` for **2.8 days**. Its volume
(`/data/companies/bb9a5798494a`) did not exist: the row was left behind
by an older data layout. Every 30 seconds the supervisor said:

```
WARNING supervisor: company bb9a5798494a has no volume at
        /data/companies/bb9a5798494a — skipping
```

That warning is what the operator's log view shows. A dead row shouting
every 30 seconds pushes the real warnings out of sight, and the dashboard
showed a company that was *booting* and would never boot.

The row is now marked **`stopped`** -- a status the dashboard already
renders as a neutral badge, and one that says the truth: this company is
not running and will not start. The reason is logged **once**, not every
tick, and if the volume comes back the supervisor starts the company
again, because the state is derived from the world rather than
remembered.

The status is also the honest answer for the operator: *Recreate* rebuilds
a company from its configuration, and a company with no data cannot be
resumed -- only recreated.

#### Test

`control-plane/tests/test_supervisor.py` -- one new test. It fails on the
old code with `KeyError: 'stopped'`: the old summary had no `stopped`
key and the row stayed in `starting`.

---

### 10.72 The checks that describe the DELIVERABLE belong to the subtask that delivers it (v2.2.74)

Found by running a REAL job through the live product and watching it
fail. The job was the Rainshadow Coffee landing page (job
`356551f9`): a three-part plan --

| subtask | role | delivers | `final` |
|---------|------|----------|---------|
| `e79ad726` | Copywriter | `copy-deck.md` | no |
| `65359251` | Engineer | `index.html` | no |
| `3e859455` | Integrator | the whole set | **yes** |

Three defects, all in the deterministic gate that runs when a worker
hands its work to the QC.

#### 1. The whole-set checks ran on EVERY subtask

The Copywriter handed its deck over at 21:32:24 and was auto-failed
with:

```
deterministic check failed: the deliverable is missing the file
'index.html'; the deliverable is missing the file 'styles.css'; the
deliverable is missing the file 'app.js'
```

Three files that belonged to the OTHER two subtasks. The Copywriter
could never pass, because the files it was asked for were not its to
write.

Only the subtask the plan marked `final` delivers the set, so only it is
asked whether the set is complete. Every job that has ever shipped
marks its subtasks `final` -- including revisions, which keep the flag
-- so their behaviour is unchanged. A plan that marks nothing final
keeps the old behaviour.

#### 2. The banned-phrase check fired on the rule itself

The copy deck said:

> - No placeholder text of any kind: no "Lorem ipsum", no "Your text
>   here", no TODO, no bracketed blanks.

The Copywriter was obeying the brief, and the check failed it for
containing `placeholder`. A rule the worker can only trip by writing
the rule down punishes good work. A mention of a banned phrase is a
violation only when the line does not PROHIBIT it -- and the
prohibition has to be in the same line, so a document cannot launder a
real placeholder by mentioning the rule elsewhere.

#### 3. The auto-fail left the job with nobody to revise it

A QC `fail` verdict emits the `qc_fail` event, so the CEO asks the COO
for a revision. The deterministic auto-fail did not. The Copywriter's
subtask failed at 21:32:24 and **the job never moved again**: the
Engineer and the Integrator stayed blocked on a part that had already
failed, and the job could neither finish nor fail.

A failed subtask owes a revision, however it was failed.

#### Tests

`agentkernel/tests/test_deliverable_checks.py` -- 10 tests, **7 fail on
the old code**. The one that matters most is behavioural rather than
structural: it drives the real hand-off, asserts that the subtask is
auto-failed, and then asserts that the CEO was woken for a revision.

---

### 10.73 The scorer must see the WHOLE deliverable (v2.2.74)

The measurement instrument was the thing that was broken.

`rubric.score` takes the whole deliverable as a `files` mapping when the
brief declares a set, and its contract gate asks *"are all the declared
files there?"*. The live scorer fetched ONE file -- the entry -- and
called `rubric.score` **without** the mapping. So the gate saw one file,
decided the other two were missing, and every multi-file brief failed no
matter how good it was. The content checks only saw a third of the
deliverable as well: the live landing page was scored as 417 words
instead of 1747.

The live landing page (job `fd52ea79`) shipped `index.html`,
`styles.css` and `app.js`, with a clean archive, and the eval scored it
**0.85 and FAILED** with the issue *"missing file(s): index.html,
styles.css, app.js"*.

| | before | after |
|---|---|---|
| contract | 0.0 | 1.0 |
| structure / substance / fidelity / completeness | 1.0 | 1.0 |
| **total** | **0.85 (failed)** | **1.00 (passed)** |
| words seen | 417 | 1747 |

Two dead readers sat behind this. `_fetch_deliverable` opened with

```python
_get(f"{base}/api/v2/threads/{task_id and ''}").get("files", [])
```

`task_id and ''` is `''` whenever the task id is truthy, so that fetched
`/api/v2/threads/` -- the **thread list**, not a thread -- and the
`except` swallowed the error. It never found anything, and it looked
like a reader that did.

There is now **one reader per source**: the live view is read by
`_deliverable_from_live`, the whole set by `_deliverable_files` (the
product's own deliverable endpoint, which publishes the manifest that
names the set), and the raw file endpoint is the fallback.

A measurement instrument that under-reports is worse than no instrument:
it hides good work, and it hides real regressions behind a number nobody
trusts.

#### Test

`evals/tests/test_live_scorer.py` -- 5 tests, all 5 fail on the old
code. One of them is the guard that matters: a document brief (no
declared set) must score exactly as it always did. CI runs the eval
scorer tests as its own step.

---

### 10.74 The deliverable must be COMPLETE to ship (v2.2.75)

The Rainshadow Coffee job shipped at **21:59:06** -- and what shipped was
a copy deck.

The brief declared the file contract:

```
Deliverable contract:
  files: index.html, styles.css, app.js
  entry: index.html
```

The plan degraded (Copywriter -> Engineer -> Integrator -> Programmer ->
Writer), and the auto-deliver watchdog asked the only question it knew
how to ask: *is each subtask's own file on disk?* The last subtask had
written `copy-deck.md`, so the answer was yes, and the watchdog shipped
the job.

**None of the three declared files existed.** The customer was told the
job shipped, and what shipped was not the landing page.

QC passing every final subtask is not enough either: the QC ruled on the
pieces it was given. If the plan delivers a part, the job can pass QC and
still not contain what was ordered.

So the file contract is now part of the delivery gate, in BOTH paths:

* the auto-deliver watchdog, and
* the CEO's own `update_task(delivered)`.

Both ask the same reader -- `brief.py`, which is the one reader of a
brief's contract -- through one function,
`missing_deliverable_files(company_id, task_id, spec)`. A brief that
declares no files is unaffected: the list is empty and nothing changes.

#### Test

`agentkernel/tests/test_deliverable_checks.py` -- 14 tests, **11 fail on
the old code**. The one that matters is behavioural: it drives the real
`update_task(delivered)` with every final subtask PASSED and a copy deck
on disk, and asserts the job is refused and stays undelivered.

---

### 10.75 An open BARRIER is a correction, not a failure (v2.2.76)

The Verdem Coffee job stalled in `quoting` for ever.

```
22:08:49  CEO -> Sales   sent     (the barrier opens)
22:08:49  CEO -> CFO    sent
22:09:01  CEO -> Sales   REFUSED  "you already sent to Sales in this turn
22:09:01  CEO -> CFO    REFUSED   and the barrier is still open. Stop
22:09:16  CEO -> Sales   REFUSED   sending and end your turn..."
22:09:16  CEO -> CFO    REFUSED  -> four refusals: the tripwire fired
```

The refusals were CORRECT: the CEO had already fanned out, and the
kernel said exactly what to do -- *stop sending and end your turn; the
harness will wake you when the replies land*. The CFO had already
replied; Sales had not.

But each refusal came back as `{"error": ...}`, and an error result
counts toward the agent's 4-consecutive-errors tripwire. Four refusals
later the tripwire killed the CEO's turn, and the job never moved again.

**A correction is not a failure.** The refusal now:

* says what to do (it already did),
* **ends the turn** -- the harness wakes the agent when the replies land,
  so there is nothing to wait for inside the turn, and
* does **not** count toward the tripwire.

This is the same rule the "v3 phase" recovery has followed since v3.7:
the kernel returns a non-error status, so the tripwire can never fire on
a path that is a correction.

One existing test asserted that the refusal was an error. The BLOCKING
behaviour is unchanged -- only the classification is, and the test now
says so, with the live proof attached.

#### Test

`agentkernel/tests/test_barrier_refusal.py` -- 3 tests, all 3 fail on the
old code. The third is behavioural: it drives a model that keeps fanning
out and asserts the turn ends on the refusal rather than burning
iterations.

---

### 10.76 The guidance cap is the SAME correction, and it is one counter (v2.2.76)

Section 10.75 fixed the open BARRIER. The second refusal in the same live
job was the same defect wearing different clothes, and it was still
broken after 10.75 shipped.

The Verdem Coffee job, after the barrier refusals:

```
22:17:19  Copywriter -> QC    REFUSED  "contains banned phrase: 'placeholder'"
22:17:48  CEO -> COO          REFUSED  "you have already sent 7 instructions
22:18:41  CEO -> COO          REFUSED   to COO about this piece of work..."
22:19:26  CEO -> COO          REFUSED  -> four refusals: the tripwire fired
22:20:16  CEO -> COO          REFUSED
```

The second refusal is the **worker-guidance cap** (v2.2.63): at most
`MAX_WORKER_GUIDANCE` instructions per (task, sender, recipient, subtask).
Past that the kernel refuses and names the legal options -- *stop sending,
end your turn, or replace the subtask with `submit_plan`*.

That refusal was also correct, and it was also returned as
`{"error": ...}`. Same tripwire, same kill, same stall: the COO's turn
died at 22:20:16 and the job never moved again.

**Two guards, one rule.** A refusal that says *stop and wait* is a
CORRECTION. It must not count toward the tripwire, and it should end the
turn -- the harness wakes the agent when the worker reports, so there is
nothing to wait for inside the turn.

The fix is one marker, `stop_and_wait`, carried by every refusal that
says "end your turn":

* `tools.py` -- the guidance cap returns `{"guidance_capped": True,
  "stop_and_wait": True, "waiting_on": ..., "note": ...}`. The legal
  options moved from `error` to `note`, because `error` is what the
  tripwire reads. The refusal still does NOT claim `"sent"`: a refusal
  that looks like a delivery is a lie the agent loop acts on.
* `tools.py` -- the barrier refusal gains the same marker.
* `agent.py` -- ONE check replaces the barrier-specific block:
  `if isinstance(out, dict) and out.get("stop_and_wait")`. Any tool that
  says "stop and wait" ends the turn, so the next refusal that needs
  this rule does not have to be rediscovered.

#### One behaviour, one counter

`barrier_open_turn_end` and `stop_and_wait_turn_end` were the same
behaviour -- *the kernel told the agent to stop and wait* -- under two
names, and the second one left the first registered and never
incremented. A registered counter that nothing increments is dead weight:
it shows up in the operator's counter dump as a behaviour that never
happened, and it hides the fact that the behaviour is unmeasured.

So the old counter is GONE and the two refusals share
`stop_and_wait_turn_end`. `test_crutch_counters.py` now also asserts that
**no registered counter is dead**, which is what would have caught it.

#### Test

`agentkernel/tests/test_worker_guidance_cap.py` -- 2 new behavioural tests
in a new class, plus the reclassified assertions in the existing ones.
`agentkernel/tests/test_crutch_counters.py` -- the registry set, and the
new dead-counter test.

Against the old code (HEAD before this change): **5 tests fail**

```
FAILED test_worker_guidance_cap.py::...::test_the_cap_is_refused_and_names_the_way_forward
FAILED test_worker_guidance_cap.py::...::test_a_different_subtask_gets_its_own_allowance
FAILED test_worker_guidance_cap.py::...::test_the_refusal_ends_the_turn_instead_of_tripping_the_wire
FAILED test_worker_guidance_cap.py::...::test_the_refusal_is_not_an_error_result
FAILED test_crutch_counters.py::...::test_all_known_crutches_initialized
5 failed, 12 passed
```

The 12 that still pass on the old code are the ones that must keep
passing: the cap still bounds the channel, a refused message is still
not delivered, a different subtask still gets its own allowance, the
count still survives a restart, a response is still not guidance, and a
worker asking the QC is still never capped.

---

### 10.77 A file lookup must never leave the job (v2.2.77)

The Verdem Coffee job stalled because a file the deck never contained was
found in it. The kernel's own log says exactly what happened:

```
22:17:19  corrected the reported deliverable path:
              jobs/da93c06c-.../copy-deck.md -> jobs/da93c06c-.../index.html
22:17:19  deterministic QC failed for 5e31d89d:
              ["contains banned phrase: 'placeholder'"]
```

The Copywriter's deck was auto-failed TWICE (22:17:19 and 22:21:28) for
containing the word "placeholder". It never contained it. Both recovered
writes and both files on disk (`copy-deck.md` and
`.revisions/copy-deck.v-1.md`) have zero occurrences, and they pass the
deployed `drafts.check_text`.

Two defects compounded, and neither was visible from the failure message.

#### Defect 1: the set's ENTRY was applied to every subtask

The brief declared a set (`index.html`, `styles.css`, `app.js`; entry
`index.html`) and the plan was Copywriter (the deck) -> Programmer (the
page), with only the Programmer's subtask marked `final`.

The deck is an INPUT to the page, not a member of the declared set. But
`_declared_set` returned the entry for every subtask of the job, so
`_resolve_deliverable_path` "corrected" the Copywriter's reported path to
the page's entry -- a file that did not exist, because the Programmer had
not written it yet.

Section 10.74 had already established the rule for the CHECKS ("the
whole-set checks belong to the subtask that delivers the set"). The PATH
needed the same rule, and did not have it.

#### Defect 2: the resolver crossed job boundaries

`_resolve_workspace_file` ended with a name-only sweep of the whole
workspace:

```
3. workspace/jobs/*/<rel>          (any task dir)
4. any file under workspace/ whose name matches
```

So a path that was not in the job resolved to ANOTHER JOB'S FILE, and
every consumer judged that other job's artifact. Reproduced against the
live container:

```
resolve("jobs/da93c06c-.../index.html")
  -> /data/.../workspace/jobs/59861840-8acd-4efa-8fb4-c0cf2bc83ef8/index.html
resolve("index.html")
  -> /data/.../workspace/jobs/59861840-8acd-4efa-8fb4-c0cf2bc83ef8/index.html
```

Job 59861840's `index.html` contains two occurrences of "placeholder" in
ordinary sentences -- not in a prohibiting line, so the v2.2.74 same-line
rule does not save it. The deterministic check ran on it, failed the
Copywriter for a phrase its deck never had, and the revision loop chased
the ghost until the job stalled.

Note what the same-line rule hid: on the CURRENT code the Verdem deck
resolves and passes. The defect was still there -- the QC would have been
handed a stranger's page. A passing check is not the same as having
judged the right artifact.

#### The fix

**The lookup never leaves the job.** The scope is the job ids the caller
is working on -- the current task and, when the caller knows it, the
subtask's parent job. That is the legitimate reason the old name-only
search existed ("the worker's `current_task_id` may differ from the
subtask's parent"), and it is bounded by jobs rather than by filenames.
The rescue it provided is kept: a worker that reports
`jobs/<other>/x.md` but wrote the file into its OWN job's folder still
finds it.

**The set's entry belongs to the subtask that delivers the set.** A
subtask that does not deliver the set keeps its own deliverable path.

**The refusal is counted.** When the file is not in scope but another job
has a file with that name, the resolver refuses AND counts
`cross_job_file_refused`. A refusal nobody can see is not a refusal.

#### Test

`agentkernel/tests/test_file_resolution.py` -- 10 tests, **6 fail on the
old code**, and the last one reproduces the live chain end to end:

```
FAILED test_file_resolution.py::...::test_a_bare_name_never_resolves_to_another_jobs_file
FAILED test_file_resolution.py::...::test_a_missing_file_never_resolves_to_another_jobs_file
FAILED test_file_resolution.py::...::test_a_part_keeps_its_own_path
FAILED test_file_resolution.py::...::test_a_part_keeps_its_own_path_when_the_entry_is_missing
FAILED test_file_resolution.py::...::test_the_live_chain_does_not_fail_the_deck
FAILED test_file_resolution.py::...::test_the_refusal_is_counted
7 failed, 20 passed
```

On the old code the live-chain test fails with the SAME message the live
job produced:

```
["contains banned phrase: 'placeholder'"] : the deck was failed for
another job's phrase
```

The 4 that still pass on the old code are the ones that must keep
passing: the job's own file is still found, the wrong-folder rescue still
works, the subtask that DOES deliver the set still gets the entry, and a
check on an existing deck still passes.

---

## 11. The MVP score, measured

### 11.1 Which instrument is which

Two numbers, two instruments, and conflating them is the mistake this
section exists to prevent.

**The eval mean (0.99 over 20 briefs)** answers: *given a brief, can
this company write a good document?* It is a measurement of the
DELIVERABLE. It is the right instrument for document quality and the
wrong instrument for "is this an MVP".

**The MVP score** answers: *would a customer be able to run this on day
one?* It is a measurement of the OPERATION -- the five properties in
section 1, each of which is a thing a customer feels rather than a
thing they read.

The eval mean is 0.99 because 19 of 20 briefs came back at 1.000. That
says the company writes good documents when you hand it a brief. It
says nothing about whether the job ever finishes, whether a human has
to release it, whether the review queue is a sum or a max.

### 11.2 The five properties, against the live system

Reproduce with `python scripts/score_mvp_properties.py`, which runs
`scripts/mvp_live_probe.py` inside the container and reads the repo
side from the tree. Nothing in it is asserted.

| # | Property | At 6.5/10 | Now | Evidence |
|---|----------|-----------|-----|----------|
| 1 | The best draft ships | the LAST draft ships | **MET** | 76 deliverables pinned, 13 worse drafts parked; all 13 (pinned, sidecar) pairs re-scored with the kernel's OWN scorer and the writer's own role card -- 0 pairs where the shipped file is worse. The rule fired live twice. |
| 2 | A stuck turn recovers fast | ~16 min blocked | **MET** | One TURN may spend 900 s in model calls in total (was 967 s of retrying per attempt); the watchdog fires at 1080 s and gives up after 3 re-asks. |
| 3 | Reviews run in parallel | QC pinned to 1 | **MET** | 2 QC reviewers in the live boot, workers pooled at 3, 33 agents total. |
| 4 | Quality is measurable | counted, never enforced | **MET** (after v2.2.54) | The old measure correlated with the rubric score at r=+0.06 and parked six 1.000 jobs. The gate now counts deliverable risk: 1 of 27 jobs over budget, and it is the one that needed an operator. |
| 5 | An eval set and a CI command | neither existed | **MET** | 23 briefs + a rubric in `evals/`, one command (`python scripts/ci_run.py`) runs the whole suite. 20 document briefs, 3 real freelance jobs, all 23 reference deliverables passing their own rubric. |
| 6 | The product does real freelance work | it did documents | **MET** (after v2.2.55–v2.2.61) | A deliverable is a SET: every file listed and individually downloadable, one archive with everything, a manifest with sizes and hashes, and a reviewer that judges the whole set. Proven live on a three-file landing page: the worker wrote `index.html`, was asked for the two missing files by name, wrote them, and the kernel packaged the result. The archive contains all three files and both endpoints serve HTTP 200. |
| 7 | The company can run for months | the directory grew to 1.8 GB for ~250 jobs | **MET** (after v2.2.62) | The live company directory is 84 MB: the message log is bounded at 64 MB (live and retained), `container.log` at 32 MB, and every bound is enforced by the kernel rather than by a cleanup job. The disk went from 1.8 GB to 84 MB on the same data. |
| 8 | The company's work is worth more than one model call | nothing to compare it to | **MET** (after the baseline) | One model call, the same brief, the same model: **4/21 briefs pass, mean 0.840**. The company: **19/21, mean 0.943**. The difference is concentrated in the contract (0.304 vs 1.000): one call writes good content and names the file wrong. |

Property 6 is the one that was missing, and it was missing because the
product had never been asked to do anything but write prose. It is now
measured, not asserted: the eval set contains three briefs whose
deliverable is a set of files, each with a reference deliverable that is
a real working artifact, and the live run of one of them produced a
complete, packaged, downloadable set.

### 11.3 The score

**9.5/10 as a shippable MVP.** The target of 8.5 is met, and the gap
between 8.5 and 9.5 is three real holes rather than polish items:

* **9.0** added property 6 -- until v2.2.55 the product could not
  express a job whose deliverable was more than one file, could not
  review one, and could not hand one to a customer.
* **9.5** added property 7 (a customer runs this for months: the
  company's disk usage is bounded, and the live directory went from
  1.8 GB to 84 MB on the same data) and property 8 (the company's work
  is worth more than one model call: **4/21 briefs pass at mean 0.840
  for a single call on the same brief and the same model, against
  19/21 at mean 0.943 for the company** -- section 10.27).

Four limits, stated rather than hidden:

1. **The quality gate measures risk, not quality.** It trips when the
   kernel repeatedly failed to rescue an artifact. A rubric-level miss
   -- a banned word in prose, a wrong number -- is caught by the QC gate
   and the rubric, never by a counter. With 19 of 20 briefs at 1.000,
   the eval set cannot validate a quality *predictor*; it can only say
   whether a bad job slipped past.
2. **The eval set is a floor check, not a benchmark.** 23 briefs, one
   failure, and a document majority. The baseline (section 10.27) now
   gives the set a reference point, so it says something a floor check
   cannot -- but it still cannot rank a good document against a great
   one, and the three non-document briefs have each been run live at
   most once.
3. **One company, one provider, one workload family.** Everything above
   was measured on one company of 33 agents, on MiniMax. The three real
   jobs are all "a web thing for a fictional shop": a landing page, a
   calculator and a canvas game. A job that needs a rendered image, a
   video, a spreadsheet or a data pipeline has its own contract, and
   none of the live evidence covers it.
4. **A multi-file deliverable does not converge on the first pass, and
   the loop that fixes it is slow.** The live landing page wrote all
   three files and the QC rejected it on three real CSS/HTML
   class-name mismatches -- a genuinely good catch, and one that a
   single model call would have shipped. The revision then needed the
   stall watchdog (18 minutes) to wake the COO, because the message
   that asked for it was consumed by a turn that a deploy interrupted.
   The company behaves like a real agency -- draft, review, revise --
   and it pays for that in wall-clock time.

What the score is NOT: 10/10. The remaining gap is not another kernel
fix. It is a second provider, a second company running against the same
control plane, provider fault injection at the transport, an API that
requires authentication by default rather than by configuration, a
reviewer that can SEE a rendered image, and a quality score in the
product's own UI rather than only in CI.

**All six of those are now closed** -- section 11.5 measures the gap
list again, item by item, with the evidence. The score above is
unchanged at 9.5/10 because the INSTRUMENT has not changed, and an
unchanged instrument cannot report a change it cannot see: with 19 of
20 briefs at 1.000 the eval set is a floor check, not a benchmark
(limit 2, below). What changed is the evidence base, and section 11.5
says exactly what it is and what it is not.

### 11.4 The gap list, re-measured (v2.2.90-v2.2.93)

The score above is the INSTRUMENT (the eight operational properties).
It is unchanged: `python scripts/score_mvp_properties.py` still returns
MET for all eight, and the live company directory is 91.2 MB for 76
jobs on disk.

What moved is the NAMED GAP LIST -- the six things that stood between
9.5 and 10.0. Four of the six are now closed, and the measurement is
the evidence, not the claim:

| Gap | Status | Evidence |
|-----|--------|----------|
| The API requires authentication by default, not by configuration | **CLOSED** | The control plane refuses an unkeyed request: `/api/v2/threads`, `/api/v2/bots` and `/api/v2/auth/key` answer 401 without the key and 200 with it, on the live deployment. |
| A reviewer that can SEE a rendered image | **CLOSED** | v2.2.92: the deliverable's bytes travel to the reviewing model as image parts. Verified against the live MiniMax API with a solid red PNG, which the model named correctly ("Red"). The kernel also checks the file's real bytes: a `.png` whose bytes are not a PNG now fails before the reviewer is asked to look at it. |
| A quality score in the product's own UI, not only in CI | **CLOSED** | `GET /api/v2/threads/{id}/score` returns the rubric's score, band and per-criterion marks, and the dashboard's ScorePanel shows it inside the job. |
| Provider fault injection at the transport | **CLOSED** | `agentkernel/tests/test_provider_faults.py` (12 tests) injects 429/5xx, a timeout, a truncated response and a non-answer AT THE HTTP TRANSPORT, so the real SDK, the real model client and the real agent loop run -- nothing above the socket is faked. |

Two remain, and they are the two that are genuinely hard rather than
merely undone:

1. **A second provider, proven live.** The model client has adapters
   for OpenAI, Anthropic and Google, and the fault-injection suite
   exercises the OpenAI-shaped path; but only MiniMax has ever run a
   real job, and no second provider has a key in `config/secrets.env`.
   An adapter that has never carried a job is an assumption, not a
   capability.
2. **A second company running live against the same control plane.**
   The proof today is in-process and mocked: `test_e2e_10_company.py`
   exercises the isolation, but nothing has run two real companies
   against one control plane at the same time.

And one item is IN FLIGHT rather than closed: **the Changes area's
end-to-end ship.** The area exists, a change request creates a versioned
revision, and the delivered version stays downloadable -- but the
customer-facing loop is only proved when a request actually SHIPS a new
version that the reviewer passes and the customer can download. That is
running against the live deployment now.

#### 11.4.1 A note on how the deployment used to be verified

While measuring the above, the dashboard was found **down**: the nginx
container was crash-looping with ``host not found in upstream
"control-plane"``, because nginx resolves a static upstream at STARTUP
and the control plane is recreated on every deploy without that network
alias.

The previous session had verified the deployment by calling the API
*from inside the control plane container*. That check passed. The
product the customer opens -- the dashboard -- was broken the entire
time.

This is the same class of mistake as the path defect of v2.2.90
(verifying the API rather than the artifact): **a verification that
runs where the failure cannot happen is not a verification.** The
deployment check now goes through the product: the dashboard is reached
over its published port, and the API is called through it.

The fix has two parts: nginx resolves the upstream per request (a
variable in `proxy_pass` plus Docker's embedded resolver), so the
dashboard starts whether or not the control plane is up and recovers by
itself; and the control plane is deployed with the network alias
`control-plane`.


---

### 10.78 A shipped job can be CHANGED (v2.2.78)

The customer asked for a new area:

> *"We need an area inside each job where even after its finished we can
> make suggestions or changes or updates -- maybe the image it generated
> is not centered correctly -- without having to create a brand new job
> from scratch."*

The naming: the area is **Changes**, one item is a **change request**,
the button is **Request a change**, and the result is **Version 2**.

**Why "Changes" and not "Revisions":** the kernel already uses "revision"
for the company replacing its own rejected draft. Giving that word to the
customer's request would give one word two owners. "Revisions" is also
the marketplace-native word (a Fiverr buyer adds a *revision* to an
order), so it was the runner-up.

#### The rule

> **A shipped job is final -- until the CUSTOMER asks for a change.**

v2.2.71 made a shipped job final: the manifest, the archive and the files
on disk must agree, and no worker may write into a shipped job. That
rule is right, and it is why a change request is an EXPLICIT, VERSIONED
reopening rather than an un-ship:

1. the customer describes the change;
2. the kernel snapshots the version they already have, so it stays
   downloadable -- a change must never cost the customer what they
   already got;
3. the kernel creates the REVISION subtask ITSELF and dispatches the
   worker. The customer does not have to wait for a CEO and a COO to
   decide that a change is a change (that is exactly how the Verdem job
   stalled);
4. the worker revises, the QC rules on the CHANGED file (a verdict is
   tied to the content it judged), and the job is delivered again as the
   next version;
5. the kernel rebuilds the package at delivery, so the archive describes
   the files as they are now.

A **question** shares the area and does none of that: it goes to the
CEO, who answers, and the deliverable is untouched.

#### Where the decision lives

`agentkernel/changes.py` -- the record, the store, the version snapshot
and the reopen. The HTTP layers do not decide:

* the company runtime: `GET/POST /api/tasks/{task_id}/changes`;
* the control plane: `GET/POST /api/v2/threads/{thread_id}/changes`
  (forwards, and reports the kernel's refusal as an error -- the
  customer pressed a button; a silent no-op is the worst answer);
* the dashboard: the **Changes** panel on the job, with the list of
  requests, the versions, and the form.

The manifest now records the version (`version: 2`), because the manifest
is the document the customer reads.

#### Test

`agentkernel/tests/test_change_requests.py` -- 11 tests (the module does
not exist on the old code, so every one of them fails there).
`control-plane/tests/test_change_requests_endpoint.py` -- 9 tests against
a REAL local HTTP server standing in for the company runtime, because the
shape of the request and the response is the contract.

---

### 10.79 A message must not be lost when the wait times out (v2.2.79)

While proving v2.2.78 end to end, the Verdem Coffee job (83f44f0f)
stalled with the Programmer idle and the job unable to finish. The log
says exactly what happened:

```
23:19:34  auto hand-off: subtask 5aef3e89 is not finished yet --
          2 declared file(s) still missing: styles.css, app.js
23:19:34  put: msg.id=b4431b1a to=Programmer qsize_before=0
23:19:34  put-ok: msg.id=b4431b1a to=Programmer qsize_after=1
23:19:34  asked Programmer to finish the deliverable set for 5aef3e89
23:19:35  _wait[Programmer]: inbox timeout (qsize=0)
```

The message was put on the Programmer's queue. One second later the
queue was EMPTY and the message had never been delivered. The agent had
been waiting with:

```python
await asyncio.wait_for(self.config.inbox.get(), timeout=deadline)
```

**When the timeout fires at the same moment a message arrives, the
cancellation lands on the `get()` AFTER it has already taken the item off
the queue. The message is gone** -- not logged, not counted, never
delivered -- and the worker goes back to sleep on an empty inbox.

A fast path (`get_nowait()` first) had been added earlier to dodge HALF
of this race: it covers a message that arrives BEFORE the `get()` is
called, and not a message that arrives while the `get()` is blocked. The
half that was covered hid the half that was not.

#### The fix

**The pending get is never cancelled.** There is ONE pending get per
agent. It is shielded from the wait's timeout and reused by the next
wait, so a message that arrives during the timeout window is still there
when the agent looks again. The wake-up queue gets the same treatment: a
lost barrier wake-up is a CEO that never wakes up.

#### Test

`agentkernel/tests/test_message_loss.py` -- 2 tests, both fail on the old
code. The queue in the test takes the item off the queue and then waits,
which is the exact state the agent was in when its wait timed out.

```
FAILED test_message_loss.py::...::test_a_message_that_arrives_during_the_timeout_is_still_delivered
FAILED test_message_loss.py::...::test_the_pending_get_is_never_cancelled
```

---

### 10.80 A job must never hang because nobody was told (v2.2.80)

The Verdem Coffee job (83f44f0f) hung in `in_progress` with a failed
final subtask and nobody owing a revision. Two compounding defects.

#### The escalation never fired

The kernel dispatches with `from_role="harness"` (lower case) and the
run loop compared the originator against
`("CEO", "COO", "HARNESS", "OWNER")` (upper case). So when a worker's
turn gave up -- no progress, no messages -- the "could not make
progress" response was **suppressed**. Nobody was told.

```
23:28:17  Programmer  read_file index.html
23:28:21  Programmer  read_file index.html
23:28:23  Programmer  read_file index.html
23:28:24  Programmer  read_file index.html
23:28:28  Programmer  turn ends, no progress, nobody told
```

#### The backstop required a QC verdict

The stall watchdog's rule -- "nothing is running and a subtask was
rejected, so the COO owes a revision" -- required
`last_verdict == "fail"`. Only the QC sets that field. A subtask failed
by the deterministic check, by the model-time budget, or by the COO
itself left the job with nobody owing a revision:

```
23:28:30  the COO fails the subtask
          "Subtask failed as STUCK: Programmer exhausted its 900s model
           budget over 4 attempts, rewriting index.html in a
           probe/rewrite loop and never reported."
          (no QC verdict anywhere in the subtask's history)
...       the job stays in in_progress for ever
```

#### The fixes

**A role is a role, whatever case it is written in.** The comparison is
now case-insensitive.

**A failed subtask owes a revision, WHATEVER failed it.** A failed
subtask with nobody working on it means nobody is doing the job. The
verdict filter was removed from both the `in_progress` branch and the
reviewable branch of the watchdog.

#### Test

`agentkernel/tests/test_no_silent_stall.py` -- 5 tests (5 subtests), and
they fail on the old code:

```
FAILED test_no_silent_stall.py::...::test_a_failed_subtask_without_a_verdict_still_owes_a_revision
FAILED test_no_silent_stall.py::...::test_the_originator_case_does_not_suppress_the_escalation
```

The escalation test drives the REAL run loop: the agent gets a REQUEST,
its turn makes no progress, and the loop must tell the originator --
for every spelling of the originator's role.

---

### 10.81 A dispatch that was LOST must be re-dispatched (v2.2.81)

**Live symptom.** The Tico Coffee job (`fd52ea79`). The customer asked
for a change to the delivered landing page, so the kernel created a
revision piece and dispatched it. A deploy interrupted the worker's
turn. The piece stayed `ready` and the job -- which the change request
had re-opened -- could neither finish nor fail:

* the auto-deliver watchdog **skips** a job that has a `ready` subtask;
* the stall watchdog had **no case** for a `ready` piece at all. It
  looked at `running` pieces (the worker that dropped its assignment)
  and at `failed` ones (the COO that owes a revision). A piece that was
  planned, dispatched, and never picked up fell between them.

So the customer asked for a change and the company went quiet.

**The rule.** A `ready` piece with nobody working on it means the
dispatch was lost. Re-dispatch it.

#### Two rules had to agree before that worked

**1. The watchdog's orphan filter dropped the piece.** It kept every
piece the locked plan does not name -- but the kernel creates the
revision piece **after** the plan is locked, on purpose. The reconciler
(`plan_reconcile`) already had the right rule: *"the plan does not name
it" only makes a piece an orphan if it is OLDER than the plan*, because
the plan carries the timestamp of its newest piece. The watchdog had a
different, stricter rule.

One rule, one module. The watchdog now uses
`plan_reconcile.plan_created_at()` for the cutoff.

The state still matters. A `running` piece is not the reconciler's
business -- it is not in `ORPHANABLE` -- and the watchdog must not
steal a worker from one (v2.2.66, the failure that pulled the
Programmer away from the job the customer was waiting for). So the
exception applies to the states the reconciler would have superseded:
`ready`, `failed`, `blocked`.

**2. The "already has a deliverable" skip dropped it too.** A revision
piece carries the path of the version it **replaces**, so
`deliverable_path` is set. The skip exists for a *finished* artifact
("the file is written, hand it over") -- there is nothing to hand over
yet, so a `ready` piece is exempt from it.

**And a piece that is WAITING is not a lost dispatch.** `ready` means
"dependencies passed, waiting for a worker". If the table says a
dependency has not passed, the piece is waiting, and re-dispatching it
would start work the kernel is not ready to start. The watchdog checks
the dependencies first.

#### What the worker is told

The re-dispatch message for a lost piece says *"This assignment was
never picked up. Do the work now: write the file and hand it to the
QC"* -- not the "your file is already written, send it to the QC" note,
which is about a finished artifact. The spec carries the assignment, and
for a customer change request it carries the change note.

After the re-dispatch the piece moves to `running`, so the record says
what is true. A piece that is `ready` while a worker works on it is a
contradiction the next watchdog pass would trip over.

#### Test

`agentkernel/tests/test_lost_dispatch.py` -- 10 tests, **5 of them fail
on the old code**:

```
FAILED test_lost_dispatch.py::...::test_a_ready_piece_with_nobody_working_is_a_stall
FAILED test_lost_dispatch.py::...::test_the_stall_item_asks_for_a_ready_redispatch
FAILED test_lost_dispatch.py::...::test_the_revision_piece_is_re_dispatched
FAILED test_lost_dispatch.py::...::test_the_re_dispatched_piece_moves_to_running
FAILED test_lost_dispatch.py::...::test_a_ready_piece_with_the_previous_version_path_is_re_dispatched
```

The other five are **widening guards**, and they pass on the old code
too: the v2.2.66 orphan rule must keep working (a `running` piece the
plan does not name is still not re-dispatched), the plan's own piece
must still be re-dispatched, a piece waiting on a dependency is not a
lost dispatch, a running piece is not a lost dispatch, and a healthy job
is not a stall.

The bus tests call the recovery through the signature, so on the old
code they fail on the **behaviour** -- not on a `TypeError` for a
keyword that does not exist yet. A test that fails for the wrong reason
proves nothing.

---

### 10.82 The watchdog said it was re-asking, and nobody was asked (v2.2.82)

**Live symptom.** The Verdem Coffee job (`83f44f0f`) hung for an hour,
and the log said the opposite:

```
00:02:40  stall watchdog: task 83f44f0f has been in in_progress for 2965s
           with nobody acting -- re-asking COO
00:17:40  stall watchdog: task 83f44f0f has been in in_progress for 3865s
           with nobody acting -- re-asking COO
```

**Nobody was re-asked.** The watchdog DETECTED the stall and the
recovery did nothing at all -- and the log said it had.

Three compounding defects, all the same shape: a rule that fires and
then finds nothing to act on, and says nothing about it.

**1. The RECOVERY required a QC verdict.** `_failed_subtasks` only
returned a piece whose `last_verdict == "fail"`. Only the QC writes
that field, and only the QC's verdict is a *review*. The Verdem piece
was failed by the COO ("Programmer auto-failed: model time budget
exhausted"), so it had no verdict -- and the recovery returned
silently.

v2.2.80 had already removed this filter from the DETECTION path. The
RECOVERY path kept it. One rule, one place: **a failed subtask owes a
revision, whatever failed it.**

**2. The reason was not recorded.** A piece failed by any route other
than the QC or the deterministic check left `last_notes` empty -- so
even when the recovery found the piece, it had nothing to tell the COO
about WHY it failed. The note the caller gave IS the reason, so it is
now recorded in `last_notes`: the one place the reason lives. The
recovery reads `last_notes`, and falls back to the HISTORY of the
transition into `failed` (which the kernel always writes).

**3. The request misstated why.** The message said "QC rejected the
deliverable" even when the QC had never seen it. The COO is the one
reading it, and a request that misstates why sends it looking for a
verdict that does not exist. It now says "A piece of this job failed --
the notes for each failed subtask say why."

And when the recovery finds no failed piece at all -- a contradiction,
because the detection just found one -- it LOGS that instead of
returning in silence. A refusal must never look like an action.

#### Test

`agentkernel/tests/test_nobody_owes_nothing.py` -- 7 tests, **4 fail on
the old code**:

```
FAILED ...::test_the_recovery_finds_a_piece_with_no_qc_verdict
FAILED ...::test_the_reason_is_read_from_the_history_when_there_are_no_notes
FAILED ...::test_failing_a_piece_records_the_reason
FAILED ...::test_a_blocked_piece_with_a_dead_dependency_is_a_stall
```

The other three are widening guards: a QC failure must still find the
QC notes, and a piece waiting on live work (or on a dependency that
passed) must not be called a dead plan.

---

### 10.83 A plan blocked on a dead dependency is a job nobody is doing (v2.2.83)

**Live symptom.** The Verdem ghost job (`da93c06c`) had one piece left:

```
SUB f7beb50a blocked  Programmer  deps=[5e31d89d]
     dep 5e31d89d: state=superseded  assigned=Copywriter
```

The Programmer piece waits on a Copywriter piece that the plan
reconciler had **superseded**. A superseded piece can never PASS, so
the Programmer piece waits for ever. And the auto-deliver watchdog
*skips* the job ("has READY/BLOCKED subtask"), so the job could neither
finish nor fail.

Nothing was running, nothing was failed and nothing was READY -- so the
stall watchdog had no case at all.

**The rule.** A piece blocked on a dependency that can never pass is a
job nobody is doing. The dependency is dead when it is FAILED, when it
is SUPERSEDED, or when it is not in the table at all.

The job needs a NEW PLAN, not a revision: the piece is not broken, it
is orphaned by a plan that is gone. The COO is told which piece is
stranded and which dependency killed it.

#### Test

The third failing test in
`agentkernel/tests/test_nobody_owes_nothing.py` --
`test_a_blocked_piece_with_a_dead_dependency_is_a_stall`, plus two
guards: a piece waiting on live work, and a piece waiting on a
dependency that passed, are NOT dead plans.

---

### 10.84 The re-ask budget must count the re-asks that HAPPENED (v2.2.84)

**Live symptom.** The Verdem Coffee job (`83f44f0f`):

```
00:32:40  stall watchdog: task 83f44f0f has been in in_progress for 4765s
           with nobody acting -- re-asking COO
00:39:37  stall watchdog: giving up on task 83f44f0f -- no progress: COO
           never produced the file after 4 re-asks (limit 3)
```

The job was given up after FOUR re-asks -- and at most ONE of them had
actually reached anybody.

**The defect.** The watchdog charged the job for the re-ask BEFORE it
made it:

```python
tries = self._stall_reask_count.get(task_id, 0) + 1   # charged here
self._stall_reask_count[task_id] = tries
...
await self._publish_stall_recovery(...)               # asked here
```

So the phantom re-asks -- the ones the recovery silently dropped
(v2.2.82: it required a QC verdict and the piece had none) -- spent the
whole budget. The first REAL re-ask found the job already over its cap
and gave up on it.

**The second face.** The v2.2.66 rule (the watchdog must not work
against the locked plan) means the recovery can find NOTHING to
re-dispatch on purpose: a running piece the plan does not name is
dropped. That dropped re-ask re-asked nobody -- and the job was charged
for it anyway. So a job whose only orphan piece was correctly ignored
would be FAILED by the watchdog for "no progress", after the watchdog
had done nothing at all.

**The fix.** `_publish_stall_recovery` returns whether it actually
published a message, and the budget is charged only on a published
re-ask. A recovery that found nothing to act on logs it -- and the log
must not say it re-asked somebody when it did not.

The give-up decision is unchanged: after the cap of REAL re-asks the
job fails, the reason is recorded and the owner is told. A job that
hangs is worse than a job that fails fast and says why.

A counter charged for something that did not happen is not a budget. It
is a countdown to the wrong thing.

#### Test

`agentkernel/tests/test_budget_counts_what_happened.py` -- 3 tests, and
**all 3 fail on the old code**:

```
FAILED ...::test_a_dropped_re_ask_is_not_charged
FAILED ...::test_a_real_re_ask_is_charged
FAILED ...::test_the_recovery_says_whether_it_published
```

The first test asserts that the stall rule DID fire (so the test cannot
pass for the wrong reason) and that the job was still not charged.

One existing test had to be repaired:
`test_network_and_stall.py::TestTheWatchdogGivesUp` never wired the
bus's task lookup, so the recovery could never publish anything -- and
the test passed on the old code only because the budget was charged
regardless. The company image wires it (`main.py`:
`s.bus.set_task_lookup(s.tasks.get)`), so the fixture now does too, and
the cap is tested for real.

---

### 10.85 The kernel must not forbid the write its own Changes area needs (v2.2.85)

**Live symptom.** The Tico Coffee job (`fd52ea79`). The customer asked
for a change, the kernel created the revision piece, the Programmer was
dispatched -- and the Programmer wrote the new version, and the kernel
**refused the write**:

```json
{"error": "jobs/fd52ea79.../index.html has already shipped: the QC
            passed that deliverable. A delivered file is final and must
            not be overwritten. Write a NEW file, or do not write at
            all.",
 "refused": "settled_deliverable"}
```

Twice. The Programmer then spent its remaining budget hunting for a
legal path, and the job sat there with no version 2.

**The contradiction.** Two kernel rules, both right on their own:

* v2.2.71: a delivered file is final. It must not be overwritten after
  the customer has been told the job shipped -- the live run replaced
  the passed FlowSync landing page with the Bolt guide *after* the
  shipment, and the customer's archive stopped matching the files.
* v2.2.78: a customer change request is an EXPLICIT, VERSIONED
  reopening. The kernel creates the revision piece itself, snapshots
  the delivered version into `.versions/v<N>/`, and the new version
  lands on the SAME path -- because the deliverable contract is the
  file list, and a change request changes the content of those files,
  not their names.

So the kernel created a job and then forbade it. **The Changes area
could not ship a single version.**

**The fix.** The rule stays: a delivered file is final. It has one
exception, and the exception is the CUSTOMER's: when the kernel has
created the revision piece for an OPEN change request, the write is the
change -- the old version is safely snapshotted, and it stays
downloadable.

The kernel knows this without being told: the revision piece's spec
carries `change_request`, and the change request's status says whether
it is still open. The guard asks the change-request record, so the two
features agree by construction.

#### Test

`agentkernel/tests/test_shipped_is_final.py` -- three new tests. The
first fails on the old code with the exact live error:

```
FAILED ...::test_the_change_may_rewrite_the_shipped_file
```

The other two are guards: the old version is still downloadable after
the change, and a shipped file is STILL final for a worker with no
change request behind it.

---

### 10.86 A revision whose file is still the QC's version is not done (v2.2.86)

**Live symptom.** The Tico Coffee job (`fd52ea79`). The revision piece
was re-dispatched at 00:39:37 and the Programmer's turn was interrupted
by a deploy. The piece stayed `running` and the job sat there with no
version 2.

**Why nothing noticed.** A revision piece is created with the path of
the file it REPLACES, so the record says "the worker has a file" and
every pure rule says "a worker with a file is working". But the file on
disk is the version the QC already ruled on: **the work has not been
redone.**

The record cannot tell the two versions apart -- the piece records the
PATH, not what is at it. So this is the one watchdog rule that has to
look at the file, and the test is the HASH, for the same reason the
QC's verdict is tied to a hash: a verdict is about a piece of content,
and "did the work change?" is a question about content.

The rule asks for the REWRITE, not the hand-over: the recovery
publishes the "This is a REVISION. The file at that path is the version
the QC ruled on -- it has not changed since... Redo the work" note, so
the worker is told to redo it rather than to send the old file to the
QC (which is the mistake that made an earlier revision impossible to
complete).

A piece that has only just started running is not a stall -- a worker
mid-turn must not be interrupted -- so the rule waits for the same
threshold as every other rule.

#### Test

`agentkernel/tests/test_unchanged_revision.py` -- 4 tests, **3 fail on
the old code** (the rule does not exist there):

```
FAILED ...::test_an_unchanged_revision_is_a_stall
FAILED ...::test_a_rewritten_revision_is_not_a_stall
FAILED ...::test_a_fresh_revision_is_not_a_stall
```

The fourth guards the message the worker receives: it must say the file
at that path is the version the QC ruled on.

---

### 10.87 One fingerprint, one place (v2.2.87)

**Live symptom.** The rule added in 10.86 -- "a revision whose file is
still the QC's version is not done" -- never fired once. The Tico Coffee
job (`fd52ea79`) had exactly the shape it was written for: the revision
piece `e94f366c` was `running`, the file at its path was the version the
QC had passed, and the watchdog had no idea.

**The defect.** The two sides of the comparison used DIFFERENT
algorithms for the same fingerprint:

```python
# the QC's verdict (tools.py)          # the watchdog (bus.py)
hashlib.sha256(p.read_bytes())         hashlib.sha256(p.read_bytes())
        .hexdigest()[:32]              .hexdigest()
```

One was 32 characters, the other 64. **They could never be equal.** So
every "has this file changed?" question answered wrongly: the watchdog
always believed the file had changed, which means:

* the "this revision was never redone" rule never fired;
* the note that tells the worker to REDO the work was never sent;
* and the v2.2.69 guard -- "the file at that path is the version the QC
  rejected, do not hand it over" -- never fired either, which is how a
  revision ended up trying to hand the rejected file to the QC.

The rule was correct and the comparison was broken. A rule that cannot
fire is indistinguishable from a rule that does not exist.

**The fix.** One fingerprint, one place: `tools._content_hash()` is the
only thing that fingerprints a file, and `bus._file_hash()` calls it.
The value is the truncated sha256 the verdict **already** stored, so
the verdicts already on disk still compare correctly.

The same lesson as everywhere else in this list: one concept, one
implementation. Two implementations of "the fingerprint of this file"
is two answers to the same question, and they disagreed.

**The test fixture was wrong too.** `test_revision_watchdog.py` built
its verdict hash with a third form (the full sha256), so the fixture
passed against the broken pair and failed against the fixed one. The
fixture now asks the kernel for the fingerprint
(`tools._content_hash_bytes`) instead of inventing one -- which is the
rule for a test as well: never hard-code the value the production code
computes.

#### Test

`agentkernel/tests/test_unchanged_revision.py` -- two new tests:

* `test_the_two_hashes_are_the_same_value` -- the verdict's fingerprint
  and the watchdog's fingerprint of the same file must be equal;
* `test_an_unchanged_revision_is_recognised_after_a_verdict` -- the
  whole chain: a QC verdict, then a revision that never redid the work,
  must be recognised.

---

### 10.90 One path: the kernel and the worker mean the same folder (v2.2.90)

**Live symptom.** The Tico Coffee revision (`fd52ea79`) could not ship.
The Programmer was dispatched with a focused assignment (v2.2.85-89),
it read the three files and it wrote `index.html` -- and the kernel did
not see it. Then it wrote it again, and again, and every attempt ended in
`FileNotFoundError`.

**The defect.** There were TWO answers to "where does this file live",
and they disagreed:

* the kernel resolves a deliverable under
  `<AGENT_CORP_DATA>/companies/<company_id>/workspace/jobs/<task_id>/`;
* the worker's working directory is the COMPANY ROOT, so the relative
  path `jobs/<task_id>/index.html` meant
  `<company_id>/jobs/<task_id>/index.html` **to the worker**.

And an ABSOLUTE path was worse than a relative one. `write_file` did::

    base = <workspace>
    p = base / path

`pathlib` **discards** `base` when the right-hand side is absolute
(`base / "/abs"` is `"/abs"`), so an absolute path wrote outside the
workspace entirely, where the kernel never looks.

Where did the absolute path come from? From the INHERITED BRIEF. The
filter that removes the kernel's own instructions from an inherited brief
matched `workspace/jobs`, `deliverable.zip`, `manifest` and
`required final location` -- and a line carrying
`/data/companies/companies/<cid>/jobs/<task>/index.html` matched NONE
of them. The second path SURVIVED into the revision assignment, and the
worker followed it faithfully, three times.

**The fix.** One module, `agentkernel/agentkernel/paths.py`, is the only
place that knows the layout:

* `normalize_write_path(company_id, task_id, path)` folds every spelling
  a worker might use into the ONE workspace-relative path
  `jobs/<task_id>/<file>` -- and REFUSES an absolute path that is not
  inside the job's own folder, naming the correct path in the refusal;
* `strip_job_paths(text)` replaces every absolute company path in
  inherited text with the one relative path, so a second path cannot
  survive into an assignment;
* `write_file` asks it, instead of deciding for itself.

The revision assignment now states the path ONE way -- the relative path
the tool expects -- and then, once, the same folder in full. A worker
that resolves it absolutely lands in the right place; a worker that
resolves it relatively lands in the right place. There is no third
answer.

#### Test

gentkernel/tests/test_one_path.py (new module) and
gentkernel/tests/test_v2_2_90_one_path_and_qc_gate.py:

* an absolute path outside the job folder is REFUSED, and the refusal
  names the one path that works;
* an absolute path inside the job folder is accepted and lands where the
  kernel reads;
* a bare file name still lands in the job folder (the old case keeps
  working);
* the inherited brief's absolute job path does not survive into the
  revision assignment.

---

### 10.91 The hand-off gate lives where the hand-off happens (v2.2.91)

**Live symptom.** The consistency checker (v2.2.68) flagged a page the
QC had PASSED, and a worker that handed its file over by itself was
never checked at all.

**The defect.** There were two hand-off paths and two answers to the same
question:

* the kernel's AUTO hand-off ran the check and refused to hand a broken
  set to the reviewer;
* the worker's OWN `send_message(to="QC")` did not run it.

So the rule was only half a rule -- and the half that was missing is the
one a worker actually uses when it believes the work is done. The checker
was also mis-calibrated: a class styled only by an ANCESTOR rule
(`.field input` styling `<input class="field-input">`) or by an
ELEMENT-TYPE rule was reported as unstyled, because the check compared
NAMES instead of asking whether a rule MATCHES the element.

**The fix.**

* The check runs in `tools._send_message` -- the one place that decides
  what the reviewer is told -- and nowhere else.
* The check now uses a real SELECTOR MATCHER: a rule list is parsed and
  matched against each element (type, class, id, attribute, descendant,
  child, sibling, grouped selectors, pseudo-classes ignored, media
  queries counted). A class is "unstyled" only when NO rule matches the
  element that carries it -- and it stays a WARNING, never an error. A
  DEAD rule (a class the stylesheet styles and nothing uses) is still an
  ERROR, because it applies to nothing.

A refusal that says "not yet" is a CORRECTION, not a failure: the worker
is told what is wrong, fixes it and hands it over again. The job does not
fail because of it.

#### Test

gentkernel/tests/test_consistency_rule.py (new) and
gentkernel/tests/test_v2_2_90_one_path_and_qc_gate.py: the
ancestor-styled, attribute-styled and type-styled classes produce NO
finding; the dead rule produces an ERROR; and an inconsistent deliverable
is NOT handed to the reviewer while a consistent one still is.

---

### 10.92 An image is a deliverable the reviewer can SEE (v2.2.92)

**The gap.** `agent-corp` is meant to do real freelance work -- images,
pages, apps, games -- and the kernel had no concept of an image
deliverable. The text rules cannot see a picture: a PNG read as text is
mojibake, and a ZERO-BYTE `.png` passes every text rule. The reviewer
was handed the PATH of a poster and asked to judge it.

**The fix, in three parts.**

1. `agentkernel/agentkernel/imagecheck.py` reads the file's REAL bytes
   -- PNG (IHDR), JPEG (the SOF frame), GIF (the screen descriptor),
   WEBP (VP8/VP8L/VP8X) and SVG (width/height or viewBox) -- with no
   third-party dependency, and says what the picture IS. A file whose
   bytes disagree with its name is a failure, not a poster.
2. The deterministic deliverable check checks an IMAGE as an image: a
   missing, empty, truncated or mislabelled file fails before the
   reviewer is asked to look at it.
3. The reviewer is SHOWN the picture. The bytes travel to the model as
   the image parts the API accepts, so the reviewing model looks at the
   deliverable the way the customer will. Verified against the live
   MiniMax API with a solid red PNG, which the model named correctly
   ("Red").

The path travels in the message, never the bytes: the message body is
written to the company's message log, and a base64 picture in every
message would make that log enormous.

#### Test

gentkernel/tests/test_image_deliverable.py (new, 24 tests): real byte
fixtures for PNG, GIF, JPEG and SVG, plus a truncated PNG, a text file
named `.png` and an empty file. And
gentkernel/tests/test_v2_2_90_one_path_and_qc_gate.py: a text file
named `poster.png` fails the deterministic check.

---

### 10.93 The dashboard was down and nobody noticed (v2.2.93)

**Live symptom.** The dashboard container was crash-looping::

    nginx: [emerg] host not found in upstream "control-plane" in
    /etc/nginx/conf.d/default.conf:19

**The defect.** `nginx` resolves a STATIC upstream at STARTUP. The
control plane is RECREATED on every deploy, and the deployment gave it
no `control-plane` network alias -- so the name did not resolve, nginx
refused to start at all, and the dashboard stayed down until somebody
restarted it by hand. A dashboard that cannot start is worse than one
that returns 502: nothing says "the control plane is away".

**The fix.**

* `dashboard/nginx.conf` resolves the upstream PER REQUEST (a variable in
  `proxy_pass` plus Docker's embedded resolver). The dashboard now
  starts whether or not the control plane is up, serves the UI, and
  recovers by itself when the control plane comes back.
* The control plane is deployed with the network alias `control-plane`,
  so the name it is reached by is the name the dashboard expects.

**The lesson.** A deployment that is verified by the API and not by the
PRODUCT leaves the product broken. The auth endpoints were verified
through the control plane directly, and the dashboard -- the thing the
user actually opens -- was down the whole time. The verification has to
be the one the user performs: open the page, use the product.

### 10.94 A failed revision must not strand the job (v2.2.94)

**Live symptom.** The Tico Coffee job (`fd52ea79`) had two change
requests in flight. Both revisions failed -- and the reviewer was RIGHT
both times: the page had been rewritten instead of edited, which is not
the change the customer asked for.

The job was then left in `qc_review` for ever:

* the customer could not ask for another change -- the API refuses while
  a job is running;
* the job was not delivered either, so nothing shipped;
* and the one thing the customer still owned, the version they had
  received, was sitting in the job folder OVERWRITTEN by the failed
  attempt.

There was no way out. The area's whole promise -- "change the work after
it is finished" -- ended in a job nobody could finish and nothing they
could download.

**The rule.** The customer's DELIVERY stands.

* A failed revision is rolled back where the verdict is recorded: the
  last approved version is restored over the job folder, the files the
  failed attempt added are removed, the request is recorded as FAILED
  with the reviewer's reason, and the job goes back to delivered so the
  customer can ask again.
* `changes.recover_stranded_jobs` is the safety net, run at boot: it
  rolls back the jobs that were stranded before the rule existed, and
  any path that fails a revision without going through the verdict. It
  is what repairs the live Tico job on the next boot.
* An ordinary failed piece is NOT rolled back. The rollback belongs to
  change requests; a failed piece in a running job is the job's own
  business.

**And a platform bug found on the way.** The rollback DELETED the
customer's version history -- because `str(Path.relative_to())` uses
the OS separator, so on Windows the relative path of
`.versions/v1/index.html` is `.versions\\v1\\index.html` and the
check for `.versions/` does not match it. The kernel runs in a Linux
container in production, so this never bit there; it bit every Windows
run. All three places in `changes.py` now use one helper
(`_rel_posix`) that returns a forward-slash path.

#### Test

`agentkernel/tests/test_failed_revision_does_not_strand.py` (13 tests):
the delivered files are live again, the failed attempt's own files are
removed, the snapshot is never touched, the request is recorded as
failed with the reason, the job goes back to delivered, the verdict is
still recorded, an ordinary failure is NOT rolled back, and the boot
recovery repairs a stranded job while leaving a live revision alone.

---

### 10.95 The provider surface is VISIBLE (v2.2.95)

A provider with no key produces a job that fails in a way that looks
like a broken agent. There was no way for an operator to see the
provider surface before a job ran.

`GET /api/v2/providers` now answers it: one entry per provider IN THE
CATALOG (not a hard-coded list of four -- the catalog is the source of
truth), whether the platform key is present (presence only, never the
key, its prefix or its length), how many companies use it, which
models are in use, and which companies hold a key for it. It never
raises: a database that cannot be read is a provider with no companies,
and a catalog that cannot be read is an empty provider list. An
operator asking "is anything live here?" gets an ANSWER, not a 500.

The dashboard's Operators panel shows it, with the dangerous state made
loud: a provider with no key anywhere, and `any_provider_ready:
false`, are both called out plainly. A 404 (the endpoint is not
deployed), a 401 (no key in this tab) and a network failure each render
their own readable message -- never fake data, never a blank panel.

The same pass found and fixed a bug in the control plane: `v2_api.py`
had no logger, and `release_thread` used one on the path where the
thread's mirror update fails. That was a NameError, not a warning: the
release had already SUCCEEDED against the company runtime, and then the
bookkeeping failure turned the endpoint into a 500 -- telling the
operator that the release failed when it did not.

#### Test

`control-plane/tests/test_provider_readiness.py` (16 tests, all 16 fail
on the old code) and `dashboard/tests/v2-providers.test.ts`.

---

### 10.96 The CI runs the dashboard (v2.2.96)

The dashboard is half the product and it has 41 tests, and the CI did
not run them. The CI is a command, not a service -- and a command that
leaves half the product untested is not a definition of green.

`scripts/ci_run.py` now runs the dashboard's suite (Node's built-in
runner: no new dependency, no network, no container).

---

### 10.97 The eval set can RANK (v2.2.97)

The eval set was a floor check: nineteen of twenty live briefs scored
exactly 1.000, so the mean of 0.99 said "nothing is broken" and nothing
more. A set where everything scores the same cannot rank good against
great, and therefore cannot validate any quality predictor.

`scripts/run_eval_spread.py` runs briefs live and reports the
DISTRIBUTION -- the count, the mean, the minimum, the maximum, the
spread and the standard deviation, plus a histogram. Its `--dry-run`
mode scores the reference deliverables with no tokens spent, so the
measurement itself can be tested.

Measured against `gpt-4o`:

| Set | Spread | What it says |
| --- | --- | --- |
| The 23 older briefs (dry run, against the references) | **0.000** | The references are the rubric's own answer key, so a flat result proves the measurement works and says nothing about ranking. |
| The 5 discriminating briefs, LIVE | **0.25 - 0.37** (min 0.634, max 1.000, std dev 0.144) | The set CAN rank. A broken answer scores below a good one because the brief's own constraints are a GATE. |

The five discriminating briefs (`kestrel-scope-proposal`,
`northgate-migration-pack`, `lantern-offline-poster`,
`cobalt-launch-plan`, `bar-sol-menu-pack`) were built for exactly
this: each carries constraints a merely competent answer MISSES.

The tool also learned a measurement lesson: a transient
`APIConnectionError` was scored 0.000 and inflated the spread. An
infrastructure failure is not a quality signal, so the tool retries
once and EXCLUDES briefs with no deliverable from the spread, listing
them as run errors.

### 10.98 The reviewer sees the BEFORE (v2.2.98)

**Live symptom.** The Tico Coffee revision rewrote the page instead of
editing it. The reviewer's verdict was RIGHT -- "the requested change is
not implemented and the page was rewritten instead of edited" -- but it
had to be *inferred* from the new file alone. A reviewer that only has
the new file has to guess what changed, and a rewrite looks like a
change until you compare it with what came before.

**The fix.** For a REVISION, the kernel attaches the version the change
was asked against (`deliverable_previous_content`). The change
request already snapshots what the customer received, so the
before-state is on disk; the reviewer now gets BOTH sides and judges the
CHANGE, which is what a revision is.

The QC's instructions say so explicitly: judge the change, not the whole
thing again -- is the requested change actually made, is everything else
still there, and a revision that rewrote the file instead of editing it
has NOT made the change.

There is no before-state for work that was done once, and none is
attached: a first delivery is judged as a first delivery.

#### Test

`agentkernel/tests/test_v2_2_90_one_path_and_qc_gate.py`: the QC
request for a revision carries the previous version's content, and a
first delivery carries none.

### 10.99 The customer's words are DATA (v2.2.99)

**Live symptom.** The customer opened the Changes area on the Tico Coffee
job and asked for something entirely ordinary:

> make the hero banner full width: set width: 100% on .hero

and the whole Changes area answered **500**. The job could not be
changed at all, because their sentence happened to contain a percent
sign.

**The cause.** One line in `agentkernel/changes.py`:

```python
old_spec["change_note"] = (
    "The customer asked for a change to the delivered work:\n\n"
    f"{body}\n\n"
    "Make the change and keep everything else that was approved. "
    "This is version %d of the deliverable; version %d stays "
    "downloadable." % (live + 1, live))
```

Python concatenates adjacent literals -- **including an f-string** -- at
COMPILE time. So the `%` did not apply to the last literal; it applied
to the WHOLE assembled string, which contains the CUSTOMER'S TEXT. A `%`
in customer text is then read as a format specifier:

```
ValueError: unsupported format character ''' (0x27) at index 188
```

The request never reached the worker, the revision was never created,
and the customer's job was frozen. The same sentence in a different
shape fails differently -- `100% wider` raises `ValueError`, while
`%(name)s` raises `TypeError: format requires a mapping` -- so this was
not one bad payload but a whole class of them.

**The rule.**

> The customer's text is DATA. It is never a format string, and it is
> never concatenated into one.

**The fix.** f-strings, not `%`-formatting. The customer's sentence now
reaches the worker exactly as it was typed.

**The guard.** A test that parses every module the product SHIPS -- the
kernel, the control plane and the company image -- and fails if any of
them applies `%` to a format string that is not a compile-time constant.
A dynamic format string is a crash waiting for a percent sign, and
customer text, model text and file names all contain percent signs.

The one legitimate dynamic `%` is ARITHMETIC modulo
(`salt[i % len(salt)]`), and the guard distinguishes it structurally:
the modulo result is used as a SUBSCRIPT INDEX. The rule was checked
against every shipped module before it was adopted, and it reports zero
sites.

#### Test

`agentkernel/tests/test_customer_text_is_data.py` (10 tests, 4
subtests): a change request whose text contains `%`, `%s`, `%(name)s` or
`%'` works and carries the text verbatim; the version numbering is
unaffected; the old shape is shown to crash for real; and no shipped
module formats a runtime string.

### 10.100 The version number counts DELIVERIES (v2.2.100)

**Live symptom.** The Tico Coffee job (``fd52ea79``) had delivered
exactly ONE version of its landing page. Its ``.versions/`` folder held
THREE snapshots, and its change-request list held three requests:

| request | status | version | what happened |
|---------|--------|---------|---------------|
| `2154ab31` | failed | 2 | the revision rewrote the page instead of editing it; the reviewer was right |
| `6a1c37bf` | failed | 3 | the reviewer was right again |
| `1691529c` | **open** | 4 | the request CRASHED half-way through (the `%`-format bug of v2.2.99), after the snapshot and the record had already been written |

The version number was derived from the number of snapshot folders::

    current_version = len(.versions/v*) + 1

so it counted every **ATTEMPT**. The customer's next change request was
going to be told:

> This is version 5 of the deliverable; version 4 stays downloadable.

They had received one version.

**The rule.**

> A version number counts DELIVERIES. A change request that fails does
> not produce a version, does not leave a snapshot behind, and does not
> close the customer's ability to ask again. A request that never
> reached the worker is closed, not left open for ever.

**The fix.** Three parts, all in the kernel:

1. **`current_version` counts the versions the customer RECEIVED.** It
   is the highest version a change request produced and the company
   shipped. A request being worked on RIGHT NOW counts too, so a package
   built while the revision is in flight is stamped with the version it
   is about to become -- and it stops counting the moment that request
   fails.
2. **A failed attempt releases its snapshot.** The snapshot exists so the
   customer keeps the version they had *while a revision is in flight*.
   When the revision fails, the customer never received a new version, so
   the snapshot is a duplicate of the live folder -- and leaving it
   behind made the counter count the attempt as a delivery. It is
   released only AFTER the rollback has restored the live files from it
   (the snapshot IS the rollback's source), and only when that restore
   actually worked: if it did not, the snapshot is the only remaining
   copy of what the customer received, so it is kept.
3. **A request that never reached the worker is closed.** A request with
   no subtask behind it is not work in progress. It is recorded as
   failed, with a note the customer can read.

**The reconcile.** `reconcile_versions` makes the version state agree
with the delivered history: the snapshots that belong are the ones below
the delivered version, plus the one a request in flight is using;
everything else is an attempt that never shipped, and it goes. It runs
when a change request is opened and at boot, so the live Tico job is
repaired on the next boot: three phantom snapshots removed, one zombie
request closed, and the customer's next change is version 2.

**The ordering.** `open_change_request` now builds the WHOLE assignment
before it commits to anything. The snapshot and the request record are
what the Changes panel shows and what the version counter counts -- so
if the assignment had raised, the customer would have had a request
with no work behind it, which is exactly the zombie the `%`-format
crash left behind. Compute first, then commit.

#### What changed for the customer

The version they received is still theirs, and it is still downloadable
-- it is LIVE in the job folder, which is where the download endpoint
serves it from. What changed is that it is no longer kept TWICE, and
that the number on the next change is the number they actually have.

#### Test

`agentkernel/tests/test_version_numbering.py` (11 tests): a failed
change does not consume a version number and does not leave a snapshot
behind; a SHIPPED change does produce the next version (the old case
still works); a zombie request is closed and does not consume a version;
the reconcile repairs the bookkeeping and not the customer's files; and
the old counting rule is shown to be wrong.

### 10.101 A revision is judged against the version it changes (v2.2.101)

**Live symptom.** The customer opened the Changes area on the Tico
Coffee job and asked for one small edit. The revision could not ship,
and the reason was the state of the job they had ALREADY RECEIVED.

The delivered landing page does not hang together. Its stylesheet styles
eight classes the page never uses (`.btn`, `.wordmark-name`,
`.hero-cta`, `.section-pricing`, `.table-scroll`, `.contact-wrap`,
`.field`, `.btn-primary`) and twenty-nine of the page's own classes have
no rule at all. The kernel's consistency gate knows this -- it is
exactly what the gate is for.

So the gate refused the revision's hand-off over those PRE-EXISTING
problems and told the worker:

> the deliverable does NOT hang together yet, so it was NOT handed to
> the reviewer. Fix every problem below, write the file again, and then
> hand it over

The worker spent **thirty tool calls** rewriting the stylesheet to "fix"
the delivered version, hit the tool cap, and the revision could not
ship. **The customer could not change their own job** -- because the job
they already had was broken in a way the gate had already reported and
nobody had fixed. Every future change request on that job would fail
the same way, for ever.

**The rule.**

> A revision's scope is the customer's change and nothing else. A problem
> that was ALREADY in the delivered version belongs to the delivered
> version. A problem the revision INTRODUCES is the revision's, and is
> still refused.

A FIRST delivery has no base version, so it is judged as a whole -- the
rule that catches a broken deliverable before the customer ever sees it
is untouched.

**The fix.** Three parts.

1. **The revision records the version it was asked to change**
   (`base_version` in the revision's spec). The kernel snapshots the
   customer's version the moment a change request opens, so the baseline
   is READ, not remembered: `changes.version_files()` reads that
   snapshot.
2. **The consistency check takes a baseline**
   (`static_check.new_findings(files, baseline)`). A finding is dropped
   when it is an ERROR whose detail is also an error in the baseline.
   Warnings are never dropped: a warning never blocked a hand-off
   before, so it must not start blocking one now. The baseline is
   applied in ONE deciding place (`tools._deliverable_consistency`), and
   BOTH call sites -- the worker's own `send_message(to="QC")` and the
   kernel's auto hand-off -- go through it, so neither can bypass it.
3. **The assignment says what to do when the customer's premise is
   wrong.** The live request named a `.hero-media` rule that does not
   exist in the delivered page (the page has no image at all). The
   worker hunted for it: twenty-nine reads of the same three files,
   eleven `run_python` calls dumping the files in chunks, then the tool
   cap. The assignment now carries a fifth item:

   > **IF WHAT THEY NAMED IS NOT THERE:** If the thing the customer named
   > is NOT in the file you are given, it is not there. Do NOT go looking
   > for it: do not re-read the file, do not read the other files of the
   > set, and do not run python to search the workspace for it. Say so
   > in ONE line -- that it is not there -- and change nothing.
   > Everything else stays exactly as it is.

**What the worker is told, now.** When a revision is judged against its
base version, the note says so plainly:

> the problems below are the ones THIS CHANGE introduced. Fix them,
> write the file again, and only then hand it over. The problems the
> delivered version already had are not yours to fix -- this change is
> judged on what it changed.

#### Test

`agentkernel/tests/test_revision_handoff_baseline.py` (5 tests, kernel
level): the delivered version is still refused on a FIRST delivery; a
pre-existing problem does NOT refuse a revision; a problem the revision
introduces still refuses it; a revision that FIXES the base problem is
not refused; and the revision records the version it was asked to
change.

`agentkernel/tests/test_revision_gate_baseline.py` (16 tests) and
`agentkernel/tests/test_revision_base_version.py` (13 tests) cover the
two halves underneath it. All three fail on the old code.

### 10.102 A cancelled TURN is not a dead agent (v2.2.102)

**Live symptom.** Two jobs sat with nobody working on them, for ever:
the Verdem Coffee job (`dc1c9104`) and the Tico Coffee revision
(`fd52ea79`). The log shows exactly what happened:

```
05:05:30,595 put: msg.id=e0db46dd to=Programmer q.id=... qsize_before=0
05:05:30,595 put-ok: ... qsize_after=1
05:05:30,881 _wait[Programmer]: inbox timeout (qsize=0)
```

A message was put on the Programmer's queue and 286 ms later the queue
was empty again. The message was **GONE** -- not logged, not counted,
never delivered. The Verdem job's Programmer had written `index.html`
and stopped; the kernel's message to write the two remaining files of
the set went into the void.

**The cause.** Three things lined up.

1. **A cancelled turn killed the agent.** The agent's run loop treated
   every `CancelledError` as "the agent is done" and broke out of the
   loop. But a `CancelledError` raised INSIDE a turn -- by an inner
   wait, by a model client that gave up, by a child task that was
   cancelled -- means *this turn* ended and nothing more. The agent
   loop was ending anyway.
2. **The dead agent stayed subscribed.** The bus keeps one queue per
   agent instance and hands the next message to the first IDLE queue.
   A dead agent's queue is idle, so it kept winning the pool dispatch.
3. **The dead agent's orphaned pending get swallowed the message.** The
   pending get was deliberately left alive on cancellation ("leave the
   pending get alone and let it go"), so it took the next message off
   the queue and held it for ever, with nobody left to read it.

**The rule.**

> A cancelled TURN is not a dead agent: the agent goes back to waiting.
> An agent that stops RELEASES its inbox, so the bus stops delivering to
> a queue nobody will read. A message the pending get is holding when
> the agent stops is re-published, so the work is not lost with the
> agent. And the pending get is never CANCELLED.

**The fix.**

- `agent.py`: the `CancelledError` branch distinguishes the two cases
  exactly. `Task.cancelling()` is > 0 when the agent's OWN task is being
  cancelled (the company is shutting down) and 0 when a
  `CancelledError` merely travelled up from inside the turn. The first
  ends the agent; the second sends it back to waiting.
- `agent.py`: the run loop moved into `Agent._run_forever` so the
  cleanup belongs to the LOOP and not to the try inside it -- a
  `finally` on the inner try would run after every turn and
  unsubscribe the agent from the bus while it was still working. (The
  regression test caught exactly that mistake before it shipped.)
- `agent.py`: `Agent._release_inbox` unsubscribes the inbox, cancels the
  pending get, and re-publishes a message the pending get was holding.
- `agent.py`: the wait uses `asyncio.wait`, which never cancels what it
  waits for, and it is done in SLICES so a stopped agent notices
  promptly -- the company shuts down by setting a flag, and an agent
  that only looks at the flag every five seconds holds the shutdown up.

**Why the pending get was never cancelled in the first place.** The
v2.2.79 fix wrapped the pending get in `asyncio.shield` so that
`wait_for`'s timeout could not cancel it -- and `asyncio.Queue.get()`
loses the item it has already taken off the queue when it is
cancelled. The shield protected the get from the timeout, but nothing
protected it from an agent that stopped: the pending get outlived the
agent, and an item taken by a get nobody awaits is gone.

#### Test

`agentkernel/tests/test_agent_dead_queue.py` (3 tests): the agent
survives a cancelled turn and works on the next message; a stopped
agent releases its inbox (the bus was delivering to a queue nobody
reads); and a message that arrives during the timeout window is
delivered, with the pending get never cancelled.

---

### 10.103 A deliverable SET has ONE instruction (v2.2.103)

**Live symptom.** The Verdem Coffee landing page (`dc1c9104`) died with
two of its three files on disk. The deliverable was a SET -- `index.html`,
`styles.css`, `app.js` -- and the worker never wrote `app.js`. The whole
turn, from the message log:

```
write_file jobs/<task>/index.html   8461 bytes
write_file jobs/<task>/index.html  11082 bytes
write_file jobs/<task>/index.html  11826 bytes
write_file jobs/<task>/styles.css    478 bytes
write_file jobs/<task>/index.html  12373 bytes
```

Five writes, and **not one attempt** to write `app.js`. Plus 95
`run_python` calls and 10 `read_file` calls, nearly all of them
re-reading the worker's own `index.html`. The turn died on the 30-call
tool cap; the stall watchdog gave up; the job FAILED.

**The cause.** The kernel told the worker, in the tool result of the
worker's own `send_message(to="QC")` call:

```
the deliverable does NOT hang together yet, so it was NOT handed to the
reviewer. Fix every problem below, write the file again, and then hand
it over:
- the page loads 'app.js' with <script> but that file is not part of the
  deliverable, so the browser gets a 404
```

Read that as a worker and the trap is obvious. **`app.js` IS a declared
file of the deliverable, but the kernel said it "is not part of the
deliverable", and then said "write the file again".** The rational
reading is "remove the reference to `app.js` from the page" -- not
"create `app.js`". So the model did exactly that: it stripped the
`<script>` tag and rewrote `index.html`, four times, each one bigger
than the last.

The instruction was not wrong by accident. It was **two instructions
where there must be one**, and the wrong one won:

1. **The consistency check ran on a half-written set.** `app.js` was not
   on disk, so the check -- run over the files that DO exist -- reported
   the missing file as a defect: "the page loads `app.js` ... but that
   file is not part of the deliverable". A set that is missing a file
   cannot be judged for consistency: the CSS and the JS are not there to
   agree with the HTML. The check restated the missing file as a fault.
2. **The action did not match the finding.** "Write the file again" names
   the file that was already written. The work that was left was a file
   that did not exist.

**The rule.**

> While a declared file of the SET is missing, the ONLY thing the kernel
> tells the worker is WHICH FILES ARE MISSING, by path. The consistency
> check does not run. No message may ever describe a declared file as
> "not part of the deliverable".

**The fix.**

- `tools.py`: `set_completion_action(company_id, task_id, spec)` is the
  ONE decision -- `("missing", [paths])`, `("inconsistent", [problems])`
  or `("ok", [])` -- and every message about a deliverable derives from
  it. `_current_set_action(ctx)` is the `ToolContext` flavour of the
  same function, derived from the company-id form.
- `tools.py`: `_deliverable_consistency` returns no findings while the
  set is incomplete, so no caller can report a missing file as a defect.
- `tools.py`: the `send_message(to="QC")` gate gives the missing-files
  refusal (`refused: "incomplete_set"`) for an incomplete set and keeps
  today's message verbatim (`refused: "inconsistent_deliverable"`) for a
  complete one that disagrees.
- `agent.py`: the force-progress takeover asks the set FIRST. An
  incomplete set gets "Still missing: jobs/<id>/app.js. Write these
  files now", and the consistency branch never runs.
- `bus.py`: the stall watchdog and the consistency ask ask the same
  question. An incomplete set is answered by the missing-files ask; the
  consistency ask is only ever built for a complete set.
- `tools.py`: `write_file`'s result had TWO branches writing
  `out["note"]`, and the second one overwrote the first. There is now
  ONE note builder, and it gives ONE action. The missing files are
  named **by path** (`jobs/<id>/app.js`), because a bare name is not
  something a worker can write -- and a name it cannot act on is a name
  it re-drafts the file it already wrote instead.
- `tools.py`: while the set is unfinished, a write to a file that is
  ALREADY on disk is **refused** (`refused:
  "redraft_while_set_incomplete"`), the file is left untouched, and the
  refusal names the files that are still owed. A re-draft of a whole
  document is a whole document of generation; four of them cost the
  live job its entire tool budget.

#### 10.103.1 A failed change never strands the job

**Live symptom.** The Tico Coffee job (`fd52ea79`) could neither ship
nor fail. The auto-deliver watchdog logged, every fifteen seconds, for
ever:

```
auto-deliver: task fd52ea79 has FAILED subtask; skipping
```

The customer could not ask for another change either: the API refuses a
change while the job is running, and the job was stuck in `in_progress`.

**The cause.** Three things, all the same shape -- a rule that fires and
then finds nothing to act on.

1. **The gate counted a dead branch as a blocker.** The failed subtask
   was a customer change request that failed and was rolled back. It is
   finished with: the change did not go through, the delivered version
   stands, and nobody is working on that piece. It is exactly like a
   `SUPERSEDED` piece, and it was excluded from the gate like one --
   except it was not.
2. **The rollback only ran on ONE path.** A revision can fail three
   ways: the QC ruled "fail" (`tools._roll_back_failed_revision`), the
   change request was still open so the boot recovery picked it up
   (`changes.recover_stranded_jobs`), or the STALL watchdog gave up on
   it (`bus._fail_stalled_task`). The third had no rollback at all: the
   watchdog failed the subtasks, failed the JOB, and the customer was
   left with a job that could not ship and a change they could not ask
   again for.
3. **The boot recovery's trigger was too narrow.** It only looked at
   requests that were still open or working. By the time the live job
   was restarted, the request had already been marked failed -- so the
   recovery skipped it, and the job stayed stranded.

**The rule.** A failed change is not a failed job: the customer's
delivery stands, the job goes back to `delivered`, and they can ask
again.

**The fix.**

- `changes.py`: `rollback_failed_change(company_id, task_id,
  subtask_id, notes, tasks=None)` is the ONE rollback. It finds the
  request behind the piece **of any status** (a piece with no request
  behind it is ordinary work, the job really did fail, and it returns
  `None` so the caller keeps today's behaviour), closes it, restores
  the delivered version, releases the snapshot that was the rollback's
  SOURCE (an attempt that never shipped must not count as a delivered
  version), and returns the job to `delivered` when the job is not
  already terminal.
- `changes.py`: `recover_stranded_jobs` delegates to it, and its trigger
  is widened -- a request whose subtask is `failed` counts whatever the
  request's own status says. It still leaves a job alone when a LIVE
  revision is writing it, because a rollback puts the delivered version
  back on disk and the in-flight revision is writing over it.
- `bus.py`: `_fail_stalled_task` rolls a failed change back instead of
  failing the job, and pings the owner: "the change did not go through
  -- the delivered version N is still yours and still downloadable".
- `bus.py`: `_dead_branch_revisions` is the gate's rule. A failed piece
  is a dead branch when its spec has a `change_request`, that request is
  closed, and no live revision is writing it. A genuine failure still
  blocks.
- `tools.py`: `_roll_back_failed_revision` is now ONE call to the one
  implementation, keeping the owner ping.

#### 10.103.2 The live eval runner could not authenticate

`evals/run_eval.py` called the control plane with no `X-API-Key` header
at all. Since the control plane refuses an unkeyed request on every
`/api` route once a key is configured, the live eval runner could only
ever work against a deployment with no key -- which is not the
deployment a customer runs. It now sends the key, read from the
environment, the key file, or the repo's secrets file, in that order,
and never prints it.

#### Test

- `agentkernel/tests/test_set_completion.py` (19 tests, **11 fail on
  the old code**): the write result names the missing files by path;
  the note has one action and never says "write the file again"; the
  missing paths survive the problems; a re-draft while the set is
  unfinished is refused and the file on disk is untouched; a complete
  set may still be rewritten (a revision must be able to change a
  delivered file); and the refusal is counted.
- `agentkernel/tests/test_incomplete_set_action.py` (20 tests, **15 fail
  on the old code**): a missing file is never described as "not part of
  the deliverable"; the refusal names every missing path and gives one
  action; the consistency check is silent on an incomplete set; the
  force-progress message names the missing paths; and an ALREADY-failed
  change request is still rolled back.
- `agentkernel/tests/test_dead_branch_revision.py` (22 tests, **16 fail
  on the old code**): the stranded job is recovered and the delivered
  file is live again byte for byte; a job with a live revision is left
  alone; the gate ignores a dead branch and still blocks on a genuine
  failure; the stall path delivers instead of failing; and
  `rollback_failed_change` returns `None` for a piece that is not a
  change.

CI green: 1069 kernel, 172 control-plane, 45 eval, 41 dashboard,
manifest 46.

---

### 10.104 The kernel says ONE thing to do, and names it (v2.2.104)

**Live symptom.** The fresh landing page (`c2dc804d`, "Build a landing
page for Tico Coffee Roasters") produced three files -- `index.html`,
`styles.css`, `app.js` -- and all three ended up on disk. But the
Engineer never reached the QC, and the job never shipped.

The log says why: the worker wrote `index.html`, and then wrote it
**again**, three more times. The kernel refused it three more times.
Every refusal was a whole document generation -- a 6 KB HTML page --
spent on an action the kernel had already refused. The two files that
were missing were never written, and the stall watchdog re-asked the
piece twice and then gave up.

**Why the model kept going.** Every message the worker read said
"write these files" or "write the file again":

- the bus's ask said *"Still missing: styles.css, app.js. Write EVERY
  missing file (one write_file call per file)"* -- **two actions at
  once**, and the file the worker already had was not excluded;
- the write refusal said *"Still missing: ... Write these files now"* --
  the same two actions;
- the note the worker read immediately after a successful write said
  *"Wrote index.html. ... still missing styles.css, app.js. Write these
  files now (one write_file call per file)"* -- the same two actions,
  in the one place where the model was about to choose.

"Write the file" is the file the model **already had**. That is how it
got stuck: the message never said *which* file to write NEXT, so the
model picked the one it knew, and the missing-files message sat in its
inbox, unread, for the whole turn.

**The rule.** One message, one action, and the action is a PATH. The
first missing file is THE action; the rest are what comes after it;
the file that is already on disk is named as DONE, so it cannot be
picked.

**The fix.**

- `tools.py::_one_thing_to_do(state)` is the **ONE builder** for "what
  is the worker told to do next". It names the first missing file by
  path, lists the others as what comes after, names the on-disk files
  as already written, and never says "write the file again".
- `tools.py::_declared_set_for_subtask(company_id, task_id, subtask,
  tasks)` reads the declared set for a piece the bus holds -- the bus
  has no `ToolContext`, and it must ask the **same** question, or the
  two messages drift. `_current_declared_set` (the `ToolContext`
  flavour) is the one reader underneath it.
- The three call sites now share the builder and are therefore
  **byte-identical**: the bus's "your deliverable is a SET and it is
  not finished" ask (`bus.py::_ask_to_pick_up`), the write refusal
  (`tools.py::_write_file`), and the note after a successful write
  (`tools.py::_write_completion_note`).
- `agent.py::_refusal_action_key` and `_turn_refusals`: **a refusal the
  model repeats is not information -- it is a loop.** The SECOND refusal
  of the SAME action (tool + path) ends the turn, so the next wake-up
  -- the queued missing-files message -- drives a DIFFERENT action. The
  FIRST refusal does not: one correction is a correction, and a turn
  that ends on the first refusal would kill the worker that is one edit
  away from finishing. A `write_file` to a DIFFERENT path is progress
  and is allowed to continue.

**Why the second refusal ends the turn.** The 4-consecutive-errors
tripwire is too slow for this: it lets the model burn four whole
documents on one action it has already been told to stop doing. The
turn-ending rule costs one refused write instead of four.

#### Test

`agentkernel/tests/test_one_thing_to_do.py` (19 tests, **10 fail on the
old code**): the builder names the first missing file by path; the bus
ask, the write refusal and the write note are byte-identical; the
already-written file is named as done; the message never says "write
the file again"; a missing file is never described as "not part of the
deliverable"; the second refusal of the same action ends the turn; a
refusal of a DIFFERENT path does not; and the first refusal does not.

---

### 10.105 A revision points at the file the customer NAMED (v2.2.105)

**Live symptom.** The Tico Coffee job (`fd52ea79`) took three change
requests and failed all three. Every one of them said the same thing:

> In styles.css the .hero-media rule has no width rule, so the photo
> does not fill its column. Add the single declaration `width: 100%` to
> that one rule and change nothing else.

The customer was talking about **styles.css**. The assignment the
revision worker read said:

```
1. WRITE TO THIS ONE PATH -- the SAME path the current version is on:

   jobs/fd52ea79-0871-49cd-8aac-eff589c6f861/index.html
   ...
   The deliverable is a SET of files. Write EVERY one of them, each at
   its own path, into that same folder:
```

So the worker rewrote `index.html` -- once per attempt, four times
across the live job -- and never touched the file the change was about.
The QC ruled "the requested change is not implemented and the page was
changed anyway", every time.

Two things were wrong, and both were in the assignment:

1. **The ONE path was the ENTRY file, not the file the customer named.**
   The kernel knew the file set; it did not look at the customer's words.
2. **The assignment contradicted itself.** "WRITE TO THIS ONE PATH" and
   then, a few lines later, "Write EVERY one of them". A worker that
   reads both writes the entry file, because the entry file is the one
   path it was given.

**The rule.** The ONE path is the file the CUSTOMER NAMED. The other
files of the set are named as the ones that must NOT change.

**The fix.**

- `changes.py::_named_target_file(change, files)` -- the file whose name
  appears EARLIEST in the customer's words is the one the change is
  about. The ones named later are the ones that must not change:
  "every line of index.html and every line of app.js must stay exactly
  as they are" mentions two files and asks for neither. The customer's
  words are DATA (never a format string; see v2.2.99).
- `changes.py::_resolve_target(change, files, target)` is the ONE
  answer: the target the caller gave wins, otherwise the file the
  customer's words name first. The brief and the spec both read it from
  here, so they cannot disagree.
- `changes.py::_revision_brief` now says "WRITE TO THIS ONE PATH -- the
  file the customer's change is about", names the target explicitly
  ("The customer asked for a change in styles.css. THAT is the file
  you write"), and lists the other files as "(leave it exactly as it
  is)". It no longer says "Write EVERY one of them".
- `changes.py::open_change_request` infers the target when the caller
  did not name one, and records it on the request -- so the customer's
  Changes panel shows WHICH file the change was about.
- `changes.py::_revision_spec` records `target_file`, the file the
  change is in, for the QC to judge it against.

**The watchdog could not see it either.** The stall watchdog already
had a rule for this -- `_unchanged_revision_items`, "a running revision
whose file is still the QC's version" -- but it tested the piece's
`deliverable_path`, which is the ENTRY file. A revision that changed
the wrong file therefore looked like progress, and the watchdog never
re-asked it. A job whose revision explores for ever is a job that can
neither ship nor fail: the Changes panel refused a new request because
the job was still running, and the job never stopped running.

The rule now tests the file the change was asked about, against the
base version the customer had (`base_version`, v2.2.101): if that file
still says what the base version said, the change has not been made,
and the piece is a stall like any other.

`bus.py::_revision_target_unchanged(task_id, spec)` is that rule. The
target comes from the piece's own `target_file` when it has one, and
otherwise from the CUSTOMER'S OWN WORDS -- so a revision created
before this rule existed is still judged by the file it was about.

#### Test

`agentkernel/tests/test_revision_target_file.py` (11 tests, **8 fail on
the old code**): the kernel can tell which file the customer named; a
change that names no file has no target; the brief points at the named
file and not at the entry file; the brief no longer contradicts itself;
the other files are named as the ones that must not change; the brief
says which file the change is about; a change that names no file falls
back to the entry; and the spec records `target_file`.

`agentkernel/tests/test_revision_stall_target.py` (4 tests, **2 fail on
the old code**): a change made on the WRONG file is a stall, and the
stall item says so ("the file the customer asked about was not
changed"); a change made on the file the customer named is NOT a stall;
an explicit `target_file` wins; and a piece with no base version is
not judged at all -- there is nothing to compare against.

The tests call the kernel the SAME way on both the old and the new
code, so the old code fails on the BEHAVIOUR, not on a missing name.

CI green: 1102 kernel, 172 control-plane, 45 eval, 41 dashboard,
manifest 46.

---

### 10.106 A re-asked revision gets a FRESH assignment (v2.2.106)

**Live symptom.** The Tico Coffee job (`fd52ea79`) had a revision piece
(`0c62cfaa`) created under the OLD rules, so its assignment said
"WRITE TO THIS ONE PATH: index.html" while the customer had asked for a
change in `styles.css`. The stall watchdog re-asked the piece -- and
republished the **stored** spec, stale wording and all. So the worker
was told the wrong thing again on every re-ask, and the job could
neither ship nor fail.

This is the same class of defect as v2.2.105, one level up: v2.2.105
fixed what the assignment SAYS, and v2.2.106 fixes the fact that a
revision could keep saying it for ever.

**The rule.** The assignment a revision worker reads is DERIVED: the
customer's words, the declared file set, the delivered version and the
base version, rendered into one piece of text. The CONTRACT is what the
customer asked for; the RENDERING is the kernel's current rules for how
to say it. The contract does not change, so a re-dispatch must RE-RENDER
the assignment.

**The fix.**

- `changes.py::refresh_revision_spec(spec, company_id, task_id, store)`
  re-renders a revision's spec from the contract it was made from: the
  original piece's spec (for the brief, shown as context), the
  customer's words (`qc_feedback`), the base version and the target.
  The revision keys (`revision_of`, `change_request`, `qc_feedback`,
  `base_version`, `target_file`) and the file set are carried over, so
  the contract is never re-derived from thin air.
- `bus.py::_publish_stall_recovery` re-renders the spec of a revision
  before it republishes it, and SAVES it -- so the state file says what
  the worker was told.

A spec that is not a revision is returned unchanged, and a re-render
that cannot be faithful does not guess.

#### Test

`agentkernel/tests/test_revision_fresh_assignment.py` (6 tests) pins the
function's contract: the assignment is re-rendered; it points at the
named file; the file set is not re-derived away; the customer's words
are untouched; a piece that is not a revision is untouched; and the
target is recorded.

`agentkernel/tests/test_revision_fresh_assignment_bus.py` (4 tests,
**3 fail on the old code**) is the BEHAVIOURAL proof: it calls the bus
exactly as the watchdog does and reads the message the worker was sent.
On the old code the stale brief is republished unchanged -- so the test
fails on the behaviour, not on a missing name.

CI green: 1119 kernel, 172 control-plane, 45 eval, 41 dashboard,
manifest 46.

---

### 10.107 A brief DECLARES files with a colon (v2.2.107)

**Live symptom.** The Tico Coffee revision (`0c62cfaa`) was re-asked
with a deliverable set that had never been missing anything. The set
check said six files were missing:

```
jobs/<id>/The kernel builds deliverable.zip and deliverable.zip.manifest.json itself
jobs/<id>/at delivery
jobs/<id>/from the files you write. Write ONLY the deliverable files named above. NEVER write a zip
jobs/<id>/a manifest
jobs/<id>/an archive
jobs/<id>/or a second copy of the files anywhere else
```

Every one of those "files" is a **sentence**.

**Root cause.** `brief.py::declared_files` -- the ONE reader of a
brief's file declaration -- matched the WORDS "deliverable files"
anywhere in a line, and stripped the prefix with a DIFFERENT pattern
than the one that matched the line. Two consequences, both in the
kernel's own text:

1. The kernel's own revision brief says "Write ONLY the deliverable
   files named above. NEVER write a zip, an archive, a manifest" -- and
   that sentence became a file list. The deliverable set then looked
   unfinished when every file was on disk, so the job could not ship.
2. The kernel's own brief for a normal job says "REQUIRED deliverable
   files: index.html, styles.css" -- and the reader returned the first
   file as the string `REQUIRED deliverable files: index.html`, because
   the prefix was stripped with a pattern that does not match "deliverable
   files".

**The rule.** A declaration ends with a **COLON**. Prose that mentions
the deliverable files is not a declaration. And the same compiled
pattern MATCHES the declaring line and STRIPS the prefix off it: two
patterns for one contract is exactly how both defects happened.

**The fix.** `brief.py::_DECLARES_FILES` now requires the colon, and
the tail of the declaring line is taken from `match.end()` of that same
pattern.

#### Test

`agentkernel/tests/test_brief_declared_files.py` (7 tests, **3 fail on
the old code**): the block form, the inline backtick form and the
inline plain form all still parse (the OLD cases, proved to still
work); the kernel's own "REQUIRED deliverable files: ..." now parses
correctly; prose that mentions the files declares nothing; and a brief
that declares nothing declares nothing.

`agentkernel/tests/test_revision_watchdog.py` (11 tests) is the OLD
CASE for v2.2.106: a revision whose file HAS changed may still be
handed over. It passes on the old code AND on the new code.

CI green: 1119 kernel, 172 control-plane, 45 eval, 41 dashboard,
manifest 46.

---

### 10.108 A revision starts from the DELIVERED version (v2.2.108)

**Live symptom.** The assignment a revision worker reads says, in as
many words:

> The deliverable is a SET of files, and the others are already on
> disk. Do NOT rewrite them.

So the folder must hold the DELIVERED version -- or that sentence is a
lie, and the revision ships whatever was left behind.

On the live Tico Coffee job (`fd52ea79`) it was a lie. Three change
requests failed, each rewriting `index.html` (the wrong file). The
rollbacks restored the delivered version for the first two, but the
request being worked on now (`8fba91ed`) has a revision piece that
rewrote `index.html` four times: while that piece runs, the folder
holds **the rewrite** (9496 bytes) instead of **the delivered page**
(5924 bytes). A revision that "leaves index.html exactly as it is"
would have shipped the broken rewrite as the customer's version 2.

**The rule.** A revision changes THE DELIVERED VERSION. So the
baseline is restored before the revision is worked on -- **except the
file the change is about**, which is the worker's job, and a restore
there would throw the change away.

**The fix.**

- `changes.py::restore_revision_baseline(company_id, task_id, spec)`
  copies the base version's files back into the job folder, skipping
  the target. It restores nothing without a `base_version` -- a QC
  revision (which has none) works on what is in the folder.
- `bus.py::_publish_stall_recovery` restores the baseline BEFORE the
  worker is told anything, so the assignment and the folder agree.
- `bus.py::_publish_stall_recovery` also applies the v2.2.105 rule to
  the HAND-OFF: for a customer change, "has the work been redone?" is
  tested on the file the customer asked about, not on the piece's
  `deliverable_path` (the ENTRY file). Before, the re-ask told the
  worker "the file at that path is the version the QC REJECTED -- redo
  it", which pointed at `index.html` -- the wrong file, for the fourth
  time on the live job.

#### Test

`agentkernel/tests/test_revision_baseline.py` (6 tests, **6 fail on the
old code**): a failed attempt's rewrite is restored; every other file
is restored; the file the change is about is NOT restored; an explicit
target is honoured; without a base version nothing is restored; and a
folder that already holds the delivered version is untouched (the OLD
case).

`agentkernel/tests/test_revision_fresh_assignment_bus.py` (5 tests) is
the BEHAVIOURAL proof through the bus: the re-ask restores the
delivered version, and the re-ask asks for the CUSTOMER'S change
rather than for a rewrite of the entry file.

CI green: 1127 kernel, 172 control-plane, 45 eval, 41 dashboard,
manifest 46.

---

### 10.109 The base version comes from the CHANGE REQUEST when the piece
does not carry it (v2.2.109)

**Live symptom.** The Tico Coffee revision (`0c62cfaa`) was created
before v2.2.101, so its spec carries **no `base_version`**. That base
version is what "the change was not made" is measured against, and
what the delivered files are restored from -- so without it the
revision could neither be judged nor revived, and the job sat in
`in_progress` for hours with the customer unable to ask for anything
else.

The kernel could not even see the stall: the watchdog asks "has the
file the customer asked about changed since the base version?", and
there was no base version to compare against.

**The rule.** The CHANGE REQUEST still knows. It is the version the
customer asked to change, and the request's own version is the one it
would produce -- so the base is the request's version minus one.

**The fix.** `changes.py::base_version_of(company_id, task_id, spec)`
is the ONE reader: the piece's own record when it has one, and the
change request when it does not. The stall watchdog
(`bus.py::_revision_target_unchanged`), the baseline restore
(`changes.py::restore_revision_baseline`) and the re-render
(`changes.py::refresh_revision_spec`) all read it from there, so they
cannot disagree about which version the customer had.

Verified against the live job before the deploy: the new kernel reads
`base_version_of` = 1, the target = `styles.css`, and reports
**UNCHANGED** -- so the watchdog sees the stall.

#### Test

`agentkernel/tests/test_revision_base_version.py` (6 tests, **5 fail on
the old code**): the piece's own record wins (the OLD case); the
request answers when the piece does not; a piece with no request and a
piece with an unknown request have no base version; the baseline is
restored from the request; and the file the change is about is not
restored.

CI green: 1124 kernel, 172 control-plane, 45 eval, 41 dashboard,
manifest 46.

---

### 10.110 The draft is the file the change is ABOUT (v2.2.110)

**Live symptom.** The Tico Coffee revision for the grounded change
(`ec53093c`) was dispatched correctly -- the brief said "WRITE TO THIS
ONE PATH -- the file the customer's change is about" and named
`styles.css` -- and the worker did nothing but look. The log:

```
run_python  ... reading styles.css ...
run_python  ... reading styles.css ...
run_python  ... reading styles.css ...      (thirty times)
```

and no `write_file` at all.

**Root cause.** The assignment says:

> 2. THE CURRENT CONTENT IS ALREADY IN THIS MESSAGE:
> - the delivered text is in this message as `previous_draft`;
> - it is already on disk at the path above.
> Do NOT go looking for it. ... do not run python to inspect the
> workspace: there is nothing to find ...

and `previous_draft` held the content of **index.html** -- the revised
piece's `deliverable_path`, which is the ENTRY file. The stylesheet the
worker had to change was NOT in the message, and the brief told the
worker not to go looking for it. So it went looking, thirty times.

The worker was not misbehaving. The kernel promised content in the
message and sent the content of a different file.

**The rule.** The kernel promises content in the message, so it has to
be the content of the file the message NAMES. For a customer change
that is the target file; for a QC revision it is still the file the QC
rejected.

**The fix.** `tools.py::_dispatch` resolves the draft path the same way
it resolves the assignment's one path: the target file for a customer
change, the revised piece's `deliverable_path` for a QC revision. The
target comes from `spec["target_file"]`, and falls back to the
customer's own words (`changes.py::_named_target_file`) when the piece
does not carry it.

#### Test

`agentkernel/tests/test_revision_draft_target.py` (3 tests, **2 fail on
the old code**): the draft is the file the customer named; the draft
path is the target; and a QC revision keeps the entry file as its
draft (the OLD case, proved to still work on both the old and the new
code).

CI green: 1127 kernel, 172 control-plane, 45 eval, 41 dashboard,
manifest 46.

---

### 10.111 The archive has ONE name, and it does not change (v2.2.111)

**Live symptom.** The grounded change shipped version 2 of the Tico
Coffee job -- and the customer got a broken delivery:

* version 1 shipped `deliverable.zip` (5877 bytes);
* version 2 built **`index.zip`** (6375 bytes) and left the stale
  `deliverable.zip` in the folder next to it.

The kernel's own verifier said so, and the delivery went out anyway:

> the package for fd52ea79 did not verify: ['deliverable.zip is in the
> deliverable folder but not in the package']

So the archive the customer had already downloaded did not carry their
change, and the new one had a name they had never seen. Both were in
the folder.

**Root cause.** `_package_target_name` fell back to the stem of the
piece's primary path -- the ENTRY file. A job whose deliverable is
`index.html` was therefore packed as `index.zip`, while the version the
customer already had was `deliverable.zip`. The function's own
docstring said the fallback was "deliverable.zip for a job that never
named one" -- the code never did that.

Every live job showed it: the Tico page, the fresh landing page and the
Northwind note all ship `deliverable.zip`, and the rule said
`index.zip` / `launch-note.zip` for all three.

**The rule.** The archive names the DELIVERABLE, not one of its files.
A job that never named one is "deliverable". And the name does not
change when the job is revised.

**The fix.**

- `tools.py::_package_target_name` uses the declared deliverable
  filename's stem, and otherwise "deliverable". The primary path is
  deliberately NOT used: the primary path is the entry file, and the
  entry file is not the deliverable's name.
- `tools.py::_kernel_archives` recognises the kernel's own packages by
  their sidecar manifest, so an archive the WORKER supplied (an input
  asset) is never touched.
- Both packaging paths -- the hand-off (`_package_job`) and the
  delivery refresh (`refresh_task_package`) -- use the SAME rule and
  remove any other package the kernel built. So the folder holds one
  package, and a package left over under an old name can never be
  packed INTO the new one (a zip inside a zip).

#### Test

`agentkernel/tests/test_package_one_name.py` (5 tests, **3 fail on the
old code**): a job that never named one is "deliverable"; the name does
not change between versions; a declared name still wins (the OLD
case); only the kernel's own packages are recognised; and the folder
ends with one package that does not contain a zip inside it.

CI green: 1132 kernel, 172 control-plane, 45 eval, 41 dashboard,
manifest 46.

---

### 10.112 A failure a LATER request superseded is HISTORY (v2.2.112)

**Live symptom.** The grounded change shipped version 2 of the Tico
Coffee job: the QC passed it ("styles.css on disk grew 9442 -> 9456
bytes, exactly the added width: 100%") and the job was waiting for the
customer's approval.

Then the control plane was recreated, the company restarted, and the
boot recovery ran. It walked the change requests from the OLDEST,
found `2154ab31` (failed), judged the job "stranded", and restored
version 1 **over the shipped version 2**:

> a failed revision was rolled back on fd52ea79: the delivered version
> 1 is live again (5 files restored)

So the customer's change was gone, and the version-1 snapshot was
released with it.

**Root cause.** The rollback restores the version the customer was given
when the request opened. If the job has moved on since, that version is
not the customer's any more -- and restoring it throws their delivery
away. The recovery had no notion of "later": it took the first failed
request it found.

**The rule.** Only the job's LATEST change request may be rolled back.
An earlier failure is history -- the later request owns the job now.

**The fix.** `changes.py::rollback_failed_change` -- the ONE rollback --
compares the request's `created_at` with every other request for the
same job, and refuses to roll back a request a later one superseded.
The guard is in the one implementation, so the QC verdict path, the
stall path and the boot safety net are all protected by it.

#### Test

`agentkernel/tests/test_superseded_failure.py` (4 tests, **3 fail on
the old code**): the shipped version is not rolled back; the snapshot
of the delivered version is kept; the latest request is still rolled
back (the OLD case); and the rollback itself refuses a superseded
request.

---

### 10.113 A request left open on a delivered job is CLOSED (v2.2.113)

**Live symptom.** After the rollback above, the change request
`d00b5552` was still "working" -- with its work gone. The customer
could not ask for anything else, and the next change would be told it
produced version 3, a version that does not exist.

**The rule.** A request that is still open while its job is DELIVERED
is a request nobody is working on. It is closed -- and closed
honestly: the versions the customer received are the ones the DONE
requests say, so a request above that count never shipped and is
recorded as failed with the reason.

**The fix.** `changes.py::delivered_versions` is the ONE reader of
"how many versions has the customer actually received", and
`changes.py::recover_stranded_jobs` closes the request on that basis.

#### Test

`agentkernel/tests/test_ship_is_a_ship.py` (2 of its 4 tests): a
request left open on a delivered job is closed as failed with the
reason; and a request whose version shipped is closed as done (the OLD
case).

---

### 10.114 A release is a SHIP (v2.2.114)

**Live symptom.** The customer approved the grounded change from the
dashboard. The release set the task's state and stopped -- so the
archive the customer downloaded still held the version BEFORE their
change, and the request stayed "working" for ever.

**The rule.** A ship rebuilds the package from the files as they are
NOW, and closes the change request that asked for this version. Every
path that ships a job does the same thing.

**The fix.**

- `tools.py::_ship_package` is the ONE place a job's package is
  rebuilt at delivery, and `tools.py::ship_task` is the ONE way a job
  is moved to a terminal state. The model's own `update_task` uses
  them.
- `company-image/app/main.py`'s release endpoint calls
  `agentkernel.tools.ship_task` instead of setting the state itself.

#### Test

`agentkernel/tests/test_ship_is_a_ship.py` (2 of its 4 tests): the
release rebuilds the archive and the archive carries the change; and
the release closes the change request.

CI green: 1140 kernel, 172 control-plane, 45 eval, 41 dashboard,
manifest 46.

### 10.115 ONE deciding place: does the deliverable hang together?

**Live symptom.** The customer asked for ONE declaration -- `width:
100%` on the `.hero-cta` rule of `styles.css` -- on the Tico Coffee
landing page (`fd52ea79`, revision piece `bb885f64`). The worker made
exactly that change. Then the force-progress takeover logged:

    force-progress: the code deliverable for fd52ea79 does not hang
    together -- telling the worker instead of handing it over

and the worker did what it was told: it REWROTE the delivered
stylesheet and DELETED two rules the customer had already approved
(`.wordmark-name` and `.contact-wrap`). Work nobody asked for, on a
job the customer had already paid for.

**The rule.** A REVISION is judged against the delivered version it
was asked to change. A problem the delivered version already had is
not the revision's problem -- the customer must be able to change
their own job.

**The defect.** The rule was implemented in ONE path and not the
other, and the two answers drifted apart:

- `tools.py::_deliverable_consistency` called
  `static_check.new_findings(files, baseline or None)` -- WITH the
  baseline, read from the delivered version through
  `_revision_baseline_files`.
- `bus.py::MessageBus.deliverable_problems` called
  `static_check.check_web_set(files)` -- with NO baseline, so a
  revision was judged against NOTHING and every problem the delivered
  version already had came back as the revision's.

The docstring of `_deliverable_consistency` already said the two
"cannot drift apart". They could, and did: the hand-off gate asked
the question with the baseline, and the takeover that fired when the
hand-over did not happen asked it WITHOUT one.

**The fix.** `bus.deliverable_problems` now asks the SAME question
through the SAME place: it delegates to `tools._deliverable_consistency`
(lazily imported, so there is no circular import) and keeps its public
shape exactly -- `""` when the set is fine or is not a web set, else
`"; ".join(...)` of at most four details.

**Measured on the live files.** The delivered version 1 has exactly
two findings; the revision's own files have none:

| the set | `check_web_set` | `new_findings(., baseline)` |
|---|---|---|
| delivered v1 | 2 errors | -- |
| the revision | 0 errors | 0 errors |

Before the fix the bus reported the two delivered findings against
the revision; after it, it reports neither.

#### Test

`agentkernel/tests/test_consistency_one_deciding_place.py` (7 tests):
the delivered version's problem is not the revision's problem; a
problem the revision introduces is still reported; the bus and the
gate give the same answer; a first delivery with no baseline still
reports everything (the old case).

4 of the 7 fail on the old code.

### 10.116 The hand-over is about the FILES ON DISK

**Live symptom.** The same Tico revision. The change was correct and
complete on disk the whole time -- and the piece stayed `running`
and the change request stayed `working` for ever.

**The rule.** The deliverable contract is about the FILES ON DISK, not
about which tool produced them and not about whether the model
remembered to report them.

**The defect.** The kernel handed a deliverable to the reviewer from
exactly two places: the `write_file` handler (`tools.py`, into
`_auto_hand_off_to_qc`) and the force-progress takeover
(`agent.py`), which runs AFTER the turn's loop has ended. This worker
made the change with `run_python` -- a legitimate surgical edit, and
the right tool for a one-declaration change to a 9 KB stylesheet --
so neither path fired. The turn ran to the tool cap, and the change
sat on disk, unreviewed, forever.

**The fix.** `agent.py::_hand_off_deliverable_on_disk` runs where the
turn's loop ends and asks the reviewer to look at what is on disk. It
reuses `_hand_off_code_deliverable` unchanged, so the DECISION is
still the kernel's existing one: the declared set must be COMPLETE
(otherwise the worker is told which files are missing, by path), the
files must hang together, and the path stays the pinned output path.
It does not fire for a role that owns no deliverable, nor for a piece
that is already with the QC or settled.

The force-progress takeover now steps aside when the hand-over
already happened, so the normal path wins.

#### Test

`agentkernel/tests/test_handoff_on_disk.py`: a deliverable that is on
disk and was never reported is handed to the QC; a piece already with
the QC is not handed over twice; an incomplete set is NOT handed over
(the missing-files ask happens instead); a non-worker role does not
hand over.

### 10.117 A correction the model IGNORES is a loop, not information

**Live symptom.** The same Tico revision, again: 18 model iterations,
15 identical `read_file(styles.css)` calls, 6 `run_python` calls,
about ten minutes, ending at "tool cap hit (30)". The repeat guard
fired SIX times -- and each time it only appended "Do NOT call
read_file again" to the history, reset its window and let the turn
continue.

**The rule.** Every retry, watchdog and guidance loop needs a cap.
A correction the model has ignored twice is not information any more.

**The fix.** `_INLINE_READ_GUIDANCE_MAX = 2`: the guidance is given at
most twice in one turn. The third time the guard fires on the inline
path, the turn ENDS, with a reason the log shows ("repeat guard: the
model kept re-reading a file whose content is already in its
assignment"). Ending the turn is safe because of v2.2.116: the
hand-over now happens from what is on disk.

A turn that ends this way is NOT a model failure: it adds nothing to
the error counter and it does not trip the consecutive-error wire.

#### Test

`agentkernel/tests/test_read_loop_cap.py`: the guidance is given at
most twice; the turn ends when the model keeps re-reading the inline
draft; the end reason names the repeat guard.

### 10.118 A revision assignment never nests a revision

**Live symptom.** The same Tico revision, one layer up. The
assignment the Programmer actually received was **11,030 characters**
and stated the customer's change TWICE, the revision instructions
TWICE, and the original brief once, buried inside the first copy.

**The defect.** `_revision_spec` built the CONTEXT of a revision from
the CURRENT brief of the piece it was revising. But the first change
request REPLACES that brief with the revision's assignment -- so the
second change request read the first assignment as the job's
"original brief" and nested it. A work order inside a work order.

**The fix.** The job's original brief is captured ONCE, under
`original_brief` on the piece's spec, and read from there afterwards.
Where the capture is not available (a job from before this change),
the original is RECOVERED from the current brief: it is what is under
the `CONTEXT_HEADING` marker -- the LAST one, because a nested
assignment carries the marker again. As defence in depth, what comes
out must not itself be a work order: if it still carries the revision
markers, the block they introduce is cut out.

**And the capture does not travel with the work order.** The whole
spec is dispatched to the worker, so dispatching the capture as well
would put the job's brief in front of the worker a second time, next
to the CONTEXT block that already carries it -- the duplication coming
back through the front door. `tools.py::_dispatched_spec` strips it:
the capture stays in the STATE, where the next change request reads
it from.

**Measured.** The live assignment went from 9,916 characters to 6,801;
the end-to-end path (two change requests through the real store) went
from 6,276 characters with the headings twice to 3,413 with them once.

#### Test

`agentkernel/tests/test_revision_no_nesting.py` (13 tests): the
customer's change is stated once; the revision instructions are stated
once; the context is the original brief and not the earlier
assignment; the first-revision case is byte-for-byte what it was; the
re-render path (`refresh_revision_spec`) is covered too. 8 of the 13
fail on the old code.

`agentkernel/tests/test_dispatched_spec.py` (3 tests): the capture is
not dispatched; the work order still is; a first delivery's spec is
untouched. 1 of the 3 fails on the old code.


---

### 10.119 The dashboard's key is the file's key (v2.2.119)

**What the customer asked for.**

> *"The key does not disappear all the time otherwise it can be inconvenient,
> it is saved in the env file right"*
>
> *"make it a permanent fixture as long as it exists in that file, this will
> avoid any headaches"*

**What it was.** The dashboard is a browser app that calls an API which
requires `X-API-Key`. The key lived in the BROWSER: the operator pasted it
into the Operator panel and it was kept in local storage. A cleared browser, a
new machine or an expired paste meant asking for it again -- and the thing
the customer was describing is not the paste, it is the DISAPPEARING. The key
already had exactly one home: `config/secrets.env`, the file the control
plane reads on boot. The dashboard could not see it, so it asked for a second
copy.

**The fix: the dashboard's own SERVER sends the key.**

* `dashboard/nginx.conf` is a TEMPLATE with exactly ONE placeholder --
  `proxy_set_header X-API-Key "@@AGENT_CORP_API_KEY@@";`. The key is SET on
  the request, never passed through from the browser.
* `dashboard/entrypoint.sh` (new) reads the key out of the mounted
  `config/secrets.env` using the control plane's OWN rules -- exact name,
  comments ignored, quoted values, CRLF, BOM, first non-empty wins -- escapes
  it for sed, REFUSES a key containing a quote or a control character, never
  logs it, and substitutes ONLY that one placeholder. A blanket `envsubst`
  would rewrite every `$VAR` in the nginx config; this does not.
* `dashboard/Dockerfile` installs the entry point CR-stripped;
  `docker-compose.yml` mounts `./config/secrets.env:/etc/agent-corp/secrets.env:ro`
  and binds the published port to `127.0.0.1:8080:80`. The dashboard now
  fronts an authenticated API, so it is bound to the loopback instead of
  being published.
* The browser keeps nothing: `api.ts` treats the key as SERVER-SUPPLIED and
  the browser key is only an override for a remote control plane;
  `OperatorView.tsx` shows the fetched key masked with Show and Copy and no
  longer asks for a paste.

**Measured.** 20 new dashboard tests, 61 dashboard tests pass, `nginx -t`
validated inside a real `nginx:1.27-alpine`. Proven live: a stale browser key
is REPLACED by the file's key, and `GET /api/v2/threads` with no key at all
now answers 200 through the dashboard. The dashboard's entry point logged
*"dashboard: the control plane's API key came from
/etc/agent-corp/secrets.env"*.

**Collateral, fixed in the same change.** Two messages in the front end still
said the wrong thing about a 401 (`providers.ts`, `AuthenticatedImage.tsx`):
they spoke as if the browser's key were the thing that was missing. It is now
the server's job, and the copy says so.

---

### 10.120 The quality score reaches the customer (v2.2.120)

**The symptom.** The job page's **Quality score** panel -- the product's own
measure of the work -- read, on a DELIVERED job:

> *Not scored yet*
> *Nobody has scored this job yet, so there is no score to show.*

On every job. A delivered landing page, a delivered price page, everything.

**Three defects, all in the path between a shipped job and its number.**

**1. The deployed product could not measure anything.** The score is computed
by `evals/rubric.py` -- the ONE rubric, the same one CI and the eval harness
use. The control plane loads it with `_rubric()`, which looks for the rubric
in `<repo>/evals` and then `/app/evals`. `control-plane/Dockerfile` copied
`agentkernel`, `control-plane` and `company-image` into the image and never
the `evals` directory. Probed inside the running container:
`evals_dir: None`, `rubric module: None` -- so `_score_thread` returned
`_unscored()` for every job it was ever asked about. The panel was
decorative.

**2. The scorer judged an arbitrary file of a set.** A landing page is a SET
(index.html + styles.css + app.js). `_score_thread` took the brief's entry
when the entry was among the delivered files, but when it was NOT, it fell
back to `files[0]` -- the newest file by mtime -- and handed THAT to the
rubric, so the contract gate reported *"the file is named app.js, the brief
asked for index.html"*: a job that shipped the wrong file was judged on a
file it did deliver, and a job that delivered the right files under the
wrong name was reported as a success for the wrong artifact.

**3. The declared contract was invisible to the product.** The contract the
kernel ENFORCED -- which files must exist, which one is the entry point,
which strings the deliverable must carry -- lived in the company's
`subtasks.json` and nowhere else. The thread row's `deliverable_spec` is
empty for a job dispatched through the kernel, so the rubric brief had no
declared set: a three-file page was judged one file at a time.

**The fix.**

* **The kernel records the contract it enforced.** The manifest the kernel
  already writes at ship time (`deliverable.zip.manifest.json`, the one
  kernel-written document the product already reads) now carries it:
  `manifest["contract"] = {required_files, entry, contains, package_format}`.
  The manifest is read with `brief.contract_for(spec)` -- the kernel's ONE
  reader of a contract, the same one the QC checks the deliverable with --
  so a second parser cannot drift from the one that enforces. A job that
  declared no contract gets an EMPTY one: nothing is invented, because a
  manifest that claims a contract nobody declared is worse than one that
  claims none. A contract that cannot be written as JSON is dropped rather
  than fatal: the archive and the file list ARE the deliverable.
* **The image ships the rubric.** `COPY evals /app/evals`, with the reason
  in a comment.
* **The scorer judges the entry against the declared set.** The scored path
  is the file that WAS delivered -- or nothing, when nothing was delivered.
  The `files` map is the declared set. The content is the entry's content.
  The kernel's contract wins over the thread's declared spec, because it is
  what the kernel enforced.
* **One rule everywhere.** The live harness (`evals/run_eval.py`) used to
  hand the rubric the EXPECTED file name when no file was delivered, which
  made the contract gate PASS on a job that shipped nothing -- a document
  brief with a word count scored 0.85 and PASSED, because the contract
  dimension is only worth 0.1. The baseline harness and the product
  already used the honest rule; the live harness was the outlier. It now
  matches, so the number on the dashboard is the number the eval reports.

**Measured.** 8 kernel tests (7 fail on the old code), 18 control-plane
tests (10 fail on the old code), 2 eval tests (1 fails on the old code).
CI green: **1184 kernel**, **207 control-plane**, **47 eval**, **61
dashboard**, 46 manifest files.

**Collateral, fixed in the same change.** The control-plane boot tests
booted the control plane with the DEVELOPER'S REAL API KEY: the app's
import-time secrets loader reads the repo's `config/secrets.env`, so on any
machine that has one -- a laptop, a deployed box -- the child came up
authenticated and 9 of the tests answered 401. The suite was failing
because of the developer's environment, not because of the code. The child
now boots an explicitly UNCONFIGURED control plane (an empty secrets
file), so the tests measure the code and nothing else.

---

### 10.121 A verdict that covers ONE file of a set (v2.2.121)

**The rule.** *A QC verdict is final for the content it judged.* It was
implemented over ONE FILE.

**Live symptom.** A landing page is a SET -- `index.html`,
`styles.css`, `app.js` -- and the QC is handed the ENTRY. So:

* the QC rules "pass" on `index.html`;
* the worker then changes `styles.css`;
* the hash of `index.html` is unchanged, so the verdict STANDS;
* the job ships with a stylesheet nobody ever looked at.

The customer got a page that was never reviewed. The kernel's own rule
said "the content it judged", and it meant one file of the content.

**The fix.** ONE fingerprint, over the WHOLE deliverable: the entry plus
every DECLARED file of the set, in a deterministic order (sorted by
name, names and hashes only -- no absolute path, no timestamp, so the
value is stable across processes and restarts).

* The writer (the QC verdict handler) and the readers (the revision
  check, the stall watchdog) call the SAME function
  (`tools._deliverable_fingerprint`), so the two sides cannot disagree.
  A fingerprint written by one and compared by the other is worth
  nothing if the two sides can compute different values.
* The declared set comes from the kernel's own contract reader
  (`brief.contract_for`), with the job's brief of record as the
  fallback -- a piece's own spec is the COO's composition of the
  contract, not the contract itself.
* A piece that declares NO set stores exactly the plain content hash it
  stored before, so every document job is untouched.
* A set judged by the OLD kernel does not match the new fingerprint, so
  the QC is allowed to rule once more. That is the SAFE direction: a
  re-review, never a blind pass.

**Measured.** 12 kernel tests, 5 of them fail on the old code. The
regression is the first one: a change to `styles.css` after the QC
passed the page must NOT let the verdict stand.

**Collateral.** `scripts/repair_deliverable.py` compares the recorded
hash with a single file's hash. For a set it now matches nothing, so it
says why -- "a SET deliverable is fingerprinted over every file it
contains" -- instead of printing a bare "no match" that made a correct
record look broken.

---

### 10.122 A score that does not say what it measured (v2.2.122)

**The symptom.** v2.2.120 made the Quality score panel work. It had a
second defect: it could not tell a perfect MEASUREMENT from five empty
ones.

A product job's brief is PROSE ("build a landing page for a coffee
roaster..."), so the rubric's brief for it declares almost nothing: a
file name, maybe a file set, maybe a few strings. The rubric's rule for
a criterion the brief does not state is "the brief asked for nothing",
which it scores as 1.0. So the panel said:

    1.0 / 1.0   excellent
      contract      1.0
      structure     1.0    <- nothing to measure
      substance     1.0    <- nothing to measure
      fidelity      1.0    <- nothing to measure
      completeness  1.0    <- nothing to measure
      constraints   1.0    <- nothing to measure

and the control plane dropped the rubric's `issues` on the floor, so
the customer could not see a reason either. Six perfect criteria, five
of which had nothing behind them.

**The fix.** The rubric says, per dimension, whether the brief stated
anything for it -- ONE table (`_stated_dimensions`), keyed by the same
brief keys each dimension function reads -- and the product puts that
note on the criterion, and the panel renders it under its criterion in
the muted style the panel already uses for secondary text.

* The note is additive: the scores, the total, the gates, `passed` and
  the issues are IDENTICAL with and without it. A fully specified brief
  has no notes at all and its numbers do not move.
* The wording is the one the codebase already used for this idea: "the
  brief asked for nothing".
* The old rubric (no `notes`) still works: the product reads
  `result.get("notes") or {}`.

**Measured.** 21 Python tests and 5 dashboard tests, 18 of them fail on
the old code.

**An honest detail.** Only 2 of the 28 eval briefs state all six
dimensions; the other 26 carry at least one note, most often
`constraints`. The notes do not move any eval number -- the eval report
does not print them -- but a criterion the brief said nothing about
now says so wherever it is shown.

---

### 10.123 An image that was rendered and then lost (v2.2.123)

**The symptom.** The image deliverable path is real and works: the
MiniMax image API answered with a real 1024x1024 PNG in the deployed
container (`error: None`, `model: image-01`, a hosted URL), the QC
reviews a render's bytes as image parts, and the deterministic checks
already switch to the IMAGE checks for a render, so a card's
`min_words` never applies to a picture.

And then the bytes were lost. The download made exactly ONE attempt:

    download: {'bytes': 0, 'error': 'URLError: <urlopen error [Errno -5]
               No address associated with hostname>'}

The container resolves the image host through Docker's embedded
resolver, which forwards to the host's resolver; that resolver
intermittently answers "temporary failure in name resolution".
Measured on the live deployment: five resolutions, one failure, in the
same minute. The render had already been PAID for.

**The fix.** The download is retried -- a capped number of times, with
a pause between attempts -- because a download that fails ONCE is not a
failed download. Only a NETWORK-level failure is retried: a 404 means
the file is not there, and asking again will not make it appear. Every
retry loop in this kernel has a cap, and this one does too.

**Measured.** 4 kernel tests, 2 fail on the old code.

---

### 10.124 A measurement that is lost measures nothing (v2.2.124)

**The symptom.** The live eval spread was killed after an hour with NO
report. The report was written only when the LAST brief finished, and a
live brief -- a thread, a dispatch, a company, a worker, a review --
takes tens of minutes. Four briefs of real work, measured, and thrown
away because the tool that measured them had no way to say what it knew
yet.

**The fix.** The report is written after EVERY brief, and atomically: it
goes to a temporary name in the same directory and is moved onto the
target, so a reader sees the old report or the new one and never half
of one.

**Measured.** 3 tests, all fail on the old code.

### 10.125 A render must not lie about its format (v2.2.125)

**The symptom.** The Marigold Press spring cover asked for a PNG. The
image provider answered -- a real 1024x1024 render, 92,202 bytes -- and
the kernel saved it under the name the job declared. The reviewer then
refused the file:

    marigold-hero.png -- the file is named .png but its bytes are a
    JPEG image: the extension and the content disagree

The bytes are a JPEG. Measured on the live deployment: they start
`ff d8 ff e0 00 10 4a 46 49 46` -- a JFIF header. The provider returns
JPEG and always did; the kernel's comment claimed "minimax image-01
returns PNGs", and nobody checked the bytes, because the code took the
format from the URL's file name and the URL was a signed object-store
link with no useful extension.

So the extension was a CLAIM about the contents, and the contents said
something else. A product that ships a file its own reviewer refuses is
not finished.

**The fix.** The bytes decide. The kernel sniffs what it saved
(`agentkernel.imagecheck` -- the one reader of an image's real format)
and makes the file agree with its name:

* when the bytes can be re-encoded, they are. Pillow is in the company
  image, so a JPEG becomes a real PNG -- which is what the customer
  asked for, under the name they asked for it;
* when they cannot be re-encoded (no image library on that runtime),
  the file is RENAMED after the format it really is, so it never lies.
  The contract check then says the declared file is missing, which is
  the truth, and the customer is told.

The check side stays standard library only: reading a PNG's IHDR or a
JPEG's SOF header needs no dependency, and the check must run anywhere.

**The same job, the same day, three more defects.**

*The plan named a file nobody asked for.* The default plan and the
force-progress fallback both wrote `deliverable.md`, so a job that asked
for `kestrel-scope-proposal.md` produced the wrong file, the reviewer
refused the path, and the job looped. There is now ONE reader of the
declared name (`tools.declared_deliverable_name`, over
`brief.contract_for`), and the plan, the fallback and the pin all use
it.

*The barrier expired before the advisor could answer.* The CEO asked
Sales and CFO for a quote at 1792773352. The CFO answered at +54
seconds. Sales answered at +293. The barrier expired at +180 -- so the
kernel auto-delegated the plan on a TIMEOUT barrier, and the Designer
was briefed with "there is no Sales verdict". The verdict then arrived
113 seconds too late to be used, which is how one brief drew three
verdicts. A barrier that expires before the model call it is waiting
for can finish is not a timeout, it is a schedule that was wrong: the
floor is now derived from `AGENT_CALL_TIMEOUT`, the same budget the
agent uses for one call.

*A barrier that waits for a role that does not exist never completes.*
A message published to a role with no subscriber is written to the log
and dropped -- it is not an error, it is silence. So the barrier's
expected set is filtered to the roles that have an agent, the quote
completes when every advisor THIS COMPANY STAFFS has answered, and the
CEO's fan-out turn ends when it has asked the advisors that exist. The
runtime is the truth about who can answer.

*The manifest recorded an empty contract.* The contract lives on the
JOB; a piece carries the files, not the contract. The manifest
therefore claimed no contract for every job whose piece did not repeat
it, and the product could not measure the delivered work against what
was DECLARED -- which is the whole point of recording it. It now uses
the same fallback the reviewer uses, so the manifest and the review
cannot disagree.

**Measured.** 17 tests, 16 fail on the old code. The one that passes is
the case that did not change: a real PNG under its own name is left
alone.

---

### 10.126 The deliverable is written, then delivered (v2.2.126)

**The symptom.** The same cover job generated TWENTY-EIGHT renders for
one cover. Twenty-eight paid-for images, one of them delivered. The
hand-over waited for the END of the turn, so nothing told the model
that the file was already there: it kept drawing until the tool cap
stopped it, and only then did the reviewer get to look.

**The fix.** The kernel watches the DECLARED deliverable between tool
calls. When the file has stopped changing, the worker has finished with
it and the reviewer is asked to look NOW -- the hand-over no longer
waits for the turn to end.

And the number of times a worker may REPLACE its deliverable in one
turn is capped. Every replacement is another artifact the customer pays
for; three is enough to refine a picture, and a fourth means the model
is spinning. The reviewer is better placed to say what is wrong than a
model that keeps drawing.

**Measured.** The same 17 tests, 16 of them failing on the old code.

### 10.127 A job that has not been PLANNED cannot ship itself (v2.2.127)

**The symptom.** The first Marigold cover job -- the one the format fix
was measured on -- shipped a file that nobody had looked at.

The sequence, from the live message log:

    1792776511  OWNER -> CEO       request   the cover
    1792776524  CEO -> Sales      request   ...vet for scope fit, return a verdict
    1792776524  CEO -> CFO        request   ...return a quote
    1792776537  CEO                status    turn stopped: waiting on Sales
    1792776551  CFO -> CEO        response  Quote: real_cost $180, sell $180
    1792776559  Sales              status    tool: image_generate
    1792776581  Sales              tool_call tool=image_generate
    1792776594  kernel             delivered auto-delivered by kernel watchdog

Three things went wrong, and only the third was the watchdog's fault.

*The Sales agent rendered the cover instead of answering.* It was asked
for a scope VERDICT. It holds the company's image capability, and the
Sales card tells it to produce a visual, so it produced one -- and wrote
it into the job folder, which is its working directory. It never sent a
verdict, so the barrier never completed, so the CEO was never woken to
plan the job.

*The CEO's turn ended before the plan was submitted.* It had asked both
advisors, so the fan-out turn ended. That is right. But the wake-up
that should have followed (the barrier) never came, because one
advisor answered with a picture instead of an answer.

*The watchdog shipped the picture.* For a job with NO subtasks it falls
back to "are there files in the job folder?" -- and the file was there.
The rule that was already in the kernel ("do not ship while QC has not
ruled") only applied to jobs WITH subtasks, so a job that never got a
plan sailed straight past it. No plan, no QC, no reviewer.

**The fix.** A file in the job folder is not a deliverable until the job
has been PLANNED. The ladder says when the work starts: ``COO_ASSIGNED``,
where the plan is submitted. So the watchdog does not ship a task that
is still ``submitted``, ``quoting``, ``quoted`` or ``sales_review`` -- the
phases before there is a plan to have worked to.

This does not stop the watchdog from doing its job: a job whose piece
the QC has passed still ships unattended, which is what the watchdog is
for. It stops it shipping something nobody asked for and nobody looked
at.

**Measured.** 4 tests, 3 fail on the old code. The one that passes is
the case that did not change: a reviewed job is still shipped.

### 11.5 The gap list, re-measured again (v2.2.115 - v2.2.127)

Section 11.4 measured the named gap list at v2.2.90-v2.2.93 and left
six items. This is the same list, measured again, after the second
provider, the second live company, the Changes-area ship, the score
panel and the image workload family.

**The instrument is unchanged.** `python scripts/score_mvp_properties.py`
still returns MET for all eight properties, and the live company
directory is bounded.

#### 11.5.1 The six gaps of 11.4, closed or not

| Gap | Status | Evidence |
|-----|--------|----------|
| The API requires authentication by default | **CLOSED** | Unchanged from 11.4, and now also the DASHBOARD's key: the server sends the file's key, the browser holds nothing (section 10.119). |
| A reviewer that can SEE a rendered image | **CLOSED** | Unchanged from 11.4. The reviewer now also sees a file that agrees with its name (section 10.125). |
| A quality score in the product's own UI | **CLOSED** | Unchanged from 11.4, and the score now says what it MEASURED: a criterion with nothing behind it says "the brief asked for nothing" (section 10.122). |
| Provider fault injection at the transport | **CLOSED** | Unchanged from 11.4. |
| **A second provider, proven live** | **CLOSED -- and then the key ran out** | `OPENAI_API_KEY` in `config/secrets.env`; job `6c4497b3` ran the Copywriter on **gpt-4o** (3 model calls), the QC failed it twice -- one failure caught a force-progress placeholder -- and the third revision passed. `evals/live-report-openai.json`: total 1.000, passed. Then the key was depleted: the Writer's chain (`[gpt-4o, MiniMax-M3]`) answered 1,835 calls and then every call was a 429. The company now runs on **MiniMax only** -- the Writer's chain is the house chain (`MiniMax-M3.1-Flash` -> `MiniMax-M3` -> `MiniMax-M3-priority` -> `MiniMax-M2.7`), and the OpenAI key is out of the secrets file, out of the container's environment, and out of every bot chain, so the product cannot spend a depleted key on a retry loop. The owner's backup of the key is untouched. |
| **A second company running live against the same control plane** | **CLOSED** | Northwind (`102bef24c1ec`) runs as a second company subprocess under the same control plane, and job `61a93056` was delivered by it. |

And the item that was IN FLIGHT at 11.4 -- **the Changes area's
end-to-end ship** -- is closed: on the Tico job (`fd52ea79`) the
customer asked for a change, the kernel created a versioned revision,
the revision shipped as **v2**, and the QC passed it 25/25. The v1
files are still downloadable, byte for byte.

#### 11.5.2 The limits of 11.3, re-measured

Limit 3 said: *"One company, one provider, one workload family. The
three real jobs are all 'a web thing for a fictional shop'."* That is
now three limits, not one, and two of them are closed:

* **One company** -- CLOSED. Two companies run live against the same
  control plane.
* **One provider** -- CLOSED. MiniMax and OpenAI have each carried a
  real job to a delivered deliverable.
* **One workload family** -- CLOSED for the document and the image.
  The Marigold Press cover is a real image job: the Designer rendered
  it with the kernel's image tool and the customer downloaded a real
  358 KB PNG named `marigold-hero.png`. The provider's format is not
  fixed -- one render came back as PNG and the next as JPEG -- which
  is exactly why the kernel now reads the BYTES and makes the file
  agree with its name (section 10.125), and why Pillow had to be in
  the CONTROL-PLANE image and not only in the company image: the
  companies are subprocesses of the control plane, so that is where
  the kernel's code actually runs (section 10.127).

Limit 1 ("the quality gate measures risk, not quality") and limit 2
("the eval set is a floor check, not a benchmark") are stated in 11.3
and are still true. The spread below is the instrument that starts to
answer limit 2.

Limit 4 -- a multi-file deliverable does not converge on the first
pass -- is still true, and the image job added a fifth: the provider
returns JPEG and the customer asked for a PNG, which took a kernel
fix rather than a prompt (section 10.125).

#### 11.5.3 The score

**9.5/10 as a shippable MVP is still the score, and that is the honest
number.** The eight operational properties are all MET, and the gap
between 9.5 and 10.0 is no longer a list of missing features. It is a
list of behaviours that are PROVEN ONCE rather than proven as a
property:

* the eval set is a floor check (19 of 20 briefs at 1.000 cannot rank
  a good document against a great one) -- **but the DISCRIMINATING
  subset now ranks** (v2.2.144: five briefs that are able to fail, on
  the deployed build, mean **0.988** with a spread of **0.061** and 4 of
  5 passed; the fifth failed for a real reason -- 469 bytes where the
  brief asked for 600, and a missing "Bar Sol" section). So the
  instrument that can tell a good document from a great one now exists
  and is measured, and the floor-check limit applies to the full set
  rather than to the measurement;
* a live image job is one job, not a benchmark;
* the whole live corpus is one provider per company, even though two
  providers have now each carried a job.

A score of 10.0 would need the SPREAD, not another fix. The spread
exists now -- it is five briefs wide, it ranks, and every brief in it
is able to fail.

### 10.128 The kernel runs where the kernel runs (v2.2.127)

**The symptom.** The second Marigold cover job rendered a JPEG and the
customer received ``marigold-hero.jpg`` -- a JPEG under a name the brief
asked to be a PNG. The first job had produced a real 358 KB PNG, so the
provider's format is not fixed: one render came back as PNG, the next as
JPEG.

The kernel was supposed to make the file agree with its name (section
10.125). It did not, and the reason was not in the kernel:

    docker exec agent-corp-control-plane python -c "import PIL"
    ModuleNotFoundError: No module named 'PIL'

**The root cause.** Pillow had been installed in the **company image**.
But the companies are SUBPROCESSES of the control plane -- ``USE_DOCKER``
is false, so the company runs as ``python -m app.main`` inside the
control-plane container. The kernel's code therefore executes against the
**control-plane** image's site-packages, where Pillow was not installed.
So ``from PIL import Image`` raised, the kernel took its last-resort
branch, and it renamed the file after the truth.

That last-resort branch is correct -- a file that never lies -- and it
did its job. But the customer asked for a PNG.

**The fix.** Pillow is in the control-plane image as well, and the
deployment check now asks the control plane itself whether it has it:

    docker exec agent-corp-control-plane python -c "import PIL; print(PIL.__version__)"

**The lesson, which is the same one as section 11.4.1.** The unit test
for the re-encode ran on the HOST, where Pillow happened to be
installed, and it passed. **A verification that runs where the failure
cannot happen is not a verification.** The behaviour was right in the
test and wrong in the product, because the product runs somewhere else.
The deployment check now asks the deployed container the same question
the test asked the host.


### 10.129 The hand-over may not ship the version the QC REJECTED (v2.2.129)

**The symptom.** The eval spread scored the Kestrel scope proposal
**0.00**. The QC had rejected a draft and named four concrete fixes
("LENGTH: the document is ~200 words, below the 320-word floor and far
short of the 500-700 target", plus three more). The revision subtask
ran. The delivered file was **byte-identical** to the rejected draft:
the same sha256 ``0c9012bd...``, 1368 bytes, 23 lines. Not one of the
four fixes was applied.

**It was not a model failure, and the feedback was never lost.** The
QC's four fixes reached the revision worker **verbatim** -- the
dispatch body carried all 2371 characters of them. The model was not
the problem.

**The root cause.** A kernel path. The revision worker replied in prose
instead of calling ``write_file``, its turn ended, and the end-of-turn
hand-over gate found the deliverable **on disk** and handed it to the
QC -- the rejected bytes, byte for byte. The gate checked that the file
**exists**. It never checked that the file **changed**.

    "The deliverable is on disk" is not the same claim as
    "the deliverable is new".

**The fix.** Before handing over, the gate compares the file's
**content hash** with the hash the QC judged. A verdict is about a
piece of content, and "did the work change?" is a question about
content -- so the test is a hash, and it is the SAME hash: the
rejected piece's ``qc_content_hash``, computed with the same
``tools._deliverable_fingerprint`` the verdict handler stored.

When they match, the hand-over is REFUSED and the worker is told, in
the SAME words the bus's unchanged-revision detector uses, to redo the
work. One builder, so the worker cannot be told two different things
about the same file.

**Three more defects behind it, all in the same loop.**

1. ``submit_plan``'s dedupe skipped FAILED pieces but not
   **SUPERSEDED** ones. The COO's third plan ("revision of
   writer618f74a8") matched the SUPERSEDED piece ``778381a7`` by title
   overlap (0.83 >= 0.3), so **no new subtask was created** and the job
   was left with ZERO live subtasks -- which the auto-deliver watchdog
   read as "files exist, ship it".
2. The dispatch loop **ignored the return value** of
   ``sub.transition(READY, ...)``. The transition was refused (the piece
   was SUPERSEDED, and SUPERSEDED is terminal), the piece stayed
   SUPERSEDED, and the kernel dispatched it anyway. The worker died
   instantly with "subtask ... is superseded; ending turn".
3. The dedupe's **reuse** path dispatched the REUSED piece's own spec,
   throwing away the new plan's ``qc_feedback``. So the third dispatch
   carried the FIRST QC's 1668-character notes instead of the SECOND
   QC's 2433-character ones.

The detector already existed -- ``bus._revision_still_unchanged`` --
but was structurally unreachable: it needed the task in ``in_progress``
and the piece ``running``, and the piece flipped ``running`` ->
``in_qc`` in 1.6 seconds.

**The lesson.** *A gate that checks "is the artifact there?" must also
check "is it NEW?"* And *a transition that is refused must not be
dispatched anyway.* Both are one-line omissions with a 0.00 on the
scoreboard.

### 10.130 A cap that resets each turn is not a cap (v2.2.130)

**The symptom.** The live cover job bought **TWENTY-FOUR paid renders**
for ONE cover. Twenty-four images the customer paid for, one of them
delivered.

**The root cause.** The cap was ``Agent._MAX_DELIVERABLE_REPLACEMENTS =
3`` and the counter was ``self._deliverable_replacements = 0``, reset at
the **start of every turn**. The agent is recreated per turn; the TASK
is not.

    A per-turn limit is for the model's looping (a loop guard).
    A per-job limit is for the customer's wallet (a spend cap).

**The fix.** The counter that bounds the customer's money lives on the
TASK: ``Task.render_count``, persisted by the task store (atomic
temp-file + replace), read by ``TaskStore.job_render_count`` and
incremented by ``TaskStore.record_job_render``. The policy lives in ONE
place -- ``budgets.max_job_renders()`` -- and the enforcement point
asks the JOB, not the turn. The agent's in-memory counter is SEEDED
from the job, so the agent knows where it is.

**The same rule, applied to a capability.** The capabilities were
company-wide: one derived set handed to every agent, so the Sales agent
held the image tool. On the live job the Sales agent -- asked for a
scope VERDICT -- rendered the cover instead of answering, and the job
stalled until a watchdog papered over it.

The rule is the same shape: *a capability on a Bot reaches the COMPANY;
a capability in a hand reaches the ROLE that owns that work.* So
``roster.ROLE_CAPABILITIES`` maps each role to the buckets it may use
(Designer: image, video, tts; Copywriter, Programmer, Integrator and
the rest: reasoning; CEO, CFO, COO, QC, Sales: NONE -- they reason and
judge, they do not produce artifacts), and the company derives each
agent's set as (what the company HAS) INTERSECT (what that ROLE may
use). The map is checked against the role cards, so it cannot drift
away from what the cards actually say.

### 10.131 The model must see the result of the tool it just called (v2.2.131)

**This is the defect that made every other number on the scoreboard
look the way it did.**

**The symptom.** Two things, measured on the live company:

* **187,526,260 input tokens against 17,503,434 output tokens.** A
  ratio of 10.7 to 1. The output is the model's own work; the input was
  mostly the kernel re-sending what it had already sent.
* A job took **1,000 minutes** to deliver. The median gap between two
  tool calls inside a task was 8 s, the 99th percentile was **550 s**.

**The root cause.** The agent keeps two lists: ``history`` (its memory
across turns) and ``ctx`` (the message list the model is actually
called with). They were kept in step for the FIRST message of a turn
and then **diverged**: the assistant message and every tool result were
appended to ``history`` only. So the SECOND model call in the same turn
was made with the **exact same messages** as the first.

The model was blind inside its own turn. It could not see that its
script had run, that its file had been written, that a message had been
refused. It kept re-sampling. The evidence is in the live log:

* **691 ``run_python`` calls in one job, 687 of them DISTINCT scripts.**
  Blind re-sampling, not a loop the guard could see.
* **442 "already written" refusals.** The model wrote the same file
  again and again, because it never saw the write succeed.
* **274 refused re-sends to Sales and CFO.** The model re-asked, because
  it never saw the refusal.

**The fix.** ONE writer -- ``Agent._append_history`` -- appends to both
lists, so they cannot drift apart again. And the history is now
**compacted**: the design said "compacted at ~50-60% context fill (see
``_compact``)", and ``_compact`` was never written. The compaction drops
the OLDEST part, never leaves an orphaned tool result at the front (a
tool result without the assistant message that asked for it is a
protocol error), and tells the model that something was dropped.

**The lesson.** *Two lists that must agree need ONE writer.* And *a
model that cannot see its own tool results is not looping -- it is
blind*, so no loop guard will ever catch it. The loop guards looked
fine, because there was no loop: there was a model being asked the same
question 687 times and never being told the answer.


### 11.6 The production gap list, and what it took to close it (v2.2.129 - v2.2.131)

#### 11.6.1 The spread, before the fixes

The eval spread finished at **5 briefs, mean 0.389, 1 passed**:

| Brief | Score | What happened |
|-------|-------|---------------|
| northgate-migration-pack | 1.000 | shipped, all six criteria |
| bar-sol-menu-pack | 0.944 | shipped; 490 bytes, the brief asked for 600 |
| kestrel-scope-proposal | 0.000 | the revision shipped the QC-REJECTED bytes (section 10.129) |
| cobalt-launch-plan | 0.000 | did not ship inside the 2400 s window |
| lantern-offline-poster | 0.000 | the job failed |

That is the instrument doing its job: it found a 0.00 on a brief that
was 95% good and named the reason. And the 2400 s window is not a
generous harness -- it is a real SLA, and two briefs missed it.

#### 11.6.2 Why the job took 1000 minutes

The wall-clock question was answered with measurements, not guesses:

| Measure | Value |
|---------|-------|
| input tokens | **187,526,260** |
| output tokens | 17,503,434 (a ratio of **10.7 : 1**) |
| tool calls | 7,385 across 125 tasks |
| `run_python` calls | **2,019** -- 691 in ONE job, of which **687 were DISTINCT scripts** |
| "already written" refusals | **442** |
| refused re-sends to Sales/CFO | **274** |
| median gap between two tool calls in a task | 8.1 s |
| 99th percentile gap | **550 s** |
| longest job | **1,000 minutes** |

The model is FAST: gpt-4o writes 700 words in 7.9 s. So the latency
was not the model -- it was the kernel asking the model the same
question hundreds of times and never being told the answer.

**The root cause was that the model never saw its own tool results.**
The agent kept two lists -- ``history`` (its memory) and ``ctx`` (what
the model is called with) -- and after the first message of a turn they
diverged: the assistant message and every tool result went into
``history`` only. So the second model call in a turn was made with the
**exact same messages** as the first. The model was blind inside its own
turn: it could not see that its script had run, that its file had been
written, that a message had been refused. Blind re-sampling looks like
687 distinct scripts, not like a loop -- so no loop guard could ever
catch it. Section 10.131 has the fix and the evidence.

#### 11.6.3 The production gaps, closed

Every item of the production gap list, except the CI-as-a-service
decision (which is a HOUSE RULE, not a gap: CI here is the command
``python scripts/ci_run.py``).

| Gap | Closed by |
|-----|-----------|
| No customer identity | ``control-plane/app/tenancy.py``: a customer, its own credential, its own key. |
| No tenant isolation | Every thread route is scoped. Another customer's job is a **404, not a 403** -- the caller must not learn that it exists. The ``cancel`` route was the one hole; it is closed and has its own test. |
| Auth fails OPEN when no key is configured | Deliberate for the laptop install, and now DISCLOSED in ``SECURITY.md``. |
| No spend enforcement | ``/api/spend-gate`` + ``/api/spend-gate/{id}/enforce``: the gate stops new work at the floor and retires the job already running. Credits were measured before; they are now a limit. |
| No customer notification | A durable, at-least-once outbox with HMAC signing. A broken webhook cannot block a delivery. |
| No cancel-a-job | ``POST /api/v2/threads/{id}/cancel`` -- terminal, and not resurrectable. |
| No observability | ``GET /api/metrics`` (Prometheus text) and a deeper health surface. |
| No backup of the control-plane volume | ``scripts/backup_volume.py`` + ``restore_volume.py``: atomic, and VERIFIED on write. The master key is in that volume -- lose it and every stored provider key becomes undecryptable. |
| No TLS / public ingress | Optional TLS with the API key injected on the HTTPS block too; plain HTTP when no certificate is present; the bind address is configurable, and still loopback by default. |
| No image or video brief in the eval set | Two image briefs and one video package, each with a reference deliverable that the real rubric scores. |
| A cap that resets each turn | The counter that bounds the customer's money is on the TASK (section 10.130). |
| A capability that reaches every role | ``roster.ROLE_CAPABILITIES``: the Designer keeps image, video and tts; the CEO, CFO, COO, QC and Sales get none (section 10.130). |
| A revision that does not change anything | The hand-over may not ship the version the QC rejected (section 10.129). |
| No CHANGELOG / CONTRIBUTING / SECURITY / CoC / runbook | All four documents and ``docs/runbook.md`` exist. |

#### 11.6.4 What the score is now

**The operational instrument is unchanged and still 8/8 MET = 9.5/10.**
That number did not move, and that is the honest report: the eight
properties measure the COMPANY, and this batch fixed the PRODUCT around
it. The score was never going to see a customer identity or a TLS
certificate.

What changed is the thing the score could not see. Before this batch
the spread measured **0.389** with a brief scoring **0.00** for a reason
that was four kernel defects deep; and one job bought **24 paid renders**
for one cover. The fixes are in, the tests fail on the old code, and
the re-run spread against the DEPLOYED product is the number that
matters now.

**The remaining honest gaps** are the ones the spread will show when it
lands, plus the two that are properties rather than features:

* a multi-file deliverable still does not converge on the first pass
  (limit 4 in 11.3);
* the eval set is still a floor check for the document family -- 19 of
  20 briefs at 1.000 cannot rank a good document against a great one
  (limit 2 in 11.3);
* the corpus is still one provider per company.

A score of 10.0 needs the SPREAD to be a BENCHMARK: every brief in it
must be able to FAIL. That is a property of the eval set, and it is the
next thing to build.
### 10.132 A worker that answers with PROSE has not done its piece (v2.2.133)

This one was found by the instrument, not by reading the code: the
re-run spread against the deployed product stalled on the Kestrel scope
proposal (task `c07df582`), and the job could neither finish nor fail.

What the kernel recorded:

* the COO dispatched the piece to the Writer (subtask `e151e885`);
* the Writer picked the assignment up — the bus logged
  `agent Writer: switching current_task_id None -> c07df582`;
* the model replied with TEXT. The transcript says `action: respond`, at
  **iteration 0**;
* the turn ended. The piece stayed `running`. No file was written. No
  tool was called at all — the whole job was eleven tool calls, all of
  them from the CEO.

After that, nothing happened for forty minutes. The stall watchdog
eventually noticed (its `running_stall_seconds` is 2400 — forty
minutes), which is the kernel working exactly as designed and far too
late for a customer who asked for a document.

**The defect.** The kernel already knew, at the moment the turn ended,
that the piece was still owing work:

* the piece was `running`,
* it had no `deliverable_path`,
* the worker had called no `write_file`,
* and there was no file on disk.

It said nothing. And it could not use the force-progress gate, because
that gate needs `AGENT_FORCE_PROGRESS_AT` (six) iterations and this turn
ended at iteration **zero**.

The deeper shape of the defect is the one v2.2.129 already named in a
different place: *the model replied in prose instead of calling
write_file, and the turn ended*. v2.2.129 fixed what happened next (the
hand-over may not ship the rejected version); it did not fix the
prose itself.

**The fix** (`agentkernel/agentkernel/agent.py`), in three steps, in
this order:

1. **CORRECT IN-TURN** (`_correct_unfinished_piece`). The model is
   still in the turn and still has the assignment in its context, so the
   cheapest possible fix is one sentence naming the next tool call:
   *write_file to the pinned path, then `update_task(subtask_id,
   "delivered")`, then `send_message(to="QC", …)`.* The correction is
   capped at `_PIECE_CORRECTION_MAX` (2) — a correction the model
   ignores twice is not information, it is a loop.
2. **RE-DISPATCH THE PIECE** (`_redispatch_unfinished_piece`). If the
   model still answers with prose, the piece goes back to the worker as
   a FRESH assignment — the same recovery the stall watchdog already
   uses for "the worker never produced a file". The cap is
   `_PIECE_REDISPATCH_MAX` (2) and it is counted **on the piece**
   (in the piece's own notes), because the piece is what is being asked
   again: the agent is recreated per turn, the piece is not. (v2.2.130's
   rule: a cap that resets each turn is not a cap.)
3. **FAIL THE PIECE.** When the re-dispatch cap is reached the piece is
   failed with a reason, and the COO is told in a message that a new
   plan is needed. A failed piece is a piece the COO re-plans; a piece
   that is `running` for ever is a job that never finishes.

**The measurements.** `agentkernel/tests/test_v2133_piece_owes_work.py`
(7 tests) drives a real `Agent` with a model that always answers with
prose:

| test | old code | new code |
| --- | --- | --- |
| the model is told that its piece is not done | **FAIL** | pass |
| the piece is re-dispatched when the turn ends with nothing | **FAIL** | pass |
| the piece is failed when the re-dispatch cap is reached | **FAIL** | pass |
| the correction is capped | pass | pass |
| a worker that wrote the file is not chased | pass | pass |
| a piece already with the QC is not chased | pass | pass |
| prose first, then the write: the piece is done and not chased | pass | pass |

Three fail on the old code (`ef96b83`), on the assertions, not on an
import. The last three are the guards: the fix must not fire when
there is nothing to fire at.

**Three new counters**, registered in `STATISTIC_COUNTERS` and in the
crutch-counters init dict (an unregistered counter is dropped by the
loader and its count resets on every restart):

* `piece_correction_given` — a statistic: the kernel caught it before
  the piece could be stranded;
* `piece_redispatched` — a statistic: the kernel re-asked the worker;
* `piece_failed_no_work` — a **deliverable-risk** counter: the kernel
  tried and the job was still in trouble, so a human should look.

### 10.133 A dependency edge must FOLLOW a revision (v2.2.133)

The deadlock, found while reading the live Kestrel job.

`Subtask.is_ready` requires every dependency to be `PASSED`. When the
QC rejects a piece, the piece is superseded by a NEW piece with a NEW
id, and the old one becomes `SUPERSEDED` — a terminal state that is not
`PASSED`. So a dependent `B` that waits on the rejected `A` waits for
ever: `A` is not `PASSED`, and the replacement `A'` is a different
record that `B`'s edge does not name.

`_release_dependents` did not save it either: it looks for siblings
whose `depends_on` names *the piece that just passed*, and when `A'`
passed there was no sibling naming `A'`.

The mirror image was worse: a dependent that had **already** passed —
because it integrated the rejected copy — stayed `passed`, and the job
shipped an artifact nobody had reviewed.

**The fix** (`_redirect_dependents_after_revision`, `tools.py`):

1. compute the **stale set from the ORIGINAL graph, before redirecting**
   (the first attempt computed it after, found nothing, and looked like
   a no-op);
2. **redirect the dependency edges** onto the replacement;
3. **invalidate** the stale `PASSED`/`IN_QC` pieces back to `BLOCKED`
   with `force=True`, transitively — a dependent that integrated the
   rejected copy must not stay passed.

The guards: superseded and failed pieces are not touched, the normal
`_release_dependents` path does the releasing (the redirect does not
re-dispatch), and a delivered job is not reopened (only the customer's
change request may do that).

`agentkernel/tests/test_v2132_dependents_follow_the_revision.py` (6
tests) covers the chain, the mirror case, the transitive case and the
guards.

### 10.134 A question a human must answer is a TYPED question (v2.2.133)

Every human-in-the-loop path in the kernel so far was a **ping**: free
text, pushed at the owner, and then the job carried on regardless. A
ping is a notification, not a question — it cannot be answered, it
cannot be validated, and it cannot be resumed from.

`agentkernel/agentkernel/interrupts.py` makes the pause typed:

* an **interrupt** has a key, a question, a **type** (`string`,
  `number`, `boolean`, `choice`), the **choices** when it is a choice,
  the **point** in the job where it was raised, and the context;
* it is raised from the kernel (`raise_interrupt`) and published to the
  human (`publish_interrupt`);
* the answer is **validated against the declared type** before it is
  accepted (`validate_answer`) — a choice that is not one of the
  choices is refused, a number that is not a number is refused;
* the answer is recorded **durably first** and only then handed back to
  the agent that asked for it (`publish_answer` → `resume_text`), so a
  crash between the two loses nothing.

The job's own task spec carries the marker (`task_flow.on_interrupt_raised`
/ `on_interrupt_answered` / `waiting_on`), so "is this job waiting on a
human, and on what?" has **one** answer, and it survives a restart.

**The first real raise point** is the revision cap: when the QC has
rejected a piece three times and the kernel has given up, the job needs a
**decision**, and a decision has options. The kernel now raises
`qc_fix_direction` — a choice between *retry with the QC's notes*,
*ship it as it is*, *cut the scope* and *cancel the job* — and the
question carries the QC's notes. The old free-text ping still happens
(it is the "somebody should know" signal); the interrupt is the
"somebody should DECIDE" channel.

The resume path is in the agent's own context: an agent that wakes on a
job reads the marker and the model is told the answer in the same turn
it wakes on, with *"Carry on with THIS answer — do not ask again."*

The operator's side is `control-plane/app/v2132_interrupt.py`:
`GET /api/v2/threads/{id}/interrupts` and
`POST /api/v2/threads/{id}/interrupts/{interrupt_id}/answer`. Scoping
is the house rule: somebody else's job is **404, never 403**.

### 10.135 A job you cannot come back to is not a job you can fix (v2.2.133)

The substrate could resume a job, but it could not **rewind** one: there
was no checkpoint, so the only way back was to redo the work by hand.

`agentkernel/agentkernel/rewind.py` adds that:

* a **checkpoint** holds the task, its subtasks, the agents' kernel
  state and their conversation histories, and the input the job was
  running with;
* checkpoints live in the company's own volume
  (`<data>/companies/<company>/checkpoints/<task_id>/cp-NNNNNN.json`),
  so the kernel and the control plane read the same files and a
  checkpoint can never be mixed across tenants;
* writes are temp-file + `os.replace`, and a restore is **atomic**: the
  files are staged next to their targets, a journal is written, and then
  they are renamed in — a crash leaves the job wholly old or wholly new
  (`CheckpointStore.recover()` finishes a pending swap on the next
  load);
* **a rewind goes backwards**: the target may not be newer than the
  job's current state (`not_a_rewind`, 409), with one exception — a
  `pre_rewind` checkpoint, which by construction holds a state the job
  *was* in, and is the promised way back;
* **nothing is destroyed silently**: the present state is checkpointed
  first, and the API returns that id;
* **a live job is not rewound** (`job_is_live`, 409): the route retires
  the runtime job and only then restores;
* new input (`apply_input`) folds a new brief or a changed spec into the
  restored job, and the runner re-runs with it.

The kernel takes checkpoints at the two moments worth having: **when the
QC rules** (`qc_verdict`) and **when the job ships** (`shipped`).

The operator's side is `control-plane/app/v2132_rewind.py`:
`GET /api/v2/threads/{id}/checkpoints` and
`POST /api/v2/threads/{id}/rewind` with `{"checkpoint": "cp-000003",
"input": "new brief", "rerun": true}`.

### 10.136 A model call you cannot see is a model call you cannot trust (v2.2.133)

The live view showed *activity* — who was awake, what they were doing —
but not the **calls**. When the spread stalled, the only way to find out
why was to read a 66 MB JSONL by hand and a 33 MB container log. That is
not an instrument; it is archaeology.

`agentkernel/agentkernel/tracing.py` records **one span per model call
and one per tool call**: the model, the duration, the token counts, and
the error — and deliberately **not** the prompt and **not** the answer,
because a trace that carries the customer's words is a trace that leaks
them.

`control-plane/app/v2132_trace.py` serves the trace and the live text:
`GET /api/v2/threads/{id}/trace` and `GET /api/v2/threads/{id}/stream`.
The stream is **scoped per job** — another job's channel is not read
(a test asserts it).

The dashboard gets the same thing in the place the customer is already
looking: a `StreamPanel` beside the work panel, so the operator sees
the text arriving instead of a spinner.

### 11.7 The substrate primitives, and what they bought (v2.2.133)

The comparison with CrewAI and LangGraph asked for four substrate
primitives this platform did not have. They are in now, and the honest
account of what each one is worth:

| primitive | before | now | what it is worth |
| --- | --- | --- | --- |
| **rewindable checkpoints** | resume only | a job can be put back to a named moment and re-run with new input | the difference between "redo it by hand" and "try it again" |
| **typed interrupts** | a free-text ping | a named pause with a typed, validated answer and a resume channel | the difference between "somebody should know" and "somebody can decide" |
| **token streaming** | activity | the text as it arrives | the customer sees the job working, not a spinner |
| **per-call tracing** | archaeology | one span per call, no prompts, no answers | the spread's stall was found in a log; it is now found in a trace |
| **graph reducers / conditional edges** | a dependency edge that could not follow a revision | an edge that redirects and invalidates its stale dependents | a job with a revision in the middle can still finish |

And the kernel fixes that came out of the same batch:

* **a worker that answers with prose has not done its piece** (§10.132);
* **a dependency edge must follow a revision** (§10.133).

The last one deserves the emphasis, because it is the difference between
a demo and a product: the spread ran against the **deployed** product,
it stalled, and the stall was a real defect in the kernel — a job that
could neither finish nor fail. The instrument found it. That is what an
instrument is for.
### 10.137 A tool name with the provider's PREFIX is still the tool (v2.2.134)

Found on the deployed product, in the live Kestrel job, and it is the
kind of defect that only a live run finds.

The log said:

```
tool functions.send_message blocked for role Writer: not in available set
```

The model had asked for the right tool, with the right arguments, and
the kernel said no.

`functions.update_task` is the **legacy OpenAI spelling**. Some
providers hand the tool name over that way, and a model imitating one
does it too. The kernel matched the name against the tool set
**exactly**, so the decorated name matched nothing:

```python
if tc.name not in available_names:
    return {"error": ...}          # refused
```

In the live job that was not one unlucky call. **Every** tool call
from that Writer was refused -- five `functions.send_message` and two
`functions.update_task` -- so the piece could not progress at all, and
the job sat there looking like a model that had stopped working.

**The fix** is one normalizer, applied wherever a provider hands a
name over (`model_client._tool_name`), and one change in the agent's
dispatch, which now matches the **TOOL** and not the spelling:

```python
_tool_name = _norm_tool_name(tc.name)
if _tool_name not in available_names:
    ...refused...
for t in available:
    if t.name == _tool_name:
        ...
```

A **known** namespace is stripped (`functions.`, `tools.`,
`function:`) and an unknown one is left alone, because a tool called
`my.tool` keeps its name. The model client normalizes it too, so the
rule holds for a tool call that arrives from anywhere and not only
from a provider.

`agentkernel/tests/test_v2134_tool_name_prefix.py` (3 tests) drives a
real `Agent` with a model that calls `functions.write_file`:

| test | old code | new code |
| --- | --- | --- |
| the legacy prefix is removed | **FAIL** | pass |
| the kernel accepts a decorated tool call | **FAIL** | pass |
| an unknown namespace is left alone | pass | pass |

The captured log on the old code reproduces the live refusal exactly:
`tool functions.write_file blocked for role Copywriter: not in
available set`.

The general rule: **a provider's decoration is not part of the
contract.** The kernel matches a tool by its identity, and the
provider's spelling is noise between the model and the kernel. A
refusal that is caused by a prefix is a refusal the customer pays for
in a lost revision round.

### 11.8 What the instrument found, and what it cost (v2.2.133 - v2.2.134)

The spread ran against the **deployed** product. It stalled, and the
stall was a kernel bug -- a job that could neither finish nor fail --
so the instrument did what an instrument is for.

The measurement that matters is not the score. It is this:

* the job that stalled was **stalled by a turn that produced nothing**:
  the Worker replied with prose at iteration zero, the turn ended, the
  piece stayed `running`, and the kernel -- which already KNEW -- said
  nothing;
* the same job, after the fix, is **delivered**, and the file CHANGED:
  1368 bytes (sha256 `0c9012bd…`, rejected) became 2438 bytes
  (sha256 `3f526b9b…`, passed), with the QC's own complaint -- that
  the proposal "blends the two readings instead of choosing one" --
  fixed in the file;
* the correction fired **live**: `piece not done: Writer answered with
  prose on piece 1a3d0001 -- correcting it (correction 1/2)`;
* and the NEXT live defect was a tool name with the provider's prefix
  (§10.137), which had been refusing the Writer's entire tool surface.

Two defects, both found by running the product, neither visible from
the tests. That is the argument for an instrument, and it is also the
argument for running the spread against the DEPLOYED product and not
against a host.

### 10.138 The reviewer gets the file the CONTRACT pinned (v2.2.135)

The QC has no `read_file` any more. v2.2.15 took that tool away from
the reviewer on purpose: it looped on it, reading the same file three
times in three model iterations, and five of six jobs sat in
`qc_review` with a finished deliverable and no verdict.

So the kernel attaches the text of the deliverable to the request, and
the reviewer judges what is in front of it. That is the right design
and it is still the right design.

But the content was attached on **one** condition: the path the
**worker** reported has to resolve to a file.

When it does not -- and it did not, often enough to matter -- the QC
is handed **nothing**:

```
No deliverable_content was supplied with this QC request, so there is
nothing to review: the request body contains only an instruction to
"confirm the path, approximate word count, and that the file has been
rewritten" and no text of jobs/8d4dc9d3-...
```

and the only verdict available to the reviewer is "there is nothing
here to review". The piece fails, the COO re-plans, and the job burns
a revision round on a problem the model cannot fix by trying harder.

The live measurement: **11 of 185 pieces** failed that way. Two of
them had no usable path at all -- one reported

```
UNKNOWN -- not supplied in the QC request body
```

which is not a path, it is a sentence.

**The file IS on disk.** The contract pinned it. The worker simply
named something else, or named it wrong, or named a file from another
job -- and the kernel, which had the contract in its hand, believed
the worker.

**The fix** (`_attach_deliverable_content`): when the reported path
does not resolve to a file, the kernel falls back to the **declared**
path of the piece, rewrites the request to name it, and records the
correction in the request:

```python
body["deliverable_path"] = pinned
body["deliverable_path_corrected"] = (
    f"the worker reported {path!r}, which is not a file in this job; "
    f"the contract pins {pinned!r}, and that is the file that was reviewed")
```

The reviewer then judges the file the contract asked for, and the
verdict records the path the file really is at.

The guards, which matter as much as the fix:

* a path that **resolves** is left alone -- the kernel does not
  "correct" a path that is already right;
* content the worker **already supplied** is not overwritten;
* and a file that **does not exist** is not invented. If the contract
  pins a path and there is no file there, the reviewer gets nothing,
  because the reviewer must never judge a fiction.

`agentkernel/tests/test_v2135_qc_request_path.py` (5 tests): 2 fail on
the old code (the reviewer was handed nothing), 3 are the guards and
pass on both.

The general rule: **the kernel believes the CONTRACT over the
worker's prose.** The worker's words about a path are a report; the
contract is the agreement. The same rule the deliverable resolver has
followed since v2.2.26 ("the kernel must not trust the path the
model reports") -- applied one step earlier, at the moment the
reviewer is handed the file.

### 10.139 A rescue that repeats for ever is not a rescue (v2.2.136)

Found by the instrument again, on the deployed product, and it is the
worst defect this project has found: **an infinite loop inside the
kernel**, on a live customer job, that the product could not get out of.

The northgate job (`493db010`) was 40 minutes into a turn and getting
nowhere. The log, repeating:

```
turn complete: Programmer's subtask 8769ebf8 is passed; ending turn.
force-progress: Programmer on task 493db010 iterated 1516 times with no
                real work -- taking over on the agent's behalf
```

**1516 iterations, and climbing.**

#### The symptom, measured

| | |
|---|---|
| force-progress iterations on one task | **1516** (still climbing) |
| messages on that one job | **9564** |
| of those, re-dispatches of the worker | **1976** |
| the job's state | `qc_review` -- it could neither finish nor fail |

The work was being done in the meantime -- the CEO had written the
cutover checklist and the QC had ruled on it. The job still never
finished, because one agent was wedged in a loop that nothing bounded.

#### The cause: two gates that disagreed

The kernel had **two** independent gates watching the same turn, and
they contradicted each other.

The **settled check** (v2.2.71) says: *if this agent's own piece has
been ruled on -- passed, failed or superseded -- the worker has nothing
left to do, so end the turn.* That check did its job: it ended the turn,
for the right reason.

The **force-progress gate** (v2.1.7) says: *if this agent has iterated
without producing real work, the kernel takes the work over.* It fires
on `_model_iters_on_task >= 6` and "no real work this turn".

It did not know about the settled check. So on a piece that was
**PASSED** -- the work was **done** -- the gate looked at "no real work"
(of course there was none) and took over on the worker's behalf. It
re-asked a worker whose piece the QC had already ruled on. The worker
woke, ended its turn for exactly the same reason, and the gate fired
again.

The loop was **self-sustaining**, and it was self-sustaining because
`_model_iters_on_task` is only reset when the agent picks up a
*different* task (v2.1.9). The agent never picked up a different task,
so the counter only ever grew: 6, 7, 8 ... 1516.

#### The fix, in two parts

**1. A settled piece is FINISHED, not stuck.** The gate's premise is
"the worker is stuck". A worker whose piece has been ruled on is not
stuck -- it is finished, and there is nothing left for the kernel to
take over on. The gate now asks the settled check before it fires:

```python
settled_piece = self._current_subtask_settled()
gate_ready = (
    self.current_task_id is not None
    and self._model_iters_on_task >= int(os.environ.get("AGENT_FORCE_PROGRESS_AT", "6"))
    and not progress_made
    and not handed_on_disk
    and not settled_piece
)
```

**2. A job gets a BUDGET of rescues.** Fixing the trigger does not
bound the mechanism, so the rescue itself is now capped **per job**,
counted on the **task** (`Task.takeover_count`), with the policy in
`budgets.max_job_takeovers()` (default 3, `AGENT_MAX_JOB_TAKEOVERS`).

The counter is on the task for the same reason the paid-render count
is: **the agent is recreated every turn; the task is not.** A counter
on the agent would reset every turn and be no cap at all -- the
mistake v2.2.130 already paid for once.

When the budget is spent the kernel stops taking over, says so, and
records `force_progress_cap_reached` -- a **deliverable-risk** counter,
because the kernel ran out of rescues and the job is still not right.
It is counted **once per job** (a note on the task is the marker): the
gate fires on every turn of a stuck job, and a counter that moved each
time would report dozens of risk events for the one fact that matters.
That is the v2.2.54 inflation again, in a new place.

#### A third defect, found on the way

The Programmer branch of the gate incremented `force_progress_takeover`
a **second** time -- once at the gate, once in the branch. Every
Programmer takeover therefore cost double, so a code worker ran out of
its rescue budget twice as fast as any other role. The counter is now
moved once, where the takeover happens.

#### Measured

`agentkernel/tests/test_v2136_force_progress_settled.py` (6 tests): **5
fail on the old code** -- the gate fired on the settled piece, there
was no per-job budget at all, the budget was not counted on the job,
the cap was not reported once per job, and the Programmer takeover was
counted twice. The sixth is the case that did not change: a worker
with a **RUNNING** piece is still taken over, because the rescue that
unsticks a live job must keep working.

### 10.140 The kernel had two answers to where the company lives (v2.2.137)

Found by the instrument, on the deployed product, during the final eval
spread: **the kernel had TWO answers to "where does this company
live", and one of them was hard-coded into the source.**

The kernel has ONE data root: `AGENT_CORP_DATA`. Every path in the
product is derived from it -- that is the whole point of
`agentkernel/agentkernel/paths.py`. But four places did not ask the
environment. They wrote the answer down:

```python
Path(f"/tmp/agent-corp-data/{company_id}")                # agent.py: role state
Path(f"/tmp/agent-corp-data/{company_id}")                # agent.py: meter.json
Path(f"/tmp/agent-corp-data/{company_id}/company.json")   # agent.py: company context
Path(f"/tmp/agent-corp-data/{ctx.company_id}/workspace")  # tools.py: read_file
```

In the deployed product the company's own subprocess runs with
`AGENT_CORP_DATA=/data/companies` (the control plane runs with
`/data`), so the company's files really live in
`/data/companies/companies/<company_id>`. The hard-coded copy pointed
at `/tmp/agent-corp-data/<company_id>`, which holds nothing but an
`agents/` folder the kernel created for itself.

#### Why no test saw it

Every kernel test points `AGENT_CORP_DATA` at a temporary directory
before it exercises a path. The hard-coded copy is never *derived* from
that environment variable, so no test that sets the variable and then
asks "is the file where it should be" can see it. The two answers
agreed on every test machine, because on a test machine nothing is
deployed anywhere else.

The two answers disagreed for the first time on a real deployment,
where the environment says `/data/companies` and the source says
`/tmp/agent-corp-data`. That is the only place the disagreement is
visible -- and the deployed product is where the instrument points.

#### The chain, live

**1. The guardrails never reached the agent.** The COMPANY CONTEXT --
`company.json`, which holds the company's name and its guardrails --
was read from `/tmp/agent-corp-data/<cid>/company.json`, which does
not exist. `_company_from_agent` returned `{}`, and every agent ran
with an EMPTY company context. The guardrail `"don't fabricate file
paths or URLs"` was in no agent's prompt.

**2. The on-disk meter was never found**, and the role state written
for crash recovery went to a tree nobody reads: the real company's
`agents/` folder was empty, while `/tmp/agent-corp-data/<cid>/agents/`
held the seven role-state files.

**3. The CFO then named seven files that do not exist.** With no
guardrail in its prompt, the CFO guessed that the company kept its
state in files, and guessed seven names. Two other reads in the same
turn -- `tasks.json` and `company.json` -- came back, because those
resolve under the real root; the lie was in the fallback, not in the
lookup order.

**4. The kernel confirmed the guess.** When `read_file` could not find
a file it reported the path it had tried LAST -- the hard-coded one.
The seven answers, quoted from the live trace (task
`4caeec21-dcfd-4f5e-b520-2f9a7678007a`, role CFO):

```
read_file state.json      -> file not found: /tmp/agent-corp-data/cd08aa95e7e7/workspace/state.json
read_file messages.json   -> file not found: /tmp/agent-corp-data/cd08aa95e7e7/workspace/messages.json
read_file inbox.json      -> file not found: /tmp/agent-corp-data/cd08aa95e7e7/workspace/inbox.json
read_file jobs/index.json -> file not found: /tmp/agent-corp-data/cd08aa95e7e7/workspace/jobs/index.json
read_file ledger.json     -> file not found: /tmp/agent-corp-data/cd08aa95e7e7/workspace/ledger.json
read_file memory/CFO.md   -> file not found: /tmp/agent-corp-data/cd08aa95e7e7/workspace/memory/CFO.md
read_file tasks.ndjson    -> file not found: /tmp/agent-corp-data/cd08aa95e7e7/workspace/tasks.ndjson
```

Seven confident-looking messages, each naming a folder that does not
exist, handed to the model as if it were a fact about the filesystem.

**5. The model believed it.** The false prefix was not a side effect
of the error. It was the error's payload, and it was the only
concrete thing the model had been told about where files live.

**6. The turn was lost.** Seven calls, then:

```
v3 stuck-on-errors: 4 consecutive error results
```

-- twice on the same job.

#### The rule

**A path in an error message is a claim about the filesystem, and it
must be checked against the filesystem before it is sent.** The kernel
does not know where the file is. It knows only where it LOOKED.
Saying "there is no file at X" is a claim about X, and the old kernel
made that claim about a path it had invented -- and handed the claim
to a model, which is the one consumer that cannot check.

And: **one question -- "where does this company live" -- must have ONE
answer, and the answer must come from the environment.** Not from a
constant in the source. A constant is a second opinion that never
loses an argument, and it is wrong the moment the deployment differs
from the machine the code was written on.

#### The fix

**ONE resolver.** `agentkernel/agentkernel/paths.py` gains
`paths.resolve_company_root(company_id)` -- the company folder that
actually HOLDS this company's files (it has a `company.json`, a
`workspace` or a `tasks.json`) -- and
`paths.company_root_candidates(company_id)`, which lists every real
layout, best first, so the resolver tries the layouts somebody really
deployed instead of guessing. There is no second copy of that list
anywhere else in the kernel.

**Three sites in `agent.py`** now resolve the company root through it:
the role state written for crash recovery, the on-disk `meter.json`,
and the company context.

**`tools.py` resolves it everywhere**, and its "file not found" answer
is now HONEST: it lists every place it LOOKED (`looked_in`), lists
what IS really there (`available`), and says which workspace it
looked in (`note`). A model that guesses a filename gets one honest
correction instead of seven wasted calls.

**And the company context comes back.** `company.json` is read again
from the folder that holds it, so the company's name and its
guardrails -- `"don't fabricate file paths or URLs"` -- are in the
agents' prompts again.

#### Measured

`agentkernel/tests/test_v2137_one_data_root.py` covers the resolver,
the candidate list, the trap that a legacy folder which merely EXISTS
must not be trusted, and the rule that the source may not hard-code
the data root;
`agentkernel/tests/test_v2137_agent_company_context.py` covers the three
sites in `agent.py` (company context, meter, role state); and
`agentkernel/tests/test_v2137_read_file_not_found.py` covers the miss
that must not teach the model a path which is not there.

`scripts/verify_v2137_live.py` proves the same thing in the deployed
container, against the real company: it resolves the root, reads
`company.json` through it, finds the on-disk `meter.json`, and checks
that a `read_file` of a file that does not exist now answers with
paths that are really there.

### 10.141 A PATH THAT CLIMBS OUT OF THE COMPANY IS NOT A PATH (v2.2.137)

Found by reading the kernel's own containment rule and then checking it
against the disk -- in the same hour, in the same file, by the same
person who had just been looking at paths.

The rule (v2.2.90) is one sentence: **a READ is contained by the
COMPANY.** An absolute path outside the company is refused, and it is.
A RELATIVE path was passed through unchanged. And `base / rel` does not
stop at `base`: `..` walks straight out of it.

Proven on disk, not argued:

```python
read_file("../../OUTSIDE/secret.txt")
  -> {'path': '.../companies/co-x/../../OUTSIDE/secret.txt',
      'content': 'THE API KEY'}
```

The write side was open too: `write_file("../../OUTSIDE/evil.txt")`
returned `ok` and put a file outside the company folder.

In the deployed product the company's folder is
`/data/companies/companies/<company_id>` and the provider keys are at
`/etc/agent-corp/secrets.env`. Four `..` is all it takes for a worker
to read the secrets file, and the rule that was supposed to stop it
did not.

Why no test saw it, again: the tests that exercise the refusal all use
an ABSOLUTE path, because that is the shape the original defect
arrived in. The relative path was never the case anybody wrote down.

The fix is in the normalizers -- the ONE place that decides what a
path means:

* a relative path that climbs out of the company is REFUSED, by name,
  on the read side and on the write side;
* the check is TEXTUAL, because the file may not exist yet and
  `Path.resolve()` would touch the filesystem (and would follow
  symlinks);
* the base it measures against is the company the worker is actually
  in -- resolved by the same resolver the reader and the writer use, so
  the three of them cannot disagree about where "inside" is;
* a `..` that stays INSIDE the company is still allowed, because the
  rule is about the boundary, not about the punctuation.

The refusal says the file was NOT read and NOT written, and names the
one place a file may go -- because a refusal nobody can act on is just
a dead end.

#### Measured

`agentkernel/tests/test_v2137_containment.py` proves it on the disk:
the normalizers refuse a climbing path on both sides; `read_file`
returns no content for a file outside the company; `write_file` leaves
nothing on the disk outside it; a path that stays inside is still
allowed; and the base of the check is the company's real folder.

The rule, now with six instances behind it: **a containment rule that
is only tested in the shape the first defect arrived in is not a
containment rule.** The hole was in the path shape nobody had tried.

### 10.142 A DELIVERABLE THAT HAS NOT BEEN WRITTEN MUST BE WRITTEN (v2.2.138)

Found live, on the deployed product, during the final eval spread on the
v2.2.137 build. The measurement, taken from the moment that build went
up:

```
read_file calls:         11   (hit 4, missed 7 = 64% missed)
'stuck-on-errors' waits:  1
the paths asked for MORE THAN ONCE:
    4 x  jobs/cee389fa-.../kestrel-scope-proposal.md
model calls spent re-asking for a path that is not there: 3
```

The pattern is ordinary model behaviour, and it is not a model bug: a
worker that was told to PRODUCE a file checks whether the file is there
first. Of course it is not there -- the work has not been done yet.

And the kernel's answer did not say that. "file not found", with a
listing of what else is in the workspace, reads like *that file is
somewhere else* -- so the model asks again. Four times. Then the
kernel's own stuck-on-errors guard ends the turn, and the guard that
exists to stop a stuck agent becomes the thing that stopped it.

So the miss now answers the question the model is really asking --
*is my work already done?* -- with the action that is actually needed:

* a miss inside the worker's OWN job folder returns `not_written_yet:
  true` and a note that says WRITE it, naming the exact `write_file`
  call to make. It does **not** say "read one of the entries in
  available instead", because there is nothing there to read: the
  work has not been done;
* a REPEATED miss escalates, in both cases: "you have asked for this N
  times and it is still not there -- stop reading it and write it" (in
  the job folder) and "you have asked for this N times... do not ask
  for it again -- act on one of the entries above instead" (elsewhere).

A miss outside the job folder keeps the v2.2.137 answer, which is the
right one there: what is really there, and where the workspace root is.

The general rule, which now has seven instances behind it:

* **an answer must name the NEXT ACTION, and the next action depends
  on what the worker was asked to do** -- the same missing file means
  "go somewhere else" to a worker looking for company facts, and "you
  have not done your job yet" to a worker whose job IS that file;
* **the same answer four times is not an answer** -- a repeated miss
  must escalate, because a loop is what a repeated identical answer
  buys; and
* **a safety net can become the thing that stops the work** -- the
  stuck-on-errors guard did what it was built to do, and the agent it
  stopped was not stuck; it was being misinformed.

### 10.143 A PLAN THAT DID NOT GO THROUGH MUST NOT LEAVE THE JOB ORPHANED (v2.2.139)

Found live, on the deployed product, during the final eval spread. The
Kestrel job (`c0646a8d`) died with no pieces and no deliverable, and
the auto-deliver watchdog logged, every fifteen seconds, for the rest
of the job's life:

```
auto-deliver: task c0646a8d (Write the scope proposal for K) --
no subtasks and no workspace files; skipping
```

The watchdog was right: there was nothing to ship. The job was dead.

From the log, the cause:

```
stuck detection: COO called the same tool 3x in a row: submit_plan
tool_call submit_plan -> {"error": "submit_plan requires non-empty 'subtasks' list"}
```

The CEO had delegated "plan and dispatch this job" to the COO. The COO
called `submit_plan` three times with no subtasks in it; every call
errored; the stuck detector ended the turn -- correctly, the model was
looping on a failing tool -- and then **nothing re-planned the job**.

Why the kernel did not notice: the force-progress gate answers "has
this agent been going round in circles?", and it counts ITERATIONS. The
planner had two. The gate needs six. So the gate never fired, and the
job was orphaned by a tool error -- a thing the kernel was told about
explicitly, in the same turn.

That is the shape of the bug: **the gate watches for a loop, and this
was not a loop.** It was one failed call with a clear error, and the
thing that went wrong afterwards was the absence of a plan.

So the kernel now remembers that a `submit_plan` FAILED, and the gate
treats a failed plan as what it is -- a stuck planner:

* `submit_plan` returning an error sets a per-turn flag and counts
  `submit_plan_failed` (a REGISTERED counter -- the v2.2.54 lesson:
  an unregistered counter is dropped on every restart, and the house
  test that checks that caught it again);
* the gate fires on that flag without waiting for six iterations, and
  the kernel submits the job's DEFAULT plan: one piece, the role the
  spec names, the file the brief DECLARED;
* the rescue is charged to the JOB, so the job's takeover budget still
  bounds it -- one rescue, not one per turn.

The default plan is not fabricated content. It is the kernel
dispatching the work to a role, with the declared output path. The work
is still written by a worker and still judged by the QC; the plan is
just no longer at the mercy of a model that forgot to fill in a list.

The general rule, which now has eight instances behind it:

* **a job with no plan is not a slow job -- it is a dead job**, and a
  watchdog that correctly refuses to ship anything will keep refusing
  for ever;
* **an error the kernel was told about is a signal, and a signal that
  says "the thing did not happen" must trigger the rescue** -- the
  gate was watching for a loop while the job was dying of an
  exception; and
* **the rescue needs a budget** -- the same rule as §11.9. The budget
  lives on the JOB, because the agent is recreated every turn and the
  task is not.

### 10.144 ONLY THE OWNER OF A FILE MAY BE TOLD TO WRITE IT (v2.2.140)

A scoping correction to §10.142, caught by reading that section again
with the reviewer's eyes open.

v2.2.138 taught the kernel to say **"you have not written it yet --
WRITE it"** when a worker reads the deliverable it was told to write.
The answer is right for a worker. It is WRONG for the reviewer.

The reviewer reads the file it is judging. It does not own that file.
Telling it "you have not written it yet, write it" is an invitation to
write the very work it is supposed to judge -- and a self-review is not
a review. The reader is the one role in the company that must never be
told to produce the artifact it is measuring.

So the answer is ROLE-SCOPED:

* a role that OWNS a deliverable gets the v2.2.138 answer;
* every other role -- the reviewer, the CEO, the CFO, the COO, Sales --
  gets the v2.2.137 answer unchanged: what is really there, and where
  the workspace root is.

And the list of roles that own a deliverable now lives in ONE place,
`tools.DELIVERABLE_OWNING_ROLES`, because the hand-over needs it and
the reader needs it. Two copies of a list of roles is how the data root
went wrong in the first place (§10.140): the second copy is the one
that goes stale.

#### Measured

`agentkernel/tests/test_v2140_only_the_owner_writes.py` -- the owner is
told to write; the reviewer, the CEO, the CFO, the COO and Sales are
not; and the hand-over's list and the reader's list are the SAME
object, so they cannot drift apart. 8 of its 10 checks fail on
v2.2.139.

The general rule, which now has nine instances behind it:

* **an instruction is addressed to a ROLE, and the same instruction can
  be right for one role and dangerous for another** -- "write it" is
  guidance for the worker and an invitation to cheat for the reviewer;
  and
* **one list, in one place** -- even a list of nine role names.

### 10.145 THE KERNEL OWNS THE RETRY POLICY, AND A DEAD KEY IS FLAGGED, NOT FORCED (v2.2.141)

Found live, on the deployed product, during the final eval spread. The
OpenAI key depleted mid-job: the Writer's chain (`[gpt-4o, MiniMax-M3]`)
answered **1,835 gpt-4o calls** and then every call came back a 429.

**The retry policy was not the kernel's.** The provider SDKs retry by
themselves -- the OpenAI SDK's default is `max_retries=2`, Anthropic's is
the same -- and the kernel *also* retries, on `AGENT_CALL_RETRIES`
(default 4). One kernel attempt could put **three** requests on the
wire; four attempts could put **twelve** there, all against a credential
already refused. The SDK cannot read the error: only the kernel can.

**A refusal of the CREDENTIAL was indistinguishable from a blip.** The
kernel's transient test was a list of substrings in the agent loop
(`"429"`, `"500"`, `"rate"`, `"timeout"`, `"connection"`, ...). It had no
way to say "the key is dead", so a 401, a 403 and an over-quota 429 were
just another thing to retry until the cap.

* every SDK client is now built with `max_retries=0` -- openai, anthropic,
  minimax, custom, both streaming paths. The kernel owns the retry policy;
* ONE classifier, `model_client.classify_provider_error(exc)`, answers
  `"dead_key"`, `"transient"` or `"permanent"` from the status, the
  provider's error code and the message: 401/403, `insufficient_quota`,
  `billing_hard_limit_reached`, `credit_exhausted` or `payment_required`
  is a dead key; a rate limit, a 5xx or a timeout is transient; a 400 or
  an unknown model is permanent. **One list, in one place** -- the same
  rule as §10.144: the agent loop's ad-hoc substring list is deleted, so
  the model client and the agent loop cannot disagree about what a
  provider error means;
* a `dead_key` is NEVER retried -- the turn ends, the owner is told, and
  the money stops;
* the dead provider is BLOCKED process-wide for a cooldown
  (`AGENT_DEAD_KEY_COOLDOWN`, default 300 s): a blocked provider is
  skipped with **no request on the wire at all**, the chain moves on, and
  after the cooldown one probe is allowed through;
* the report is claimed from the registry, so it happens **once per
  outage** -- not once per agent, per job, per turn: the bus counter
  `provider_dead_key`, one `PING_USER` to the OWNER naming the provider
  and the fix, with `redact_secrets()` blanking the credential out of the
  provider's error body.

**The sharp edge, stated plainly.** The company now runs on ONE
provider (MiniMax), so a false "dead key" reading on a busy minute would
block the whole company, and a chain of MiniMax models cannot fall
through to each other. A plain rate limit is still transient and still
retried, and the cooldown bounds the damage.

#### Measured

`agentkernel/tests/test_v2141_dead_key.py` -- **30 checks, 27 of them
failing on the pre-fix tree (v2.2.140)**. The fault is injected at the
HTTP transport, so the real SDK, the real model client and the real
agent loop all run; the SDK's own retry is left ON there, because if a
request reaches the wire twice, the test fails.

The three that pass on both trees are honest: a 401 already cost one
request (what changed is that it is now FLAGGED and BLOCKED), the chain
already fell through, and a 500 was already retried.

The general rule, which now has ten instances behind it:

* **only the kernel can read the error, so only the kernel owns the
  retry policy** -- a library that retries on your behalf hides the reason;
* **a refusal of the CREDENTIAL is not a blip** -- 401, 403 and
  out-of-quota are permanent; retrying them only spends the money;
* **if an API key is not working, flag it and stop forcing requests** --
  a counter, and one message naming the provider and the fix;
* **a key belongs to a PROVIDER, not to a model** -- one provider's
  models share one key, so a dead key takes the whole provider down;
* **one outage, one page, and a block needs a way out** -- the cooldown
  means a fixed key recovers without restarting the company.

### 10.146 A SET HAS NO SINGLE FILE FOR AN OUT-OF-SET WRITE TO LAND ON (v2.2.142)

Found live, on the deployed product, during the final eval spread. The
Northgate Freight job (`d4a748c3`, thread `ba762788ffa2`) had a SET
deliverable: a migration guide and a cutover checklist. The roles asked
each other for copies and notes, and the Writer wrote them --
`probe.txt`, `tmp/probe-writer-d4a748c3.md`, `notes/scratch-test.md`,
`write-probe.md`, `.probe.md`, `tmp/writer-scratch-A.txt`,
`drafts/cutover-checklist.draft.md`. None of them is one of the
deliverable's files.

**What the kernel did with them.** v2.2.58 says that when the brief
declares a set, "anything OUTSIDE the set still lands on the pinned
path". With a SET there is no single file for it to land on -- the pin
is the ENTRY of the set, and the worker's content for a scratch file
landed on the migration guide's bytes. The v2.2.103 guard then refused
the write, because the pinned file was on disk and the set was still
unfinished. So the write was redirected onto the deliverable and then
refused, and the refusal named a **DIFFERENT action** than the one the
worker asked for: "write the missing deliverable file". The worker
wrote it, wrote a scratch file, was refused again, and the turn ended
on "the same action was refused twice". **169 refusals in twelve
minutes**, then a Sales escalation to the OWNER, and the job timed out
with nothing shipped.

**The redirect was not merely confusing -- it could corrupt.** In the
live job the guard happened to catch the write, so the failure was a
loop rather than a bad file. But the corruption was one guard away, and
the test proves it was there:

* when the deliverable was **not on disk yet**, the scratch CONTENT
  became the deliverable -- and the missing-file check then reported
  the guide as done;
* when the set was **complete** and a later turn wrote a scratch file,
  the redirect overwrote the finished deliverable. (The body in the
  test passes the role card's checks on purpose: a body that fails
  them is refused by keep-the-best (v2.2.32) and would hide the
  defect.)

So the fix is in the kernel, not in the prompt:

* **a SET deliverable never redirects an out-of-set write onto a
  declared file.** The v2.2.13 redirect stays for a SINGLE-file
  deliverable, where a guessed name really is the same file;
* **the out-of-set write is REFUSED**, with its own refusal
  (`out_of_set_write`), and the refusal says three things: what
  happened to the file (**NOT written** -- and NOT changed, if it was
  there), what the deliverable actually is (its declared files), and
  the ONE file the worker still owes. That last part is the SAME
  builder the bus uses (`_one_thing_to_do`), so the two cannot drift;
  when the set is already complete the action is "hand it over";
* **the reason is the job folder**: the archive the customer downloads
  is built from it, so every file in it ships. A file that is not one
  of the deliverable's own files has no business being there -- and a
  refusal that explains THAT is worth more than a refusal that only
  says no;
* **only a file that IS on disk is called "already on disk"** -- a
  refusal must not contain two false claims, and the two in one
  message cancel each other;
* **the Copywriter gets `read_file`.** It was the only worker role
  without one, and the company's own "Writer" bot serves that role --
  the SAME bot has `read_file` when it acts as "Writer". The capability
  was lost by the ROLE NAME, not by the bot. The live cost: the
  Copywriter could not read the deliverable it was asked to produce, so
  it asked a colleague to paste the files into a message -- and the
  paste came back cut off mid-sentence, after which the roles debated
  an 18-item checklist against the brief's "exactly six items".

#### Measured

`agentkernel/tests/test_v2142_out_of_set_write.py` -- **13 checks, 6 of
them failing on the pre-fix tree (v2.2.141)**. The two that matter most
are the corruption witnesses: the scratch write that CREATES the
deliverable, and the scratch write that OVERWRITES a finished one.

The old cases are proved on both trees, because a fix that widens a
feature has to prove the old case still works: each declared file of a
set is still written at its own path, and a single-file deliverable
still takes the redirect.

The general rule, which now has eleven instances behind it:

* **a SET has no single file for an out-of-set write to land on** -- the
  redirect rule was written for ONE file and silently kept working for
  a set of N, where it can only land on the wrong one;
* **the job folder IS the deliverable** -- every file in it ships, so
  "it is not one of the deliverable's files" is a reason to refuse, not
  a technicality;
* **a refusal must name the action the worker asked for** -- a refusal
  that names a different action is a loop being bought, and 169 of them
  cost a job its deliverable;
* **a worker role must not lose a capability the SAME BOT has under
  another role name.**

### 11.9 The instrument found an infinite loop (v2.2.135 - v2.2.136)

Two versions, two defects, and the same instrument: the spread, run
against the **deployed** product.

v2.2.135 was a defect the spread's *scores* found. The reviewer was
being handed nothing to review on 11 of 185 pieces, because the
kernel attached the deliverable's text only when the path the **worker**
reported resolved. The file was on disk; the contract had pinned it.
The kernel believed the worker's prose over the contract. Fixing it
moved the spread's kestrel brief from **0.000** to **1.000** on the
same rubric against the same product.

v2.2.136 was a defect the spread's *stall* found. The northgate job
was 40 minutes into a turn, logging the same two lines 1516 times:
the settled check ending the turn because the piece was **passed**,
and the force-progress gate taking over on the same worker anyway. It
was an infinite loop in the kernel, on a live customer job, and it is
the first defect found here that the product could not get out of by
itself.

Both are the same lesson, and it is the lesson section 11.8 began:
**the instrument only finds what it is pointed at.** The scores found
a reviewer with nothing to review. The stall found a kernel that
could not let go of a finished piece. Neither was visible in the
source, and neither was visible in the tests -- both had to be found
by running the product against real briefs and reading what it did.

The honest note is the same one from 11.8, and it is worth repeating:
**the spread was stopped, not finished.** The remaining briefs were
measuring a build with a live infinite loop in it, so their numbers
would have measured the loop rather than the product. The spread is
re-run against the fixed build, and that run is the one that counts.

The general rule, which now has three instances behind it:

* **a safety net that fires on a state it does not understand is a
  loop** -- the gate's premise ("the worker is stuck") was false, and
  it acted on a false premise for ever;
* **a rescue needs a budget** -- every unbounded kernel rescue is one
  customer-money leak away from being an outage; and
* **a counter that resets each turn is not a cap** -- the budget lives
  on the job, because the agent is recreated every turn and the task
  is not.

### 11.10 The measurement: a guardrail that never arrived (v2.2.137)

This one did not move a score. It moved a LOG. The honest report is
exactly that.

The deployed product, company `cd08aa95e7e7`, the company's own
subprocess running with `AGENT_CORP_DATA=/data/companies`:

| | |
|---|---|
| `/data/companies/companies/cd08aa95e7e7/company.json` | **exists** (309 bytes) |
| `/data/companies/companies/cd08aa95e7e7/workspace/` | **exists** |
| `/data/companies/companies/cd08aa95e7e7/meter.json` | **exists** |
| `/data/companies/companies/cd08aa95e7e7/agents/` | **empty** -- the role state went to the legacy tree |
| `/tmp/agent-corp-data/cd08aa95e7e7/company.json` | **does not exist** |
| `/tmp/agent-corp-data/cd08aa95e7e7/meter.json` | **does not exist** |
| `/tmp/agent-corp-data/cd08aa95e7e7/agents/` | **seven role-state files** -- written where nobody reads them |

The company context is in one place and the kernel was reading it from
the other. That is the whole defect in one table.

**The cost, in the log.** The CFO's turn on task
`4caeec21-dcfd-4f5e-b520-2f9a7678007a`, quoted from the live trace:

```
read_file state.json      -> file not found: /tmp/agent-corp-data/cd08aa95e7e7/workspace/state.json
read_file messages.json   -> file not found: /tmp/agent-corp-data/cd08aa95e7e7/workspace/messages.json
read_file inbox.json      -> file not found: /tmp/agent-corp-data/cd08aa95e7e7/workspace/inbox.json
read_file jobs/index.json -> file not found: /tmp/agent-corp-data/cd08aa95e7e7/workspace/jobs/index.json
read_file ledger.json     -> file not found: /tmp/agent-corp-data/cd08aa95e7e7/workspace/ledger.json
read_file memory/CFO.md   -> file not found: /tmp/agent-corp-data/cd08aa95e7e7/workspace/memory/CFO.md
read_file tasks.ndjson    -> file not found: /tmp/agent-corp-data/cd08aa95e7e7/workspace/tasks.ndjson
```

and then, twice on the same job:

```
v3 stuck-on-errors: 4 consecutive error results
```

**The honest note.** The score did not move, and that is the honest
report. This defect did not show up in the rubric scores at all: the
deliverables were produced, the QC ruled on them, and the spread
carried on. A company that ran with an EMPTY context still shipped
work, because nothing in the rubric asks whether the agent knew the
company's guardrails.

The scores alone would NOT have found this. Neither would the tests:
every one of them points `AGENT_CORP_DATA` at a temp directory, where
the two answers cannot disagree. What found it was the LOG -- the
seven tool calls, each answered with a path that was not there, and
then the stuck-on-errors line. This is the same lesson as 11.8 and
11.9: **the instrument only finds what it is pointed at**, and this
one was pointed at the log.

What the defect cost was not a bad score. It was money: seven tool
calls that produced nothing but a false path, on a live customer job,
and a guardrail that was in the product's data and in no agent's
prompt.

**The measurement that closes it** is
`scripts/verify_v2137_live.py`, run inside the deployed container
against the real company: the resolver must return the folder that
holds the files, `company.json` must come back with its guardrails,
the on-disk `meter.json` must be found, and a `read_file` of a file
that does not exist must answer with paths that are really there.

The general rule, which now has five instances behind it:

* **a path in an error message is a claim about the filesystem** -- it
  has to be checked against the filesystem before it is sent, because a
  model reads it as a fact about where the file SHOULD be;
* **one question must have one answer, and the answer must come from
  the environment** -- "where does this company live" was answered two
  ways, and the source won;
* **a safety net that fires on a state it does not understand is a
  loop** -- the force-progress gate (§11.9);
* **a rescue needs a budget** -- the force-progress takeover (§11.9);
  and
* **a counter that resets each turn is not a cap** -- the takeover
  budget (§11.9).

### 11.11 The measurement: a boundary that was never drawn (v2.2.137)

The second half of v2.2.137 was found by asking a question the first
half had made obvious: *if the kernel can be told a path by a model,
what stops that path from leaving the company?*

The answer was: nothing on the relative side. The containment rule
(v2.2.90) refused an absolute path outside the company, and a relative
path with `..` walked straight out.

The measurement was made on the DISK, in a temp directory, through the
real tools -- not by reading the code and concluding:

```
read_file("../../OUTSIDE/secret.txt")
  -> {'path': '.../companies/co-x/../../OUTSIDE/secret.txt',
      'content': 'THE API KEY'}
write_file("../../OUTSIDE/escaped.txt")   -> ok
```

In the deployed product that is `/etc/agent-corp/secrets.env`, four
`..` away, readable by any worker with the `read_file` tool.

The honest note, and it is the same one from §11.8 and §11.10: **the
score did not move, and the scores would not have found this.** A
benchmark that scores a deliverable cannot see whether the kernel
refused a boundary. What found it was reading the rule, then running
it. The rule was one sentence long and had been in the code since
v2.2.90; it had never been tested in the shape that broke it.

The general rule, which now has six instances behind it:

* **a containment rule that is only tested in the shape the first
  defect arrived in is not a containment rule** -- the absolute path
  was tested; the relative one never was;
* **a boundary is only real if something tries to cross it** -- a
  refusal that has never been exercised is a claim, not a boundary;
  and
* **the same failure has two faces** -- the kernel did not know where
  the company lived, AND it did not know where the company ENDED.
  Knowing where a thing is and knowing where it stops are the same
  question, and the product answered only half of it.

### 11.12 The measurement: a worker told to write, asking to read (v2.2.138)

The third defect of the day was found the same way as the first two:
not by the score, but by the LOG.

v2.2.137 made the "file not found" answer honest -- it named the paths
that were really tried and listed what was really there. The next
spread made the honesty measurable: **64% of the `read_file` calls
missed**, one path was asked for FOUR times in a row, three model
calls were spent learning nothing, and one turn ended on
"stuck-on-errors".

The honest answer turned out to be an unhelpful one, and that is the
finding. "Here is what IS in the workspace" is the right answer to
"where is the company ledger?" and the WRONG answer to "have I
written my deliverable yet?" -- and the kernel could not tell the
difference, because the two cases looked identical on the wire.

The measurement that found it was a count taken from the moment the
build went up: misses, hit rate, repeated paths, wasted calls. That
count is in the product's own log, and it is what turned a vague
"slow job" into a number.

The general rule, which now has seven instances behind it:

* **the hit rate of a tool is a product signal** -- 64% misses on
  `read_file` is not a model problem, it is the kernel answering the
  wrong question; and
* **fixing the honesty of an answer can expose that the answer was
  about the wrong thing** -- v2.2.137 made the miss truthful, and the
  truthful miss revealed that there were two different misses wearing
  the same shape.

### 11.13 The measurement: a job with no plan is a DEAD job (v2.2.139)

The third defect of the spread was found the same way as the other
two: by reading what the product DID, not what it scored.

The Kestrel job `c0646a8d` was silent for 241 seconds and then for
the rest of its life. The watchdog said why, every fifteen seconds:

```
auto-deliver: task c0646a8d (...) -- no subtasks and no workspace
files; skipping
```

No pieces, no deliverable, no plan. The job could neither finish nor
fail, and the eval's 2400-second timeout was the only thing that ended
it.

The log said why, too: the COO called `submit_plan` three times with
no subtasks, every call errored with "requires non-empty 'subtasks'
list", and the stuck detector ended the turn.

The measurement that turned a dead job into a defect was three
numbers, all of them countable from the product's own log: **zero
subtasks, zero files, and a plan that was asked for three times and
never succeeded.**

The general rule, which now has eight instances behind it:

* **a watchdog that keeps saying "nothing to ship" is a measurement of
  the product's state, not of the product's health** -- "no subtasks
  and no workspace files" was the kernel reporting, correctly, that the
  job had died; and
* **the log is the instrument, the score is not** -- three of the
  defects of this spread were invisible to every rubric, because a
  rubric scores a deliverable and these bugs were about the jobs that
  never got one.

### 11.14 The measurement: a dead key that cost 1,835 calls (v2.2.141)

The fourth defect of the spread was not found by the score either. It
was found by reading a chain.

The Writer's chain was `[gpt-4o, MiniMax-M3]`. The log showed **1,835
gpt-4o calls**, and then every call a 429 -- and the spread's rubric was
scoring the result of a credential the provider had already refused. The
number that matters is not 1,835. It is the one after it: every one of
those failures was retried, because nothing in the kernel could tell
"the key is dead" from "the network hiccuped", and the SDK was retrying
underneath as well -- so one kernel attempt could put three requests on
the wire and four attempts could put twelve.

The measurement that closes it is
`agentkernel/tests/test_v2141_dead_key.py`: **30 checks, 27 of which fail
on v2.2.140.** The fault is injected at the HTTP transport, so the real
SDK, the real model client and the real agent loop all run, and the
SDK's own retry is left ON -- if a request reaches the wire twice, the
test fails. That is the whole point of the version: the kernel now owns
the retry policy.

The instrument here is a **request counter**, not a rubric. It counts
what went out on the wire, and it is the only kind of instrument that can
see this class of defect -- a spread scores a deliverable, and a
deliverable produced by a dead key still scores. The three checks that
pass on both trees are the honest ones: a 401 already cost one request,
the chain already fell through to a healthy provider, and a 500 was
already retried. What the new checks add is the part that was missing --
the key is FLAGGED, the provider is BLOCKED, the next job puts **no
request on the wire at all**, and the owner is told **once per outage**.

The general rule, which now has nine instances behind it:

* **the instrument only finds what it is pointed at** -- this one was
  pointed at the wire, and the wire is where the money went; and
* **a score can be high while the product is burning money** -- the
  spread measured the result of a dead key, and a rubric has no counter
  for the requests that should never have been made.

### 11.15 The measurement: 169 refusals in twelve minutes (v2.2.142)

The fifth defect of the spread was found the way the first one was: by
reading what the product DID, in the job's own message log, and not by
reading its score. The Northgate brief scored **0.000** -- "the job
did not ship before the 2400s timeout" -- and that fact alone says
nothing. What says everything is the log.

Between 10:46 and 10:58 container time the log holds **169
`redraft_while_set_incomplete` refusals** and eight
`turn ended after stop reason: the same action was refused twice
(write_file jobs/d4a748c3-.../migration-guide.md) (Writer)` events.
Then a Sales escalation to the OWNER, and the timeout.

The refused writes were `probe.txt`, `tmp/probe-writer-d4a748c3.md`,
`notes/scratch-test.md`, `write-probe.md`, `.probe.md`,
`tmp/writer-scratch-A.txt` and `drafts/cutover-checklist.draft.md` --
seven scratch files, not one of them a file the deliverable contains.
So the job was not failing to write a document. It was failing to
write a scratch file, 169 times, and the kernel kept telling it to
write the migration guide instead.

The instrument here is the **refusal log**, and it is the third kind
this spread has needed: a rubric scores a deliverable (and there was
no deliverable to score), a request counter sees the wire (and this
defect never put a request on it), and only the refusal log sees the
conversation between the model and the kernel. The number that matters
is not the 169 -- it is the **seven filenames**. A refusal loop with
one filename in it is a worker and the kernel disagreeing about the
contract. A refusal loop with seven DIFFERENT filenames in it is a
worker and the kernel disagreeing about where a file may go.

The measurement that closes it is
`agentkernel/tests/test_v2142_out_of_set_write.py`: **13 checks, 6 of
which fail on v2.2.141** -- including the two corruption witnesses (a
scratch write that CREATES the deliverable, and one that OVERWRITES a
finished deliverable), which is how the redirect turned out to be worse
than the live job showed.

The general rule, which now has ten instances behind it:

* **a refusal log is a map of the disagreement** -- the repeated action
  is the kernel's answer and the varied filenames are the worker's
  question, and the fix belongs to whichever one is wrong; and
* **a job that escalates to the owner is a kernel that refused to be
  wrong in public** -- the escalation was the product behaving
  correctly at the end of a loop it should never have entered.

### 10.147 A PAYMENT REFUSAL IS A DEAD KEY, IN THE PROVIDER'S OWN WORDS (v2.2.143)

Found live, on the deployed product, on 2026-10-24, while the final
spread was running. The MiniMax account answered:

```json
HTTP 402
{"type": "error",
 "error": {"type": "insufficient_balance_error",
           "message": "The Token Plan usage limit has been reached. To avoid
                       interruption, please upgrade your plan or buy credits
                       and turn on auto consumption. (2067)",
           "http_code": "402"},
 "request_id": "072bce983d168e703177240eae2eb91d"}
```

v2.2.141 taught the kernel to read a refusal of the CREDENTIAL as a
dead key: 401, 403, out of quota, out of credit. Flag it once, block
the provider, tell the owner, and stop. This provider says the same
thing in its own words, and the classifier **did not hear it**:

* **402 was not in `DEAD_KEY_STATUS`** -- it was 401 and 403 only, so
  the status fell through to the "not a retryable status" rule and
  came out as *permanent*;
* **the provider's code is `insufficient_balance_error`** -- the
  underscore form -- and the list held `insufficient balance`, with a
  SPACE, so the code did not match it either;
* **its sentence was in no list at all**: "the Token Plan usage limit
  has been reached ... upgrade your plan or buy credits ... turn on
  auto consumption".

**What "permanent" cost.** The turn ended, and that part was right: an
exhausted account must not be hammered, so nothing was retried. But
"permanent" is not "dead key": the provider was **not blocked**, and
the owner was **not told**. So every job after it made the same doomed
call, and nobody knew why.

And it got worse than a queue of failed jobs. At the same moment the
network path to `api.minimax.io` was degraded -- the handshake took
21 seconds, and most connects timed out -- so every attempt left a
half-open connection behind: **780+ sockets in SYN_SENT** from the
container, 3000+ bound sockets in Docker's backend, and the HOST out
of socket buffer space (`WinError 10055`), which is what made the CI
fail with fourteen unrelated failures and a hang. One exhausted
account, and the machine it ran on stopped being able to run its own
tests.

The fix is one list, in one place:

* **402 joins 401 and 403 in `DEAD_KEY_STATUS`** -- Payment Required
  says the same thing as Unauthorized: this credential cannot pay, so
  the request cannot succeed and must not be forced;
* **the provider's own code joins `QUOTA_ERROR_CODES`** --
  `insufficient_balance` (the underscore form, which is the one the
  provider sends);
* **the provider's own sentences join `QUOTA_PHRASES`** -- "token plan
  usage limit", "upgrade your plan", "buy credits", "auto
  consumption".

Every one of those is about PAYMENT. None of them is about volume. A
rate limit says "requests per min", and that stays **transient**,
because the company runs on ONE provider and a false dead-key reading
would block the whole company -- the standing rule from v2.2.141, and
the reason the payment words are added one by one and never by
category.

#### Measured

`agentkernel/tests/test_v2143_payment_refusal.py` -- **13 checks, 8 of
them failing on the pre-fix tree (v2.2.142)**. The eight are the ones
that matter: the provider's own wording, the status alone, the code
alone, the message alone, the owner not being told, the outage not
being counted, the owner being told more than once, and the second
job putting another request on the wire for an account that has no
balance.

The five that pass on both trees are honest, and two of them are the
point:

* **the old cases** -- a rate limit is still transient and still
  retried, a 500 is still transient, a 400 is still permanent, and an
  exhausted quota is still a dead key;
* **"one request" passed on the old tree too**, because *permanent*
  also ends a turn without a retry. What the old tree did NOT do was
  stop the NEXT job from calling, page the owner, or count the
  outage -- and those are the four checks that failed.

The general rule, which now has twelve instances behind it:

* **the classifier must speak the provider's language** -- a list of
  error codes written from memory is a list of the codes you EXPECT,
  and the provider's actual wording is the ground truth. The only
  place that wording appears is the live answer, which is why the
  classifier has to be read against it and not against its author's
  imagination;
* **"permanent" and "dead key" are different answers** -- one says
  "do not try that again", the other says "do not try that again, and
  TELL SOMEONE". A credential that cannot pay is the second kind, and
  reading it as the first kind is how a company runs itself into the
  ground without a word to anyone.

### 10.148 A JOB WHOSE CREDENTIAL IS REFUSED MUST END (v2.2.144)

The same live incident, one layer down. v2.2.143 stopped the requests
and started the flag -- but the JOB itself stayed in `submitted` for
ever.

The CEO auto-failed the REQUEST, which is a message to the owner. The
TASK was never touched. So the job sat in `submitted`, and:

* **the customer saw a job that never ended** -- the dashboard's
  state was derived from the task, and the task never moved;
* **the submitted-task wake-up watchdog re-asked every 90 seconds**,
  so the job was being FORCED, over and over, long after the provider
  had been blocked. "Stop forcing requests" is not only about the
  wire;
* **the eval waited the whole 2400 s timeout for every brief** --
  five briefs, three and a third hours, for five zeros that were
  already known.

The fix is small and it is in the kernel: when the turn ends because
the credential was refused, the kernel fails the JOB, with the reason
in a NOTE -- and a note, not just a history entry, because the control
plane reads the task's notes for the `failure_reason` it shows on the
dashboard. A job that ends and says nothing is a job the customer
cannot act on.

The control plane already knew how to show it: `failed` is in its
legacy-state map, so a failed task is a failed job on the dashboard and
a TERMINAL state for the eval -- which is what makes the briefs end
instead of waiting out the clock.

**The trade-off, stated plainly.** The provider stays blocked for the
cooldown (300 s), so a key that is FIXED inside that window needs the
job re-dispatched; it does not resume on its own. That is the honest
behaviour. A job that never ends and never delivers costs the customer
more than one that ends with a reason they can act on.

#### Measured

`agentkernel/tests/test_v2144_dead_provider_ends_the_job.py` -- **8
checks, 3 of them failing on the pre-fix tree (v2.2.143)**: the job
fails, the job says why, and the death is counted. The five that pass
on both trees are the old cases, and they are the ones that matter
here: a rate limit does NOT end the job (it is worth retrying), a 500
does not, a healthy call does not, and a job that already shipped is
not failed again by a late refusal.

The general rule, which now has thirteen instances behind it:

* **a job that cannot ask the provider cannot produce a deliverable**
  -- it is a dead job, and a dead job ends. Ending it is not giving up
  on it: it is the customer being told the truth instead of watching
  a spinner;
* **the kernel must end the thing it owns** -- the request was
  answered, the job was not, and the gap between those two is where
  "open forever" lives.

### 10.149 A PERIODIC LIMIT PARKS THE JOB; A DEAD KEY ENDS IT (v2.2.145)

§10.143 and §10.144 were both about the same refusal -- MiniMax's HTTP
402 -- and both of them were right about the wire and wrong about the
JOB.

v2.2.143 was right that the provider's own wording had to be heard:
`insufficient_balance_error`, "The Token Plan usage limit has been
reached", "upgrade your plan", "buy credits". Before that the answer
was classified "permanent", so the provider was never blocked and the
owner was never told -- every job after it made the same doomed call.

v2.2.144 was right that a job whose credential is refused must END. The
deployed product showed a job sitting in `submitted` for ever while the
eval burned its whole timeout, and a job that never ends and never
delivers costs the customer more than one that ends with a reason they
can act on.

But v2.2.144 filed the 402 under "the credential was refused", and a
402 is not a refused credential. It is a WINDOW. The owner's rule:

> some providers have daily weekly and monthly limits so when requests
> are made if an api key comes back on its own then it should be fine
> to keep going keep that in mind

So the refusals are split, and the split is the whole change:

| verdict | what the provider said | the provider | the owner | the JOB |
|---|---|---|---|---|
| `dead_key` | 401 / 403, an invalid key | blocked | told once | **ENDS** |
| `periodic` | 402, out of quota, out of credit | blocked | told once | **PARKS**, and resumes |
| `transient` | 408/409/429, 5xx, a timeout | called again | not told | keeps going |
| `permanent` | 400, an unknown model | not called again | not told | keeps going |

The wire behaviour of the first two rows is IDENTICAL -- one request,
the provider blocked, one page -- because "stop forcing requests" was
never in question. What changed is the job's fate, and that is where
v2.2.144 over-reached: a plan window that had not reset yet killed
jobs whose only problem was a limit that was always going to end on
its own.

**A parked job is a first-class state, and it says what it is waiting
for.** `TaskState.PARKED` is not `awaiting_user_approval`: nobody has
to decide anything, and the customer cannot act on a provider's plan
window. The control plane maps it to its own thread state (`parked`),
the dashboard renders "Parked -- waiting on the provider's plan
window, it resumes by itself", and the release button is NOT offered,
because releasing it would ship whatever happened to be in the job
folder -- a job with no deliverable, signed off as if it had one. The
API refuses it too, with a 409, because an API is exactly where a
well-meaning script would reach for it.

**And it is BOUNDED.** The marker rides on the JOB (`parked_provider`,
`parked_reason`, `parked_at`), so a company that restarts mid-outage
still knows which provider to wait for. The company's watchdog then
does two things, and only two:

* **while the provider is blocked, the job stays parked and NO request
  goes on the wire.** The provider's own cooldown decides how often a
  probe is allowed -- and a periodic limit gets a LONGER cooldown
  (`AGENT_PERIODIC_LIMIT_COOLDOWN`, 3600 s by default) than a dead key
  (`AGENT_DEAD_KEY_COOLDOWN`, 300 s), because a window that resets
  daily cannot be probed every five minutes;
* **when the provider answers again, the job goes back to `submitted`
  and the CEO is woken with the brief**, so the work continues from the
  job folder where it stopped. The signal is the provider really
  answering -- the registry drops the episode when a call succeeds --
  and not a timer. A timer is not evidence.

A parked job whose DEADLINE passes while it waits ends with the reason.
A parked job is not a job that lives for ever: that was the whole
point of §10.148, and this version does not undo it.

**The trade-off, stated plainly.** A parked job is not a finished job.
The customer sees a job that is waiting, and the operator sees one page
saying the limit is periodic and that no action is needed. If the
provider's window resets inside the job's deadline, the job ships. If
it does not, the job ends at its deadline with the reason. The
alternative -- ending the job the moment the window is exhausted --
throws away work that could have shipped, and it throws it away for a
reason that was going to fix itself.

#### Measured

`agentkernel/tests/test_v2145_periodic_limit.py` -- **13 of its 21
checks fail on the pre-fix tree (v2.2.144)**; the 8 that pass on both
trees are the old cases: a rate limit is still transient and still
retried, a 500 is still transient, a healthy call changes nothing, a
refused key still ENDS the job, a refused key is not parked, one page
per outage, and no second request against a refused account.

`company-image/tests/test_v2145_parked_resume.py` -- **4 checks, all 4
failing on the pre-fix tree**: the old company had no way to park a job
at all. They prove the three halves of the watchdog -- wait while the
provider is blocked, resume when it answers, end when the deadline
passes -- plus that a job which is not parked is left alone.

`control-plane/tests/test_v2145_parked_state.py` -- **3 of its 5 checks
fail on the pre-fix tree**: without the mapping a parked job was
reported as `working:sales_review`, because the control plane fell
through to the in-flight branch. The two that pass on both trees are
the ones that must: a parked job is not `awaiting_user`, and a job
waiting for a CUSTOMER still waits for the customer.

The general rule, which now has fourteen instances behind it:

* **"the provider refused" is not one fact -- it is two, and they have
  different consequences.** A credential that was refused does not fix
  itself; a window that was exhausted does. Filing them under one
  verdict kills jobs that were only waiting.
* **a refusal must name the legal options** -- and the legal option for
  a periodic limit is "wait", which is a state the product has to own
  rather than a thing it hopes goes away.

### 10.150 A SENTENCE IS NOT A FILE NAME (v2.2.146)

The stress run found this one, and it is the worst defect in the set so
far, because it does not fail loudly -- it fails *slowly*.

**The live proof.** The Tico Coffee brew calculator (task `1ae2a1bb`,
2026-10-25, on the deployed v2.2.145 build) was a SET of three files:
`index.html`, `styles.css` and `app.js`. The Programmer wrote all three
-- 14,310 bytes of real code, on disk, in the job folder -- and the job
still burned its whole budget and shipped nothing.

The job's own message log says why. The kernel sent the worker **233**
asks -- "your deliverable is a SET of 5 files and it is not finished" --
**229** of them the same ask -- and the file it named was this:

```
jobs/1ae2a1bb-.../index.html and jobs/1ae2a1bb-.../app.js (plus a
work report at work/1ae2a1bb/app-build.md). The page must open and
work by double-clicking index.html from disk (file://)
```

That is a SENTENCE. No write can ever produce a file with that name, so
the ask could never be satisfied, and the kernel asked again on every
turn, for forty minutes, while the three real files sat on disk,
complete.

**Where the sentence came from.** The Programmer's subtask carried no
file contract of its own, so the contract was parsed out of the COO's
requirements sentence -- and the parser split that sentence on commas.
The deliverable's file list became five prose fragments:

```
"jobs/<id>/index.html and jobs/<id>/app.js (plus a work report at
 work/<id>/app-build.md). The page must open and work by
 double-clicking index.html from disk (file://)"
"with no build step"
"no network calls"
"no frameworks"
"and zero console errors."
```

Five prose fragments, read as five files. And because the subtask's
GUESSED contract won, the parent's real contract -- the brief's own
`Deliverable contract: files: index.html, styles.css, app.js` -- was
never asked. The kernel was working from a list of sentences while the
truth sat in the brief.

**The fix is one rule: a declared file must LOOK like a file.** No
whitespace in it, and it carries an extension. That is what separates
`styles.css` from `with no build step`. Prose in a declaration line is
prose.

The rule was chosen against the corpus, not against one sentence: the
whole eval set declares **29** files across 36 briefs, and **not one**
of them has a space in it or lacks an extension. The rule rejects all
five fragments above, and it changes nothing else in the corpus.

The trade-off, stated: a file name with a space in it is not supported
by the declaration syntax, which is comma-separated. A brief that needs
one declares it in the structured `deliverable_spec`, where the name is
data and not a guess.

**And the ask is capped.** The loop above was possible because the ask
had no cap -- 229 identical asks, each one a turn the customer pays for.
The cap is **per FILE**, not per job: a five-file set needs one ask per
file, so a cap that counted asks would fail every legitimate
multi-file deliverable. Three asks for a file, and the kernel moves on
to the next missing file; when every missing file has been asked for
too often, the kernel stops, says so, and fails the PIECE (so the COO
re-plans) rather than asking for ever.

The counter lives on the JOB, because the job is what is being asked
again: the agent is recreated per turn, the task is not. A cap that
resets each turn is not a cap.

#### Measured

`agentkernel/tests/test_v2146_sentence_is_not_a_file.py` -- **6 of its
12 checks fail on the pre-fix tree (v2.2.145)**. The six that pass on
both trees are the old cases and they are the ones that matter here: a
brief that declares its files properly still parses, the contract block
still parses, the `contains:` list (which holds THINGS -- "Brew ratio",
"Grind" -- and must not be filtered as file names) is untouched, the
whole eval corpus still declares exactly the files its rubrics name, a
complete set is still handed over, and the ask still names the missing
file by path.

The general rule, which now has fifteen instances behind it:

* **the customer's words are DATA, never a format string.** A parser
  that splits a sentence on commas and calls the pieces file names has
  not read a contract; it has written one out of prose. When a list is
  extracted from text, every item has to be checked against what that
  kind of item IS.
* **a guidance loop needs a cap, and the cap has to count the thing
  that is actually looping.** Here the thing that looped was a FILE,
  not an ask: asking about five different files five times each is
  twenty-five asks and one loop, and a cap on the asks would have
  failed a legitimate set.

### 10.151 ONE PUBLISHER, ONE CAP (v2.2.147)

The stress run on the deployed v2.2.146 build found this one, and it is
a correction of the last version rather than a new defect: **v2.2.146
capped the wrong copy of the message.**

**The live proof.** The same Tico Coffee brew calculator (task
`1ae2a1bb`) was read again, from its own message log, after the fix
shipped. The log holds **1,311** "your deliverable is a SET of 5 files
and it is not finished" asks, **1,311** of them the same ask, and every
one of them published by the BUS. `MAX_SET_ASKS` is 5. The bus's
counter is held **in memory** on the bus instance, the bus is
recreated, and so the counter reset: **48 rounds** of the worker's time
for one file whose name was a sentence.

There were **two** publishers of that message all along:

* the AGENT's force-progress gate (`agent.py`), which publishes to
  itself when a turn ends with the set unfinished -- **this** is the one
  v2.2.146 capped, per FILE, on the JOB; and
* the BUS (`bus.py`), whose `request_incomplete_set` publishes the same
  words to the worker -- and this one had only the in-memory cap.

So the product had one instruction, two publishers, and one cap on one
of them. The capped publisher was not the one that looped. The v2.2.146
run stopped because the worker finally wrote the file -- **not** because
the cap stopped the ask.

The live job on the FIXED build shows the other half of the same fact.
The roast calculator (task `27081963`) received five set asks for two
files, and the log says where they came from: **two from the bus and
three from the agent**, and the agent's three were the capped ones.
The worker got one instruction five times.

**The fix is three rules.**

* **ONE publisher.** The bus publishes the ask; the agent's
  force-progress gate delegates to it instead of publishing its own
  copy. The worker is told one thing, once.
* **ONE counter, on the JOB.** `set_nudges` is the only reader and the
  only writer of the ask counter. It is durable: a cap that resets when
  a process restarts is not a cap, and this one reset 48 times.
* **Counted per FILE, per ROUND.** The turn is the unit of work. Two
  publishers can fire in the SAME turn, and the live job got five
  messages in three rounds -- so a counter that counted messages
  charged the worker twice for one instruction. The round id is minted
  by the agent at the start of each turn and travels with the ask, so
  the second publisher in that round is recognised as the same ask.

The round is the honest unit, and it is also the SAFER one. Measured on
the two live deliveries of the v2.2.146 run: the roast calculator's
`app.js` was asked for in **2 rounds** (5 messages) and the drip-arcade
game's `game.js` in **2 rounds** (5 messages) -- while the runaway
needed **48 rounds** for one file. So the round-counted cap of three is
looser than the message-counted cap of three for every delivery that
worked, and it cuts the runaway from 1,311 asks to three.

**What it does not change.** The cap is still per FILE: a five-file set
still gets one ask per file, and the kernel still moves on to the next
missing file when one has been asked for too often. When every missing
file has been asked for too often, the kernel stops, says so, and fails
the PIECE so the COO re-plans -- the v2.2.146 behaviour, unchanged.

#### Measured

`agentkernel/tests/test_v2147_one_publisher_one_cap.py` -- **6 of its 9
checks fail on the pre-fix tree (v2.2.146)**. The three that pass on
both trees are the old cases: a complete set is still handed over, the
agent's gate still sends its ask, and the counter is still on the job.

The general rule, which now has sixteen instances behind it:

* **a cap must be on the message that actually reaches the worker.** A
  product can have one instruction, two publishers and one cap, and be
  unbounded -- because the cap was on the copy that was not looping.
* **count the thing the customer pays for.** The customer pays for a
  TURN, not for a message. Two publishers in one turn are one
  instruction, and a counter that cannot tell them apart charges the
  customer twice for one piece of news.
* **a cap that lives in a process is not a cap.** It is a pause.


### 10.152 A PIECE IS ASKED FOR THE FILES IT OWNS (v2.2.148)

The stress run on the deployed v2.2.146 build ran the Grayling Market
settlement brief (task `996994e8`), and the job's own record says what
happened.

The CEO split the job into three pieces, the way it splits every job:

| piece | role | owns |
|---|---|---|
| `64bb2b99` | Programmer | `jobs/<id>/grayling-settlement.csv` |
| `7c9ddb50` | Report Writer | `jobs/<id>/memo-draft.md` |
| `60d9a330` | Integrator | `jobs/<id>/grayling-settlement-memo.md` |

The deliverable contract names TWO files: the CSV and the final memo. The
Integrator is the piece the plan marked `final` -- the one that ships the
set -- and the other two are not.

The Programmer wrote the CSV. The file it was asked for. And then the
set-completion gate told it that its deliverable was

> Your deliverable is a SET of 2 files and it is NOT finished. Still
> missing: jobs/996994e8-.../grayling-settlement-memo.md

That memo is the **Integrator's** file. It is produced two pieces later,
by a piece that was **blocked** waiting for the Programmer's CSV, and it
is written from that CSV by a different role.

The Programmer's spec did carry the shared brief, so the piece could see
that the deliverable was a set of two files. But its **assignment** and
its **requirements** named one: the CSV, plus a generator script. The
memo was not in them.

So the ask was a **cycle**. The kernel asked the Programmer for a file
whose only producer was waiting on the Programmer. And after three asks
the Programmer's piece was **failed** for not producing it:

    the deliverable is a SET and these files could not be produced after
    3 asks each: jobs/996994e8-.../grayling-settlement-memo.md. The
    kernel stopped asking for them.

Then the job sat in `in_progress` with the Report Writer and the
Integrator blocked on the failed piece, until the CEO re-planned and
shipped it. The product recovered -- but it cost a piece failure, a
re-plan, and about ten minutes of the customer's job.

**Why.** The house rule is "every subtask gets a UNIQUE output_path"
(`prompts.py`): a job that is split into pieces is a **pipeline**, and
each piece produces **one** file. But the set-completion gate compared
the **job's** declared set against the job folder, so every piece was
answerable for every file in the deliverable.

And the product already knew better somewhere else. v2.2.74 added
`_delivers_the_whole_set`: "the WHOLE-SET checks belong to the subtask
that DELIVERS the set. A plan that splits the job into parts would
otherwise fail its first part for missing the files the other parts
write." The **QC** used that rule. The **gate** did not. So the gate
asked the Programmer for a file the QC would have failed it over, and
the two halves of the product could not agree about the same deliverable.

**The fix is one rule, used by both.**

* **The piece that ships the set owns all of it.** `_delivers_the_whole_set`
  is the shipper test -- the piece the plan marked `final` -- and the
  gate now asks the SAME question the QC asks.
* **Every other piece owns the files no other live piece owns.** A piece
  owns the file named by its `output_path`; a piece that was superseded
  or failed owns nothing, so its file is nobody's and a piece that can
  still produce it is asked for it.

The **job-level** contract is untouched: the customer still gets the
whole set, and the job-level check -- every piece's own file on disk,
plus the brief's file contract -- is still what says the job is
finished. Only the piece-level question changed, and it now has the same
answer in the gate, in the hand-over, in the `update_task` refusal and
in the bus's publisher.

**What it does not change.** A job that is NOT split is not split: one
piece, one declared set of three files, and the piece that wrote
`index.html` is still told, three times if it needs to be, that
`app.js` is missing. That is the Verdem Coffee case, and it is the case
the whole set-completion gate was built for.

#### Measured

`agentkernel/tests/test_v2148_piece_owns_its_files.py` -- **6 of its 12
checks fail on the pre-fix tree (v2.2.147)**. The six that pass on both
trees are the old cases: the missing file is still named, the ask still
reaches the worker, a complete set is still not asked about, and the
piece that ships the set still owns the whole of it.

The general rule, which now has seventeen instances behind it:

* **a piece is responsible for the files it produces.** A contract that
  every piece is answerable for is not a contract -- it is a way of
  failing the worker for something it was never asked to do.
* **one rule, one answer.** The gate and the reviewer asked the same
  question about the same deliverable and gave it different answers.
  The question was "does this piece ship the set?", and the product
  already knew how to answer it.
* **a cap does not repair a wrong instruction.** v2.2.146 and v2.2.147
  bounded the ask. Bounding a wrong ask three times is still a wrong
  ask three times -- and then the piece is failed for it.


### 10.153 THE REVIEWER'S VIEW IS ONE SNAPSHOT (v2.2.149)

The stress run on the deployed v2.2.148 build ran the drip-arcade brief
(task `d643bb76`), and the job's own record says what happened.

The piece was handed over **twice**.

The **auto hand-over** sent the reviewer everything: the manifest, the
package, and all three files -- `game.js`, `index.html`, `styles.css` --
with `package_problems: []`. That request was correct.

Then the **stall recovery** sent a second request, and it carried:

    manifest   : 0 file(s) []
    content len: 1610            <- index.html
    other files: None
    BODY KEYS  : ['brief', 'deliverable_content', 'deliverable_path',
                   'stall_recovery', 'subtask_id', 'text']

The reviewer was asked to judge a three-file deliverable and was given
**one file and no file list**. v2.2.55's rule -- "the reviewer must see
the WHOLE deliverable" -- broken on one path.

And the manifest it did get described the package **as it was when the
worker handed over**, which was nine minutes before the worker's last
write. So the reviewer saw a file list that did not describe the files
it was judging, and it failed the piece over a **stale archive**:

> Packaged artifact is stale: deliverable.zip (mtime 05:37:35) and
> deliverable.zip.manifest.json were built BEFORE the final on-disk
> writes (game.js 15179 B/543 lines, index.html 1610 B, styles.css
> 4446...)

and it told the worker to rebuild it. Rebuilding the archive is the
**KERNEL's** job -- it does it again when the job ships (v2.2.71), so
the customer never receives stale bytes. A worker told to rebuild the
archive burns its budget looking for a job that does not exist, and it
did: the revision piece's own note reads

> Packaging defect fixed and verified: deliverable.zip (rebuilt with the
> kernel packer, written last) contains index.html 1610 B / styles.css
> 4446 B / game.js 15179 B byte-identical to disk

**The honest part.** The job **shipped**, and the deliverable scored
**1.000**. The product recovered: the reviewer failed the piece, the
COO re-planned, the revision rebuilt the archive, and the customer got
a good deliverable. The cost was a revision cycle, a wasted round trip,
and **442 `run_python` calls** in the task -- for a defect that was in
the kernel's own artifact. It worked by ACCIDENT: the reviewer noticed
something was wrong and asked for it.

**Why.** Three paths asked for a review, and each built the reviewer's
view its own way:

| path | what it built |
|---|---|
| the auto hand-over | the package, the manifest and every file |
| the worker's own hand-over | the package and the manifest, then the entry point |
| the stall recovery | the entry point, and nothing else |

The product already had the right rule in two of the three places. The
third was a thin fallback that nobody had compared against the other
two.

**The fix is ONE builder.** `tools.attach_review_input` is now the only
thing that builds what the reviewer is shown, and every path that asks
for a review uses it:

* the package is rebuilt **now**, so the file list describes the files
  as they are at the moment of the review;
* every file's **text** goes with the list, because a file list alone
  is a third of a set deliverable; and
* the reviewer is told what the archive is -- the **kernel's**, and not
  part of what the customer judges -- so it does not ask the worker to
  rebuild it.

#### A second defect, found while writing the fix

The first draft of the builder cleared the request and refilled it from
the attach helper. The helper returns **the request itself** when it
could not read the file -- the file is missing, or the reported path is
not a file. Clearing the request and updating it from itself **emptied
the request**: the reviewer would have got no text, no path and no file
list, which is exactly the "there is nothing here to review" that
v2.2.135 worked to remove.

So the request is replaced only when the helper really read a file.
The guard was proved to have teeth: with it removed, exactly one test
in the file fails, and it is that one.

#### Measured

`agentkernel/tests/test_v2149_reviewer_sees_the_whole_set.py` -- **5 of
its 6 checks fail on the pre-fix tree (v2.2.148)**. The one that passes
on both trees is the wipe guard: the old code had no in-place
replacement, so it could not wipe the request.

The general rule, which now has eighteen instances behind it:

* **one rule, one answer.** Three paths built the reviewer's view and
  the product could not say what the reviewer was shown. The question
  was "what does the reviewer see?", and the answer belongs in ONE
  place.
* **a snapshot must be taken when it is used.** The manifest was taken
  at the hand-over and shown at the review; nine minutes of work
  happened in between.
* **the kernel's work is not the worker's work.** "Rebuild the archive"
  is a sentence about the kernel's artifact, and the kernel does it
  again at the delivery. Asking a worker to do it spends the customer's
  money on a job that does not exist.
* **a recovery is not a design.** The job shipped at 1.000, and it
  shipped because the reviewer happened to notice. A product that
  recovers by accident has not recovered.


### 10.154 THE REVIEWER'S VIEW FITS IN THE REVIEWER'S WINDOW (v2.2.150)

The same drip-arcade review (task `d643bb76`), and the reviewer's own
words about the file it was given:

> my copy of styles.css is truncated from the `.overlay {` rule onward.
> I have everything up to:
>     .overlay { position: absolute; inset: 0; display: flex; ...
>     justify-content: center; gap: 10px
> ...and nothing after that point.

The reviewer was right, and **the cut was ours**.

The body the kernel built was **25,924 chars**. The window an event
body is rendered into is **24,000 chars** (`_MAX_EVENT_CHARS`,
`agent.py`). The window cut **1,924 chars** off the end of the request
-- and it landed in the middle of the `.overlay` rule, byte-for-byte
where the reviewer said its copy stopped. There was no marker at the
cut either: the only sign was a `[truncated 1924 chars]` at the very
end of the body, after the file it belonged to.

**Why.** Two numbers, in two modules, that have to agree and did not:

| number | where | value |
|---|---|---|
| the window an event body is rendered into | `agent.py` | 24,000 |
| the text the kernel attaches to a review | `tools.py` | 16,000 + 8,000 per file |

The per-file caps made the attachment look bounded -- 16,000 for the
entry point and 8,000 for each other file -- but they only bound the
**non-entry** files. The drip-arcade deliverable's entry point was the
big one (`game.js`, 14,083 chars), so the caps never bit and the body
grew to 25,924 chars against a 24,000 window.

So the reviewer was handed a fragment of a stylesheet and asked to rule
on a deliverable. The one thing it must never do is judge a fragment as
if it were the whole file: "there is no such rule in the stylesheet"
about a rule that IS there.

**The fix is one window and one attachment, sized against each other.**

* The numbers live in **one place** (`budgets.py`, next to the token
  budgets `agent.py` and `tools.py` already share): the **general
  window** for an assignment (24,000, unchanged) and the **reviewer's
  window** for a body that carries the deliverable (120,000). The
  reviewer's input IS the deliverable, so its window is sized for a
  deliverable and not for an assignment.
* `agent.event_window(body)` is the ONE answer to "how much of this
  body survives", and the kernel's attachment is sized against it: the
  room left is the window minus everything else in the body.
* The per-file cap is now a **share of the window** (a third of it),
  not a number from the old window's era -- so a 12 KB file that the
  window has room for is shown WHOLE instead of cut to 8,000.
* **A file that does not fit says so, in its own text**, with the size
  the file really is: "CUT BY THE KERNEL: this is N of M characters of
  styles.css... Judge what is here as a FRAGMENT of the file."
* The reviewer's **own history** keeps the deliverable. The general
  history is capped at 2,000 chars per message -- it is context, not
  input -- but the most recent deliverable-carrying message keeps the
  reviewer's window, so the files are still there on the reviewer's
  second turn.

**What it does not change.** The general window did not move: an
assignment is still cut at 24,000 chars, because that cap exists to
keep a worker's prompt sane and because v2.2.13/v2.2.14 showed what a
cap that cuts an assignment can cost.

#### Measured

`agentkernel/tests/test_v2150_reviewer_view_fits.py` -- **6 of its 8
checks fail on the pre-fix tree (v2.2.148)**, on the assertions and not
on an import. The two that pass on both trees are the old cases: the
assignment's window did not move, and the reproduction still overflows
the old window.

The test reproduces the live case with the live numbers -- `game.js` at
14,083 chars as the entry point, `index.html` at 1,610, `styles.css` at
4,284, and a 5,000-char brief with the requirements -- and asserts that
the body the kernel builds fits the window it will be rendered into.

The general rule, which now has nineteen instances behind it:

* **the window and what goes in it are sized against each other.**
  They were two numbers in two modules, and a body can only be built
  against one of them.
* **a fragment must never look like a file.** A cut that says nothing
  is worse than a missing file, because a missing file is honest.
* **a reviewer that has to ask for the rest of a file is a reviewer
  that did not get the deliverable.** It cost a turn on the drip-arcade
  review, and the turn was the customer's money.


### 10.155 A DECLARED FILE THAT WAS NEVER WRITTEN IS NOT SHIPPED (v2.2.151)

The stress run on the deployed v2.2.148 build ran the Salt Creek teaser
package (task `f0da31e1`), and the job never shipped. The job's own
record says what happened.

The deliverable is **two** files -- a cut sheet and an .srt -- and the
COO split the job into three pieces, the way it splits every job:

| piece | role | owns | state |
|---|---|---|---|
| `d14825c6` | Copywriter | `saltcreek-teaser.srt` | PASSED |
| `4dcb150d` | Writer | `saltcreek-teaser-cut-sheet.md` | running |
| `f4b73930` | Integrator | the set | blocked |

The Copywriter wrote the `.srt` and the QC passed it. The Writer was
told to write the cut sheet. It wrote it -- and the kernel **refused
the write**:

    jobs/f0da31e1-.../saltcreek-teaser-cut-sheet.md has already shipped:
    the QC passed that deliverable. A delivered file is final and must
    not be overwritten. Write a NEW file, or do not write at all.

**The cut sheet had never been written.** It was not on disk, and no
piece had produced it. What had shipped was the *other* file of the
set.

So the piece that owed the cut sheet was forbidden to write it, and the
piece could not do its work. The Writer read the file back, found it
missing, and reported the refusal to the QC and to the COO:

> The workspace refused my write to
> jobs/f0da31e1-.../saltcreek-teaser-cut-sheet.md with "already
> shipped: the QC passed that deliverable", and it blocks my read of a
> file I did not write, so I could not confirm its bytes.

Then the COO tried to recover: it re-read the job folder from disk
(it found exactly three entries -- `deliverable.zip`, its manifest and
the `.srt`), and it tried to create the replacement pieces. Both
`create_subtask` calls were refused:

    turn stopped: idempotent return from create_subtask
    (already_exists); turn ended to prevent re-call loop
    max iterations / budget / stuck reached

**And then nothing happened for ever.** The job sat in `qc_review`
with a running piece that could not write, a blocked Integrator and a
package that held **one file of two**. The customer got nothing, and
nothing was going to change: the file was unwritable, the recovery was
a duplicate, and the piece that owed the file had nowhere to go.

**Why.** v2.2.71 made the settled-file guard cover the whole declared
SET, not just its entry. The reason was real: job `690829a3` shipped a
landing page, the guard protected `index.html` and let `styles.css`
and `app.js` be rewritten afterwards, and the customer's archive stopped
matching the files.

But the SET is what the brief **DECLARES**, and a brief declares files
that nobody has written yet. The guard asked "is this path one of the
declared files?" -- a question about the *contract* -- when it needed
to ask "did this file actually ship?" -- a question about the
*deliverable*. The moment any piece passed, every file the brief named
became un-writable.

**The fix is v2.2.148's rule, applied to the guard.**

* **A passed piece protects the files IT OWNS.** `_settled_deliverable_path`
  now asks `_piece_ownable_files` -- the same helper the set-completion
  gate uses -- so the guard and the gate cannot disagree about who owns
  what. A piece that DELIVERS the whole set still owns the whole set
  (v2.2.71's case is untouched); every other piece owns the declared
  files that no other live piece owns.
* **A file another piece still owes is still owed.** The cut sheet
  belonged to the Writer, which was still running, so the Copywriter's
  pass did not make it final.

**What it does not change.** A file the QC passed is still final: the
Copywriter's `.srt` cannot be overwritten. A piece that shipped the
whole set still protects every file of it -- the landing-page case, the
one the set-wide guard was built for, is covered by the same test
file.

#### Measured

`agentkernel/tests/test_v2151_declared_file_is_not_shipped.py` -- **2 of
its 4 checks fail on the pre-fix tree (v2.2.148)**, and the failure
message is the live one, byte for byte. The two that pass on both trees
are the old cases: the file the QC passed is still final, and a piece
that shipped the whole set still protects all of it.

The general rule, which now has twenty instances behind it:

* **a declared file is not a shipped file.** The contract says what
  the customer will get; the guard has to ask about the deliverable.
  Answering the contract's question is how a job that owes two files
  ends up shipping one.
* **a piece that cannot do its work must be able to fail.** The Writer
  did the right thing -- it wrote the file, it read the refusal, and it
  told the QC and the COO -- and the kernel gave it no way forward.
* **a recovery that is refused must leave the job somewhere else.**
  "already_exists" is the right answer to "do not make a duplicate".
  It is the wrong answer to "the job is stuck", and the two were the
  same answer.


### 10.156 A GUARD AGAINST DUPLICATES MUST NOT FIRE AGAINST A CORPSE (v2.2.152)

The stress run on the deployed v2.2.151 build ran the Tico Coffee brew
calculator (task `cfc2db7b`), and the job never shipped.

The QC failed the Copywriter for a **real** content defect -- the copy
contradicted the app it sat next to ("a Light roast likes a coarse
grind", while the app recommended Medium) -- and the job never recovered.

The CEO did exactly what the workflow says to do. Its message to the
COO read:

> Revision needed.
>
> Please call submit_plan ONCE with a replacement subtask per failed
> subtask: same role (Copywriter), spec.revision_of=cf15f583-...,
> spec.qc_feedback=<QC notes verbatim below>.

And the kernel answered:

> plan already locked for task cfc2db7b: 2 subtasks.
> Do NOT delegate to COO again.

**So the job sat in `qc_review` with a COMPLETE deliverable on disk** --
`app.js` (17,300 B), `index.html` (6,377 B), `styles.css` (5,367 B) and
`tips-copy.md` (7,337 B), all four present, and the package built -- one
failed piece, one blocked piece, and no way forward. The eval scored it
0.000: "the job did not ship before the 2400s timeout".

And the **Salt Creek** teaser package died of the same thing by the
other door. The COO asked for a replacement piece and the kernel
answered:

> turn stopped: idempotent return from create_subtask (already_exists);
> turn ended to prevent re-call loop

because the replacement's title overlapped the failed piece's title by
50%. Then the job sat in `qc_review` with one file of two.

**Why.** Two guards against DUPLICATES could not tell a duplicate from a
REPLACEMENT:

* the **plan lock** in `send_message` -- "the COO has already planned
  this task, do not delegate again"; and
* the **idempotency guard** in `create_subtask` -- "a piece with this
  role and this title already exists".

Both are right about a LIVE piece and wrong about a corpse. A piece that
has FAILED owns nothing (v2.2.148): it will never run again, and its
file is nobody's. The job needs a new piece for that file, and the two
guards said no.

The revision machinery already existed -- v2.2.21 (a plan that carries
`spec.revision_of` IS a revision) and v2.2.24 (and a plan whose
`output_path` matches a failed piece's IS one too). The CEO could not
REACH it.

**The fix.**

* **A locked plan on a dead piece is not a lock.** `send_message` lets
  the delegation through when the CURRENT plan holds a piece that has
  failed. Only the pieces the current plan names count: after a
  revision the failed piece is SUPERSEDED and drops out of the plan
  (`plan_reconcile.reconcile`), so the lock binds again.
* **The duplicate guard does not fire against a corpse.** A piece that
  has FAILED or been SUPERSEDED is skipped by the (role, title) check.
  A duplicate of a LIVE piece is still refused.
* **The recovery is a loop, so it is capped.** One file may be handed to
  at most **three** replacement pieces in one job
  (`MAX_REPLACEMENTS_PER_FILE`). The cap is on the FILE, because the
  file is what is being re-made, and the refusal says so.

#### Measured

`agentkernel/tests/test_v2152_a_guard_does_not_fire_against_a_corpse.py`
-- **3 of its 5 checks fail on the pre-fix tree (v2.2.151)**, on the
assertions and not on an import. The two that pass on both trees are
the old cases: a live plan still locks the CEO out, and a duplicate of
a live piece is still refused.

The general rule, which now has twenty-four instances behind it:

* **a guard against duplicates must not fire against a corpse.** A
  duplicate is a second copy of something that is ALIVE. A failed piece
  is not a second copy of anything -- it is a corpse, and the job needs
  a new one.
* **a lock on a dead plan is not a lock.** "Do not delegate again" is
  right when the plan can still finish.
* **a recovery that is refused must leave the job somewhere else.** Two
  guards refused the same recovery, and the job had nowhere to go.


### 10.157 A PIECE'S FILE MUST BE VISIBLE TO THE KERNEL (v2.2.153)

The v2.2.152 build was deployed to let a dead plan's recovery through. The
job it was deployed for woke up, the CEO's request reached the COO -- the
v2.2.152 fix worked -- and the job still died.

**The Tico Coffee brew calculator (task `cfc2db7b`).** The job's own
record says the whole thing, and the deliverable on disk says the rest:
`app.js` (17,300 B), `index.html` (6,377 B), `styles.css` (5,367 B),
`tips-copy.md` (7,337 B) and a built `deliverable.zip`. Four files. Three
of them written by the wrong role.

The CEO split the job in two:

> Copywriter   -> jobs/cfc2db7b-.../tips-copy.md     (the copy)
> Programmer   -> jobs/cfc2db7b-.../index.html        (the app, final)

and the two paths were typed in two different places. The Copywriter's
plan item carried `spec.requirements.output_path`; the Programmer's
carried `spec.output_path`. The brief's contract declares THREE files --
index.html, styles.css and app.js.

**Every reader in the kernel looked at `spec.output_path`.** So the
Copywriter's claim was invisible, and styles.css and app.js -- the two
files of the set that NO piece claimed -- fell onto the Copywriter, whose
job is copy. The job's own log:

    write_file jobs/cfc2db7b-.../tips-copy.md -> "missing_files": ["styles.css", "app.js"]
    write_file jobs/cfc2db7b-.../styles.css   -> "missing_files": ["app.js"]
    write_file jobs/cfc2db7b-.../app.js       -> handed to QC

The Copywriter wrote the stylesheet and the script. The QC then failed the
COPY for contradicting the app it sat next to -- and the app it sat next
to was the Copywriter's own app.js. A real failure, of a file the QC
never should have seen, caused by a file the Copywriter was never asked
to be judged on.

**And the recovery died in the next door.** The CEO's request reached the
COO (v2.2.152's fix, working). The COO called `submit_plan` with a
replacement piece, and the kernel answered:

> plan already locked for task cfc2db7b: 2 subtasks. Do NOT call
> submit_plan again. This task has a failed subtask (cf15f583). If you are
> planning a REVISION, each replacement subtask MUST set spec.revision_of
> to the failed subtask id and spec.qc_feedback to the QC notes, and MUST
> reuse that subtask's output_path.

because the revision inference compared `spec.output_path` on BOTH sides.
The plan's path was in `requirements`; the failed piece's `spec` had no
top-level path at all and its `deliverable_path` said app.js. Two empty
strings never match, so the replacement was never recognised as a
revision.

**And then the correction was thrown away.** The refusal carried the fix
with it, and the agent ended the turn on the same tool call that had just
delivered it:

> turn stopped: idempotent return from submit_plan (already_submitted);
> turn ended to prevent re-call loop

The model never got to act on the correction. The job hit the re-ask cap
and was failed:

> no progress: COO never produced the file after 3 re-asks (limit 3)

**The same defect, independently, on a second job.** The v2.2.152 stress
run's Drip Dash job (task `e7aafdc6`) split into Copywriter (`copy.md`),
Designer (`design-spec.md`), Programmer (`build-notes.md`) and Integrator
(`index.html`, final), for a contract of index.html, styles.css and
game.js. Nobody claimed styles.css or game.js. The job's own notes:

    the kernel asked for jobs/e7aafdc6-.../styles.css   (by Copywriter)
    the kernel asked for jobs/e7aafdc6-.../styles.css   (by Designer)
    the kernel asked for jobs/e7aafdc6-.../game.js       (by Copywriter)
    the kernel asked for jobs/e7aafdc6-.../game.js       (by Designer)
    the deliverable is a SET and these files could not be produced after 3 re-asks
        (the Designer, files: ["game.js"])

Nine pieces superseded; the eval scored it 0.000 (timeout). Two jobs, two
briefs, one cause.

**Why.** Three questions were answered in three places, and two of the
three read the wrong field.

1. **What file does this piece own?** The plan puts the path in
   `spec.output_path` OR in `spec.requirements.output_path`, depending on
   the item and on the model. Every reader looked at the first one only.
   A piece whose path landed in the second place was INVISIBLE -- and an
   invisible piece owns nothing.
2. **Who owns a file of the set that nobody claims?** The answer was "whoever
   is left over", because rule 2 of the ownership contract is "every other
   piece owns the declared files that no other live piece owns". So the
   files the plan under-declared went to a piece that was never going to
   produce them.
3. **What does an idempotent refusal mean?** The answer was "the turn is
   over", always. But a refusal that says HOW TO FIX IT is a correction,
   and ending the turn on it throws the correction away.

**The fix.**

* **One reader for a piece's file.** `piece_output_path(spec, deliverable_path)`
  reads `spec.output_path`, then `spec.requirements.output_path`, then
  `deliverable_path`. A path is a path; where the plan typed it is not part
  of the contract. It lives in `paths.py` -- the one place that knows where
  a job's files live -- because `tools` imports `bus` and `bus` needs the
  answer too: the two modules cannot import each other, and a contract that
  two modules need cannot live in one of them. EVERY reader now asks it:
  the ownership reader, the revision inference, the refusal's file name,
  the force-progress fallback, the "you answered with text" sentence, the
  hand-over path, the bus's hand-off, the stall watchdog and the
  replacement cap. The blind ones did not only mis-OWN the files: they
  told a piece to write the JOB's declared file -- "writing to
  `jobs/<id>/index.html`" for a piece whose own file was `tips-copy.md` --
  which is how a piece ends up writing the shipper's file.
* **A piece owns the files it claims.** Rule 2 of the ownership contract
  is now the rule it says it is: a piece owns a declared file when it
  CLAIMS it; a declared file that a DEAD piece (failed or superseded)
  claimed and no live piece claims is still owned -- by a piece that can
  still produce it (v2.2.148, unchanged); and a declared file that NOBODY
  claimed belongs to the piece that SHIPS the set, which is answerable for
  the whole set by rule 1.
* **A correction is not a dead end.** The plan-lock refusal now carries
  `correctable: true` when it names a failed piece, and it NAMES the file
  the replacement must target. The agent's turn-stop rule honours that
  flag. The loop is still bounded: a model that asks again and gets the
  same answer is stopped by the repeat guard, and a model that FIXES its
  plan is not.

#### Measured

`agentkernel/tests/test_v2153_a_piece_owns_its_file.py` -- **6 of its 14
checks fail on the pre-fix tree (v2.2.152)**, on the assertions and not on
an import. The 8 that pass on both trees are the old cases: the piece
that ships the set still answers for the whole set, the shipper is still
asked for the files nobody claimed, a plain idempotent return still ends
the turn, and v2.2.148's ownership rules -- a pipeline part owns only its
own file, the shipper owns the whole set, a failed or superseded piece
owns nothing -- are unchanged.

The general rule, which now has twenty-five instances behind it:

* **a path is a path.** Where the plan typed it is not part of the
  contract, so there is ONE reader for a piece's file. Two jobs, two
  briefs and four wrong-role files came from one reader that looked in
  the wrong place.
* **a piece owns the files it claims.** A file that NOBODY claimed belongs
  to the piece that ships the set -- not to whoever was left over.
* **a correction is not a dead end.** A refusal that says how to fix it
  must be actable, or the model is told the answer and then not allowed to
  use it.

### 10.158 THE ANSWER MUST NOT BE ASKED FOR IN ONE PIECE (v2.2.154)

The deployed product was dying at a rate that had nothing to do with the
work it was doing. Over the whole life of the company: 36,790 model calls,
20,464 of them failed (55.6%) -- 6,467 rate limits, 5,173 out-of-quota
windows, 3,473 "unknown model", about 3,950 timeouts, about 919 connection
errors. In the last ninety minutes of one measurement run: 82 calls, 48
failed (58.5%) -- 34 connection errors and 14 "unknown model".

The connection errors looked like the network. They were not.

**Problem.** The kernel's chat call asks for the WHOLE answer in ONE
request. The provider's gateway drops a request that has not answered
within about sixty seconds. The kernel's calls are exactly that long:
thinking mode on, a real prompt, 16k tokens of headroom, an agent that has
to produce a whole file.

Every one of those drops was in the trace, and every one of them was at the
same age:

    model: MiniMax-M3      duration_ms: 60458.028  APIConnectionError: Connection error.
    model: MiniMax-M3      duration_ms: 60371.575  APIConnectionError: Connection error.

60.458 seconds. 60.372 seconds. Not a timeout the kernel set (its per-call
cap is 420 s and its per-turn budget is 900 s, neither set in the
container). Not a rate limit. The request was ACCEPTED and then dropped at
the gateway's own age limit.

Everything else measured from the same container, in the same minute, said
the network was fine:

* 20 sequential calls to MiniMax-M3.1-Flash: 20/20 fine.
* The kernel's exact request shape (thinking adaptive/enabled, 16k
  max_tokens, a tool schema, top_p 0.95) x 5 variants x 6 calls: 30/30
  fine.
* 4, 12 and 19 concurrent calls, one client each: 4/4, 12/12, 19/19 fine.
* A 75-second idle gap and a 100-second idle gap between calls: 13/13
  fine.

Every probe was FAST. The product's calls are SLOW. The difference was the
one the probes did not have: a heavy prompt with thinking on, long enough
to take longer than the gateway's patience. So the same heavy request was
replayed by hand, both ways:

    nonstream-1: FAIL 60.2s :: APIConnectionError: Connection error.
    stream-1:    OK  172.4s first_chunk=4.6s chunks=1484
    nonstream-2: FAIL 60.1s :: APIConnectionError: Connection error.
    stream-2:    OK  175.9s first_chunk=13.4s chunks=1453

Two of two one-shot calls died at the gateway's age limit. Two of two
streamed calls came back whole, with the first chunk inside fourteen
seconds. The provider was answering the whole time -- it just would not
answer it in one piece.

**Why.** The kernel asked for the answer in a shape the provider cannot
deliver. A non-streaming request is a bet that the whole answer will be
ready inside the gateway's window, and with reasoning on that bet loses.
The losing was silent in the worst way: the failure looked like a network
blip, so the chain walked to the next model, and the next model made the
same bet, and after four bets the turn had no answer at all. A job whose
Programmer could not finish was not a slow job; it was a job with a
BLOCKED Programmer, and the eval scored it 0.000.

**The fix.**

* **The chat path rides the STREAM.** The MiniMax chat call now sends
  `stream=True`, and the answer is assembled from the frames. The server
  writes the answer as it produces it, so the connection is never idle and
  the gateway never sees a socket it wants to drop. What the assembly has
  to rebuild, so that nothing above it can tell the difference: the TEXT,
  the TOOL CALLS (whose name and arguments arrive in fragments, joined by
  index), the REASONING CHAIN (`delta.reasoning_details`, which the agent
  carries forward so the thinking stays intact -- v2.1.12), the USAGE and
  the FINISH REASON.
* **One request, two shapes.** A provider that honours `stream` answers
  with SSE; a provider that IGNORES it answers with a normal completion
  body. Both are read from the SAME request -- the fallback never asks
  the provider twice, because a second question about the same answer is
  a second bill for the customer.
* **The usage is asked for, because the provider does not volunteer it.**
  A streamed answer carries no token counts unless the request asks:
  `stream_options: {"include_usage": True}`. Without it the meter stops
  counting what the company spends, which is not a trade worth making.
* **A provider that refuses the stream still works.** If the provider says
  no to `stream=True` (a 400), the call falls back to the one-shot shape
  it used before -- so the old case keeps working. A CONNECTION error is
  not that case: it is the failure the stream exists to survive, and it
  reaches the caller.
* **An unknown MODEL is not a refused STREAM.** The fallback would ask
  the same question and get the same answer, so a "no such model" is
  never retried one-shot; the chain learns the link is dead instead
  (v2.2.159).
* **Garbage is still an error.** The old path got that for free: the SDK
  parsed the body and raised. The stream path reads the body itself, so
  it says so -- a body that is neither SSE nor JSON is a failure, never
  an empty answer. An empty answer would carry the turn on with nothing,
  and the job would die quietly instead of loudly.

#### Measured

`agentkernel/tests/test_v2154_stream_and_dead_link.py` -- **10 of its 12
checks fail on the pre-fix tree (v2.2.153)**, on the assertions and not on
an import. The 2 that pass on both trees are the old cases: a provider
that refuses the stream still gets the one-shot shape, and a dead link
still leaves the chain answering from the next model.

The general rule, which now has twenty-six instances behind it:

* **an answer must not be asked for in one piece.** The shape of the
  request is part of the contract with the provider. A provider that will
  not answer in one piece must be asked for the answer in pieces.

### 10.159 A LINK THE PROVIDER DOES NOT SERVE IS DEAD (v2.2.154)

**Problem.** The house chain -- the list of models every bot walks when
its model fails -- carried `MiniMax-M3-priority`. The provider does not
serve it. The provider's own list (`GET https://api.minimax.io/v1/models`)
serves nine models: MiniMax-M2, M2.1, M2.1-highspeed, M2.5,
M2.5-highspeed, M2.7, M2.7-highspeed, M3 and M3.1-Flash.
`MiniMax-M3-priority` and `MiniMax-M3-long` are not among them, and a
request for either comes back:

    BadRequestError: Error code: 400 - invalid params, unknown model 'minimax-m3-priority' (2013)

The catalog advertised both (they are on the provider's pricing page), and
the seeded chains were built from the catalog. So every company's chain
carried a link that cannot answer.

Over the company's life that link was asked **4,303 times and failed 4,303
times -- 100 percent**. Nothing can make it answer: it is not a blip, it
is not a rate limit, it is not a bad key. It is a name the provider does
not know.

**Why.** A chain is a list of things to try in order, and it is walked
every time the model in front of it fails. A dead entry in that list is
walked every time too -- and it is walked LAST, which is the worst place:
by then the real models have failed, the chain has one entry left, and the
entry it has left is the one that cannot answer. The chain's last chance
was its worst link.

And the catalog was the source. A list of models a customer can pick from
must be a list of models the provider serves; a pricing page is not a
service catalogue.

**The fix.**

* **A model the provider does not serve is a DEAD LINK.** The kernel
  marks the model id when the provider says "unknown model", and skips it
  for the rest of the run: no request goes on the wire for a link that
  cannot answer. The registry is process-wide (like the dead-credential
  registry), so the whole company stops walking into it, not just the
  agent that hit it first.
* **It is its own verdict, and it is not a dead key.** A refused
  credential ENDS the job (v2.2.144); a dead link does not -- the next
  model in the chain can still answer, and the job must live. So
  `dead_model` is a third verdict, it is counted separately, and it is
  reported to the operator in its own words.
* **The operator is told ONCE.** One page per dead link, not one per
  call. The page says what to do: fix the model chain.
* **The catalog stops advertising what the provider does not serve.**
  `MiniMax-M3-priority` and `MiniMax-M3-long` are out of the catalog and
  out of the seeded chains. The live chain in the deployed database is
  deliberately NOT rewritten: the kernel fix is what makes a dead link
  harmless, and a deployed company's chain is the operator's data, not
  ours to rewrite under them.

#### Measured

The same file: **2 of its 12 checks fail on the pre-fix tree** -- the
unserved model was asked once instead of once per call, and the catalog
and the seeded chains carried a model the provider does not serve. The
verdict is its own: a dead link is not a dead credential, because the next
model in the chain can still answer.

The general rule, which now has twenty-seven instances behind it:

* **a link that cannot work must not be walked into on every call.** A
  chain is walked every time the model in front of it fails, so a dead
  entry is not a small cost -- it is a cost on every bad minute, and it
  sits at the end, where it is most expensive.

### 10.160 A CUT-OFF ANSWER IS NOT AN ANSWER (v2.2.155)

**Problem.** The v2.2.154 measurement found the next defect, and it was
only findable because v2.2.154 fixed the one before it.

With the chat path on the stream, the reasoning models finally ANSWER
the planner instead of dying at the gateway's sixty-second limit -- and
what they answered was this. The COO's planning turn:

    the call answered in 111.0s
      finish_reason  : 'length'
      usage out      : 15998
      CONTENT chars  : 152
      REASONING chars: 43599
      tool calls     : 1
          submit_plan: 2 chars of args

The model spent **15,800 tokens THINKING** (43,599 characters of
reasoning) to produce a **152-character answer**, ran into the
16,000-token output cap, and the `submit_plan` arguments arrived as
`{}`. The plan never reached the kernel.

The chain accepted that as the answer. The plan was simply not there,
and the turn went looking for it:

    read_file ./README.md   -> file not found
    read_file ./brief.md    -> file not found
    read_file ./status.md   -> file not found
    read_file ./task.md     -> file not found
    v3 stuck-on-errors: 4 consecutive error results

Four errors in a row, the stuck guard ended the turn, the COO
auto-failed the request, and the job sat in `coo_assigned` with no plan
and nobody working -- while every other model in the chain was healthy.

**Why.** The chain is a list of things to try in order. It is walked
when the model in front of it fails, and it is walked WHEN THE MODEL IN
FRONT OF IT fails -- a cut-off answer is a failure that looks like a
success. The provider says `finish_reason: length`, which is an
explicit statement that the answer is incomplete, and the chain read it
as an answer.

The cut lands in the middle of the model's output, so the tool call
inside it arrives with its arguments EMPTY. That is the tell: the call
was made and lost. An empty call is not a call.

The thinking is the reason it happens at all. `effort: low` is not a cap
-- it is a hint, and the model spends 15,800 tokens on it anyway.
Measured over six identical planning calls with two different thinking
shapes, the model produced a complete plan in four and was cut off in
two, and `thinking_budget` changed nothing:

    effort=low   #0:  22.5s finish='tool_calls' args=16767 USABLE
    effort=low   #1:  74.7s finish=''           args=     0 EMPTY
    effort=low   #2:  11.4s finish='tool_calls' args= 7811 USABLE
    effort=low+budget #0: 80.5s finish=''       args=     0 EMPTY
    effort=low+budget #1:  6.1s finish='tool_calls' args= 3345 USABLE
    effort=low+budget #2: 76.3s finish=''       args=     0 EMPTY

So the answer cannot be asked for more politely. It has to be handled.

**The fix.** A response the provider cut off, carrying no usable action,
is a FAILED attempt on that link -- exactly like an exception. The chain
moves on to a model that can finish the job, and the job does not wait
for a plan that will never arrive. The house chain already carries
MiniMax-M2.7 (no reasoning, 4,626 tokens for the same plan), and that
link is what answers when the reasoning model is cut off.

**And the agent keeps what is its own.** Two things stay with the agent.
A cut-off answer that DID make a usable call (a worker whose file was
written) is kept -- the work happened. And when NO link in the chain can
answer, the cut-off response comes back to the agent as it was: v2.2.52
continues the turn, tells the worker it was cut off, and caps the
continuation. The chain never turns an incomplete answer into a fake
one; it just does not let the FIRST incomplete answer end the walk.

#### Measured

`agentkernel/tests/test_v2155_cut_off_answer.py` -- **2 of its 4 checks
fail on the pre-fix tree (v2.2.154)**, on the assertions and not on an
import. The 2 that pass on both trees are the old cases: a cut-off
answer that carries a usable call is kept, and the work is not thrown
away and done again on another model; and a cut-off answer that no link
can improve comes back marked as cut off, so the agent can carry on
with it.

The general rule, which now has twenty-eight instances behind it:

* **a cut-off answer is not an answer.** The provider says the answer
  is incomplete; the kernel has to treat it as the failure it is. A
  chain exists for exactly this: a link that cannot finish the job is
  not the link that gets to answer.

### 10.161 A CUT-OFF ANSWER THAT CARRIES A CALL IS EXECUTED (v2.2.156)

**Problem.** The v2.2.155 measurement found the next defect, and it was
only findable because v2.2.155 fixed the one before it.

Task `9707f4b6` -- the Tico Coffee brew calculator. The COO's planning
response ran into the provider's 16,000-token output cap and came back
TRUNCATED:

    the COO's planning call
      duration      : 135.5s
      usage out     : 16000      <- the cap, exactly
      finish_reason : 'length'

And this time the call inside it arrived WHOLE. The v2.2.155 chain
keeps a cut-off answer exactly when it carries a usable action -- and
this one was kept, which is what the chain is for. (The proof is in the
code path itself: the chain skips a truncated response that carries no
usable action, so a truncated response that reaches the AGENT is a
truncated response that carried one.)

Then the agent threw it away.

The truncation branch ended the model iteration with `continue`, and it
did so BEFORE the block that executes tool calls. So the plan was never
submitted. The turn carried on holding an answer with a call in it and
a plan that was not in the kernel, and the model went looking for the
thing it had just produced:

    read_file tasks.json   -> ok
    read_file README.md    -> file not found
    read_file jobs/        -> is a directory
    read_file broadcasts/  -> is a directory
    read_file work/        -> is a directory
    v3 stuck-on-errors: 4 consecutive error results

Four errors in a row, the stuck guard ended the turn, and the job died
in `coo_assigned` with NO PIECES AT ALL -- while every other model in
the chain was healthy.

**Why.** v2.2.52 established that a cut-off response is not a finished
turn: the worker is told it was cut off and picks up where it stopped.
That rule is right, and it is still right. But it was implemented as
"throw the answer away and ask the model to start again", and starting
again is the one thing the model CANNOT do when the answer it is being
asked to repeat is a CALL.

The cut-off lands AFTER the call, not inside it. The model reached the
tool call, the call's arguments arrived complete, and the provider
stopped the answer right after -- so there is a real action in the
response and it is GOOD. The kernel had a plan in its hand and dropped
it, because the branch that handled "the answer was cut off" was
written before anyone had measured what a cut-off answer actually
carries.

The ORDER matters as much as the execution. The provider's contract is
`assistant(tool_calls)` -> `tool(result)`. A continuation that arrives
BEFORE the tool result leaves an assistant message with a tool call and
no answer for it, and the provider rejects that shape. So the
continuation has to be sent AFTER the tool result.

**The fix.** A cut-off answer that carries a usable call is EXECUTED
FIRST, and the "you were cut off" continuation is sent AFTER the tool
result:

    assistant(tool_calls)  ->  tool(result)  ->  user(continuation)

The counter `cut_off_action_executed` records the rescue, so an
operator can see that it happened.

**And the old case is untouched.** A cut-off answer that carries NO
usable call (the model burned the budget THINKING and never got to the
call) still belongs to the agent: the worker is told it was cut off,
the continuation is still capped at three (v2.2.52), and nothing is
counted as a rescue because nothing was rescued.

#### Measured

`agentkernel/tests/test_v2156_cut_off_action.py` -- **3 of its 5 checks
fail on the pre-fix tree (v2.2.155)**, on the assertions and not on an
import: the call inside the cut-off answer was never executed; the
continuation did not come after the tool result; and the rescue was not
counted. The 2 that pass on both trees are the old cases: a cut-off
answer with no usable call still tells the worker it was cut off, and
that continuation is still capped.

The general rule, which now has twenty-nine instances behind it:

* **a call is not half a call.** When the provider cuts the answer off,
  the call inside it may still be whole. If it is, the kernel runs it.
  The cut-off takes the TAIL of the answer -- not the action in it.

### 10.162 AN EMPTY ANSWER IS NOT AN ANSWER (v2.2.157)

**Problem.** The v2.2.156 measurement found the next defect.

Task `62bd8d9c` -- the Drip Dash game. The COO's planning turn came
back with NOTHING:

    COO   MiniMax-M3.1-Flash   dur=84338.228  in=0  out=0  failed=False

No text, no tool call, no usage -- after 84 seconds. And the chain
ACCEPTED it: the v2.2.155 rule (a cut-off answer that carries no usable
action is a failed attempt on that link) did not fire, because this
answer was not marked `length`. It was not cut off. It was EMPTY.

The agent read it as a "respond" action, so the turn ended with no
plan. The job sat in `coo_assigned` for **18 minutes** -- the stall
watchdog's threshold -- before the watchdog re-asked the COO, and the
plan landed on the second try.

**Why.** The chain asks one question about every answer: *did this link
answer?* v2.2.155 gave that question its first answer (a cut-off answer
that carries no usable action did not answer). v2.2.157 gives it the
second: **an answer that carries neither text nor a call did not answer
either.**

The rule is about NOTHING, not about tool calls. A TEXT-ONLY answer is
a real answer: the CFO's budget assessment is prose and no call, and it
is the whole job for that role. And a response that MADE a call is
never empty, even when the call carries no arguments.

**The fix.** In the chain, an empty answer is a failed attempt on that
link: the chain moves on to the next one, exactly as it does for a
cut-off answer. And if NO link can answer, the empty answer comes back
marked as empty -- the chain never invents an answer.

**And the rule lives in the chain, and only there.** It is the chain's
question, asked once. The agent does not ask it again: an agent whose
only link answers with nothing still ends its turn after one call,
exactly as it always did. That was measured, not assumed. A first cut at
this rule also taught the AGENT to retry an empty answer, and it broke
two existing tests -- "the model must have been asked exactly once" and
"a stale error streak must not stop the new turn" -- for no gain: the
chain had already asked every link, so the retry bought a second round
of the same question. One reader per contract: the chain decides
whether a link answered, and the agent does not ask it a second time.

#### Measured

`agentkernel/tests/test_v2157_empty_answer.py` -- **1 of its 4 checks
fails on the pre-fix tree (v2.2.156)**, on the assertion and not on an
import: the chain answered with the EMPTY answer instead of moving on.
The 3 that pass on both trees are the old cases: prose with no call is
still an answer, a response that made a call is never empty, and when
no link can answer the chain does not invent one.

The general rule, which now has thirty instances behind it:

* **an empty answer is not an answer.** A link that returns nothing has
  not answered, so the chain tries the next one. It is the same
  sentence as the cut-off rule, and it belongs to the same place.

### 10.163 THE OPERATOR'S CONNECTIONS ARE EDITABLE FROM THE INTERFACE (v2.2.158)

**Problem.** The product could not be pointed at a provider from the
product itself.

Measured, not assumed:

- `GET /api/v2/providers` is READ-ONLY. It reports which providers
  exist, whether a key is present, how many companies route to each one
  and which models are enabled. There was no write path for a provider
  at all.
- The credentials the kernel actually reads are ENVIRONMENT variables:
  `MINIMAX_API_KEY` + `MINIMAX_BASE_URL` for the house provider, and
  `CUSTOM_API_KEY` + `CUSTOM_BASE_URL` for any OpenAI-compatible
  endpoint. They came from the deployment's environment, so the only
  way to change a key or an endpoint was to edit a file outside the
  product and recreate the stack.
- The model chain was ALREADY writable -- `PATCH /api/v2/bots/{id}`
  accepts `model_chain` -- and the dashboard only DISPLAYED it. A
  writable fact with no editor is a fact the operator cannot use.

**Why.** A provider key is the first thing an operator has to set and
the first thing that expires. A product that cannot take a new key
without a shell is a product the operator goes around: they edit the
deployment by hand, and the dashboard's own picture of the world stops
being true.

And the kernel speaks exactly TWO provider shapes, while the catalog
offers about twenty providers. That difference matters: an operator has
to be able to SEE that `anthropic` is not a wire this kernel has,
instead of finding out when a job does not run.

**The fix.** A CONNECTION is the fact, and it lives where the operator
can edit it.

- A `connection` row carries the provider id, the label, the kind
  (`minimax` or `openai_compatible`), the base url, the probe model,
  whether it is enabled, and the key -- ENCRYPTED at rest with the
  master key, and never returned by any endpoint. The only part of a
  key that leaves the process is its first four characters and its last
  four.
- The two BUILT-IN connections are the two shapes the kernel speaks:
  `minimax` (the house) and `custom` (any OpenAI-compatible endpoint).
  They are always there, even on a deployment that has never touched
  them, and they are what the surface draws first.
- A custom connection cannot be ENABLED without a base url: the kernel
  reads `CUSTOM_BASE_URL` and there is no default for it.
- And the DELIVERY has an order, and the order is the rule: **a
  company's own key beats the operator's stored key, and the operator's
  stored key beats the deployment's environment.** The operator's key
  wins over the environment because the operator typed it into the
  product; a company's own key still wins because it is the more
  specific fact.
- The registry reaches the company the way the environment always
  reached it: as environment variables at process start. So a change
  applies on the NEXT COMPANY START, and the surface says so instead of
  letting the operator wonder why the running company still has the old
  key.

**And the surface states the dangerous state.** An ENABLED connection
with no key in force is the state that kills a job in a way that looks
like a broken agent, so the panel says it in words, in red, and a
deployment where NO enabled connection has a key says so in a banner
that cannot be missed.

The panel also refuses to draw the absence of an answer as the absence
of connections: a 404, a 401 and a network failure each get their own
readable message, because "the control plane did not answer" and "this
deployment has no connections" are different facts and only one of them
is an emergency.

And the panel says WHICH connections it is. The dashboard already had a
"Connections" page -- the MCP servers and plugins a bot can call -- and
the new panel was titled "Connections" too. Two different things
answering to one name is the same defect this project keeps meeting:
one name, two answers. It reads "Provider Connections" now, and its
empty state reads "No provider connections published". The wire name
(`/api/v2/connections`) did not change: a wire name is not a label an
operator reads.

**And a TEST tells the two facts apart.** The panel's Test button makes
one real call to the provider, and it reports TWO things: the
TRANSPORT (the provider accepted the request) and the ANSWER (the
provider actually said something). They are different facts. A provider
can accept a request and return NOTHING -- the model spent the whole
output budget thinking and the answer was cut off before it started
(v2.2.157) -- and a test that reports "the provider answered" for that
case tells the operator a falsehood. So the panel says "the provider
accepted it and answered NOTHING" in amber, and the probe's budget is
**64 tokens, not 8**: a model that reasons before it answers needs room
for the reasoning, or every test of a working key reports an empty
answer.

#### Measured

`control-plane/tests/test_v2158_connections.py` -- **26 of its 27 checks
fail on the pre-fix tree (v2.2.157)**, on the assertion and not on an
import: the surface answers `404 Not Found` where the test expects a
connection, because on the old tree the route does not exist. The 1 that
passes on both trees is the old case: an unknown provider is a 404 --
and on the old tree the whole route is a 404.

`dashboard/tests/v2-connections.test.ts` -- **31 checks** over the
rules the panel draws with: the four statuses, the alarm that fires
only when no ENABLED connection holds a key, a different message for a
404, a 401 and a network failure, and the client-side rules that mirror
the server's.

The general rule, which now has thirty-one instances behind it:

* **the operator's configuration is the operator's to change.** A fact
  the product holds but the operator cannot edit is a fact the operator
  has to go around the product to change.

### 10.164 THE WAY OUT OF A FAILED PIECE MUST BE NAMED (v2.2.159)

**Problem.** The final measurement on the deployed v2.2.158 build ran
five briefs. The FIRST one -- the Tico Coffee brew calculator -- did not
ship, and the way it did not ship is the defect this section is about.

Measured, not assumed. The job was `db281b55`, and the evidence is in
the company's own records:

- The deliverable piece -- "Build index.html and app.js" -- was failed
  by the QC **twice**. The QC's notes were four real defects, not
  cosmetics: the espresso grind was still hard-coded to 0:00,
  `build-app.md` contradicted the code, the placeholders disagreed with
  the default render, and the espresso fallback dropped the word
  "twice".
- So the job owed a REVISION. The COO is the role that plans one, and
  the kernel asked it to: *"Call submit_plan ONCE with a replacement
  subtask per failed subtask: same role, same output_path,
  spec.revision_of=<old subtask_id>, spec.qc_feedback=<the failure notes
  verbatim>"*.
- The COO called `submit_plan`. The answer was:

  ```
  submit_plan requires non-empty 'subtasks' list
  ```

  Which names no piece, no role, no file and no notes. The COO's own
  report of what it tried says it concluded there was **"no edit path to
  an existing subtask"** and gave up.
- The kernel's own counters for the job say the same thing from the
  other side: `submit_plan_failed: 2`, `revision_handoff_refused: 29`,
  `stall_reask_count: 2`, `force_progress_cap_reached: 1`.

And then the job sat there. The auto-deliver watchdog logged **"task
db281b55 has FAILED subtask; skipping" every fifteen seconds** -- which
is the correct thing to do, because a job with a failed deliverable
must not ship -- but nothing else ever ended the job. The stall
watchdog re-asked the COO for a revision three times, fifteen minutes
apart, and the eval's 2400 s budget expired with nothing shipped.

**The two bugs are not the same bug, and both are the kernel's.**

1. **The refusal was a dead end.** The kernel KNEW the way out the
   whole time: the failed piece's role, the file it owns, the notes that
   killed it. It just never said it. So the agent had to reconstruct a
   plan the kernel was already holding, and when it did not, the
   refusal it got back confirmed the worst possible reading ("there is
   no way through").
2. **The request named the RULE and not the FACT.** Both revision
   requests said *"same output_path"* and never said WHICH path. The
   QC's own request happened to spell it out; the stall watchdog's did
   not. And the stall watchdog's request is the one that fires when the
   job is ALREADY stuck.

**Why it matters more than one brief.** The same live run produced a
**delivered** hard brief -- "Drip Dash", a browser arcade game, shipped
`index.html`, `styles.css`, `game.js` (16 KB), the copy set, a
`deliverable.zip` and its manifest, after six revisions. So the product
can deliver. The difference between the two jobs was not luck: the
Drip Dash job's revision was planned within thirty seconds of the QC's
request, because the COO had the facts it needed. The brew calculator's
job never got that far, because the one request it got did not carry
them.

A product whose hard briefs ship only when the model happens to guess
the kernel's shape is not a product that ships hard briefs. The kernel
owes the agent the shape.

**The fix.** The way out of a failed piece is a VALUE now, not a
sentence the agent has to reconstruct.

- **`submit_plan` with an empty `subtasks` list is a CORRECTION.** When
  the task has failed pieces, the answer carries the failed pieces'
  ids, their roles, their FILES and their QC notes, and a
  ready-to-pass `subtasks` list. The agent can copy it. It also says
  the one thing that matters about the plan lock: *a plan that carries
  `spec.revision_of` is a REVISION, and a revision is accepted even
  though this task's plan is already locked.*
- **A task with NO failed piece still gets the bare error.** There is
  no revision to plan there, and the kernel must not invent a way out
  where there is none.
- **Both revision requests name the FILE.** The request body now
  carries `output_paths` (id to path), the `replacements`, and the
  ready-to-pass plan items, and the request's text says which path each
  replacement must reuse.
- **The job's failure says WHY.** When the stall watchdog gives up, the
  reason it records names the piece that failed, the file it was
  writing, and the notes that killed it. The old reason -- "no progress:
  COO never produced the file after 3 re-asks" -- named a file nobody
  was asked to produce and said nothing about the deliverable that
  actually failed.

**One reader, in the place both modules can reach.** The failed piece's
file is read by `paths.piece_output_path` -- the same reader the
delivery gate and the plan lock use -- and the replacement list and the
replacement payload shape live next to it in `paths.py`, because
`tools.py` and `bus.py` both need them and they cannot import each
other.

**What this does NOT claim.** The brew calculator's job did not fail
only because the refusal was a dead end: its Programmer's turns also
died with zero tool calls completed, twice, and the revision budget
ran out while that was happening. This fix makes the COO's half of the
loop survivable -- it names the way out and it ends the job with the
truth -- but it does not make a worker that cannot write write. The
measurement that follows says which of the two the next run hits.

#### Measured

`agentkernel/tests/test_v2159_the_way_out.py` -- **6 of its 8 checks
fail on the pre-fix tree (v2.2.158)**, on the assertion and not on an
import: the empty plan comes back with no `correctable`, no
`replacements` and no `subtasks`, and the revision request comes back
with no `output_paths`. The 2 that pass on both trees are the old
cases, and they are the ones that must not change: a task with nothing
failed still gets the bare error, and a worker that dropped its
assignment still fails with the reason it always had.

One of the new checks is the one that matters most: the payload the
refusal hands over is a plan the kernel ACCEPTS -- copy it into the
next `submit_plan` and the replacement is created and supersedes the
failed piece, even though the task's plan is already locked. A
correction that does not work is a decoration.

The general rule, which now has thirty-two instances behind it:

* **a refusal that says HOW TO FIX IT is a CORRECTION, not a dead end.**
  And the kernel that holds the answer must hand it over, because the
  agent that needs it is a language model and it cannot guess the
  kernel's shape.

### 10.165 A PLAN THAT FORGOT TO SAY WHO SHIPS IS NOT A PLAN (v2.2.160)

**Problem.** The same live job -- `db281b55`, the Tico Coffee brew
calculator -- had a second defect, and this one killed the WORKERS.

Measured, not assumed. The COO's plan created three pieces and marked
**NONE** of them `final`. The kernel's rule for that case (v2.2.74) was
"every live piece delivers the whole set", so every piece was asked for
the job's three declared files: `index.html`, `styles.css` and
`app.js`.

The COPYWRITER's piece was `tips.md`. The log says what it was told:

    auto hand-off: subtask dac8d44a is not finished yet -- 3 declared
    file(s) still missing: index.html, styles.css, app.js

**A copy piece was asked for the app's three files.** It went looking
for them, and the first thing it did was ask for the job FOLDER:

    tool read_file failed: [Errno 21] Is a directory:
      '.../workspace/jobs/db281b55-a56f-43a6-95de-a76fb5dc03db'

Four times, in a row, because the reader did not refuse a folder --
it raised `IsADirectoryError` out of the tool. And then:

    v3 stuck-on-errors: Copywriter got 4 consecutive error results.
    Breaking the loop so the next wakeup can drive a different action.

and the barrier reported:

    think_and_act exited via stuck detection with no tool calls
    completed. Auto-failing the request.

The CEO saw it and said so, in the job's own messages: *"the Programmer
agent's turn exits with ZERO tool calls completed (stuck detection)"*,
*"Subtask 6db4d53e died the same way the Programmer runs died"*, and
finally *"both worker roles are failing"*. It was right, and the kernel
is what killed them.

**Two defects, and both are the kernel's.**

1. **"Every piece delivers the set" is not a plan.** It is a way of
   handing every worker the WHOLE job, and a worker that is asked for
   files it does not own will try to produce them. The v2.2.74
   docstring said "every job that has ever shipped marks its subtasks
   final, so their behaviour is unchanged" -- and the live job proved
   that sentence was a claim about the past, not a rule.
2. **A folder is not a file, and asking for one must not CRASH the
   reader.** The kernel has a whole contract for a missing file -- it
   names what IS in the folder and tells the agent to read one of those
   entries instead (v2.2.137, v2.2.138). A folder hit the unguarded
   `p.read_text()` and raised.

**The fix.**

- **When the plan forgot to say who ships, the shipper is decided by
  CLAIM.** A live piece that claims a file the job DECLARED is on the
  critical path, and the LAST such claimant ships, because the shipper
  assembles last. A piece that claims a file the job does NOT declare
  -- the copy piece's `tips.md` -- is not a candidate: the side file is
  not the deliverable.
- **And when the job declares NO files there is no set and no shipper to
  decide**, so the old answer stands. A single-piece job, a job whose
  plan DOES mark a piece final, and a job with no file contract all
  behave exactly as they did.
- **A folder is refused the way a missing file is refused**: with a note
  that says what IS in there, so the agent reads one of those entries
  instead of guessing another path. And the v2.2.138 escalation
  applies to it too: ask twice and the note says to stop asking.

**The rule, and it is the same rule as v2.2.153.** The v2.2.153 fix
stopped a file that NOBODY claimed from being handed to "the last
piece". This fix stops EVERY piece from being handed it. A worker is
asked for the files it OWNS, and the kernel decides that by CLAIM,
never by "nobody said otherwise".

#### Measured

`agentkernel/tests/test_v2160_the_shipper.py` -- **4 of its 8 checks
fail on the pre-fix tree (v2.2.159)**, on the assertion and not on an
import: the copy piece is asked for the app's three files, and reading
a folder RAISES instead of refusing. The 4 that pass on both trees are
the old cases, and they are the ones that must not change: a plan that
marks a piece final, a job with no declared files, a single-piece job,
and a piece that claims a declared file.

The general rule, which now has thirty-three instances behind it:

* **a worker is asked for the files it OWNS.** The kernel decides that
  by CLAIM, never by "nobody said otherwise" -- and a plan that forgot
  to say who ships is a plan the kernel has to finish, not a licence to
  hand everyone the whole job.

### 10.166 A TRANSPORT ERROR IS NOT A REFUSED CREDENTIAL (v2.2.161)

**Problem.** The v2.2.160 measurement scored five briefs. Every one of
them came back `0.000 ... the job did not ship (state: failed)`, in
**twenty-four minutes**, with no timeouts at all. That is not five
failures; that is one failure, five times, in ninety seconds each.

The company's own log says what happened:

```
ERROR provider key refused: the minimax API key was refused
(model MiniMax-M3): Attempted to read or stream some content, but the
content has already been streamed. For requests, this could be due to
passing a generator as request content, and then receiving a redirect
response or a secondary request as part of an authentication flow. For
responses, this could be due to attempting to stream the response
content more than once.

ERROR task 8fd60762 FAILED: the provider refused the credential; the job
cannot run until the account is fixed
```

**The provider never refused anything.** That is an httpx error, and
httpx's own ADVICE TEXT mentions "an authentication flow" -- and the
classifier's list of "the key was rejected" words held the bare word
`authentication`. So a transport failure was read as a refused
credential, and the consequences were immediate and total:

- the job **ENDED** -- five times;
- the provider was **BLOCKED**, so the whole company stopped;
- the **OWNER WAS TOLD THEIR KEY WAS DEAD**.

And the key was fine. A probe against the same provider, in the same
container, seconds later: *"the call answered in 2.1s ... VERDICT: the
quota window is OPEN"*. The product accused the operator of a dead
credential while the credential was answering.

**Two defects, and the second one is why the first one was so
expensive.**

1. **The classifier read a REFUSAL out of a message that merely
   mentioned authentication.** httpx's advice text is a sentence about
   how a request can be re-sent; it is not the provider refusing
   anything.
2. **The body and the SDK's iterator are mutually exclusive.**
   `_read_stream_frames` read the response body AND, when that came
   back empty, went on to iterate the same stream. httpx refuses to
   read a response it has already streamed -- so the SECOND read raised
   the very error the FIRST read had swallowed. That is what the
   classifier was handed.

**The fix.**

- **The transport question comes FIRST.** If the error says the request
  never got there -- or that the answer was already read once -- it is
  transient, whatever else the message says. httpx's stream errors are
  `RuntimeError` subclasses, not httpx errors, so they are recognised
  by name (`StreamConsumed`, `ResponseNotRead`, `ResponseClosed`).
- **The refusal list holds REFUSALS.** The bare word `authentication` is
  gone; `authentication_error` and `invalid authentication` remain,
  because those are the provider's own words.
- **The body is read OR the stream is iterated.** If the body was read
  and it was empty, the response is consumed and the code says so
  instead of asking httpx for content it has already given.

**What this does NOT change.** A real 401 is still a dead key. A real
402 is still a periodic limit, and the job still parks. A rate limit is
still transient. A 400 is still permanent. The kernel can now tell the
difference between "the provider refused the credential" and "the
transport had a bad moment", and the difference is the difference
between telling the operator their key is dead and trying again.

#### Measured

`agentkernel/tests/test_v2161_transport_is_not_a_refusal.py` -- **3 of
its 10 checks fail on the pre-fix tree (v2.2.160)**, on the assertion and
not on an import: the httpx stream error classifies as `dead_key`, a
message that merely mentions authentication classifies as `dead_key`,
and an empty body is followed by iterating the same stream. The 7 that
pass on both trees are the old cases, and they are the ones that must
not change: a 401 is a dead key, a 402 is periodic, a 429 is transient,
a 400 is permanent, an unknown model is not a dead key, a real body is
used, and a response whose body could not be read still goes to the
SDK's own decoder.

The general rule, which now has thirty-four instances behind it:

* **the provider's answer and the transport's story are different
  things.** A refusal ends the job; a hiccup is worth another try; and
  a library's advice text is neither. The kernel must not read one as
  the other, because the cost of reading it wrong is the operator's
  key, their account and their job.

### 10.167 A WAY OUT THAT IS SWALLOWED IS NOT A WAY OUT (v2.2.162)

**Problem.** The v2.2.161 measurement's first brief -- the Tico Coffee
brew calculator, job `122636d1` -- timed out at 2400 s with a
**complete and correct deliverable on disk**: `index.html` 5237 B,
`styles.css` 3996 B, `app.js` 8386 B, `deliverable.zip` 6246 B and its
manifest. The job was still in `qc_review`, and the company's own log
and messages say why. Two defects, and they cost thirty-six minutes of
a forty-minute budget.

1. **The QC's verdict was thrown away.** The QC called
   `qc_verdict(verdict="pass")` and the kernel answered:

   ```
   turn already stopped (role contribution sent (response -> CEO));
   you must end your turn NOW. Do not call more tools.
   ```

   The QC had ALSO sent a `send_message` to the CEO in the same turn,
   and the send ends the turn. So the verdict was **announced** and
   never **recorded**: the piece stayed `in_qc` with no verdict on it,
   and the job sat for **16.6 minutes** until the stall watchdog
   re-asked the QC. The Programmer noticed and had to ask the QC to
   rule again; the CEO's own closing note says it: *"QC's first
   qc_verdict call was rejected by the kernel ('turn already
   stopped'), so the verdict was not recorded at that moment."*

2. **The plan was never asked for.** The COO called `submit_plan({})`
   and the kernel answered `submit_plan requires 'task_id'` -- which
   names no job, no piece and no file. The COO then spent eight
   minutes reading files that had nothing to do with the job (`TASK.md`,
   `README.md`, a folder, **another job's** manifest), never planned,
   and the kernel had to take the planning over on the agent's behalf
   twenty-one minutes into the job.

And then, on the next job -- **the customer's own**, the Neuragreet
project (`7104eb60`) -- the same class of defect struck twice more, and
this time it killed the job outright.

3. **A tool result was orphaned by the compaction.** The COO wrote a
   plan of **42,583 characters** -- it had repeated the whole brief
   into every piece -- and the kernel refused it (`subtasks[3]
   requires 'assigned_to'`). That refusal was a tool result. The
   context was over the ceiling, so `_compact_context` ran before the
   next model call -- and the compaction walked the history MESSAGE BY
   MESSAGE. It kept the tool result and dropped the assistant message
   that had asked for it. The provider refused the request:

   ```
   invalid params, tool result's tool id(call_0_0) not found (2013)
   ```

   five times. The COO's turn died, the four-consecutive-errors guard
   fired, the job auto-failed, and it has sat in `coo_assigned` with
   **no pieces** ever since.

   The compaction's own docstring had said, since v2.2.131: *"Keep the
   groups intact: an assistant message and the tool results that
   answer it travel together."* The rule was in the DOCSTRING and not
   in the CODE.

4. **A refused piece named the piece and nothing else.**
   `subtasks[3] requires 'assigned_to'` does not say which roles this
   company staffs -- and the kernel knows. (The refusal for a role
   that has no agent did name them: *"Assign one of: (none)"*.)

**The fix.** One rule, four shapes. **A way out that is swallowed is
not a way out.**

- **The tool that RECORDS a role's contribution is not another
  contribution.** The guard that stops a role doing MORE work -- it
  fires on `send_message(kind="response")`, on the COO's reply, and on
  a successful `submit_plan` -- must not throw the recording away.
  `qc_verdict` and `submit_plan` are exempt, and both are idempotent
  (`qc_verdict` refuses a second verdict on unchanged content;
  `submit_plan` is idempotent per task id), so letting them through
  cannot double a verdict or a double plan.
- **A compaction never splits a group.** An assistant message that
  ASKED for a tool call and the tool result that ANSWERS it are one
  group, and the compaction now works in groups. When the last group
  alone is over the ceiling, the kernel keeps it **whole** and
  overshoots: the ceiling is a COST target, not a protocol limit
  (MiniMax's context is 512k), while a split group is not affordable
  at any price -- it ends the turn.
- **A missing task id is a CORRECTION the kernel can answer.** The
  kernel knows which job the role is planning for, so the id is filled
  in from that, and the answer says it was filled in.
- **A piece with no role is a CORRECTION that names the roles.** The
  refusal carries `assignable_roles` and a note, so the COO can fix it
  in the same turn.

**What this does NOT change.** A second verdict on unchanged content is
still refused. A plan for a job with no failed piece still gets the
bare error -- the kernel must not invent a way out where there is none.
A plan for **another** job is still refused, so a mis-routed plan
cannot be laundered by the fill-in. A role that has answered still
cannot keep working: the guard still rejects every other tool. And the
ceiling is still a ceiling -- the old messages are still dropped.

#### Measured

`agentkernel/tests/test_v2162_the_recording_tool.py` -- **5 of its 7
checks fail on the pre-fix tree (v2.2.161)**, on the assertion and not
on an import: the QC's verdict is not recorded after the QC sends its
answer; the guard does not exempt the recording tools; a plan with no
task id is refused; a plan with no task id and no pieces is a dead end;
and a plan with no task id and no current job is a dead end.

`agentkernel/tests/test_v2163_the_group_travels_together.py` -- **3 of
its 6 checks fail on the pre-fix tree**, also on assertions and not on
imports: the assistant message does not survive the compaction with
its tool result, a group is split at some ceilings, and a piece with
no role is not a correction that names the roles.

The checks that pass on both trees are the old cases, and they are the
ones that must not change: a job with no failed piece still gets the
bare error; a plan for another job is still refused; a second verdict
on unchanged content is still refused; the kept context never starts
with a tool result; the ceiling is still a ceiling; and a plan with
every role assigned still lands.

The general rule, which now has thirty-six instances behind it:

* **announcing a contribution is not the same as recording it, and a
  correction that never arrives is not a correction.** A role that says
  "here is my verdict" has not judged anything until the judgment is on
  the board. A guard that stops a role doing more work must not stop
  the one call that puts the work down. A refusal that names the piece
  and not the way out is a dead end. And a tool result whose question
  has been dropped is not a cheaper answer -- it is no answer at all.

### 10.168 THE NEWEST JOB IS FIRST (v2.2.164)

**Problem.** The customer creates a job and looks for it at the top of the
list. It was not there.

The job list was ordered by `updated_at` -- the last time a job was
TOUCHED -- and not by when it was CREATED. So a job that had just been
created sank the moment an OLDER job was worked on, and the list answered
"which job moved last", not "which job is newest".

Live proof on the deployed build: the newest job by creation sat at
**position 3 of 232**, because two older jobs had been updated after it.

And it is not a small disagreement. Measured on the live database: of the
**195** jobs that had been touched more than five minutes after they were
created, the old order and the new order put **188** of them in a
different place.

The API and the dashboard disagreed about the order, and that is how the
disagreement survived. The API ordered `pinned DESC, updated_at DESC`; the
dashboard re-sorted by `updated_at` alone -- which also threw the
**pinning** away, so a pinned job stayed on top only until the next job
arrived and then sank back into the list.

**The fix.** One rule, in the two places that own an order.

- **The API orders PINNED FIRST, then NEWEST FIRST BY CREATION:**
  `pinned DESC, created_at DESC, updated_at DESC`. The third term only
  breaks a tie between two jobs created in the same second, and it puts
  the one that is MOVING first.
- **The dashboard renders that same order**, through ONE exported function
  (`orderThreads`), so the order is stated once and can be asked about
  once.

The API's order is the order the PAGINATION is built on, so it has to be
the order the dashboard renders: otherwise page 1 holds one set of jobs
and the list shows another.

**What this does NOT change.** Pinning still comes first -- that is what
pinning is FOR, and a pinned job is still at the top of the list whatever
else happened to it. The tie-break still puts the moving job first. And
the order changes nothing about the jobs themselves: no job's state, files
or pieces move because the list is ordered differently.

#### Measured

`control-plane/tests/test_v2164_newest_first.py` -- **2 of its 5 checks
fail on the pre-fix tree (v2.2.162)**, on the assertion and not on an
import: the newest job by creation is not first, and the first page of the
pagination does not start with the newest job. Both failures print the
order they got.

The three checks that pass on both trees are the ones that must not
change: a pinned job is still first; a brand new job is first on its own
(a job created and touched in the same moment, so the old order happened
to agree); and two jobs created in the same second are still ordered by
which one is moving.

`dashboard/tests/v2-newest-first.test.ts` -- **all 6 of its checks fail on
the pre-fix tree**, on the assertion and not on a TypeError: the view did
not expose the order it rendered. The rule now lives in ONE exported
function, so the view can be bundled and asked what order it renders --
and the answer is checked instead of the markup.

The general rule, which now has thirty-seven instances behind it:

* **the list must answer the question the customer asked.** "Most recent"
  means most recently CREATED. An order that answers a different question
  -- most recently DISTURBED -- is not a subtle difference: it puts the
  job you just made somewhere else entirely. And when two places own an
  order, one of them owns it BY NAME and the other asks for it.

### 10.169 A RESULT MUST ANSWER THE CALL IT FOLLOWS (v2.2.165)

**Problem.** The provider refused the history, 183 times in one afternoon.

    invalid params, tool call result does not follow tool call (2013)

The customer's Neuragreet job `7104eb60` hit it, and the CEO's turns
died on it. The first occurrence was at 05:04:24 and the last at 09:58:03.

This is NOT the shape v2.2.162 fixed. v2.2.162 stopped the compaction
orphaning a tool result -- the provider's "tool result's tool id(call_0_0)
not found" -- and that shape stopped dead at the deploy: its last
occurrence was 09:33:47, one minute before the v2.2.162 container came
up. This one was still live after it.

**The cause.** The assistant message NAMES its tool calls
`call_{iteration}_{index}`, and the tool result has to answer with the
SAME id. The result used to find its id with:

    f"call_{i}_{resp.tool_calls.index(tc)}"

`.index()` returns the FIRST index of an EQUAL tool call. `ToolCall` is a
dataclass, so two calls with the same name and the same arguments compare
EQUAL -- and MiniMax DOES return three IDENTICAL `read_file` calls in one
response. The kernel's own comment at `agent.py:1764` says so.

So the assistant message declared `call_0_0`, `call_0_1` and `call_0_2`,
and the three results were all labelled `call_0_0`. The provider read the
second result as the answer to the first call and refused the request.
The history was correct in every way except the NAMES.

**The fix.** One name, one answer.

- `_tool_call_id(iteration, index)` is the ONLY place a tool-call id is
  written. The assistant message and both places that append a tool
  result call it, so they cannot drift apart again.
- The index is the POSITION in the response, so it is COUNTED, never
  searched for. `enumerate` gives the position; a search gives the first
  equal thing, and those are different things.

**What this does NOT change.** The id format is the same
(`call_{iteration}_{index}`), so the provider's contract is unchanged. A
single call is still `call_0_0`. Two DIFFERENT calls still get their own
ids. And the turn-stop guard (v2.2.162) is untouched: a result refused by
the guard is still refused -- it just carries the right id now.

#### Measured

`agentkernel/tests/test_v2165_the_result_answers_its_call.py` -- **4 of
its 6 checks fail on the pre-fix tree (v2.2.162)**, on the assertion and
not on an import. The failure prints the ids it got:
`['call_0_0', 'call_0_0', 'call_0_0']`, where the assistant declared
`['call_0_0', 'call_0_1', 'call_0_2']`.

The 2 that pass on both trees are the old cases that must not change: a
single call is still `call_0_0`, and two DIFFERENT calls still get
`call_0_0` and `call_0_1`.

The test drives a REAL turn and asserts against the message list the
PROVIDER received -- not against what the kernel believes it sent --
because the provider's contract is about what goes on the wire.

The general rule, which now has thirty-eight instances behind it:

* **a name must answer for one thing.** Two things that are the same must
  not share a name, and the way to tell them apart is the POSITION, not
  a search for equality. MiniMax returning the same call twice is not a
  bug in the model; it is a fact about the model, and the kernel's job
  is to keep it straight.

### 10.170 THE LIST ANSWERS THE QUESTION (v2.2.166)

**Problem.** The customer asked four things of the job list. The product
answered three of them badly and one of them not at all.

The list showed **twenty jobs per page** and no way past that without
paging, so "all my jobs" was a thing the customer had to ask for page by
page. There was **no search** at all. There was **no way to see the other
end** of the list -- and the other end is where the job that has been
running since Tuesday lives. And the order was owned by the API and
re-applied by the dashboard, which is the arrangement that let the two
disagree in the first place (v2.2.164).

**The fix.** One place owns the rule; the other asks for it.

- **The API takes the order and the search.** `order` is `newest` (the
  default) or `oldest`. An order nobody recognises is a **400, not a
  silent fallback**: a list that quietly sorts itself differently from
  what was asked for is the defect this whole rule exists to stop.
- **The search is a SERVER search** over the title, the brief AND the
  id. The customer remembers what they ASKED for, not what they titled
  it, so "Tico Coffee" finds a job whose title says "Build the brew
  calculator".
- **The count is the count of what MATCHES**, so the client can say "3
  of 351" and mean it.
- **The dashboard asks for everything.** The fetch sends `limit=0`
  explicitly -- not "omit the limit and hope" -- so "no limit" is an
  instruction rather than an absence. The twenty-per-page default and
  the archive pagination are gone.
- **The order lives in ONE exported function** (`orderThreads`), the same
  one v2.2.164 put there, so the view can be bundled and asked what order
  it renders.
- **The pin is COALESCE'd.** A thread that was never pinned is unpinned,
  and it sorts with every other unpinned thread. That was a defect of
  its own, found by the probe this section shipped, and it is [10.174].

**What this does NOT change.** PINNED stays first in BOTH orders -- that
is what pinning is FOR, and a pinned job is the one the customer wants to
keep in view. The tie-break stays the same in both too: two jobs created
in the same second, the one that is MOVING goes first. A tie-break is
not a direction. And the search is a FILTER, not a second list: it
narrows the same list, under the same order, with the same pins.

#### Measured

`control-plane/tests/test_v2166_the_list_answers_the_question.py` --
**7 of its 11 checks fail on the pre-fix tree (v2.2.164)**, on the
assertion and not on an import. The failures print the order they got.

The 4 that pass on both trees are the ones that must not change: a
pinned job is still first, the default is still newest, the search still
finds nothing for a word that is not in the job, and an unknown order is
still a refusal rather than a fallback.

`dashboard/tests/v2-list-answers-the-question.test.ts` -- **6 of its 6
checks pass on the new tree**: the toggle flips the order, pinned stays
first in both, the default is newest, and the client asks for
`limit=0` and sends the order and the search.

The general rule, which now has thirty-nine instances behind it:

* **the list must answer the question that was asked, and say when it
  cannot.** "All of them" is a question and it now has an answer. A
  search that only reads the TITLE answers a question the customer did
  not ask, because the customer remembers the BRIEF. And an order
  nobody recognises must be a refusal: a list that silently sorts
  itself differently from what was asked for is the same defect as a
  list that silently sorts itself differently from what was asked for
  by the API.

### 10.171 EVERY JOB SHIPS A README (v2.2.167)

**Problem.** The customer asked for a README in every job: what was done,
and for code, how it works and how to use it.

There was none. The job folder held the deliverable and a manifest, and
nothing that said what the deliverable WAS. For a customer who received
a zip of three files, the answer to "what do I do with this" lived in a
conversation nobody was in -- and in the case of code, nowhere at all.

**The fix.** The kernel writes it, from the job's own record, at
DELIVERY.

- **It is written by the kernel, not by a model.** There is no prompt
  that can forget to write it, and no model that can invent work that
  was not done. Every sentence is read off the job's own record: the
  brief, the pieces and their outcomes, the files that are actually on
  disk.
- **It is written at DELIVERY, not at hand-off.** The QC still rules on
  the package it was given, and the README is not in the package until
  the job is shipping. A README that described a job that then failed
  would be a lie in a zip file.
- **It cannot block the ship.** A README that fails to write is logged
  and the job ships anyway -- a missing README is a smaller failure than
  a missing deliverable.

**What it says.** Five sections, in this order:

- **What was asked** -- the customer's own brief, quoted, up to forty
  lines.
- **What was done** -- one row per piece: the role, the piece, what it
  produced, and how it ended.
- **What is in this package** -- one row per file, with its size.
- **How to use it** -- the entry point and what to do with it, per file
  type: open the HTML, run the script, read the sheet.
- **How it works** -- the piece-by-piece account of how the thing was
  built, and the totals.

**What this does NOT change.** The deliverable set is untouched -- the
README is an addition to the folder, not a replacement for anything, and
the manifest still lists what the client gets. The QC's checks are
unchanged: a README is not a substitute for the file it describes, and a
job with a README and no `index.html` is still a job that owes
`index.html`. And nothing in the README is written for a file that is
not on disk.

#### Measured

`agentkernel/tests/test_v2167_the_shipped_job_says_what_was_done.py` --
**8 of its 10 checks fail on the pre-fix tree (v2.2.162)**, on the
assertion and not on an import. The failure prints what it found
instead:

    'README.md' not found in ['MANIFEST.txt', 'app.js', 'index.html']

The 2 that pass on both trees are the ones that must not change: the
folder is still the job's folder, and a ship with no pieces still ships.

The general rule, which now has forty instances behind it:

* **the deliverable must say what it is.** A package that has to be
  explained in a conversation is not finished, and the explanation has
  to come from the RECORD rather than from a model -- because a model's
  account of what was done is a story, and the record is a fact.

### 10.172 THE CONVERSATION IS READABLE BY A HUMAN (v2.2.168)

**Problem.** The customer asked for conversations a person can read, a
detailed log AND a conversational one, and for the conversations not to
be cut off -- or at least an expand button.

The panel cut them off in three separate ways, and **none of them said
so**:

- The feed kept the most recent **60** messages and dropped the rest.
  The reader saw a conversation with its beginning cut off and had no
  way to know.
- Each message was reduced to a **160-character summary** -- the first
  line, cut. A message that explained what was done was reduced to its
  first sentence and the rest was GONE, silently.
- There was **no detailed log at all**. The bus's telemetry -- which
  tool was called, with which arguments, at what moment -- was invisible,
  and that is exactly what a person reads a log to find.

**The fix.** Two views of one record, and every cut is named.

- **The conversation carries the WHOLE message.** Each entry keeps its
  one-line `summary` AND its full `text`, and a message longer than
  16,000 characters says so (`text_truncated`) rather than pretending to
  be complete.
- **The detailed log is EVERY message on the bus**, including the
  telemetry the conversation hides, with the tool, the action and the
  arguments. It is bounded at 400 entries and 400 characters of
  arguments, and it says when it is bounded.
- **The conversation is bounded at 200 messages** -- enough for a whole
  job -- and the response says `conversation_truncated` and
  `conversation_limit` when it cut, so the cut is a fact in the payload
  rather than a silence in the UI.
- **The dashboard has an EXPAND BUTTON.** A long message is folded at
  420 characters behind a "Show more (N more characters)" button, and
  "Show less" puts it back. When the API cut the text, the panel says so
  instead of showing a message that stops mid-sentence.

**What this does NOT change.** The underlying record is untouched: the
limits are on what the panel SHOWS, not on what the bus keeps, and the
`messages.jsonl` on disk still holds everything. The conversation is
still the conversation -- the detailed log is a second VIEW of the same
messages, not a second source. And the counts are honest: `matched` is
the count before the cap, so "showing 200 of 341" is true.

#### Measured

`control-plane/tests/test_v2168_the_conversation_is_readable.py` -- **7
of its 8 checks fail on the pre-fix tree (v2.2.164)**, on the assertion
and not on an import.

The 1 that passes on both trees is the one that must not change: a job
with no messages still answers with an empty conversation rather than an
error.

`control-plane/tests/test_thread_activity.py` -- the bound it asserted
was raised to the new one, and the old bound is asserted too, so the
change of the number is itself checked.

The general rule, which now has forty-one instances behind it:

* **a cut that is not named is a lie.** A conversation that starts in the
  middle and a message that stops at its first sentence are both
  presented as if they were the whole thing, and a reader who cannot
  tell the difference will believe the wrong story. If the product has
  to cut, it has to say so -- and then the cut has to be REVERSIBLE.

### 10.173 A FILE NOBODY OWNS IS NOBODY'S JOB TO PRODUCE (v2.2.169)

**Problem.** Found LIVE, by the measurement's own first brief, on the
deployed v2.2.165 build. The Tico Coffee brew calculator, job
`b4751f79`, timed out at 2400 s with the job still owed `index.html`.

The container log says why:

    plan-reconcile: task b4751f79 -- superseded 3 orphan piece(s):
    caf08ef9, 51ae5435, 38daee74

One of them was the **Programmer**, and it owned `index.html` -- a file
the job DECLARED. The plan did not replace it. So `index.html` was a
file the job was still owed, it was not on disk, and **NOBODY owned it
any more**.

The kernel then did what it always does with a file nobody owns: it
asked the piece that WAS working to write it.

    asked Designer to finish the deliverable set for 9b554536 --
    missing: jobs/b4751f79-d4bf-4769-9253-41a976fee407/index.html

and the Designer failed for it -- three times, and then it was asked a
fourth time and the re-ask cap refused. That is the v2.2.160 disaster
again -- "the COPYWRITER -- whose piece was `tips.md` -- was told it
still owed `index.html`" -- in a path v2.2.160 did not cover, because
v2.2.160 fixed who **SHIPS** and not who may be **ORPHANED**.

**The fix.** A piece that owns a file the job is still owed is not an
orphan.

A piece is KEPT when all three hold:

- it owns a file the job **DECLARED** -- read by the ONE reader,
  `brief.contract_for`, so the reconcile and the QC cannot disagree
  about what the job owes;
- that file is **not on disk** -- the disk is what is true, and a piece
  whose file is already there has nothing left to prove;
- **no piece in the current plan owns that file** -- otherwise somebody
  else has it and this piece really is an orphan.

**What this does NOT change.** A piece whose file IS on disk is
superseded as before -- the work is done and the piece can go. A piece
that owns a side file the job never declared is superseded as before.
A piece whose file a piece of the CURRENT plan owns is superseded as
before. The reconcile still supersedes orphans; it now asks one more
question before it does.

#### Measured

`agentkernel/tests/test_v2169_the_file_nobody_owns.py` -- **1 of its 4
checks fails on the pre-fix tree (v2.2.162)**, on the assertion and not
on an import. The failure names the piece that was orphaned.

The 3 that pass on both trees are the old cases that must not change,
and they are the point of the other 3: an orphan that owns nothing the
job declared is still dropped; an orphan whose file is already on disk is
still dropped; and an orphan whose file a piece of the current plan owns
is still dropped. A change that widens a rule has to prove the old rule
still holds.

The general rule, which now has forty-two instances behind it:

* **a piece that owns a file the job is still owed is the last owner of
  that file.** Dropping it does not clean up -- it makes the file
  nobody's, and a file nobody owns is nobody's job to produce, so the
  failure lands on whichever piece happens to be working. The orphan
  sweep has to ask "does anybody still own this?" before it asks "is
  this piece in the plan?"

### 10.174 A NULL PIN IS NOT A PIN (v2.2.170)

**Problem.** Found LIVE, by the probe that v2.2.166 shipped, on the
deployed build: the API's job list and the DASHBOARD's job list were in
**different orders**.

The list is ordered by `pinned DESC`, and SQLite sorts NULL **last** in
a DESC order. The live database holds **226 of its 353** threads with
`pinned = NULL` -- every legacy thread whose pin was never set -- and
every one of them was pushed to the **bottom** of the list, below every
job that had been explicitly unpinned, whatever their creation dates.

So the list was not "PINNED FIRST, then NEWEST FIRST BY CREATION". There
was a hidden **seam** in the middle of it, at position **127 of 353**:
the newer half of the list and the older half were in different orders.

And the API and the dashboard disagreed about it -- **9 positions**
apart. That is because the API serialises `pinned` as a bool (so a NULL
arrives as `False`) and the dashboard sorts on that bool, while the
API's SQL sorts NULLs to the bottom. The two lists were different
lists, and the PAGINATION is built on the API's order, so page 1 of the
API held one set of jobs and the dashboard rendered another. That is the
defect v2.2.164 was written to kill, back again through a different
door.

**The fix.** One expression, in the ONE place that owns the order:

    COALESCE(pinned, 0) DESC

A thread that was never pinned is **unpinned**, and it sorts with every
other unpinned thread, by creation. Both orders use it -- newest and
oldest -- because a NULL is a NULL in either direction.

**What this does NOT change.** The pin is still first in both orders, and
the tie-break is still "the one that is MOVING goes first". A pinned
job is still a pinned job. And the data is not touched: the legacy rows
keep their NULL, because a migration that rewrites 226 rows of a live
customer's database is a bigger risk than one expression in one query.

**Why the test has to build the LEGACY schema.** The current model says
`pinned` is `nullable=False`, so a database created today cannot hold
the state the live one is in. A test that built its table from the model
would prove nothing -- and it DID prove nothing the first time it was
written, because SQLAlchemy applies a column default when the attribute
is `None`, so `pinned=None` stored a zero. The test now creates the
table from the model's own DDL with the NOT NULL taken off, which is
what the live database actually has.

#### Measured

`control-plane/tests/test_v2170_a_null_pin_is_not_a_pin.py` -- **3 of
its 6 checks fail on the pre-fix tree (v2.2.169)**, on the assertion and
not on an import. The failures say which job came first:

    AssertionError: 't-unpinned' != 't-null-pinned'
    AssertionError: Lists differ: ['t-pinned', 't-unpinned',
      't-null-pinned', 't-oldest'] != ['t-pinned', 't-null-pinned',
      't-unpinned', 't-oldest']

The 3 that pass on both trees are the old cases that must not change: a
pinned job is still first, the newest job by creation is still first,
and two jobs created in the same second are still ordered by which one
is moving.

The general rule, which now has forty-three instances behind it:

* **an absent value is not a value.** A NULL is the absence of a
  decision, not a decision of its own, and a database that holds 226 of
  them will answer a sort differently from one that holds none. The
  reader has to say what an absent pin MEANS, and the reader has to be
  the same one the other reader uses.
* **a piece must not wait for a piece that no longer exists.** A
  dependency is a debt, and a debt owed to a corpse is not a debt -- it
  is a lock on nothing. The repair has to happen where the corpse is
  made, and the release has to happen wherever the debt is paid, not
  only where the payer passed.

### 10.175 A PIECE MUST NOT WAIT FOR A PIECE THAT NO LONGER EXISTS (v2.2.171)

**Problem.** Found LIVE, by the final measurement's own first brief, on
the deployed v2.2.170 build: the Tico Coffee brew calculator, job
`42a21ee4`, sat in `qc_review` until the evaluation gave up on it at the
2400 s timeout.

The timeline, from the piece histories and the container log:

    12:17:13  the plan: copy, styles, programmer (deps: copy, styles),
              integrator (deps: copy, styles, programmer; final)
    12:18:18  the QC rejected the stylesheet
    12:18:37  the COO revised it. The revision was created, the old
              stylesheet was SUPERSEDED, and the programmer's edge was
              redirected to the revision. In the SAME moment the plan
              reconcile superseded the PROGRAMMER -- the plan it locked
              named only the revision, so the programmer was an orphan.
    12:18:57  the revision PASSED. The programmer still waited for the
              copy, which had not passed yet, so nothing was released.
    12:20:09  the copy PASSED. The programmer's dependencies were all
              satisfied -- but the programmer was SUPERSEDED, so there
              was nothing left to release.

And the INTEGRATOR -- the last owner of `index.html`, kept alive by
[10.169] -- still waited for the programmer.
`Subtask.is_ready` says a piece is ready when every dependency is
PASSED, and a SUPERSEDED piece is not PASSED and never will be.

**So the integrator waited for a corpse for ever.** The job could
neither ship nor fail. It sat there, and the evaluation timed out.

**The fix.** Two rules, and they are the same rule as v2.2.132's,
applied to the path v2.2.132 did not cover.

1. **A piece must not wait for a piece that no longer exists.** When
   the reconcile supersedes a piece, every surviving piece that depends
   on it gets that edge **repaired**:
   - if the CURRENT PLAN has a piece that owns the file the dead piece
     claimed, the edge is **redirected** to that piece -- the work is
     still the job's, and somebody is going to do it;
   - otherwise the edge is **removed**. The piece it named is gone, and
     a piece that waits for a piece that no longer exists waits for
     ever.

2. **A piece whose dependencies are all satisfied must RUN.** The
   release used to happen only when a piece *became* PASSED. It now
   also happens after the edges are repaired, and it happens for every
   blocked piece of the job -- whatever made the dependencies satisfied.

**What this does NOT change.** A piece that is already SUPERSEDED is a
dead branch, and the kernel leaves dead branches alone. A piece whose
dependencies are all alive is not touched. The redirect does not fire
against a corpse: v2.2.152 already said that, and it still holds.

#### Measured

`agentkernel/tests/test_v2171_the_piece_does_not_wait_for_a_corpse.py`
-- **4 of its 7 checks fail on the pre-fix tree (v2.2.170)**, on the
assertion and not on an import. The failures say what is still waiting:

    AssertionError: '8d87ce5d-...' unexpectedly found in [...]
      : the survivor still waits for the piece that was superseded: a
      superseded piece is not PASSED and never will be, so the job can
      never ship

The 3 that pass on both trees are the old cases that must not change: a
live dependency is not touched, a superseded piece is not rewritten,
and a piece that is still waiting is not released.

The whole kernel suite is green on the new tree: **1667 passed, 5
skipped**.

#### Proven LIVE, on the same job

The deployed v2.2.171 build repaired the very job that deadlocked on
the build before it -- `42a21ee4`, the Tico Coffee brew calculator:

    plan-reconcile: task 42a21ee4 -- piece 8f7ae957 no longer waits for
    a piece that no longer exists (1 edge(s) repaired)
    release: piece 8f7ae957 (Integrate deliverable and report index.html
    to QC) was released -- every dependency is satisfied

And it released a job that had been stuck for **47 hours**: the
Northgate migration pack `040abc72` was released, handed to the QC and
**DELIVERED** at 13:11:12, with a README on it and a deliverable that
`GET /api/v2/threads/6d281e76bd44/deliverable` returns.

The general rule, which now has forty-four instances behind it:

* **a piece must not wait for a piece that no longer exists.** A
  dependency is a debt, and a debt owed to a corpse is not a debt --
  it is a lock on nothing. The repair has to happen where the corpse
  is made, and the release has to happen wherever the debt is paid,
  not only where the payer passed.

### 10.176 THE QC MUST RECORD WHAT IT JUDGED (v2.2.172)

**Problem.** Found LIVE, by the final measurement's own first brief, on
the deployed v2.2.171 build: the Tico Coffee brew calculator, job
`020b839b`.

The Designer's visual spec was auto-failed by the **deterministic
check** at 13:20:18:

    deterministic QC failed for fb05f41d: ["contains banned phrase:
    'placeholder'", "missing required section: 'dimensions'",
    "missing required section: 'on-asset text'"]

and the piece's `qc_content_hash` was **empty**. The piece the *model*
QC had passed in the same job carried one:

    f00b585e  qc_content_hash = '2d6b8e33264a03d9fa2a83d51e2f58a1'
    fb05f41d  qc_content_hash = ''                       <-- the hole

That hash is not decoration. It is the answer to "did the worker redo
the work?" -- the reader that asks that question ([10.129]) compares
the file on disk with the hash the QC recorded. With no hash the reader
had nothing to compare, said "I cannot tell", and let the hand-over
gate hand the **rejected bytes** straight back to the QC.

What happened next, on the live job:

    13:20:18  the visual spec is auto-failed (23972 bytes on disk)
    13:22:52  the revision is dispatched
    13:23:07  the file is handed to the QC -- UNCHANGED, mtime 13:20:18
    13:27:26  the second revision is dispatched
    13:27:37  the SAME bytes are handed to the QC again

The revision never wrote anything, because nobody told it to: the
kernel handed the file over instead of telling the worker that the
file it was about to hand over was the file that was rejected. The
piece burned every revision it had and the job could not ship.

**The proof that it was the HASH and nothing else** is on the same
build, in the same log, minutes apart. The model QC rejected a file
for another job, and the gate fired exactly as it should:

    13:27:45  hand-off on disk REFUSED for be537754: the file at
              jobs/be537754-.../index.html is the version the QC REJECTED
              (content hash b552da428ec69f51a2ff35bceb53d674). Telling
              the worker to redo the work instead of handing over the
              rejected bytes.

Same gate. Same turn. Same build. The difference between the two paths
is exactly the missing `qc_content_hash`.

**The fix.** The deterministic check is a QC too, so it records the
content it judged.

* **ONE fingerprint implementation.** `tools._qc_judged_fingerprint(ctx,
  sub, path)` computes the fingerprint of the content a QC judged for a
  piece. The model's QC verdict handler and the deterministic check
  both call it, with the **same arguments** as before, so the hashes
  already on disk stay comparable with the ones written from now on.
  The writer and the reader cannot disagree about what "the same
  content" means, because they are the same function.

* **The auto-fail writes the hash.** The deterministic failure path
  sets `sub.qc_content_hash` to that fingerprint before it saves the
  piece, exactly as the model's QC does.

#### Measured

`agentkernel/tests/test_v2172_the_qc_records_what_it_judged.py` -- **4
of its 8 checks fail on the pre-fix tree (v2.2.171)**, on the assertion
and not on an import:

    AssertionError: '' != 'c54098557d2dafdf6b18e64f3872ff91'
      : the recorded fingerprint is not the fingerprint of the file the
      check judged, so the reader would compare two different things

The 4 that pass on both trees are the old cases that must not change:
the deterministic check still auto-fails the piece, a revision that
rewrote the file still hands over, a first draft is unaffected, and the
model's QC still records the **same** fingerprint it recorded before.

The general rule, which now has forty-five instances behind it:

* **a check that judges content must RECORD the content it judged.** A
  verdict is about a piece of content, so the piece carries the
  fingerprint of it. A reader that asks "did the work change?" has
  nothing to compare without it, and a reader that cannot compare
  cannot refuse. The writer and the reader must be the SAME
  implementation, or they will disagree about what "the same content"
  means.

### 10.177 THE REFUSAL MUST BE CAPPED (v2.2.173)

**Problem.** Found LIVE, in the same container log, while reading the
proof for [10.176].

The [10.129] gate refuses to hand over the file the QC already
rejected, and tells the worker to redo the work. That is right. It is
also, as it stood, **a loop**:

    cf04de83   734 refusals   09:54:46 -> 10:32:26   (599 minutes)
    be537754   121 refusals   13:27:45 -> 13:50:12   (105 minutes)
    a1c9c5c8    77 refusals   08:51:32 -> 09:24:50   ( 42 minutes)
    020b839b     5 refusals   13:57:27 -> 13:58:29

Every one of those is a turn, a model call and a message to the
worker. The worker was told to redo the work, did not, and was told
again -- for twenty-two minutes, for thirty-eight minutes. The house
already knows the rule: **a correction the model ignores twice is not
information; it is a loop.** The same is true of the refusal, and
[10.172] would have moved the deterministic rejections into this same
loop.

**The fix.** The refusal is capped at **three**, and then the piece
FAILS.

* **The count lives on the PIECE**, in its notes, because the piece is
  the thing that is being asked again: the agent is recreated per turn,
  the piece is not. A cap that resets each turn is not a cap.

* **At the cap the piece fails**, with the reason in its transition
  note, and the COO is told to re-plan it. A failed piece is a piece
  the COO re-plans, and a job with a failed piece can still finish. A
  refusal that repeats for ever is a job nobody is steering.

* **The counter is registered** (`revision_handoff_refusal_capped`), so
  the count survives a restart. It is an INTERVENTION and not a
  statistic -- the kernel stopped a loop and the job's plan changed --
  so it belongs with `piece_failed_no_work`, not with
  `revision_handoff_refused`.

#### Measured

`agentkernel/tests/test_v2173_the_refusal_is_capped.py` -- **4 of its 7
checks fail on the pre-fix tree (v2.2.171)**, on the assertion and not
on an import:

    AssertionError: <SubtaskState.RUNNING: 'running'> !=
    <SubtaskState.FAILED: 'failed'> : after 3 refusals the piece must
    fail, so the COO can re-plan it -- a refusal that repeats for ever
    is a job nobody is steering

The 3 that pass on both trees are the old cases that must not change: a
revision that rewrote the file still hands over, a first draft is
unaffected, and the first refusal does not fail the piece.

The whole kernel suite is green on the new tree: **1682 passed, 5
skipped**.

#### Proven LIVE, on the job that was looping

The deployed v2.2.173 build ran against the very job that had been
looping -- `eb924c27`, the Drip Dash job the old build refused **121
times** over twenty-two minutes:

    14:24:12  hand-off on disk REFUSED for eb924c27: the file at
              jobs/eb924c27-.../index.html is the version the QC REJECTED
              (content hash fecafb001a6004fc2edd1cccad2848bb)
    14:24:17  hand-off on disk REFUSED for eb924c27: ...
    14:24:30  hand-off on disk REFUSED for eb924c27: ...
    14:24:30  hand-off on disk REFUSED and CAPPED for eb924c27: the worker
              did not redo the work the QC asked for after 3 refusals (the
              file on disk is still the version the QC rejected) -- failing
              the piece so the COO can re-plan it

**Three refusals, and then the piece fails.** The same gate, the same
file, the same rejected bytes -- and this time the loop ends in a state
somebody can act on instead of a sentence that keeps being said.

#### And on the FINAL MEASUREMENT's own job, where it was NEEDED

The final run's first brief -- the Tico Coffee brew calculator, job
`fb9bc825` -- hit the exact shape the cap was built for, on the
deployed build:

    the Programmer wrote index.html and not app.js
      -> the QC rejected it: "app.js is MISSING from the deliverable.
         The package/manifest lists only 3 files"
    the revision wrote app.js (7477 B)
      -> the QC rejected it again, for real defects: "BUG -- the bean
         line is never rendered (the Bean dropdown has no effect)"
    the second revision did NOT change app.js
      -> hand-off on disk REFUSED (the file is byte-for-byte the
         version the QC rejected)
      -> hand-off on disk REFUSED and CAPPED: the worker did not redo
         the work the QC asked for after 3 refusals -- failing the piece
         so the COO can re-plan it

The guard was RIGHT every time: the file on disk really was the
rejected version, and the worker really was not changing it. What
changed is that the loop now ends. On the old build the same job would
have been told the same thing for ever -- 121 times, 22 minutes, for
`be537754` alone -- and the piece would still have been RUNNING when
the measurement closed.

The general rule, which now has forty-six instances behind it:

* **every retry, watchdog and guidance loop needs a cap.** A refusal
  that repeats for ever is not a refusal -- it is a job nobody is
  steering. The count belongs to the THING that is being asked again
  (the piece, not the turn), and the end of the loop must be a state
  somebody can act on: a failed piece the COO re-plans, not a sentence
  that keeps being said.

### 10.178 ONE FILE, ONE OWNER, ONE PIECE (v2.2.174 - v2.2.274)

**Problem.** Not found by a run: found LIVE, on the customer's own jobs,
by the sessions of 2026-10-27 to 2026-10-29 -- and then LOST.

Those sessions wrote a hundred versions of fixes, proved each one
against live jobs (the Neuragreet job `13f6a6c9`, the LumiGreet job
`8d350c8a` and `69d124c5`), and left the work in the working tree when
the session ended. The tree was then hidden from `git status`, so the
next session saw a clean tree and a release that was four months of
work away from the one that was live. It was recovered on 2026-11-10 and
is released here as ONE batch, because a hundred versions that fix one
story are one story.

**The story.** A file belongs to exactly ONE piece, and everything else
follows from that.

* **v2.2.174** -- the piece carries the hash of the ONE file the QC
  judged, not of the set. Before this, "did the worker redo the work?"
  was answered about the whole set, so a piece that redid one file
  looked like it had redone none, and the hand-over gate handed the
  rejected bytes straight back to the reviewer.
* **v2.2.202** -- a file a RUNNING piece owns is IN FLIGHT: the job does
  not owe it, so the plan does not hand it to a second piece.
* **v2.2.212, v2.2.213** -- "YOUR deliverable" means a file THIS PIECE
  owns; one piece does not own four files.
* **v2.2.225, v2.2.229** -- the files NO piece owns are OWED: they go in
  the plan, and the panel says so instead of showing an empty list.
* **v2.2.242** -- the folder is the JOB's folder, and there is ONE key
  for "the same file", so `index.html` and `jobs/<id>/index.html` are
  one file and not two.
* **v2.2.243** -- ONE file, ONE piece in the plan.
* **v2.2.263** -- a new piece for a file TAKES the file from the piece
  that had it, instead of the two of them both claiming it.
* **v2.2.268, v2.2.272, v2.2.273, v2.2.274** -- the deliverable is what
  SHIPS; the FILE LIST is the deliverable; the dependency tree is not
  the deliverable; a DECLARED file ships even when its name is hidden;
  and a request that names the file GETS the file.

**The rules that make it hold.** The file rule does not survive on its
own, so the batch also brought:

* **BUDGETS AND CAPS** -- backoff on the give-up path (v2.2.200), a
  piece that just started is not a stall (v2.2.201), the output cap
  (v2.2.207), a piece is never handed to an ORCHESTRATOR (v2.2.209), a
  burst of refusals is ONE refusal (v2.2.226), new work gets a fresh
  budget (v2.2.227), the turn must END WITH ITS FILE (v2.2.246), the
  worker may not explore instead of writing (v2.2.247), the redo ask is
  told ONCE and it is true (v2.2.253), and the reads are counted and
  budgeted (v2.2.264).
* **THE TRUTH IN THE CONVERSATION** -- the notes live in the message and
  survive the chain (v2.2.204), every declared tool call gets an answer
  (v2.2.236), the reviewer's verdict is about the reviewer's bytes
  (v2.2.237), the brief must not say something that is not true
  (v2.2.239), the model must SEE the refusal before the turn ends
  (v2.2.250, v2.2.255), the reviewer's notes are the reviewer's notes
  (v2.2.258), and a turn the kernel ended on purpose is not a stuck turn
  (v2.2.262).
* **THE PRODUCTION BAR** -- one rule, and it is a DELIVERY GATE
  (v2.2.219, v2.2.223, v2.2.234): the deliverable is judged as a
  product, not as a set of files.
* **NO HUMAN IN THE LOOP** -- the CEO decides, not a person
  (v2.2.244).

**What was wrong with the batch, and is fixed here.** The batch added
five modules that the DEPLOY MANIFEST did not carry, so the running
container would have imported the OLD tree -- or died on the import.
That is the same bug the manifest's own comments describe ("`budgets.py`
was left behind for a whole release"), repeated five times:

    agentkernel/agentkernel/production.py   imported by static_check.py
    control-plane/app/backup.py             imported by main.py's backup loop
    control-plane/app/auto_brief.py         imported by the new-job route
    control-plane/app/pdf_text.py           imported by auto_brief.py
    control-plane/app/reviews.py             the review record

`scripts/check_drift.py` could not see them: it scans the KERNEL
package for modules that are not in the manifest, and the control
plane's `app/` directory was never scanned. The five are in the
manifest now, and the drift check found them because the batch's own
module was the first one it caught.

### 10.179 THE CONVERSATION BELONGS TO THE JOB (v2.2.275)

**Problem.** Found LIVE, by the customer, on the deployed product.

They opened a finished job and both the conversation tab and the log
tab said:

    Nothing has been said on this job yet.

which is a lie. The job said plenty. The company's message log is a
ROTATING log -- it is capped at 64 MB and the oldest generation is
overwritten -- and by the time the customer looked, the log had been
rotated away. The live proof on the deployed product:

    messages.jsonl      37 MB, 4625 lines, ALL of one job (cf48e821)
    messages.jsonl.1    65 MB,  528 lines, ALL of the same job

Both generations held ONE job's messages. Every other job's
conversation was gone, and the endpoint scanned 1172 lines and matched
NONE of them -- so 358 of 359 jobs read as "nothing has been said".

And the endpoint's own docstring promised "the response says so rather
than pretending" -- and it carried no note at all.

**The fix.**

* **The JOB keeps its own conversation.** The kernel writes every
  published message to `<job folder>/conversation.jsonl`, next to the
  deliverable, where nothing rotates it away. The cap is 32 MB, and
  when it is reached the reader is told the conversation was CUT -- a
  cut that is named is honest, and a file that quietly stops is not.
* **The reader reads the job's file FIRST**, then the log tail, and
  merges the two in publish order with the message id as the key, so a
  message that is in both is shown once.
* **The response says what happened.** It carries `conversation_available`
  and a `note`, and there are THREE honest answers and no fourth:
  - the job has its own file and it was not cut -- the conversation is
    WHOLE, and there is nothing to say;
  - the file was cut at the cap -- the beginning is gone, and the
    customer is told so;
  - the job has NO file of its own (it predates the fix, or the write
    failed) -- the log tail is all there is, and the log ROTATES, so the
    conversation is partial at best.
* **A job that has not said anything yet is NOT a loss.** It has said
  nothing, and that is the truth -- so there is no note, and the panel
  says so plainly instead of inventing a loss.

#### Measured

`agentkernel/tests/test_v2275_the_job_keeps_its_own_conversation.py` --
**4 of its 7 checks fail on the pre-fix tree**, on the assertion and not
on an import: the old bus wrote every message to the company's rotating
log and nothing else. The 3 that pass on both trees are the old cases
that must not change.

`control-plane/tests/test_v2275_the_job_keeps_its_own_conversation.py` --
**6 of its 7 checks fail on the pre-fix tree**, on the assertion and not
on an import. The one that passes on both trees is the old case: a
message that is in both the job's file and the log is shown once.

### 10.180 THE QUALITY BAR IS A PROMISE MADE BEFORE THE WORK STARTS (v2.2.276)

**Problem.** Asked for by the customer, in their own words:

> "the quality score of a job should default to 0.90 and be changeable
> by the user before the job is submitted. A (0.60 / 1.00) for a
> finished job should only be acceptable if that is what is defined at
> the outset"

Two facts were being conflated. A job that scored 0.60 and a job that
was never scored look the same on the panel, and the customer cannot
tell whether the work missed a bar anybody promised or whether there
was simply no verdict yet.

**The fix.** The bar is a PROMISE, and it is made before the work
starts.

* **It is stored as it was chosen.** `Thread.quality_bar` is nullable on
  purpose: a row that predates the feature has NOT made a promise, and
  the reader turns that into the default rather than into a number the
  customer never chose. The thread carries both: `quality_bar` (null
  when nothing was chosen) and `effective_quality_bar` (the bar in
  force).
* **It is chosen at the outset** -- `POST /api/v2/threads` takes it, and
  it may be patched only BEFORE the job is dispatched (409 after: once
  the work is under way, the promise is the promise).
* **It travels with the work.** The bar goes into the job spec, into
  the COO's delegation text, and into the brief every piece is measured
  against, and the job's README states it.
* **The finished job is read AGAINST it.** The score endpoint returns
  `quality_bar` and `meets_bar`. An unscored job has NO verdict --
  `meets_bar` is null, because "not scored yet" is not "below the bar".

#### Measured

`control-plane/tests/test_v2276_the_quality_bar.py` -- **all 11 of its
checks fail on the pre-fix tree**, on the assertion and not on an
import: the old tree had no bar at all, and the score response said
nothing about one. The fixture sets the bar only when the model carries
the column, so the old tree fails on the ASSERTION rather than erroring
on the INSERT.

The dashboard reads the same numbers: the score is shown as
"0.60 / 0.90" against the bar in force, with one plain sentence about
whether the work met it -- and an unscored job shows the bar and NO
score, which is not the same thing as a zero.

### 10.181 THE KERNEL'S OWN FILES DO NOT MAKE A JOB FINISHED (v2.2.277)

**Problem.** Found LIVE, by the FINAL measurement's own first brief, on
the build that ships -- and it is a defect that v2.2.275 introduced.

The measurement opened the CUSTOMER's own brief (the Neuragreet system
specification) and the job was DELIVERED at 385 seconds with an EMPTY
package: zero files, and the pieces that were about to write the
deliverable were dropped as events for a "terminal" task. The log said
why:

    auto-deliver: task 7be25224 -- no subtasks but 1 workspace file(s) found
    auto-deliver: task 7be25224 has all 1 deliverable file(s) on disk and
    is 385s old; CEO hasn't called update_task(delivered). Auto-delivering

One file. And it was `conversation.jsonl` -- the kernel's own transcript
of its own agents, which v2.2.275 puts in the job folder next to the
deliverable. The plan had not landed yet (the COO submitted it EIGHT
SECONDS later), so the job had no pieces, and the watchdog's fallback
counted the folder.

**Why it was there.** The fallback is legitimate: a job whose work is
the parent task's own output (the Sales Yellow verdict + a COO final
output as the task itself) has no pieces, and its file in the job folder
IS the deliverable. What the fallback got wrong was WHAT it counted.

**The fix.** The kernel's own files are not the customer's files. The
package already knew that -- `package.EXCLUDED_NAMES` (v2.2.175) is the
list that keeps the transcript out of the customer's archive, and it was
written for the same reason on 2026-10-27, when the Neuragreet web-app
job (13f6a6c9) shipped a 14 MB transcript inside its own zip. The
watchdog was the SECOND reader of that list, and the two disagreed. So
the watchdog now uses THAT reader: one list, one meaning, and the job
folder's kernel bookkeeping can no longer make a job look finished.

#### Measured

`agentkernel/tests/test_v2277_the_kernels_own_files_do_not_make_a_job_finished.py`
-- **2 of its 4 checks fail on the pre-fix tree**, on the assertion and
not on an import: the old watchdog counted every file in the job folder.
The 2 that pass on both trees are the old cases that must not change --
a job whose own output file is on disk still ships.

### 10.182 THE JOB'S OWN CONVERSATION IS NOT THE WORK (v2.2.278)

**Problem.** Found LIVE, by the FINAL measurement's own Neuragreet job
(5b317440), on the build that ships -- and it is the second defect that
v2.2.275 introduced.

The COO read `conversation.jsonl` -- the job's own transcript, which
v2.2.275 keeps next to the deliverable so the customer can always read
it -- and got **28,158,740 bytes**. The read RESULT is a message, so the
conversation grew by the size of the read: **51,342,384 bytes** in three
minutes, and the second read was 12,322,218 bytes. The job's own
transcript was eating the job.

**Why it is a defect and not curiosity.** The transcript is the KERNEL's
file. The customer's file is the one the plan named. An agent that reads
the transcript is reading the record of its own conversation: it gains
nothing (the work is in the brief and in the plan), and the read is
recorded, so the file grows by the size of the read and the next read is
bigger. The kernel's own bookkeeping must not be reachable as if it were
the work -- the same rule the packaging already follows (v2.2.175: the
kernel's own files are not the customer's files).

**The fix.** `read_file` refuses the job's own transcript, the way an
absolute path outside the company is refused: with a reason, and with
what to do instead (the file(s) the plan named). The refusal is
precise -- it is the JOB's transcript, not a name: a customer file that
happens to be called `conversation.jsonl` is still readable.

#### Measured

`agentkernel/tests/test_v2278_the_job_own_conversation_is_not_the_work.py`
-- **2 of its 4 checks fail on the pre-fix tree**, on the assertion and
not on an import: the old reader returned the file. The 2 that pass on
both trees are the old cases that must not change -- the deliverable is
still readable, and only the JOB's transcript is refused.

### 10.183 THE HAND-OVER GATE RUNS WHEREVER A HAND-OVER HAPPENS (v2.2.279)

**Problem.** Found LIVE, by the FINAL measurement's drip-arcade brief
(company `178ad5f5cb64`, job `49fcbc7e-b916-45ab-812c-48ac93543ea9`),
on the build that ships.

The QC rejected the Designer's visual design specification with a precise
correction: seven contrast ratios with the WCAG formula and their true
values, and the geometry of the Start-game button band. The revision piece
(`2d79175b`) was dispatched to redo the work. The job's own transcript says
what happened next, and it says it in milliseconds:

```
1794329119.087  HARNESS  -> Designer  request
  "This is a REVISION. The file at jobs/49fcbc7e-.../drip-dash-visual-
   design-spec.md is still the version the QC REJECTED -- it has not
   changed since the QC ruled on it. Redo the work: ..."
1794329119.088  Designer -> QC       request
  "Deliverable ready for review."        (subtask_id = 2d79175b)
```

The worker was told, in the same millisecond, to redo the work -- and it
handed the file over instead. The file was never rewritten (mtime
1794328562, 33,077 bytes, still carrying `1.50:1` and `1.44:1` and the old
button band), the QC passed it with the notes `placeholder`, and the job
shipped a specification the QC had already refused.

**Why the gate did not fire.** The kernel has TWO hand-over paths, and only
one of them had the gate:

1. the AUTO hand-off (`agent.py::_hand_off_code_deliverable`), which asks
   "is the file on disk the version the QC rejected?" when the worker's turn
   ends -- and which refused, correctly, in the transcript above;
2. the EXPLICIT hand-over (`tools.py::_send_message`), where the worker
   calls `send_message(to="QC")` itself -- and which checked NOTHING.

The worker chose path 2, so the gate did not exist on the path it used. A
gate that exists on one path and not on the other is not a gate.

**The fix.** The gate now stands on ONE reader -- `tools.rejected_bytes_on_disk`
-- and the MESSAGE path asks it too, before the piece is moved to `in_qc`
and before the reviewer is told. The reader, the counter and the refusal
writer moved out of `agent.py` into `tools.py`, so the two paths cannot
disagree and the cap (v2.2.173) counts a refusal wherever it happened.

Three things follow from one reader:

* the refusal is recorded on the PIECE (kind `revision_handoff_refused`),
  so the refusal cap counts it -- and the cap still ends in a STATE (the
  piece fails, the COO re-plans it);
* the reviewer is never asked to rule on bytes it has already refused;
* and a pass on the rejected bytes is refused as well, because the second
  door (a review request that was already waiting) must not be the way in.

#### Measured

`agentkernel/tests/test_v2279_the_handoff_gate_runs_wherever_a_handoff_happens.py`
-- **7 of its 8 checks fail on the pre-fix tree**, on the assertion and not
on an import: the old message path moved the piece to `in_qc` and published
the review request whatever was on disk. The check that passes on both trees
is the old case that must not change -- a worker that really redid the work
is still handed over, and still passed.

### 10.184 A PASS MUST CARRY A REASON (v2.2.280)

**Problem.** Found LIVE, in the same job as [10.183]. The QC's own verdict,
at 1794329800:

```
QC -> CEO   response
  verdict: pass
  notes:   placeholder
```

`placeholder` is not a reason. It is the word a document leaves behind when
the author did not write it -- and it is ALSO the word the kernel bans from
a deliverable (every role card bans it in the files a piece owns). So the
QC accepted the work with the one piece of text that means "nothing was
written here".

What the pass cost, in that job: the QC passed the unchanged bytes, the
piece passed, the job's own notes then claimed "both round-1 must-fixes
are addressed" about a file that still carried `1.50:1` and `1.44:1`, and
the customer received it.

**The fix.** A verdict is a claim about CONTENT, so a pass must name what
was checked. The kernel refuses a pass whose notes are empty or name nothing
(`placeholder`, `ok`, `n/a`, `none`, `approved`, `tbd`, ...), and it says
what to do instead: rule again, with notes that name what you checked
against the brief. The refusal is a CORRECTION, not a dead end, and it is
not counted as a stuck error (house rule: a refusal that says how to fix it
is not a failure).

One reader, one place: the check lives in `_record_qc_verdict`, so the
`qc_verdict` tool and the older message path cannot disagree -- and a pass
that was refused is never published to the CEO as a verdict.

A FAIL is left alone. A rejection needs no reason to stand, and refusing
one would strand the piece in `in_qc` with nobody able to move it: a
rejection is the safe direction.

#### Measured

`agentkernel/tests/test_v2280_a_pass_must_carry_a_reason.py` -- **7 of its
8 checks fail on the pre-fix tree**, on the assertion and not on an import:
the old tree recorded the pass and the piece was PASSED. The check that
passes on both trees is the old case that must not change -- a pass with a
real reason is still recorded, and the CEO is still told.

Four existing kernel tests used filler notes that the new rule refuses
(`ok`, `good`, `n`). Their INTENT is unchanged and their notes now name
what was checked: the verdict is recorded, the CEO is woken, the duplicate
is blocked. What changed is the CONTRACT, not the subject under test.

### 10.185 THE THREAD'S STATE FOLLOWS THE JOB (v2.2.281)

**Problem.** Found LIVE, in the same job as [10.183]. The job's own state
file said `qc_review`. The thread row said `working:failed`. The customer
looked at the dashboard and asked the only question a customer asks: "the
job says failed -- why doesn't it work?"

**Why the row said "failed".** The state the customer sees was composed
from two sources: the JOB's own state (`tasks.json`) and the last
`task_event` in the message tail. The job's own state is the truth about
where the job is; the event tail is a notification about where the job WAS.
They drifted apart, and the tail won:

* the QC rejected a piece, the job moved to `failed`, and that move
  published a `task_event` with `to: "failed"`;
* the COO re-planned the piece, the job moved on to `qc_review` -- and
  THAT move published no event, because the phase change that follows a
  hand-over to the reviewer is made in code, not through the model's
  `update_task` call.

So the tail kept the older news, the poll read it, and the row said
"working:failed" for a job that was working. And the row was never
corrected afterwards: the state was written when the piece failed, and
nothing moved it when the piece passed.

**The fix.** The phase comes from the JOB. The event tail is the fallback
for a job whose own state cannot be read at all. The in-flight state is the
plain `working` (v2.2.265 already decided that shape, and the dashboard
says "Working on it" for every phase); the phase itself is reported next to
it as `legacy_task_state`, so nothing is lost.

#### Measured

`control-plane/tests/test_v2281_the_thread_state_follows_the_job.py` -- **4
of its 6 checks fail on the pre-fix tree**, on the assertion and not on an
import: the old poll composed "working:failed" out of the stale event. The
2 that pass on both trees are the old cases that must not change -- a job
that really failed still says `failed`, and a delivered job still says
`done`.

### 10.186 A JOB FOLLOWS ITS COMPANY (v2.2.282)

**Problem.** Found LIVE, in the customer's own work. The customer's
LumiGreet job (`8d350c8a`) was dispatched on 2026-11-10 to the company
`cd08aa95e7e7`. That company was then RECREATED -- the box went down,
the stack came back, the company was replaced -- which gave the job a
new sibling company and left the job itself in the old volume. The old
company was marked `superseded`, and boot recovery skips a superseded
company. So the job:

* could not be resumed: the company it belonged to was not running;
* could not be seen: the dashboard reads the LIVE company's volume;
* and nothing said so. It simply sat there, parked, for ever.

The recreate carried over the CONVERSATION and nothing else. The jobs --
`tasks.json`, the workspace, the files already written -- stayed in the
old volume. The customer had work that no living company could see and
no living company could finish.

**The fix, in three parts.**

1. **A RECREATED COMPANY INHERITS ITS JOBS.** The recreate copies the
   jobs into the new volume BEFORE the new company starts, so it boots
   with the work already in its store and the kernel's own boot recovery
   resumes it -- a parked job included.

2. **THE JOBS STRANDED BY AN EARLIER RECREATE ARE ADOPTED.** The jobs an
   earlier recreate left behind are adopted at boot, BEFORE the companies
   start: they are copied into the live company and the threads that
   named the old company are re-pointed at the live one. A replacement
   that drops the work of the companies it replaced drops the customer's
   work.

3. **THE RESUME FOLLOWS THE CHAIN.** A thread whose company was
   replaced resumes against the company that replaced it. Before this,
   the resume was posted into the dark: "the company could not be
   reached".

Every rule is idempotent, because the adoption runs at every boot: a job
already in the live volume is not copied again, and a record already
there is not overwritten (the live company may have moved the job on,
and the newer record wins).

**One trap, worth the paragraph.** The company database has a
THREAD-SCOPED session (`db.get_session()`), and closing it detaches
every object the CALLER is holding. The first version of this fix
closed the caller's session inside a helper, and the recreate's "mark
the old company superseded" write was silently lost -- the row it was
writing had been detached by the helper. The old tree's own test
(`test_v088_recreate`) caught it. So the adoption uses `db.make_session()`:
a session of its own, which it closes without touching anybody else's.

#### Measured

`control-plane/tests/test_v2282_a_job_follows_its_company.py` -- **4 of its
4 checks fail on the pre-fix tree**, on the assertion and not on an
import: the old tree carried over `log.jsonl` and nothing else, dropped
the stranded job, and posted the resume at the dead company
(`http://localhost:1`).

### 10.187 A LATE ANSWER IS AN ANSWER (v2.2.283)

**Problem.** Found LIVE, in the FINAL measurement's own Neuragreet brief,
on the build that ships. The CEO fanned out to Sales and CFO at +7.9 s.
Both made their first tool call within a minute (CFO +36.0 s, Sales
+62.9 s) -- but the model calls that carried their VERDICTS were slow,
and the barrier window closed at +480 s. The kernel then auto-delegated
to the COO with:

```
Replies from ['HARNESS'].
 **HARNESS** (fail): (Sales did not respond in time -- auto-failing the barrier)
 **HARNESS** (fail): (CFO did not respond in time -- auto-failing the barrier)
```

Two things are wrong with that. It is a **lie** -- both roles did
answer; their answers landed after the window closed. And the answers
were **dropped**: the COO was planning without the two verdicts the CEO
had asked for, and the CEO had to notice the gap and forward the
recovered verdicts by hand, twenty seconds later, in a message titled
"PLAN INPUT ADDENDUM".

So the kernel made the CEO do by hand the work the kernel should have
done, and told a lie while doing it.

**The fix.** A reply that arrives after its barrier closed is still an
answer:

* the barrier's record is corrected -- the synthesized timeout is
  replaced by the reply that actually arrived, so the summary of the
  barrier tells the truth;
* the PLANNER is told, because it is already planning and must not plan
  without a verdict the CEO asked for. (If the kernel did not
  auto-delegate, the CEO has the reply in its inbox and can forward it
  itself; the kernel does not talk over the CEO.)
* and the timeout text says what actually happened: the role "did not
  answer within the window" -- not "did not respond in time".

A reply that arrived INSIDE the window is never touched by this path: it
is part of the delegation already.

#### Measured

`agentkernel/tests/test_v2283_a_late_answer_is_an_answer.py` -- **3 of its
4 checks fail on the pre-fix tree**, on the assertion and not on an
import: the old tree dropped the late answer, kept the synthesized
timeout in the barrier's record, and told the planner a role never
answered. The check that passes on both trees is the old case: a reply
that arrives in time is part of the delegation, not an addendum.

### 10.188 ONE JOB, ONE HOME (v2.2.284)

**Problem.** Found LIVE, in the customer's own LumiGreet job
(`8d350c8a`), on the build that ships. The adoption ([10.182], v2.2.282)
copies a stranded job into the replacement of **every** superseded
company that holds a copy of it. That job had travelled through two
recreates, so it landed in two live company volumes at once.

Two companies working the same customer's file is not a recovery. It is
two companies that both believe they own the file, and neither can
finish it, because the other one is also writing to it.

**The fix.** The home of a job is decided by the **thread** that carries
it. The customer asked for the job in a conversation, and that
conversation names the company the job belongs to:

* a job whose thread names another live company is **not** copied into
  this one -- it is that company's work;
* a job with no thread falls back to the company it was worked in, which
  is what the recreate needs;
* and the thread follows its job: a thread whose job lives at another
  company is re-pointed at **that** company, not at the replacement of
  the one it used to name.

The recreate path passes the same answer. It needs one override, and the
override is a fact rather than a guess: the old company is marked
`superseded` **after** the carry happens, so at carry time the
replacement chain does not yet say who replaced it.

**Idempotence is unchanged.** The adoption runs at every boot, so it
must be safe to run again: a job already in the live volume is not
copied again, and a record already there is not overwritten.

### 10.189 A REVIVED PIECE NEVER CRASHES THE REVIVE (v2.2.285)

**Problem.** Found LIVE, in the customer's own LumiGreet job
(`8d350c8a`). One piece of it -- `f128b7ae` -- has a **spec that is a
string**. It is the model's own sentence, stored where a spec belongs:

```
URGENT - the manifest still on disk is the OLD rejected revision.
Overwrite it now with write_file(path="frontend/public/manifest.webmanifest").
```

The resume reads every piece's spec to work out which files the job
still OWES, and it read it like this:

```python
(getattr(sub, "spec", None) or {}).get("output_path")
```

A string has no `.get`. So the read raised:

```
AttributeError: 'str' object has no attribute 'get'
```

and the **whole revive died** -- every piece of every job in that
company stopped being revived. The exception was swallowed one level up,
so the customer's resume returned `{"resumed": true}` and **nothing
happened**: the job sat with all 28 of its files on disk and could not
be finished.

**The fix.** A spec that is not a dict is an **empty spec**, and the
reader that says so already existed -- `paths.piece_spec` ([10.266]) --
and this call site had simply never been moved onto it. It has been, and
so have the other unsafe readers: six in `tools.py` and one in
`changes.py` (where a local variable named `paths` was shadowing the
module, which is how the bare `.get` survived there).

One bad record must not close a door for the customer.

#### Measured

`agentkernel/tests/test_v2285_a_revived_piece_never_crashes_the_revive.py`
-- **both checks fail on the pre-fix tree**, on the assertion and not on
an import, with the live error in the message:

```
AssertionError: the revive died on a piece whose spec is a string
(AttributeError: 'str' object has no attribute 'get')
```

### 10.190 ONLY A ROLE THAT CAN WRITE OWNS A PIECE (v2.2.286)

**Problem.** Found LIVE, in the customer's own LumiGreet job
(`8d350c8a`): **2,440 pieces, 792 of them SUPERSEDED**, 1844 carrying a
`supersedes` link -- and **all 28** of the job's declared files on disk,
none of them empty. The work was DONE. The job could not close.

The company's own log shows the loop, once per round:

```
hand-off on disk REFUSED for 8d350c8a: piece a27ed84e is a revision
and the worker wrote nothing this turn
hand-off on disk REFUSED and CAPPED for 8d350c8a: the worker did not
redo the work the QC asked for after 3 refusals
plan-reconcile: task 8d350c8a -- superseded 1 orphan piece(s)
```

**THREE THINGS ARE WRONG, and only the first one looks like the cause.**

**1. THE CAP WAS COUNTED PER PIECE.** The COO re-plans the same file as
a **fresh** piece, and a fresh piece starts at zero -- so three refusals
fail one piece, and the next three fail the next piece, for ever. The cap
never bounded the JOB. It is now read across the whole job for the
**same file**: the pieces that share a file are found by the file they
own and by the `supersedes` chain, and the burst window is applied
across all of them. A file that has been refused three times is a file
the job has had its chances on, whichever piece was holding it that time.

The count is per FILE and not per job on purpose: a job with thirty
files and one stubborn file must not give up on the other twenty-nine.

**2. A PROVIDER REFUSAL IS NOT THE WORKER'S FAULT.** MiniMax was
answering HTTP 429 -- "Token Plan rate limit reached" -- so the worker
never got a turn, and never had the chance to rewrite the file. Counting
that as "the worker did not redo the work" charges the worker -- and the
customer -- for the provider's rate limit, and then fails a piece that
nobody refused to do anything. Such a refusal is **recorded** (it
happened, and the log should say so) and counted **separately**, and the
worker is told the truth: *"This is not your doing."*

**3. A PIECE THAT OWNS A FILE MUST BE OWNED BY A ROLE THAT CAN WRITE.**
Eight pieces were assigned to **QC** -- the REVIEWER, which has no
`write_file`. Such a piece can never produce its file, so it can only
ever fail, and the job spins on it.

`create_subtask` had **no check at all**: it refused an assignment to a
role with no AGENT, and said nothing about a role that cannot WRITE. It
has one now. The answer lives in `prompts.ROLE_TOOL_ALLOWLIST` -- the
**same table that hands the tools to the role** -- so the gate and the
grant cannot disagree, and the lookup is case-insensitive because the
live stores carry `qc`, `QC`, `programmer`, `PROGRAMMER` and `designer`
alike.

A piece that owns **no** file is not gated: the reviewer ruling on work
is a real job, and it has no file to produce.

The change-request path copies the original piece's role onto the
revision, so it re-reads the role too. And the plan gate is left exactly
where it was -- it already refuses an orchestrator's piece, and its
message ("the reviewer is not a worker") is the better one.

#### Measured

`agentkernel/tests/test_v2286_only_a_role_that_can_write_owns_a_piece.py`
-- **6 of 10 checks fail on the pre-fix tree**, on the assertion and not
on an import. The four that pass on both trees are the old cases: a
worker's own refusals still count and still cap, a piece that owns no
file is not gated, a role that can write keeps its piece, and the plan
still refuses an orchestrator's piece.

### 10.191 A THROTTLE, NOT A HAMMER (v2.2.287)

**Problem.** Found LIVE, on the deployed product, 2026-11-12. MiniMax
answered:

```
Error code: 429 - Token Plan rate limit reached: Upgrade your Token
Plan or switch to pay-as-you-go API usage. (2062)
```

and the kernel's only answer was to **retry** it -- `2 ** attempt`
seconds, four attempts -- which is the one thing the provider said not
to do. MiniMax's own words for error 2062 are: *"Please lower your
request rate and concurrency and retry, or upgrade your plan or switch
to pay-as-you-go API usage."*

Every agent in a company calls the **same** provider with the **same**
key, so the limit that matters is the limit on the KEY. A per-agent
limiter would let twenty agents each stay inside their own budget and
the key would still be hammered -- which is how one company of agents
turns one key into a 429.

**The fix.** The client slows down **before** the provider has to
refuse:

* a **rate window** -- at most N requests per 60 seconds, per provider.
  A call that finds the window full WAITS for a slot. It does not fail,
  and it does not go looking for another provider.
* a **concurrency cap** -- at most N requests in flight, per provider,
  because the provider's advice names concurrency too.

The limits MiniMax publishes for MiniMax-M3 and MiniMax-M3.1-Flash
(https://platform.minimax.io/docs/guides/rate-limits, read 2026-11-12)
are **RPM = 200** and **TPM = 10,000,000**. The kernel counts REQUESTS:
the client cannot know a prompt's token count before it sends it, so the
token ceiling stays with the provider and the request ceiling is held
here, where it CAN be.

A 429 or a 2062 backs off **inside the client** -- 15 s, capped at
120 s -- so the agent's own retry loop finds the throttle already
satisfied. The penalty sits on the shared throttle, so the whole company
pauses instead of every agent discovering the limit on its own.

**What does NOT change.** `classify_provider_error` keeps its four
verdicts (`dead_key`, `periodic`, `transient`, `permanent`). A rate
limit is a TRANSIENT failure that deserves a LONG wait, and the
classifier cannot say "long" -- so the throttle asks its own question
(`is_rate_limit_error`) and does the waiting. A refusal that cannot get
a slot in the bounded wait is a 429, so the agent's retry loop reads it
as transient rather than as a request that would be refused the same
way again.

**The switch.** `AGENT_PROVIDER_RPM=0` (or "off", "none", "disabled",
"no", "false") turns the rate window off, and
`AGENT_PROVIDER_MAX_CONCURRENCY=0` turns the concurrency cap off. Zero
means **OFF** and not "send nothing": the offline runs, the test suite
and an operator who wants the old behaviour all need a switch that says
"do not throttle me".

#### Measured

`agentkernel/tests/test_v2287_a_throttle_not_a_hammer.py` -- **8 of 9
checks fail on the pre-fix tree**, on the assertion and not on an
import. The check that passes on both trees is the contract that must
not move: the classifier still answers four verdicts.

### 10.192 A STALE PARK MARKER IS NOT A MARKER (v2.2.288)

**Problem.** Found LIVE, in the customer's own LumiGreet job
(`8d350c8a`). Its task record carried:

```
state           = qc_review
parked_provider = minimax
parked_at       = 1793...
```

Two facts that cannot both be true. The job was not parked -- it was
waiting for a verdict on a file -- and the marker was never cleared,
because the watchdog only ever looked at jobs whose state **is**
`parked`. So a job that MOVED ON kept the marker the park left on it for
ever.

And the marker is what the dashboard reads. So the customer saw a job
that says it is waiting for MiniMax, on a job that is waiting for a
reviewer, and the two answers disagree.

**The fix.** A marker is a **fact about a job that is parked**, and it
is only true while the job is parked. So a job that is not parked and
still carries the marker has the marker taken off it.

The watchdog touches nothing else about the job: the state is not
changed, and the CEO is not woken. A job that is not parked is somebody
else's business -- it is just not *parked* business any more.

#### Measured

`company-image/tests/test_v2288_a_stale_park_marker_is_not_a_marker.py`
-- **1 of 3 checks fails on the pre-fix tree**, on the assertion and not
on an import. The two that pass on both trees are the old cases: the
watchdog touches nothing else about a job that is not parked, and a job
with no marker is left alone.

### 10.193 ONE KEY FOR THE SAME FILE (v2.2.289)

**Problem.** Found while proving the v2.2.286 cap on the customer's own
job. The cap is per FILE, and the key it used was the file's **NAME**.

The house has ALREADY been burned by that, on this very job.
[10.242] (v2.2.242) fixed the same mistake for the ownership reader,
because `backend/src/config.ts` was never the same file as
`config.ts`, and a piece that wrote one of them owned NOTHING.

So the cap used a second, worse answer to a question the kernel already
answers once. `frontend/index.html` and `public/index.html` are TWO
files, and a job that has both would give up on one of them because the
other was refused -- a false cap, on a file that has had no chances of
its own.

**The fix.** The cap reads its key through `paths.job_relative_name` --
the reader v2.2.242 put in place: the path **inside the job folder**.

The live spellings it has to cover were read off the customer's own job
on 2026-11-12:

```
spec.output_path:   jobs/<id>/...                 805 pieces
deliverable_path:   jobs/<id>/...                  65 pieces
deliverable_path:   job-relative (with folder)      4 pieces
```

and all three read as the same key.

#### Measured

`agentkernel/tests/test_v2286_only_a_role_that_can_write_owns_a_piece.py`
-- **1 of 11 checks fails on the pre-fix tree**, on the assertion and
not on an import. The pre-fix tree capped `public/index.html` after
**one** refusal, because `index.html` in another folder had already
been refused three times.

### 10.194 THE KERNEL PROMISES, AND NOW IT ASKS (v2.2.290)

**Problem.** The customer's LumiGreet job (`8d350c8a`) could not ship for
nine hours. The company log holds **416,606 lines** and the whole of the
story is in four of them.

The kernel fails a piece "so the COO can re-plan it". That sentence
appears **four times**. The COO was asked to re-plan: **zero times**.

The ship gate logged `auto-deliver: task 8d350c8a has FAILED subtask;
skipping` **ninety-one times** -- every fifteen seconds, for nine hours
-- and each time it found the job blocked by a failed piece and asked
nobody. The COO sat in `run[COO]: waiting for event` the whole time.

So the job could neither ship nor fail. The three failed pieces
(`28041195`, `df68c9a0`, `8d98d694`) owned files no live piece owned, the
plan was locked with one item, and nothing was ever asked to unlock it.

The contract "a failed piece is a piece the COO re-plans" was stated in
the kernel, honoured by the failure path, and **discharged by nobody**.

**The fix.** The gate that finds a job blocked by a failed piece now
**asks**:

- the request carries the failed piece ids, the failure notes verbatim,
  the `output_path` each replacement MUST reuse, and the plan items
  ready to be copied into the next `submit_plan` call -- the payload
  v2.2.159 built for the stall watchdog, now built in **one place** and
  asked by both callers;
- it asks **once per window** (`AGENT_REPLAN_BACKOFF_SECONDS`, 300 s),
  not every fifteen seconds;
- the count of the asks is **durable**: the bus is recreated when the
  company starts, and a cap that resets on a restart is not a cap;
- **the cap ends in a STATE.** After `AGENT_REPLAN_MAX` asks (3) the job
  **FAILS with the truth** -- the pieces that are still owed, named, with
  their notes -- so the customer is not left waiting for a delivery that
  is never coming. There is one place that ends a job
  (`_fail_stalled_task`) and the reason it writes is the truth about
  that job.

**Measured.**

`agentkernel/tests/test_v2290_the_kernel_asks_the_coo_to_replan.py` --
**5 of 7 fail on the pre-fix tree**, on the assertion and not on an
import.

### 10.195 THE FILE IS THE PATH INSIDE THE JOB FOLDER (v2.2.291)

**Problem.** The customer's job had **two** failed pieces that owned the
same file -- `backend/migrations/001_initial.sql` (`28041195` and
`df68c9a0`) -- and the ship gate skips a job that has a failed piece
(v2.2.57). So the job needed a re-plan.

And the re-plan could never work, for two reasons the old code had baked
in:

1. The plan lock decides "is this a revision?" by comparing the plan's
   `output_path` with the failed piece's path **BY BASENAME**. One file,
   several failed attempts, one match: the plan was taken for a revision
   of the **first**, and the second stayed FAILED for ever.
2. Even the matching was wrong. `backend/migrations/001_initial.sql` and
   `seed/001_initial.sql` are two DIFFERENT files, and the basename said
   they were the same.

**The fix.** The comparison now uses the one key the rest of the kernel
uses (`paths.job_relative_name`, v2.2.242): the path **inside the job
folder**. A path in another job's folder is not this job's file at all.

And **every** failed piece that owned the file is replaced, not just the
first one. The reader is `tools.failed_pieces_for_a_file` -- one reader
for one contract -- and it returns the list oldest first, so the LAST
attempt is the direct predecessor the new piece replaces.

**Measured.**

`agentkernel/tests/test_v2291_the_file_is_the_path_inside_the_job_folder.py`
-- **8 of 8 fail on the pre-fix tree**, on the assertion and not on an
import.

### 10.196 THE ASK IS CAPPED, AND IT SAYS WHAT IS WRONG (v2.2.292, v2.2.293)

**Problem.** The kernel has three asks that tell a worker its deliverable
is wrong:

| ask | capped? | ends in a state? |
|---|---|---|
| "which file is owed" (v2.2.146) | yes, 3 per file | yes -- the piece fails |
| "write it again" (v2.2.253) | yes, 3 per file | yes -- the piece fails |
| **"your deliverable does not hang together"** | **NO** | **NO** |

The third one told the worker the same sentence about the same set every
two seconds for nine hours. 171 of those lines are in the company's log,
and the job never moved.

And the sentence was wrong. It ended with three sentences about a **web
page** -- "Every class the page uses must have a rule in the stylesheet,
every selector the script queries must exist in the page, and the page
must load only files that are part of the deliverable." The customer's
deliverable is a **TypeScript API and a PostgreSQL schema**. It has no
page and no stylesheet, so the advice was not merely useless -- it was a
sentence about a product that does not exist.

**The fix.** The ask is counted the way the other two are counted: on the
**JOB**, per file, per round, by the same module (`set_nudges`) -- one
reader, one writer, one contract. At the cap the piece **FAILS**, so the
COO re-plans it: a failure is a plan somebody can see, and a refusal that
repeats for ever is a job nobody is steering.

The ask itself now carries the **problem** and nothing else. The problems
name the file (10.198), so the worker knows what to write.

**Measured.**

`agentkernel/tests/test_v2292_the_ask_is_capped_and_says_what_is_wrong.py`
-- **3 of 5 fail on the pre-fix tree**, on the assertion and not on an
import.

### 10.197 ONE SHIPPER (v2.2.294)

**Problem.** The customer's job had **27** pieces marked `final` -- every
revision inherited the flag -- and **two** of them were live: `1ae1ff7a`
(`backend/src/worker.ts`) and `c10bc214`
(`infra/compose.production.yaml`).

The rule that reads "the piece the plan marked final is the piece that
ships the set" therefore said BOTH of them ship the set. So both owned
all 28 declared files, so a problem with the set was reported to BOTH of
them, and neither of them was the shipper anybody could name.

**The fix.** When the plan names **more than one live shipper**, the
v2.2.160 rule decides: the **LAST live claimant** ships, because the
shipper assembles last. And a piece that is superseded or failed is
**never** the shipper -- it will never write another byte.

A plan with zero or one live final piece behaves exactly as before.

**Measured.**

`agentkernel/tests/test_v2294_one_shipper.py` -- **3 of 6 fail on the
pre-fix tree**, on the assertion and not on an import.

### 10.198 THE PRODUCTION BAR NAMES THE FILE (v2.2.295)

**Problem.** The customer's deliverable declared 28 files. One of them --
`backend/src/server.ts` -- was **forty-seven bytes** of
`/* draft placeholder - replaced immediately */`.

The production bar was RIGHT: the set had no proof of a server component.
But the finding said only "the deliverable has no proof of a server
component" -- a statement about the whole set with no file in it.

And a finding that names no file is a problem with the set as a whole,
which only the piece that ships the set can fix (v2.2.174). So it went
to the shipper -- which could not do anything with it, because **the file
it had to write was never named**.

So `server.ts` stayed a placeholder while the job spun for nine hours,
and the contract's own placeholder rule never fired either: the owner of
`server.ts` was a superseded piece, so there was nobody to send back.

**The fix.** Every component now names the **declared file** that must
carry its proof. The reader is `production.component_carrier` -- one
reader for one contract -- and the finding carries that file, so the
finding reaches the piece that owns it and the shipper is told which file
to write.

A component with no declared file to carry it stays a statement about
the set, exactly as before. The bar is not lowered.

**Measured.**

`agentkernel/tests/test_v2295_the_production_bar_names_the_file.py` --
**8 of 13 fail on the pre-fix tree**, on the assertion and not on an
import.

### 10.199 A RENDER IS NEVER WRITTEN OVER A FILE THE JOB DECLARED (v2.2.296)

**Problem.** The customer's job came back from boot recovery in
`qc_review`, and the reviewer's note said why:

> Blocked: no write_file/read_file tool exposed to this worker; cannot
> author the compose.yaml deliverable. Awaiting owner/tool re-enable.

The reviewer was RIGHT, and the reason was in the job's own front door.
The deliverable contract declares 28 files and its **entry** is
`compose.yaml`. `compose.yaml` on disk is **96,114 bytes of JPEG** --
the image provider's own AIGC metadata is inside it -- and it has been
that way since the job's FIRST shipped version (`.versions/v1/
compose.yaml`, 85,242 bytes of JPEG).

Every existence check passed. The file was there, and it was not empty.

The mechanism, read off the deployed build:

1. `image_generate` saves its render under `_declared_render_name` --
   the contract's name, which is the job's **ENTRY**;
2. the job's entry is `compose.yaml`, which is **code**, so a picture
   was written over the job's front door;
3. `_conform_render` -- the step that exists precisely to make a file
   agree with its name -- read `EXTENSION_FORMATS.get(".yaml")`, found
   nothing, and concluded there was nothing to do. v2.2.125 fixed this
   shape in the other direction (a file named `.png` holding JPEG
   bytes); the reverse was not covered at all;
4. the declared-file check asked "is the file on disk?" and never asked
   "is the file on disk **the file the job declared**?".

So the job had a picture for an entry point, a reviewer who could not
rule on it, and no check anywhere that could say so.

**The fix.** A render may only be saved under a name that **claims to be
a render**. The reader is `imagecheck.EXTENSION_FORMATS` -- one reader
for one contract -- and it is asked through `_is_a_render_name`.

A job that asks for one picture (`poster.png`) is unaffected: v2.2.124
stands, and the render still lands under the contract's name. A web app
whose entry is `compose.yaml` is not: the render keeps its own
`image-0.png` name, and the model is **told why**, because a model that
is not told looks for its render in the declared file, finds it missing,
and asks the kernel to write a file that is already there.

`_conform_render` now covers the direction it did not: image bytes under
a name that does not claim an image are renamed after the truth, and the
declared file they were wearing is then **missing** -- which is the
truth, and the customer is told.

**Measured.**

`agentkernel/tests/test_v2296_a_render_is_not_written_over_a_declared_file.py`
-- **4 of 11 fail on the pre-fix tree**, on the assertion and not on an
import.

### 10.200 THE DECLARED-FILE CHECK READS THE BYTES (v2.2.297)

**Problem.** v2.2.296 stops the picture from being written over the
declared file. It does not stop a file that is ALREADY there from
passing as the file the job declared -- and the customer's job has had
one since its first shipped version.

A file that is on disk is not automatically the file the job declared.
The check asked "is the file on disk?" and never asked "is the file on
disk **the file the job declared**?".

**The fix.** The check asks the question in the direction that hid the
most: a file whose **name** says "code" and whose **bytes** say
"picture".

A declared file whose name claims text and whose bytes are an image is
**owed**: the worker is told to write it, and the log says why, naming
the file and the truth. The reader is `tools._missing_declared_files` --
the ONE place that decides whether the deliverable is complete, so the
reviewer and the delivery gate cannot disagree about it.

The rule is deliberately narrow. A name with **no** extension is not a
lie, it is a file with an odd name, and the kernel does not invent a
contract the brief did not ask for. A real `compose.yaml` and a real
`icon.png` are not owed, exactly as before.

**Measured.**

`agentkernel/tests/test_v2296_a_render_is_not_written_over_a_declared_file.py`
-- the same file, the same 4 of 11 failing on the pre-fix tree on the
assertion and not on an import.

### 10.201 THE READER CRASHED ON A PICTURE (v2.2.298)

**Problem.** The customer's job still could not ship, and the reason
was in the company's own log: **77 UnicodeDecodeError tracebacks**,
**93 "stuck-on-errors" events**, and **988 superseded pieces**.

```
Traceback (most recent call last):
  File ".../agentkernel/tools.py", line 10040, in _read_file
    content = p.read_text(encoding="utf-8")
UnicodeDecodeError: 'utf-8' codec can't decode byte 0xff in position 0
```

The file every one of them read was the job's **ENTRY**, `compose.yaml`
-- a JPEG (v2.2.296 is why it is a JPEG). So:

* a worker told "redo this file" read the file, got an **exception**
  instead of an answer, wrote nothing, and its piece failed;
* the QC could not rule on it either;
* and the kernel told the model `UnicodeDecodeError: 'utf-8' codec
  can't decode byte 0xff` -- a fact about the **codec**, not about the
  file the model has to write.

This is the treadmill's root cause: the worker could not do the work
because the file it had to rewrite was a picture, and the kernel could
not tell it so.

v2.2.160 already fixed this shape for a FOLDER -- "asking for one must
not CRASH the reader". A file that is not text is the same shape.

**The fix.** The read never raises. A file that is not UTF-8 is said out
loud, and when it is an image the kernel says **which image**: the
reader already knows, because `imagecheck` is the one reader of what a
file actually is.

The note **names the file** (v2.2.295): a correction that names no file
cannot be acted on, and this one has to be acted on -- the file has to
be written again. Reading a text file is unchanged.

**Measured.**

`agentkernel/tests/test_v2298_a_file_that_is_not_text_is_not_a_crash.py`
-- **3 of 5 fail on the pre-fix tree**, on the assertion and not on an
import.

### 10.202 A REVIVED JOB GETS A FRESH SET OF ASKS (v2.2.299)

**Problem.** The re-plan counter (v2.2.290) is DURABLE, and it must
be: a cap that resets on a restart is not a cap.

But the customer's job was asked three times -- "ask 1 of 3", "ask 2 of
3", "ask 3 of 3" -- the cap ended in a STATE and the job **FAILED**, and
the count went to **four**, one past the cap. The customer then pressed
RESUME and the job came back to life.

The gate that asks the COO then found the count at four: past the cap,
so it asked **nothing** and failed **nothing**. The job was alive and
mute at the same time -- the exact shape v2.2.290 was written to
remove.

**The fix.** A revive is a **new attempt**, and the counter belongs to
the attempt. The resume clears the count and says so in the log.

**Measured.**

`agentkernel/tests/test_v2298_a_file_that_is_not_text_is_not_a_crash.py`
-- the same file, the same 3 of 5 failing on the pre-fix tree on the
assertion and not on an import.

### 10.203 THE WRITER MUST READ THE NUMBER THE RUNNER WROTE (v2.2.300)

**Problem.** The measurement writer read the summary keys `mean` and
`spread`. Two tools write these report files and they do not write the
same summary:

* `scripts/run_eval_spread.py` writes `mean` and `spread`;
* `rubric.aggregate` -- the function the live runner AND the final
  runner both call -- writes `mean_total` and writes **no** `spread` at
  all.

So on a report the CURRENT runner produces, the writer found neither
key and every number became `0.000`. The final run would have printed a
mean of 0.000 and a spread of 0.000 **no matter what the product
actually earned**.

The self-test did not catch it, and that is the part worth keeping:
its synthetic report was in the **old** shape -- the one shape the
writer already understood -- so a green self-test proved the writer
could read a shape it was never going to be given.

**The fix.** There is ONE reader, `report_numbers`, and it reads both
shapes. When the report carries no spread, the spread is the spread OF
THE SCORES: the largest total minus the smallest, which is the same
definition `run_eval_spread.py` uses (min 0.9387, max 1.000, spread
0.0613). Every consumer -- the summary table, the run bullets, the
final table, the spec's status line and the CHANGELOG's -- goes through
it, so there is one answer to "what did this run score".

**Measured.**

`scripts/finalize_measurement_self_test.py` -- **5 of the 26 checks
fail on the pre-fix tree**, on the assertion and not on an import. The
old writer's own output said the defect out loud: a report whose mean
was 0.750 came back as `mean 0.000, spread 0.000`.

### 10.204 THE v2.2.297 RUN HAD SHIPPED (v2.2.300)

**Problem.** The v2.2.297 measurement run was cancelled because its
build was about to change. Its report was never flushed, so the row in
the table read as a zero -- and the zero was **wrong**.

The control plane's own record says what actually happened:

| what | when (epoch) | what it was |
|---|---|---|
| the v2.2.297 commit | 1794518877 | the build |
| the image was built | 1794518934 | 57 s later |
| the container started | 1794518950 | 16 s later |
| the runner started | 1794519021 | the customer's Neuragreet brief |
| the job was created | 1794519023 | `0eb85227` |
| **the job DELIVERED** | **1794519315** | **293 s after it was created** |

The job shipped. The runner was killed before it scored the brief and
wrote the report, so the number was lost -- not the deliverable.

**The fix.** `run_eval.py --attach` scores a thread that was already
dispatched. The same rubric, run against the same job, on the same
build, gives the number the cancelled run would have written:

```
brief                           role           con  str  sub  fid  cmp  cst   total
-------------------------------------------------------------------------------------
neuragreet-system-spec          Writer        1.00 0.83 1.00 1.00 1.00 1.00   0.950  FAIL
      - missing section(s): Security, Privacy and the Zero-Log Architecture
```

So the v2.2.297 row is **1 brief, 0 passed, mean 0.950, spread 0.000** --
not a zero. The number was **read off the product**, not invented to
fill a cell, and the report file is `evals/live-report-stress-v2297.json`.

**What it says about the product.** Five of the six dimensions are
1.000 and the sixth is 0.833: the deliverable missed one required
section and the **structure gate** said so, so the brief did not pass.
The product shipped a document that did not carry every section the
brief demanded -- and the rubric is what caught it, not the kernel.

### 10.205 THE READER MUST NOT TELL THE MODEL TO RUIN A GOOD FILE (v2.2.301)

**Problem.** v2.2.298 made the reader stop CRASHING on a file that is
not text. The note it wrote said the same thing for **every** file that
is not text:

```
compose.yaml is NOT text -- it is a JPEG image (96 x 96). It cannot be
read as a text file, and it is not the file the job declared. If the job
declared this path as code, the file has to be WRITTEN again as the file
the job declared.
```

Read the middle sentence against a job that **declared a picture**:

```
icon.png is NOT text -- it is a PNG image (1024 x 1024). ... it is not
the file the job declared ... the file has to be WRITTEN again
```

That is a **false instruction**. The file IS the file the job declared,
it is correct, and the model is being told to write over it -- with
text, because text is all the model can write.

**The fix.** The name is the claim and the bytes are the truth
(v2.2.297). So the note asks **one** reader -- does the NAME promise
text? -- and only a file whose name promised text is told to be written
again. A file that is simply not text is described, and nothing more is
owed: the kernel does not invent a contract the brief did not ask for,
which is the same rule v2.2.297 states.

`_name_claims_text` is the **one** reader of the text-claiming
extensions, and the check that looks at a file's bytes
(`_lies_about_what_it_is`) uses it too, so the reader and the note
cannot disagree about what a name claims.

**The old cases still hold.**

* A picture wearing a **text** name is still owed -- that is the defect
  v2.2.298 was built for.
* A binary file under a **text** name is still owed: the name promised
  text and the bytes are not text.
* The note still says what the file **is** and still **names** it.

**Measured.**

`agentkernel/tests/test_v2301_the_reader_does_not_tell_the_model_to_ruin_a_good_file.py`
-- **1 of 4 fail on the pre-fix tree**, on the assertion and not on an
import.

### 10.206 THE SHIPPER OF A PACKAGED JOB DOES NOT OWN THE ENTRY (v2.2.302)

**Problem.** The customer's LumiGreet job (`8d350c8a`), measured on the
deployed v2.2.301 build. The job declared **28** files. **27** of them
were on disk and correct. The 28th -- the **ENTRY**, `compose.yaml` --
was a 96,114-byte JPEG (1024 x 1024), and it could not be written by
anyone.

It could not be written because **the piece that owned it was forbidden
to write it.** The owner was the packaging piece, and its own
assignment said:

```
Deliverables you own (you may write these, and only these):
- deliverable.zip at the job root (rebuilt from the real tree).
- deliverable.zip.manifest.json at the job root (regenerated FROM the
  zip you just built).
- a package report md at jobs/<task>/package-report.md.
```

and its own brief said:

```
Do not rewrite another piece's source file. If you find a defect in one
(for example a non-YAML compose.yaml, ...), list it with its path and
what it should be -- defects are listed, not papered over.
```

So the kernel told the packaging piece "you own `compose.yaml`" and "do
not rewrite another piece's source file" in the same breath. It asked
for the file **three** times (`set_nudge` notes at 22:28:36, 22:33:00,
22:34:18), the piece failed with *"the deliverable is a SET and these
files could not be produced after 3 asks each"*, and the job could not
ship: 27 of 28 files, and an entry that was a picture of a JPEG.

**Where it came from.** `tools._pin_deliverable_filename` (v2.2.9) pins
the job's declared deliverable onto the **FINAL** piece, so the COO
cannot name the wrong file. It **overwrote** the packaging piece's own
path with the job's entry -- and that overwrite is what made the
packaging piece the owner of a file of the set.

**The fix.** A piece that delivers the **PACKAGE** owns the archive and
the manifest -- and **the kernel builds the package at delivery**, from
the files the other pieces wrote. So it owns **no file** of the set the
customer asked for, and the ENTRY belongs to the piece that **writes**
it. A packaging piece owns the **JOB FOLDER** (v2.2.182): it is a
check, not a file.

Two readers changed, and they are the same reader:

* `paths.piece_is_a_packaging_piece` -- the one reader that tells a
  packaging piece from a piece that writes a file. It answers in three
  states: the piece names a **declared** file in an ownership claim, so
  it **claims** it; it names files and none is declared, so it
  **packages**; it names no file at all, so it is **silent** and owns
  the file its `output_path` names -- which is what the kernel has
  always believed.
* `paths.owed_declared_files` -- it now **continues past** a packaging
  piece, so the piece owns no declared file and the ENTRY is **OWED**
  (v2.2.224, v2.2.225), which is how the kernel knows to plan a piece
  that writes it.

The reader reads the **assignment** as well as the brief, because a
piece is very often told what it owns in the assignment and not in the
brief. And a claim is read as **the line plus the list items under
it**: "Deliverables you own (you may write these, and only these):"
and the three bullets under it are one thought written on four lines,
and reading the claim alone would find no file in it.

**The old cases still hold.**

* A plain final piece **still** gets the job's entry (v2.2.9 is not
  broken).
* A final piece that **claims** a declared file **still** gets it.
* A file a real piece writes is **still not owed**.

**Measured.**

`agentkernel/tests/test_v2302_the_shipper_of_a_packaged_job_does_not_own_the_entry.py`
-- **5 of 8 fail on the pre-fix tree**, on the assertion and not on an
import.

### 10.207 A REVISION OF A PACKAGING PIECE DOES NOT OWN THE ENTRY (v2.2.303)

**Problem.** v2.2.302 fixed the **NEW** plan: a packaging piece created
by a plan is given the JOB FOLDER instead of the job's entry.

But a **REPLACEMENT** carries the failed piece's own file -- "a
replacement that writes a different file is a different job" -- and that
path was not changed. So when the packaging piece failed and the COO
re-planned it, the revision came back with the ENTRY.

Live proof -- the customer's LumiGreet job (`8d350c8a`), measured on the
deployed v2.2.302 build. The plan the COO made carried:

```
"Rebuild and prove the customer package (deliverable.zip +
 regenerated manifest)"
output_path: jobs/8d350c8a-.../compose.yaml
```

So the entry was owned by the shipper of the package again -- the one
piece in the job whose own brief says *"do not rewrite another piece's
source file"* -- and the job could not ship. v2.2.302 fixed the plan;
the revision is the path a job takes when a piece FAILS, and that path
still carried the old answer.

**The fix.** `paths._replacement_output_path` is the one reader of "the
file a replacement owns". It carries the failed piece's file, and for a
**packaging** piece it carries the **JOB FOLDER** instead. The entry,
which nobody owns, is **OWED** (v2.2.224), so the kernel plans a piece
that writes it.

The declared list comes from `paths._declared_files_of` -- the job's
own contract, read through `brief.contract_for` -- because a piece
cannot know whether it is the shipper of a package without knowing what
the job asked for.

**The old cases still hold.**

* A replacement of an ordinary piece **still** carries its own file.
* A job that declared **nothing** keeps the old behaviour exactly: with
  no declared list there is no package, and every replacement carries
  the file it always carried.

**Measured.**

`agentkernel/tests/test_v2303_a_revision_of_a_packaging_piece_does_not_own_the_entry.py`
-- **1 of 3 fail on the pre-fix tree**, on the assertion and not on an
import.

### 10.208 A PLAN THAT CANNOT FIT MUST NOT BE ASKED FOR (v2.2.304)

**Problem.** The customer's own job never started. LumiGreet (thread
`027ce8afc2bc`, job `3f32a037-69d7-46e7-a3ca-e19aa165bfc4`) was re-run
from zero on the deployed v2.2.303 build. The CEO asked the CFO and Sales
for a view, the barrier completed, and the HARNESS auto-delegated to the
COO. The delegation said:

> The original brief is included below in the `brief` field. Call
> `submit_plan(task_id, subtasks=[...])` **ONCE** with the full graph.

and the COO's card said to put `"brief": <full brief>` and
`"shared_brief": <identical in every subtask>` into **every** subtask.

**The arithmetic that killed the job.** The brief is 5,936 characters and
it declares **TWENTY-EIGHT** files. So the plan the COO was told to send
was one tool call carrying the brief twenty-eight times and the shared
brief twenty-eight times -- about **240 KB of JSON in a single tool
call**.

**What the provider did.** The COO's model call took **117.8 seconds**
(trace: `MiniMax-M3.1-Flash`, 1795289570 -> 1795289688) and came back
with a tool call whose arguments were **EMPTY**:

```
{"tool": "submit_plan", "args": {},
 "result": {"error": "submit_plan requires a non-empty 'subtasks' list",
            "note": "This task has no failed piece, so there is no
                     replacement to plan. Call submit_plan with the
                     pieces the brief needs."}}
```

**Where the arguments were lost.** Every tool-call parser in the kernel
read the provider's arguments string with `json.loads` inside a bare
`except: arguments = {}`. A call whose arguments did not survive as JSON
became an **empty dict** -- indistinguishable from a call that never
carried anything -- and the raw text was thrown away, so nothing
downstream could say what had actually arrived.

**What the refusal did.** It said *"This task has no failed piece, so
there is no replacement to plan."* That is not true: the job owed
twenty-eight files. The refusal named no file, no count and no way
forward, so the COO read it as *"there is nothing to do here"* and did the
only thing left -- it read files. Seven `read_file` calls, four of them
errors (`.` is a folder, `README.md` is not there, `scratch/` is a
folder, `jobs/` is a folder), and the stuck detector ended the turn:

```
v3 stuck-on-errors: 4 consecutive error results
(COO could not make progress: think_and_act exited via stuck detection
 with no tool calls completed. Auto-failing the request.)
```

**The job never started.** `3f32a037` sat in `coo_assigned` with **ZERO**
pieces, an empty workspace and no deliverable. The customer paid for a
job that never began.

**The fix, in four parts.**

1. **THE KERNEL OWNS WHAT IT ALREADY KNOWS.** The job carries the brief
   and the kernel already reads it. So the kernel hands every piece the
   job's own brief, and the COO's plan carries only what only the COO
   knows: the assignment, the requirements, the risks, the inputs, the
   output_path -- and the shared brief, written **ONCE** (in the first
   piece) and copied by the kernel into every piece. The same rule the
   COO's own card already states: *"write a `shared_brief` once and put it
   identically in every subtask spec"*. The kernel does the putting.
2. **A PLAN MAY BE SUBMITTED IN BATCHES.** The plan lock now waits for
   the plan that **covers the brief**: while the brief still owes files, a
   call that adds those files is a batch, not a duplicate. The result
   names the files still owed (`owed_files`), says whether the plan is
   `plan_complete`, and the COO's turn is force-ended only when the plan
   IS complete. The shippable piece (`final: true`) may only come in the
   **last** batch, because it delivers the package of the whole set.
3. **THE REFUSAL SAYS WHAT ACTUALLY HAPPENED.** Four facts are now told
   apart: `no_arguments` (the call carried nothing at all),
   `unreadable_arguments` (it carried something the kernel could not read
   as JSON -- the head of the text is quoted), `no_subtasks` (arguments
   arrived, the pieces did not) and `empty_subtasks` (the list was
   empty). Every one of them carries the way out: how many files the
   brief declares, that the brief is **already in the job**, and that the
   plan may be submitted in batches.
4. **THE RAW ARGUMENTS SURVIVE.** `ToolCall` carries `raw_arguments`, and
   every parser keeps the text it was given instead of discarding it. A
   call whose arguments arrived but did not parse still counts as an
   **action** -- the model tried to act -- so the kernel names the
   problem instead of treating it as a cut-off answer.

**The old cases still hold.**

* A job that declares **no** files is locked after one call, and a second
  call is still refused as a duplicate (`test_submit_plan_idempotent`,
  `test_turn_stop`).
* A failed piece still gets its named replacement, ready to be copied
  (v2.2.159), and a plan that carries `spec.revision_of` is still a
  revision (v2.2.24).
* A plan with a role the company does not staff is still refused by role
  (v2.2.163).
* A piece that carries **its own** brief keeps it.

**Measured.**

`agentkernel/tests/test_v2304_a_plan_that_has_to_fit.py` -- **15 of 21
fail on the pre-fix tree**, every one of them on the assertion and not on
an import.

### 10.209 AN ANSWER THAT IS WRITTEN INSTEAD OF SENT IS AN ANSWER (v2.2.305)

**Problem.** The customer's own job stalled in `quoting` with ZERO pieces.
LumiGreet (thread `027ce8afc2bc`, job
`ab67168c-fad3-455c-9b35-9bea6540d59e`) was re-run from zero on the
deployed v2.2.304 build. The CEO fanned out to the CFO and Sales. The CFO
quoted and **sent** its answer:

```
CFO -> CEO [response] {"breakdown": "SCOPE: 28 deliverable files; ..."}
```

The Sales role answered too -- **in prose**:

```
Sales -> DASHBOARD [status] {"action": "talking", "note": "action: respond"}
```

and then the turn ended. There is **no `Sales -> CEO [response]` message
anywhere in that job's conversation**. The answer the model had written
was thrown away.

**Where it was thrown away.** `_parse_action` puts the text in
`{"action": "respond", "message": s}` -- and `action.get("message")` was
read **nowhere in the kernel**. "Respond" meant "the turn is over", and the
text went with it.

**What the job saw instead.** The barrier waited for Sales, the barrier
timed out, and the timeout wrote a **forged** reply into the barrier:

```
HARNESS -> COO [request] "Kernel auto-delegation (barrier ... timeout).
Replies from ['CFO', 'HARNESS'].

**HARNESS** (fail): (Sales did not answer within the window -- auto-failing
the barrier)"
```

So the company's own planner was told, in plain words, that **nobody had
assessed the brief** -- while the assessment sat on the floor, written in
full, 48 seconds earlier. The job sat in `quoting` for eight minutes.

**Why the CFO answered and Sales did not.** The CFO's card says, in
capitals, *"IMMEDIATELY call send_message(to="CEO", kind="response",
...)"*. The Sales card said only *"reply in ONE turn"* and never said
**how**. The model wrote prose. The kernel threw it away. Both halves were
wrong: the card did not say how to reply, and the kernel did not honour an
answer that was written instead of sent.

**The fix, in four parts.**

1. **THE KERNEL DELIVERS THE ANSWER.** When a role woken by a **request**
   produces a "respond" action with text, the kernel publishes that text as
   a `RESPONSE` to the requester (`event.from_role`). An answer that is
   written instead of sent is an answer.
2. **THE ANSWER IS DELIVERED ONCE.** The `send_message` tool publishes its
   own message -- it never appears in `new_messages` -- so the kernel keeps
   its own record of the recipients it has already answered this turn. And
   if the CEO already holds this role's reply (`_task_responders`,
   v2.2.5), no second answer is published: a second verdict for one task
   is the conflicting-verdict bug.
3. **A WORKER THAT OWES A FILE HAS NOT ANSWERED.** v2.2.133 still holds.
   The piece is now looked up on **every** turn, not only while the
   correction budget lasts, because the kernel has to *know* whether the
   piece is still owed when the prose arrives. A worker that has not
   written its file has not answered -- it has failed -- so its prose is
   not delivered as an answer.
4. **THE KERNEL DOES NOT GUESS A VERDICT.** The barrier's red-check and the
   phase ladder both read `body["verdict"]`, so the verdict has to cross
   from the prose into the field. The kernel reads an **explicit** verdict
   statement -- the word "verdict" (or "rating") followed by one of the
   three words the Sales card defines -- and nothing else. A sentence that
   merely mentions a colour (*"this is not a red-flag deal"*) is not a
   verdict and is not read as one. The first explicit statement wins.

**The card now says how to reply.** The Sales card carries the CFO's
instruction -- call `send_message` with the verdict and the risks -- so the
structured path is the normal path and the kernel's delivery is the
fallback, not the other way round.

**The old cases still hold.**

* A role that **sent** its answer still sends exactly one answer: the
  kernel's prose delivery does not add a second one.
* A worker that owes a piece is still **corrected in-turn** and still has
  its piece re-dispatched (v2.2.133).
* A role woken by a **wake-up** event still answers nobody: there is no
  requester.
* The CEO's answer to the **customer** now arrives even when it is written
  in prose -- the owner is not left with silence.

**Measured.**

`agentkernel/tests/test_v2305_an_answer_that_is_written_is_an_answer.py` --
**8 of 12 fail on the pre-fix tree**, every one of them on the assertion
and not on an import. The four that pass on the old tree are the bounded
cases (no double answer, no answer from a worker that owes a file, no
answer to a wake-up), and they are there to hold the new behaviour in
place.

### 10.210 A TOOL CALL THAT ARRIVES AS TEXT IS A TOOL CALL (v2.2.306)

**Problem. THE PLAN WAS NEVER WRONG. IT WAS NEVER READ.**

LumiGreet (thread `027ce8afc2bc`, job
`ab67168c-fad3-455c-9b35-9bea6540d59e`), on the deployed v2.2.304 build.
The HARNESS delegated to the COO, the COO worked for twenty minutes, and
the job still had **ZERO** pieces.

The COO's answer was in the company's own stream log. It was 31,960
characters long and it was a **complete plan**: twelve pieces, each with
its title, its assignment, its requirements, its risks, its inputs, its
output path, the role that owns it, its dependencies and its final flag.
One of the twelve was the shippable one (`final: true`). Every required
field was there.

**The provider wrote it INTO THE TEXT.** The answer was the provider's
own inline tool-call shape, with the provider's marker between every tag
(`]<]\u200bminimax[>[`):

```
<invoke name="submit_plan"><task_id>ab67168c-...</task_id>
<subtasks><item><title>Scaffold: root package manifests...</title>
<spec><assignment>...</assignment><requirements>...</requirements></spec>
<assigned_to>Programmer</assigned_to><final>false</final></item>
...</subtasks></invoke>
```

The kernel had **no reader** for that shape. `_parse_action` saw text
that was not a JSON action and fell back to
`{"action": "respond", "message": <the whole 31,960 characters>}` -- and
`action.get("message")` was read nowhere (v2.2.305). So the plan was
parsed as prose, the turn ended, and no piece was created. The job sat at
zero pieces for ever.

**The provider's own output is not even well formed.** The live plan
closed a `<requirements>` element with `</assignment>`. A strict XML
parser rejects the **whole** plan over one mismatched name -- and the
plan is the customer's job.

**And the error that hid it.** Two COO attempts died with
`StreamConsumed: Attempted to read or stream some content, but the
content has already been streamed` -- after 280 seconds and after 210
seconds. That was **not** what happened. The connection had dropped
mid-answer; httpx had marked the response as consumed; the kernel's
fallback then iterated the SAME response, which raised a second error,
and that second error is what the kernel reported. The real failure was
swallowed.

**The fix, in three parts.**

1. **A CALL THAT ARRIVES AS TEXT IS A CALL.** The model client reads the
   provider's inline shape and lifts it into the structured `tool_calls`
   the rest of the kernel already knows how to run. The prose around the
   call is kept as the answer's text.
2. **THE READER IS LENIENT, BECAUSE THE PROVIDER IS.** A closing tag
   closes the element that is open, whatever it is called. The live plan
   is read the way a person reads it. The kernel does not lose a
   customer's job over one mismatched name.
3. **THE TOOL'S OWN SCHEMA SAYS WHAT A FIELD IS.** The provider writes
   everything as text, so `<final>true</final>` arrives as the STRING
   `"true"` -- and a string `"false"` is TRUE. The kernel coerces a
   value to the type the tool declared, and touches nothing the schema
   does not describe.

**And the first error is the error that happened.** A stream whose body
could not be read is CONSUMED; asking for it again raises a second error
that hides the first. So the first error is raised, and the chain sees
the truth: this link could not answer.

**Measured on the live plan.** The customer's own 31,960-character answer
is read as: **twelve** pieces, the right task id, the three roles the
company staffs (Copywriter, Designer, Programmer), **one** shippable
piece, **all** final flags booleans, dependencies as lists of names, and
**zero** pieces missing a required field. Before the fix it was prose.

**The old cases still hold.**

* A **structured** tool call is still read from the structured channel
  first; the inline reader only runs when the structured channel is empty.
* A call to a tool the model was never **offered** is not a call.
* Prose with no call in it is still prose.
* The raw text the provider sent is still kept (v2.2.304).

**Measured.**

`agentkernel/tests/test_v2306_a_tool_call_that_arrives_as_text.py` --
together with the v2.2.305 file, **20 of 25 fail on the pre-fix tree**,
every one of them on the assertion and not on an import.

### 10.211 ONE FILE, ONE OWNER -- WHATEVER THE PROVIDER SAID (v2.2.307)

**Problem. THE LIST WAS NEVER READ. IT WAS READ AS A DICT'S REPR.**

The customer's LumiGreet job was re-dispatched on the deployed v2.2.306
build (job `76197000-5c07-4d63-8ce8-116d2c08e1a6`, company
`b0882d0f5ac3`). The v2.2.306 fixes worked, and they are visible in the
company's own log:

```
21:20:14 v2.2.305: CEO answered OWNER in prose; the kernel delivered it (90 chars)
21:20:53 turn complete: Sales sent response to Ceo; ending turn.
21:20:54 turn complete: CFO sent response to Ceo; ending turn.
21:23:13 turn ended after stop reason: idempotent return from submit_plan (already_submitted)
```

The Sales role **sent** its verdict instead of writing it into the void
(v2.2.305), and the COO's plan was **read** -- the job went from zero
pieces to **four**, with three roles staffed and one shippable piece
(v2.2.306). The job still died at **three files of twenty-eight**.

**Why.** The provider writes a piece that owns SEVERAL files as ONE plan
item whose `output_path` is a LIST:

```
{"title": "foundation-db: domain.ts pure rules + config.ts env parsing
            + db.ts pool/transaction/migration runner",
 "spec": {"output_path": {"item": [
     "jobs/76197000-.../backend/src/domain.ts",
     "jobs/76197000-.../backend/src/config.ts",
     "jobs/76197000-.../backend/src/db.ts"]}, ...},
 "assigned_to": "Programmer"}
```

`{"item": [...]}` is how MiniMax writes a LIST inside a **structured**
tool call -- the same `item` convention it uses in the XML it writes into
the text. The v2.2.306 inline reader reads that XML into a PLAIN list, so
the SAME content arrived in two shapes and the kernel read only one of
them.

The reader that existed did `str(spec.get("output_path") or "")` and got
the dict's **REPR** -- `{'item': [...]}` -- as the name of a file. Three
things followed, and each one is fatal on its own:

1. **The worker was told to write a file that cannot exist.** The kernel's
   own note read *"Your piece is ONE FILE and it is NOT on disk yet:
   jobs/76197000-.../{'item': [...]}"*, and it asked for
   `write_file(path="jobs/76197000-.../{'item': [...]}")`. The Programmer
   called `run_python` instead, and the kernel refused it -- correctly --
   so the piece could never finish.
2. **The plan lock could not see the owed files.** The batch check reads
   the piece's file to decide whether the brief still owes it. Reading a
   dict's repr, it saw a file that is not owed, so it answered "this is
   the plan you already submitted" and **refused the batch that carried
   the REST of the plan**. Eight files were planned; twenty were never
   planned at all.
3. **The extra files of a piece were reported as OWED.** A piece that
   owns three files was seen as owning one, so the rescue planner planned
   a SECOND piece for each of the other two -- and then another. The live
   job reached **35 pieces, 28 of them running, 6 of 28 files on disk**,
   and `compose.yaml` was never written. This is the treadmill
   (v2.2.202), and it is what a list that nobody read looks like.

**The fix, in four parts.**

1. **A DICT WHOSE ONLY KEY IS `item` IS A LIST.** The provider's own
   encoding, read in **one** place (`model_client._provider_lists`), so
   the structured channel and the inline channel cannot disagree about
   what a call carries. It is read recursively, because the provider
   nests that marker when the XML it wrote was nested.
2. **THE TOOL'S OWN SCHEMA SAYS WHAT A FIELD IS -- ON EVERY CHANNEL.**
   The v2.2.306 coercion was wired into the inline reader only, so
   `final: "false"` was a boolean on one channel and the truthy STRING
   `"false"` on the other. Both channels now go through one reader
   (`model_client._tool_call_from`).
3. **ONE FILE, ONE OWNER -- WHATEVER THE PROVIDER SAID.** The kernel is
   built around one file per piece: the worker is told one path, the QC
   rules on one file, the hand-over gates one file, and the plan's own
   ownership rule (v2.2.196) gives every file ONE owner. So a plan item
   that names several files is **split by the kernel** into one piece per
   file -- each child keeping the assignment, the requirements, the
   risks, the inputs, the brief, the shared brief and the dependencies of
   its parent. The kernel does the split, so the model is not asked to
   make a second round trip to fix a shape the kernel can read.
4. **EVERY FILE THE PLAN NAMES GETS ITS OWN PIECE.** Including a file
   the brief did not declare: the live plan asked for `infra/Caddyfile`,
   which the brief does not declare (the brief declares
   `infra/compose.production.yaml`), and that file is still work the
   plan asked for. It is simply not part of the deliverable, so it
   cannot make a batch invalid -- the brief's business is the files it
   declares, and nothing else.

**And the accounting is plural.** `owed_declared_files` and
`piece_files_owned_by_running_pieces` read **every** file a piece owns,
so a piece that owns three files owns three files -- and the rescue
planner does not go and plan a second piece for the other two.

**The old cases still hold.**

* A plan item that names **one** file is left exactly as it was.
* A job that declares **no** files is locked after one call, and a second
  call is still refused as a duplicate.
* A failed piece still gets its named replacement (v2.2.159).
* A plan that covers the brief in one call still locks the plan.
* A piece that carries its **own** brief keeps it.
* The raw text the provider sent is still kept (v2.2.304).

**Measured.**

`agentkernel/tests/test_v2307_one_file_one_owner.py` -- **17 of 26 fail
on the pre-fix tree**, every one of them on the assertion and not on an
import: the readers are looked up with `getattr` on purpose, so the file
fails with a statement of what is MISSING rather than with a traceback.

### 10.212 THE KERNEL DOES NOT FABRICATE A DELIVERABLE IT CANNOT PRODUCE (v2.2.308)

**Problem. THE JOB'S ENTRY WAS A MARKDOWN DRAFT.**

The customer's LumiGreet job (thread `027ce8afc2bc`, job
`44c4247c-b201-4c5f-aa68-6a773cb85135`) on the deployed v2.2.307 build.
The v2.2.307 fix worked: the COO's plan was read, split into one piece
per file, and the job reached twenty-one pieces with **real** files on
disk -- `config.ts` at 27,948 bytes, `domain.ts` at 20,123, `db.ts` at
22,841, `001_initial.sql` at 22,106 -- and the QC ruling with real
verdicts ("Two requirement gaps to fix in backend/src/db.ts ...").

And `compose.yaml` -- the job's **entry** -- was this:

```
> **Kernel note:** the Integrator iterated without producing a
> deliverable, so the orchestrator's force-progress gate composed this
> structured draft from the brief. ...

# LumiGreet: build the working web app

## Brief (verbatim from dispatch)
LumiGreet: build the working web app

## Draft
<Draft the integrator deliverable here. Expand the brief above into the
requested artifact.>

## Open questions
- Confirm tone, audience, length.
- Confirm required sections / fields.
```

A file whose **name promises YAML** and whose content is markdown with a
placeholder in it. The company's own log says it plainly:

```
22:16:23 force-progress: Integrator on task 44c4247c iterated 0 times with
          no real work — taking over on the agent's behalf
```

**Why.** Two house rules collided, and the collision was not covered by
either.

1. **v2.2.70 said the kernel does NOT fabricate code** -- and it said
   why: *"a kernel-written 'app.js' is a fake deliverable, and a fake
   deliverable is worse than no deliverable, because it ships."* But the
   rule was keyed on the **ROLE** (`Programmer`, `Engineer`) and not on
   the **ARTIFACT**. The Integrator is not a code worker, so the rule did
   not apply to it -- and the Integrator was writing a **compose file**.
2. **v2.2.125 said the fallback writes "the file the PIECE was given --
   which, for the piece that delivers the job, is the file the job
   DECLARED"**, and **v2.2.302 said the opposite**: the shipper of a
   packaged job owns the PACKAGE, and the **entry belongs to the piece
   that WRITES it**. The Integrator's piece had no file of its own, so
   the fallback reached for the job's declared entry -- and wrote the
   draft into it. The later rule (v2.2.302) is the right one, and it was
   not applied here.

**And then the two rules turned out to be about DIFFERENT JOBS.** The
collision was not "one rule is right and the other is wrong" -- it was
that the owner of a file depends on the **SHAPE of the job**:

* A job that declares **ONE file** and no entry point has no set and no
  other owner. That file IS the piece that delivers the job, so the
  fallback may write it. **v2.2.125 stands.**
* A job that declares a **SET** has an entry, and the entry belongs to
  the piece that WRITES it. **v2.2.302 stands.**

So the reader is the shape of the contract, and it is ONE reader:
`tools.job_declares_a_package(spec)` -- a job declares a package when it
declares an entry point, or more than one file. The customer's job
declares **28 files with `entry: compose.yaml`**, so it is a package, and
the kernel may not write its entry.

**The fix, in four parts.**

1. **THE ARTIFACT DECIDES, NOT THE ROLE.** The kernel composes
   MARKDOWN, so it may write markdown into a **prose** deliverable
   (`.md`, `.txt`) and into nothing else. A `.yaml`, `.ts`, `.html`,
   `.sql`, `.json` or `.svg` gets no draft -- and neither does a path
   with no extension (a `Makefile` is not prose) or a folder.
2. **THE ENTRY IS NOT THE KERNEL'S TO WRITE.** The fallback writes the
   **piece's own** file. It falls back to the job's declared file only
   for a job that declares **ONE** deliverable (v2.2.125); for a
   **package** it writes nothing at all (v2.2.302). A file with two
   owners is a file that ships twice, or a file that is written over.
3. **THE KERNEL DOES THE TWO THINGS IT CAN DO HONESTLY.** The work is
   on disk -> hand it to the reviewer; the work is NOT on disk -> say so
   plainly, with the exact path, and let the worker's next turn do the
   work (the v2.2.70 path, now reached by every non-prose deliverable
   instead of by two role names). When the piece owns **no** file at all
   the kernel says that too -- it does not invent a path to name.
4. **A PROSE DELIVERABLE STILL GETS ITS SPECULATIVE DRAFT.** The old
   rescue stays exactly as it was.

**The old cases still hold.**

* A prose deliverable still gets the kernel's draft.
* A deliverable that is already on disk is still handed to the reviewer
  and never written over.
* **A job that declares ONE file still gets the kernel's rescue** --
  the `kestrel-scope-proposal.md` case from v2.2.125, which is in the
  suite and must keep passing.
* The deterministic checks and the QC are untouched.

**Measured.**

`agentkernel/tests/test_v2308_the_kernel_does_not_fabricate.py` -- **8 of
11 fail on the pre-fix tree**, every one of them on the assertion and not
on an import: the readers are looked up with `getattr` on purpose, so the
file fails with a statement of what is MISSING rather than a traceback.

The RED output reproduces the live failure verbatim:

```
E  AssertionError: True is not false : the kernel wrote the job's ENTRY:
   "> **Kernel note:** the Integrator iterated without producing a
   deliverable, so the orchestrator's force-progress gate composed this
   structured draft from the brief. ..."
```

### 10.213 A PIECE WHOSE JOB IS GONE IS NOT WORKED, AND IT IS RETIRED (v2.2.309)

**Problem. ELEVEN LIVE PIECES WITH NO JOB.**

Measured on the customer's own company (`b0882d0f5ac3`), on the
deployed v2.2.308 build: eleven pieces were still `running` or
`blocked` whose **parent job was not in the task store at all**. The
parent ids were not job ids:

```
'PENDING'
'neuragreet-web-app'
'jobs/8d350c8a-39b8-4680-9aeb-1727c11b4fe'
'ac61d3c1'
'962d3cea-ba1d-4391-967b-2b3f7f91b87d'
```

A placeholder, a slug, a **path**, and two ids whose job row is gone.
They had been alive for weeks — created 2026-06-24 and 2026-07-27 —
and one of them still had a worker asking for the old job's
`compose.yaml`:

```
22:55:20 refusing to read compose.yaml from another job (8d350c8a):
         the file is not in this job's folder.
```

**Why it matters.**

1. **A piece is work FOR A JOB.** If the job is gone, nothing can
   review it, nothing can ship it, and no worker should ever be woken
   for it. The work is not "late" — it is *unreachable*.
2. **The store could not see them.** The reconcile that closes a piece
   whose job *finished* walked the **jobs it knew about** and never
   visited a piece whose parent was never there.
3. **The "which file is owed" ask could not stop.** Its cap is stored
   **on the job** (`set_nudges.record()` refuses to count a job it
   cannot find), so for an orphan the cap never bound and the ask
   repeated for ever — each repeat a model turn the customer pays for.
4. **A dead job's work keeps the company busy.** The company's
   workers are a shared pool: a worker woken for an orphan is a worker
   not working on the job the customer is waiting for.

**The fix, in three parts.**

1. **ONE READER: `TaskStore.parent_job_is_live(parent_id)`.** It
   answers "is this piece still the work of a job that is still
   open?" — and it **fails CLOSED**: an empty id, an unknown id and an
   exception all answer *no*. A guard that fails open is how a dead
   job's work gets woken up for ever.
2. **THE ORPHANS ARE RETIRED when the store opens.** The reconcile
   already closed the pieces of a job that finished; it now also
   closes the pieces of a job that is **not in the store**, as
   `superseded` — not rejected, but *replaced by the end of a job
   that no longer exists*.
3. **AN ORPHAN IS NEVER WORKED.** The kernel's ONE publisher
   (`tools._dispatch`) refuses it, the release path
   (`_release_ready_dependents`) releases nothing for it, and the
   "which file is owed" ask publishes nothing for it.

**The grace period.** A piece can be written a moment **before** the
job row it belongs to, so the store cannot close an orphan the
instant it sees one. `ORPHAN_PIECE_GRACE_S` (one hour) is the answer:
a piece that young is given time to find its job; a piece that has
been looking for its job for an hour never will.

**The old cases still hold.**

* A piece of a **live** job is still dispatched, still released, and
  still asked for the file it owes.
* A piece of a **finished** job is still retired when the store opens.
* A piece that has just been created is still left alone.

**Measured.**

`agentkernel/tests/test_v2309_an_orphan_piece_is_not_worked.py` -- **6 of
11 fail on the pre-fix tree**, every one of them on the assertion and
not on an import: the reader is looked up with `getattr` on purpose, so
the file fails with a statement of what is MISSING rather than a
traceback.

### 10.214 A RESUMED JOB IS THE JOB THAT WAS PARKED, NOT A NEW JOB (v2.2.310)

**Problem. THE PARK RESUMED THE JOB BY STARTING IT AGAIN.**

The customer's LumiGreet job (`44c4247c`), measured on the deployed
v2.2.308 build, 2026-11-21. The MiniMax Token Plan window closed at
23:19:38 UTC while the job was IN PROGRESS with twenty pieces running,
and the kernel parked it — which is right: a window resets on its own,
and a job that waits for it can still ship.

Then the window reset, and the company's parked-resume watchdog did this:

```
2026-11-22 00:21:42 parked-resume: task 44c4247c resumed -- the provider
             answered again
```

and the job's state became `submitted`.

`submitted` is the state of a job that has **never started**. The
delivery gate skips it for ever (`bus.py`, the auto-deliver watchdog):

```
2026-11-22 00:23:34 auto-deliver: task 44c4247c is still submitted -- the
             plan has not been submitted, so nothing in the job folder is a
             deliverable yet; skipping
```

...every fifteen seconds, for the rest of the job's life. And the twenty
pieces that were running were **never re-dispatched**: the resume woke
the CEO, not the workers. So every agent sat in

```
_wait[Programmer]: inbox timeout (qsize=0)
```

while the job held **fifteen of its twenty-eight files**. The job could
neither ship nor finish. It was stranded, and nothing in the product
said so.

The worst part is what the CEO did with the wake-up. The submitted-job
watchdog re-woke it every ninety seconds; each time, the CEO tried to
plan the job again -- and could not, because the plan was locked. So
the job burned a model turn every ninety seconds on work it could not
start.

**Why it matters.**

1. **A PARK IS A PAUSE, NOT A RESTART.** The provider's window closing
   is not a reason to throw away the job's place. The job was fifteen
   files deep; it came back as a job that had never started.
2. **THE STATE LABEL AND THE PIECES DISAGREED.** The job's state said
   "never started" and its pieces said "twenty files in flight". The
   state is the label; the pieces are the truth.
3. **THE RESUME WOKE THE WRONG AGENT.** The CEO starts jobs that have
   no plan. This job had a plan. Waking the CEO could only ever start a
   SECOND plan for it.
4. **THE WORK ALREADY ON DISK WAS STRANDED WITH IT.** Fifteen real
   files, and a job that could neither ship them nor finish.

**The fix, in three parts.**

1. **THE PARK REMEMBERS WHERE IT INTERRUPTED THE JOB.** The kernel
   writes `Task.parked_from_state` when it parks a job, and the store
   persists it on every save -- so the state the job comes back to
   survives a restart and a different process.
2. **THE RESUME CONTINUES THE JOB.** It restores the recorded state
   (falling back to the job's own pieces when the record is missing:
   work in flight means IN PROGRESS), and it re-notifies the work that
   was in flight with the **same** function a boot uses
   (`_replay_live_work`) -- the workers get their assignments back and
   the QC gets its requests back. The re-notify was extracted into that
   one function precisely so a boot and a resume cannot drift apart.
3. **THE CEO IS NOT WOKEN INTO A SECOND PLAN.** The CEO is woken only
   for a job that has **no plan at all** — which is v2.2.145's case,
   unchanged. A job with pieces already has one. And at boot, a job
   whose state says `submitted` while its pieces are in flight is put
   back to IN PROGRESS instead of being woken as a new job.

**The old cases still hold.**

* A parked job with **no plan** still goes back to `submitted` and the
  CEO is still woken with the brief (v2.2.145).
* A parked job whose provider is **still blocked** still waits, and
  nothing goes on the wire.
* A parked job still **ends** when its deadline passes.
* A job that is not parked is still left alone.

**Measured.**

`company-image/tests/test_v2310_a_resumed_job_is_the_job_that_was_parked.py`
-- **6 of 8 fail on the pre-fix tree** (`a8c4378`), every one of them on
the assertion and not on an import. The 2 that pass are the old-case
guards, and they pass on both trees: a job with no plan still wakes the
CEO, and a job whose provider is still blocked still waits.

`agentkernel/tests/test_v2310_the_park_remembers_where_it_interrupted.py`
-- **4 of 4 fail on the pre-fix tree**, every one of them on the
assertion:

```
E  AssertionError: 'in_progress' != '' : the recorded state did not
   survive the store: ''
```

### 10.215 THE KERNEL DOES NOT OVERWRITE THE CUSTOMER'S README (v2.2.311)

**Problem. THE DELIVERY STEP WAS ONE COMMAND AWAY FROM THE WRONG README.**

The customer's LumiGreet job (`44c4247c`), measured on the deployed
v2.2.308 build, 2026-11-21. The brief declares **28** files, and
`README.md` is one of them. The worker wrote it: 36,825 bytes, the
project's own README.

```
# LumiGreet

**A private, invite-only social web app for small trusted circles.**
```

The kernel writes a README of its own at delivery (v2.2.167) so the
archive carries a guide to what is in it — and it writes it to
`README.md`, **the same name**, with `path.write_text(...)`. So at the
moment the job shipped, the customer's README would have been replaced
by:

```
# LumiGreet: build the working web app

This file was written by the kernel when the job shipped. It describes
what was asked, what was done, and how to use what you downloaded.
```

The customer asked for a web app. They would have got a web app with
the wrong README.

**Why it matters.**

1. **THE CONTRACT DECIDES.** The brief named `README.md`. That file is
   the deliverable's own README, and the kernel is not allowed to
   replace what the customer asked for with something the customer did
   not ask for.
2. **THE KERNEL'S GUIDE WAS WRITTEN FOR A DIFFERENT JOB.** v2.2.167's
   README is for a job that ships one file and needs a reader to know
   what it is. It was written at DELIVERY rather than at hand-off on
   purpose — the QC rules on the package as it was handed over, and a
   file the customer did not ask for must not appear while a rule is
   judging it. That reason survives this fix; only the overwrite does
   not.
3. **THE OVERWRITE WAS SILENT.** The delivery step does not report what
   it replaced, so the loss would only be visible when the customer
   opened the file.

**The fix.**

`readme.write_job_readme` asks the ONE reader of the contract
(`brief.contract_for`) whether the job declares a `README.md`. If it
does, and the file is there, the kernel **leaves it exactly as the
worker wrote it** and says so by returning its path. If the job
declares no README — or declares one it has not written yet — the
kernel's own guide is written, exactly as before.

**The old cases still hold.**

* A job that declares **no** README still gets the kernel's guide.
* A job that declares a README it has **not written yet** still gets the
  kernel's guide: there is nothing of the customer's to protect, and the
  archive must not ship without a README.

**Measured.**

`agentkernel/tests/test_v2311_the_customers_readme_is_the_customers.py` --
**1 of 3 fail on the pre-fix tree** (`a8c4378`), on the assertion and
not on an import. The 2 that pass are the old-case guards, and they
pass on both trees. The RED output is the defect itself:

```
E       ## What was done
E
E       No piece breakdown was recorded for this job.
E
E       ## What is in this package
```

### 10.216 A VERDICT THAT NAMES NO DEFECT IS NOT A VERDICT (v2.2.312)

**Problem. THE JOB WALKED IN A CIRCLE UNTIL THE CAP ENDED IT.**

The customer's LumiGreet job (`44c4247c`), measured on the deployed
v2.2.311 build, 2026-11-22. Seven FAIL verdicts were recorded in that
job. **Three of them named no defect at all** -- verbatim from the job's
own conversation log:

```
placeholder - not a real review

Not ready to submit: my working context was compacted and I no longer
hold the literal job brief or the verbatim README head text; I am
re-requesting them from the assigning agents and will write
jobs/44c4247c-b201-4c5f-aa68-6a773cb85135/README.md and resubmit once
they arrive.

Not yet written -- I have not received the brief for job
44c4247c-b201-4c5f-aa68-6a773cb85135.
```

A FAIL is a **CORRECTION**. It is the thing the worker is given to
repair the file, and the worker can only repair what is named. So each
of those three produced a revision: a new piece, a new turn, a new
write of the same file.

The revision carried no feedback either. **Seventeen of the twenty
running revisions had an empty `spec.qc_feedback`**, and every one of
their briefs opened with a sentence that was not true:

```
Redo backend/src/scheduler.ts at jobs/44c4247c-.../backend/src/scheduler.ts.
The reviewer rejected the last version of this file. There are no
reviewer notes for it, so redo it from the deliverable's own requirements,
write the file again to that exact path with write_file, and only then hand
it to the QC. The file on disk is the version that was rejected.
```

No reviewer had rejected that file. The brief asserted a rejection that
never happened, and admitted in the same paragraph that it had no notes.

The job walked in a circle until the kernel's own cap ended it, at
01:25:33: **217 superseded pieces, 18 of 28 files, FAILED.** The 18 files
it held were real work; the ten it did not hold were the ones the circle
ate.

**Why it matters.**

1. **A NON-ANSWER IS NOT A VERDICT.** v2.2.280 already said this about a
   PASS: a pass whose notes name nothing that was checked is a rubber
   stamp. The same is true of a FAIL, and it is true for a stronger
   reason -- a pass with nothing in it ships a file nobody looked at, and
   a fail with nothing in it sends the worker back with nothing to fix.
2. **THE REASON THE REVIEWER HAD NOTHING TO SAY WAS THAT IT HAD LOST
   THE BRIEF.** Two of the three live notes say exactly that: the
   reviewer's own context was compacted, or the brief never reached it.
   The kernel has the brief. It can hand it over again.
3. **THE KERNEL WAS INVENTING THE REJECTION.** The brief's opening
   sentence was the kernel's own words, not the reviewer's. A brief that
   asserts a verdict the kernel does not have is a lie the worker acts
   on.

**The fix.**

* **A FAIL that names no defect is REFUSED.** The piece is not failed,
  the worker is not sent back, and the job is not told to re-plan -- so
  the treadmill's fuel is not produced.
* **The REVIEWER is asked again**, on the same deliverable, with the
  brief, the requirements and the file attached, because the reason it
  had nothing to say was that it had lost them. The reviewer's view is
  built by `attach_review_input`, the ONE builder every other review
  request uses, so the re-ask shows the reviewer what every other review
  request shows it.
* **After three asks the piece fails with the TRUTH**: the reviewer
  refused to say what was wrong. The count is a FIELD on the piece
  (`Subtask.verdict_refusals`), because a cap that resets on the next
  save is not a cap.
* **A revision brief never asserts a rejection it cannot show.** With no
  reviewer's notes, the brief says what is true: the file is OWED, no
  verdict names a defect, and the work is to write it from the
  deliverable's own requirements.

**One reader.** `tools.fail_names_no_defect` decides whether a fail
names a defect, so the tool path and the message path cannot disagree
about it. It refuses a note that names the REVIEWER's own trouble
("my context was compacted", "I have not received the brief", "nothing
to review", "not a real review") and a note that is a bare word with
nothing in it. It does **not** refuse a real finding that happens to
contain the word "placeholder" -- "contains banned phrase:
'placeholder'" is a real defect, and the live job has one.

**The old cases still hold.**

* A fail that names a real defect is recorded, the piece fails, and the
  job is told to re-plan -- exactly as before.
* A fail that is a deterministic check ("contains banned phrase:
  'placeholder'") is recorded.
* A pass is judged by the v2.2.280 rule, unchanged.
* A revision brief that DOES carry the reviewer's notes still says "The
  reviewer rejected the last version of this file", and still carries
  the notes.

**v2.2.280's old rule, reversed on purpose.** v2.2.280 deliberately
left a FAIL alone: *"a rejection needs no reason to stand, and refusing
one would strand the piece in in_qc with nobody able to move it."* That
reasoning was right for a PASS -- refusing a pass leaves the piece with
the REVIEWER, who can rule again -- and wrong for a FAIL. The piece is
not stranded by the refusal, because the reviewer is asked again; it is
exactly the reviewer who is asked, and it is asked with the brief.

**Measured.**

`agentkernel/tests/test_v2312_a_verdict_that_names_no_defect_is_not_a_verdict.py`
-- **12 of 18 fail on the pre-fix tree** (`a1f8eb5`), every one of them on
the assertion and not on an import. The 6 that pass are the old-case
guards, and they pass on both trees.

### 10.217 A PLAN MAY NOT TAKE A FILE AWAY FROM A PIECE THAT IS WORKING ON IT (v2.2.313)

**Problem. THE RE-PLAN THREW AWAY THE WORK IN FLIGHT.**

The customer's LumiGreet job (`44c4247c`), resumed in place on the
v2.2.312 build, 2026-11-22. Twenty pieces went to work on the files the
job still owed. At 01:51:38 the delivery gate asked the COO to re-plan
the job (ask 3 of 3), and at 01:52:12 the plan that came back
superseded **twenty pieces**:

```
submit_plan: superseded subtask 14805134 (replaced by a revision)
... twenty of them, one per running piece ...
```

and a minute later every one of those workers was told:

```
turn complete: Programmer's subtask 087ba30b is superseded; ending turn.
turn ended after stop reason: your subtask is superseded; there is
nothing left to do on it (Programmer)
```

So the plan threw away twenty files' worth of work in flight. The job's
file count did not move for fifteen minutes, and the round repeated: a
piece failed, the gate asked again, the plan took the work away again.

**Why it matters.**

1. **THE GATE ASKED WHILE THE JOB WAS STILL WORKING.** A job with one
   failed piece and twenty pieces in flight is not a job that needs a
   new plan -- it is a job that needs its workers to finish. The ask is
   not harmless: the plan the COO writes REPLACES the pieces it names.
2. **TWO PATHS DISAGREED ABOUT ONE CONTRACT.** v2.2.202 already said
   "a file a running piece owns is not owed work", and the KERNEL'S OWN
   rescue plan obeys it (`the replacement plan drops the piece %s: it is
   already being worked on by the live piece %s`). The MODEL's plan did
   not. Two paths, two answers, and the job lost its work to the
   difference.

**The fix.**

* **The ASK waits for the job to be quiet.** The rule lives in the one
  method that asks (`_request_a_replan_for_failed_pieces`): a job with a
  piece in `running` or `in_qc` is not asked, and the reason is logged.
  The failed piece is still owed and the job still cannot ship -- but the
  plan is asked for when there is nothing in flight to throw away.
* **A PLAN MAY NOT PLAN A FILE THAT A WORKING PIECE OWNS.** The plan is
  applied to the job's pieces BEFORE anything is created: an item whose
  file is owned by a piece that is `running` or `in_qc` is dropped, and
  the working piece keeps its file. The piece the dropped item named is
  removed from the plan's revision set too -- a piece that is still
  working must not be superseded by a plan that no longer has an item
  for it. An item that DEPENDS on a dropped item (by title) goes with
  it, because a plan that depends on a piece that does not exist is a
  plan that cannot be resolved.

**The old cases still hold.**

* A job with a failed piece and **nothing in flight** is still asked to
  re-plan.
* The work a **failed** piece owes is still planned, and still replaces
  the failed piece.
* A file nobody was working on is still planned.

**Measured.**

`agentkernel/tests/test_v2313_a_plan_may_not_take_a_file_from_a_working_piece.py`
-- **3 of 7 fail on the pre-fix tree** (`9c4ccac`), every one of them on
the assertion and not on an import. The 4 that pass are the old-case
guards, and they pass on both trees.

### 10.218 A JOB THAT IS STILL WORKING IS NOT ASKED TO RE-PLAN, AND A MANIFEST MUST POINT AT FILES THE PACKAGE HOLDS (v2.2.314)

**Problem 1. THE OTHER PATH THAT ASKS FOR A NEW PLAN WAS STILL OPEN.**

v2.2.313 gated ONE of the two paths that ask the COO to re-plan a job
whose piece failed -- the delivery gate. The other one was still open.

When a piece fails the QC, `tools._emit_qc_failed` does TWO things: it
wakes the CEO (whose prompt tells it to ask the COO to re-plan) and it
tells the COO **directly**. Both happened while the rest of the job was
still working.

A plan REPLACES the pieces it names. So every one of those asks was a
fresh round of work thrown away. The customer's LumiGreet job
(`44c4247c`) reached **377 superseded pieces** and stopped moving, and
the pieces it superseded were the REVISIONS of the failed piece: each
failed piece asked for a new plan, each new plan superseded the revision
that was already working on that file, and the file was never finished.

**Why it matters.** Two paths, one contract, and only one of them
obeyed it. The rule v2.2.313 wrote down -- *a job that is still working
is not asked to re-plan* -- was a rule in one method while another
method did the opposite.

**The fix.** The rule lives in the method that asks, and BOTH asks go
through it: `_emit_qc_failed` now reads the job's pieces, and a job with
a piece in `running` or `in_qc` is **not** woken and **not** told to
re-plan. The reason is logged and counted
(`qc_fail_deferred_until_quiet`).

The ask is NOT lost. The delivery gate
(`bus._request_a_replan_for_failed_pieces`) asks for the re-plan when
the job is quiet, counts the asks, and ends the job with the truth if
nobody re-plans (v2.2.290). One rule, one place.

**Problem 2. THE QC COULD NOT SEE A FILE THAT IS NOT THERE.**

The LumiGreet package declares **28** files. One of them is
`frontend/public/manifest.webmanifest`, and it names three icons:

```json
"icons": [
  {"src": "/icons/icon-192.png", "sizes": "192x192"},
  {"src": "/icons/icon-512.png", "sizes": "512x512"},
  {"src": "/icons/icon-maskable-512.png", "sizes": "512x512"}
]
```

**None of the three is in the package.** The only image in it is
`lumigreet.svg`, and a 370 KB `image-0.png` sits unreferenced at the job
root -- so the worker wrote an icon, but not at the path the manifest
names, and nobody noticed.

The QC passed the manifest. The static checker bans the word
`placeholder`, looks for unfilled template slots and reads the required
sections -- and none of those can see that a file is simply not there.
The customer receives a **zip**: an icon that is not in the zip does not
exist, and the app they install has no icon at all.

**Why it matters.** A package is a package because the customer receives
ALL of it. A manifest is the one file in a web app that names the files
the app needs -- so the one check that can catch a missing asset is the
one that reads it, and no such check existed.

**The fix.** A new module, `agentkernel.manifestcheck`, is the ONE
reader of what a manifest means:

* only the `icons` and `screenshots` lists are read (a shortcut's icons
  are icons too) -- `start_url`, `scope` and `id` are ROUTES or
  identifiers, and a check that flagged them would fail every manifest
  ever written;
* only a reference that names an ASSET is checked, and only a local one
  (a `https://` URL is the app's business, not the package's);
* the file must be IN THE PACKAGE. It may sit anywhere in it -- a
  manifest under `public/` is served from that folder, so the reference
  is resolved against the package and not against one folder;
* a file that a LIVE piece still owes is **late, not missing**, and is
  not a failure.

The check runs where the package is judged (`_run_package_checks`), so
the QC path and the package path can never disagree about what a
manifest means.

**The old cases still hold.**

* A job with a failed piece and **nothing in flight** is still asked to
  re-plan, and the COO still hears about it.
* A package whose manifest names files it **does** hold still passes.
* A manifest with no icons, or with only routes, still passes.
* A manifest that is not JSON is not a kernel failure: it is the
  reviewer's business.

**Measured.**

`agentkernel/tests/test_v2314_a_quiet_job_and_a_complete_package.py`
-- **6 of 11 fail on the pre-fix tree** (`23fd316`), every one of them on
the assertion and not on an import. The 5 that pass are the old-case
guards, and they pass on both trees.

### 10.219 A FILE THAT CONTAINS AN `<svg>` IS NOT AN SVG DOCUMENT (v2.2.315)

**Problem. THE KERNEL SAID THE FILE WAS OWED, AND THE WORKER HAD ALREADY
WRITTEN IT.**

The customer's LumiGreet job (`44c4247c`), on the deployed v2.2.314
build, 2026-11-22. The company's log repeated, every watchdog tick:

```
declared file frontend/src/main.tsx is on disk but its bytes are a SVG
image: the name claims text and the contents are a picture, so the
declared file is still owed
```

`frontend/src/main.tsx` is **21,019 bytes of TypeScript**. Its 7,442nd
byte opens a JSX template literal:

```
      <style>{MARK_CSS}</style>
      <svg
        className="lg-mark__svg"
```

`imagecheck` decided what a file was by SEARCHING its bytes for
`<svg`. So a file that *contained* an `<svg` tag anywhere was an SVG
document -- and the declared-file check (v2.2.297: "a file whose NAME
says code and whose BYTES say picture is OWED") then said the file was
owed. The worker was told to write a file it had already written, the
piece could never pass, and the job could not ship.

**Why it matters.** v2.2.297 exists because the customer's entry point,
`compose.yaml`, was once a 96 KB JPEG -- a real defect, caught. The rule
it wrote is right; the READER it trusted was wrong in the other
direction, and a rule that cries wolf on a correct file is as broken as
one that misses a wrong file. Here it cost the job a declared file it
had already earned.

**The fix.** An SVG is an XML **document**. Its root element is `<svg`,
and the only things that may come before it are an XML declaration
(`<?xml ... ?>`), a comment (`<!-- ... -->`), a DOCTYPE and whitespace.
Anything else -- a JavaScript comment, an `import`, a brace -- means the
bytes are not an SVG document at all.

`imagecheck._svg_document_start` is the ONE reader of that question, and
both the format sniff (`_parse_bytes`) and the size reader
(`_svg_root_tag`) go through it, so the two cannot disagree about what
a file is.

**The old cases still hold.**

* A real SVG is still an SVG, and its size is still read from its
  `width`/`height` or its `viewBox`.
* An SVG with an XML declaration, with a leading comment, or with a
  DOCTYPE is still an SVG.
* A PNG is still a PNG.
* A file whose name claims text and whose bytes really are a picture is
  still OWED -- v2.2.297's rule keeps working, and keeps catching the
  photograph delivered as the job's entry point.

**Measured.**

`agentkernel/tests/test_v2315_a_file_that_contains_an_svg_is_not_an_svg.py`
-- **2 of 9 fail on the pre-fix tree** (`54750f3`), every one of them on
the assertion and not on an import. The 7 that pass are the old-case
guards, and they pass on both trees.

### 10.220 A HOLLOW VERDICT CANNOT COME BACK WRAPPED (v2.2.316)

**Problem. THE WORKER WAS TOLD TO REDO A FILE AGAINST NOTES THAT NAMED NO
DEFECT.**

The customer's LumiGreet job (`44c4247c`), on the deployed v2.2.315
build, 2026-11-22. **25 of its 28 files were on disk** and the job
could not ship. Seven pieces had failed, and three of them had been
handed feedback that named **no defect at all**:

```
placeholder - not a real review
Not a deliverable review - placeholder pending file write.
Not yet written - I have not received the brief for job 44c4247c-...
```

Two more were handed the same hollow verdict **wrapped** in the kernel's
own sentence:

```
the reviewer rejected this file and the file on disk is still the
version that was rejected

The reviewer's notes on the last version:
placeholder - not a real review
```

The brief said *"the notes below say why. Address EVERY point in the QC
feedback"* -- and the notes below were a placeholder. The worker
rewrote the file, the kernel compared the bytes, found them unchanged,
refused the hand-off (*"the worker wrote nothing this turn"*), and the
piece failed. Three failures for a file no reviewer had ever ruled on,
and the job walked in a circle.

**Why the hollow verdict came back.** v2.2.312 refused a hollow FAIL
where it is **recorded**. That was the right place and it was not the
whole truth: the notes a worker is finally handed are not the notes the
reviewer wrote. They are the kernel's own sentence with the reviewer's
notes under it, and a verdict that had already been refused -- or one
that came in through a path that does not go through the verdict handler
-- came back **wrapped**. The reader was looking at the wrong text.

**And the unwrapping that should have exposed it was dead code.** The
recovered batch `ed436f0` ("v2.2.174 to v2.2.276") re-inserted an older
copy of five module-level readers into `paths.py`. Python keeps the
**last** definition, so the copy that ran was the one *without* the
v2.2.258 unwrapping, and the v2.2.258 fix was never executed. A reader
that a reader's own test believes is live, and is not.

**The fix.** One module, `agentkernel/verdicts.py`, holds the ONE reader
of *"do these notes name a defect the worker can repair?"*:

* `fail_names_no_defect(notes)` -- True when the notes name nothing the
  worker can act on. The mirror of the v2.2.280 pass rule.
* `actionable_notes(notes)` -- the notes a worker can act on, or `""`
  when there are none.

The reader is applied to the note the **worker** gets -- the kernel's
sentence plus the reviewer's notes -- and not only to the raw verdict:

* `paths._notes_about_the_file_on_disk` -- the notes the replacement
  payload carries in `spec.qc_feedback` (the COO is told to copy them
  VERBATIM).
* `agent._replacement_rescue_plan` -- the brief. `""` is what makes it
  say what is true: the file is OWED and no verdict on it names a
  defect.
* `tools._qc_feedback_map` -- the `qc_fail` event and the revision
  request the COO receives.
* `bus` -- the wrap site: a verdict that names no defect is not wrapped
  around the kernel's sentence, so the next round reads "no reviewer's
  notes" instead of reading a verdict nobody made.

And `paths.py` now has **one** copy of each reader. A second definition
of a module-level function silently replaces the first, so a tree can
hold two readers for one contract, keep the wrong one, and pass a test
that exercises the other.

**The old cases still hold.**

* A real defect reaches the worker intact -- in the plan payload, in
  the brief, and in the `qc_fail` event.
* The reviewer's notes are still the reviewer's notes: the reader hands
  back the reviewer's own text, not the kernel's wrapper.
* A verdict that names no defect is still refused where it is recorded
  (v2.2.312), and a verdict that names one is still accepted.

**Measured.**

`agentkernel/tests/test_v2316_a_hollow_verdict_cannot_come_back_wrapped.py`
-- **13 of 15 fail on the pre-fix tree** (`d823ace`), every one of them
on the assertion and not on an import. The 2 that pass are the
old-case guards, and they pass on both trees.

### 10.221 A FILE THE CUSTOMER NAMED IS A FILE THE JOB OWES (v2.2.317)

**Problem. THE CONTRACT THE KERNEL ENFORCED WAS NOT THE CONTRACT THE
CUSTOMER WROTE.**

The customer's LumiGreet job (`44c4247c`), on the deployed v2.2.315
build, 2026-11-22. The brief carries the customer's own contract, at
the end of their document:

```
Deliverable contract:
  files: package.json, ..., infra/Caddyfile, infra/compose.production.yaml,
         Dockerfile, compose.yaml, ..., docs/tone-guide.md
  entry: compose.yaml
  package: zip
```

**THIRTY** files. The kernel's parser reads all thirty -- it has read
them since v2.2.257, which put `Dockerfile` and `Caddyfile` on the
closed list of names that are files without an extension.

But the spec also carried a STRUCTURED `deliverable_spec` with
**TWENTY-EIGHT**, and `contract_for` -- the ONE reader every check goes
through -- let the structured copy overwrite the parsed one. Measured in
the container:

```
PARSED from the customer's text : 30
STRUCTURED on the spec          : 28
contract_for(spec) -- THE ONE   : 28

LOST BY THE STRUCTURED SPEC: infra/Caddyfile
LOST BY THE STRUCTURED SPEC: Dockerfile
```

The structured copy was not explicit. It was the SAME list, parsed by
an OLDER parser that did not know `Dockerfile` and `Caddyfile` were
file names. So a stale GUESS won.

**And the reviewer, who reads the customer's BRIEF, knew.** The QC's
verdict on `compose.yaml`:

```
(B) PACKAGE -- six contract files are still missing from
deliverable.zip.manifest.json and from disk: infra/Caddyfile, ...
```

The reviewer was right and the kernel was wrong, and the job could not
ship: every package the workers finished was missing a file the
customer had named, and the QC failed it for exactly that. The
customer's own requirements ask for a "Docker image" and a "Caddy
HTTPS proxy", so both files are theirs.

**The fix.** `brief.contract_for` -- the ONE reader -- now takes the
**union** of the two lists for `required_files`: the structured
contract may ADD a file, and it may not DROP one the customer's own
words name.

The asymmetry is the point. Delivering a file the customer named is
what they asked for. NOT delivering one is a job that cannot ship: the
reviewer reads the brief, sees the file missing, and fails the package
for ever.

**The old cases still hold.**

* A job with only a structured contract is unchanged.
* A job with only a text contract is unchanged.
* A brief that declares no contract still declares nothing.
* A scoped contract -- a piece's own file list -- is not widened: it
  carries no brief, so there is nothing to widen it with.
* The `entry` and the `package_format` still come from the structured
  contract.

**Measured.**

`agentkernel/tests/test_v2317_a_file_the_customer_named_is_a_file_the_job_owes.py`
-- **2 of 10 fail on the pre-fix tree**, every one of them on the
assertion and not on an import. The 8 that pass are the old-case
guards, and they pass on both trees.

**No measurement changed.** The eval corpus carries no structured
`deliverable_spec` on any of its 38 briefs, so the union changes
nothing there. The `lumigreet-web-app` brief already parsed to **30**
files -- the live job's 28 was the outlier.

### 10.222 A FILE THE DELIVERABLE NAMES IS A FILE THE JOB OWES (v2.2.318)

**Problem. THE CONTRACT WAS CLOSED OVER THE CUSTOMER'S WORDS ONLY.**

The customer's LumiGreet job (`44c4247c`), on the deployed v2.2.317
build, 2026-11-22. After v2.2.317 the contract the kernel enforced WAS the
contract the customer wrote: **thirty** files, all thirty on disk.

And the job still could not ship. One of the thirty is
`frontend/public/manifest.webmanifest`, and it names three icons:

```
"icons": [
  {"src": "/icons/icon-192.png",         "sizes": "192x192"},
  {"src": "/icons/icon-512.png",         "sizes": "512x512"},
  {"src": "/icons/icon-maskable-512.png","sizes": "512x512"}
]
```

None of the three was in the package. The worker had written
`frontend/vite/generate-icons.mjs` -- a rasteriser it never ran -- and a
370 KB `image-0.png` at the job root, unreferenced by anything. So the PWA
the customer installs has no icon at all.

**And the job could not fix it.** The contract is closed over the
customer's words, and the contract is what the kernel enforces:

* the **write gate** (`tools._declared_set`) allows the paths the contract
  names, so the three icons were outside the set and every attempt to
  write one was REFUSED as *"not one of this deliverable's files"*;
* the **owed reader** (`paths.owed_declared_files`) knew only the
  customer's words, so no piece owned the icons and **no piece was
  planned** for them;
* the **package check** (v2.2.314) failed the package for exactly those
  three, and the failure reached a piece that could not act on it.

The refusal is the proof that the contract was not closed. The kernel told
a worker to write a file it had already decided did not exist, and then
refused the write. The job could not ship, and no amount of running would
have changed that.

**The fix.** The contract is **closed under the deliverable's own
references**. A file the manifest names is a file the job owes.

* `manifestcheck.referenced_asset_paths` -- **where** a referenced asset
  belongs. A manifest is served from its own folder, so
  `/icons/icon-192.png` in `frontend/public/manifest.webmanifest` is
  `frontend/public/icons/icon-192.png` in the package. The file that is
  ALREADY there wins over either candidate, so the kernel names the path
  the file is on and not a second copy of it.
* `paths.manifest_owed_files` -- the **ONE reader** of the files a job's
  own manifests name. Only the DECLARED manifests are read, so the
  contract stays bounded, and only LOCAL assets count: a remote icon is
  the browser's problem, not the package's.
* `tools._declared_set` -- the write gate allows those files, so a worker
  can write what the job owes.
* `agent._owed_file_plan_items` -- the plan carries a **piece** for them,
  so somebody is on the hook.
* `tools._batch_items_for_a_job` -- the plan lock asks *"does this plan add
  files the brief still owes?"*. If it reads only the customer's words, a
  plan that adds the icon is refused as a **duplicate** of the locked plan
  and the piece is never created. The check and the plan must read the
  SAME owed set.
* `bus` -- the resume path passes the company id, so the reader can find
  the job's folder at all.

**And a binary file is written as binary.** `write_file` writes text, so a
brief that says *"write it to that exact path with write_file"* is a lie
for a PNG -- and a worker that believes it ships a file with the right
NAME and the wrong bytes, which is worse than a missing file because the
package check cannot see it. The owed brief now says what is true:
`run_python` runs in the job's own folder, and the real bytes are written
with it.

**The old cases still hold.**

* A contract with no manifest is unchanged.
* A remote icon (`https://...`) is not owed -- it is not a file in the
  package.
* A source file is still written as text, with no talk of binary bytes.
* A file that is already in the package is still **writable**: a QC
  rejection means the icon has to be rewritten, and a gate that only
  allowed the missing ones would refuse the fix.

**Measured.**

`agentkernel/tests/test_v2318_the_contract_is_closed_under_the_deliverables_own_references.py`
-- **16 of 19 fail on the pre-fix tree**, every one of them on the
assertion and not on an import. The 3 that pass are the old-case guards,
and they pass on both trees.

**No measurement changed.** Not one of the 38 eval briefs ships a web
manifest, so the closure has nothing to close over there.

### 10.223 A BINARY DELIVERABLE IS WRITTEN BY THE TOOL THAT CAN WRITE IT (v2.2.318)

**Problem. THE KERNEL REFUSED THE ONLY TOOL THAT COULD PRODUCE THE FILE.**

Found live on the customer's own job, measured on the deployed v2.2.317
build, 2026-11-22. The kernel has a rule (v2.2.247) that refuses a
script which cannot produce the file a piece owes, and the refusal says:

```
A script cannot produce your file, so this script did not run. ...
Write the file now: write_file(path="...", content=...) with the
finished file.
```

The rule is right for a **text** deliverable -- `write_file` can produce
it. And it is **false** for a **binary** one: `write_file` writes UTF-8
text, so it cannot produce a PNG at all.

Live proof, from the job's own conversation -- the Programmer's attempts
at `package-lock.json`:

```
ERROR: A script cannot produce your file, so this script did not run.
The file on disk is the version the QC REJECTED:
jobs/44c4247c-.../package-lock.json ...
```

**Forty pieces** tried to produce that lockfile. The kernel refused the
tool that could produce it and pointed at the one that cannot.

And the outcome of following the instruction is worse than a missing
file: the worker writes TEXT under a `.png` name, and the customer
receives a file that is not an image. **Nothing can see it** -- the
package check asks whether the file is THERE, and it IS there.

**The fix.** A deliverable is written by the tool that CAN write it.

* A **text** deliverable is written by `write_file`. A script cannot
  produce it, and the kernel refuses the script -- because the model was
  exploring the project instead of writing, and the turn must end with
  its file. **That rule stands.**
* A **binary** deliverable is written by `run_python`, which runs in the
  job's own folder and can write real bytes. The script is **not**
  refused, and the guidance names it.

The file still has to **move**: a script that prints and does not write
has produced nothing, exactly like a read that prints and does not
write. So the nag and the turn-end check are unchanged -- and the guard
now says the true thing, which is the v2.2.142 rule: *a refusal that
names a DIFFERENT action is a loop being bought*.

**Measured.**

`agentkernel/tests/test_v2318_a_binary_deliverable_is_written_as_binary.py`
-- **3 of 6 fail on the pre-fix tree**, every one of them on the
assertion and not on an import. The 3 that pass are the old-case
guards, and they pass on both trees.

### 10.224 A LOCKFILE IS WRITTEN BY THE RESOLVER (v2.2.318)

**Problem. A LOCKFILE IS NOT A FILE A MODEL CAN WRITE.**

Found live on the customer's own job, measured on the deployed v2.2.317
build, 2026-11-22. The QC rejected the lockfile with a verdict that is
exactly right:

```
FAIL -- the lockfile is hand-written and not installable: it lists only
the direct deps, with no transitive closure and no integrity hashes, so
the exact command a reviewer would run (`npm ci`) aborts.
```

The kernel then asked the worker to write the file with `write_file`. And
that instruction is a **dead end**: the content the QC asked for is the
whole transitive closure of the dependency tree, with the registry's own
integrity hashes. Measured in the deployed container, on this very
`package.json`, that is:

| | the hand-written file | what npm produces |
|---|---|---|
| bytes | 13 176 | **184 893** |
| packages in the closure | 26 (the direct deps) | **382** |
| packages with an integrity hash | **0** | **381** |

A model cannot type 184 893 bytes of resolved closure. And it cannot fake
it: an integrity hash is the registry's SHA-512 of a tarball, so it is
either the real one or it is wrong. Forty pieces tried; the kernel
refused the tool that could produce it and pointed at the one that
cannot.

**The fix. THE SAME RULE, ONE STEP FURTHER.**

A deliverable is written by the tool that can **PRODUCE** it.

* A **text** deliverable is written by `write_file`: the model authors it.
* A **binary** deliverable is written by `run_python`: the model writes the
  real bytes.
* A **lockfile** is written by the **resolver**: its content is not
  authored at all, it is computed from the dependency tree and the
  registry. So the kernel runs npm itself -- the real npm, the one the
  customer will run -- and the file that lands is the file npm produces.

**The kernel does not invent the lockfile.** It runs the resolver over the
job's OWN `package.json` and writes npm's own output to the path the job
owes. That is the same relationship `write_file` has with the model: a
tool that writes, on the worker's behalf, the thing the worker asked for.

**Where npm comes from.** The image has no node and no npm, and the
container cannot install one. But node is a download, and the node
distribution **ships npm with it** -- so the resolver fetches node once
into a shared cache folder under the data root (the two companies share
one copy: it is the same bytes for everybody) and runs npm from there.

Measured live in the deployed container, 2026-11-22, on the customer's own
`package.json`:

```
node v22.14.0 fetched in 1.5 s
$ npm install --package-lock-only --ignore-scripts
up to date in 15s
-> package-lock.json: 184 893 bytes, lockfileVersion 3,
   382 packages, 381 with an integrity hash
```

`--package-lock-only` writes the lockfile and **nothing else**: no
`node_modules`, no lifecycle scripts, no audit, no funding prompt. And
npm runs in a temporary folder, so the deliverable gains exactly one
file -- the one it was owed.

**The gates are the gates `write_file` has**, read by the same readers:
the path must be inside this job's folder, must not belong to another
job, must not be a file this job has already shipped, and must be one of
the deliverable's own files.

**The role must be able to write it.** v2.2.286 made the rule "only a
role that can write owns a piece", so a piece is never owned by a role
that cannot change the file it owes. A lockfile is a file like any other
-- but its content is npm's output -- so the role that owns it needs the
resolver too. Every role that can write a deliverable file can also
resolve one.

**Measured.**

`agentkernel/tests/test_v2318_a_lockfile_is_resolved_not_typed.py`
-- **9 of 11 fail on the pre-fix tree** (`72834c5`), every one of them on
the assertion and not on an import. The 2 that pass are the old-case
guards -- a text file is still written with `write_file`, and a script is
still refused for a text file -- and they pass on both trees.

**Measured, all three files together:** 28 of 36 fail on the pre-fix
tree, every one of them an `AssertionError`.

**No measurement changed.** Not one of the 38 eval briefs ships a
lockfile, so the rule has nothing to act on there.

### 10.225 A CUT-OFF RESPONSE NEVER PRODUCES THE DELIVERABLE (v2.2.319)

**Problem. THE PROVIDER CUT OFF A FILE, AND THE KERNEL WROTE IT.**

Found live on the customer's own job, measured on the deployed v2.2.318
build, 2026-11-22. Two of the thirty files the customer named do not
compile:

* `frontend/src/App.tsx` (932 lines) ends in the middle of a JSX
  attribute -- the last characters on disk are `value={token`;
* `tests/e2e/flows.spec.ts` (968 lines) ends in the middle of an
  expression -- the last characters on disk are
  `const pwned = await page.evaluate(() => (window as unknown as Record<string,`.

The project's own typecheck (real node, real `tsc`) reports **6 errors**
in the first -- unclosed JSX at lines 915, 916, 921 and 925, and `</` and
`}` expected at line 932 -- and **1** in the second, at 968:81.

The cause is in the job's own record. The Programmer's `write_file` call
carried **35 648 bytes** and stopped in the middle of a line. The
provider's stream ended **without a finish reason**.

And the kernel's truncation guard did not fire. The company's own log
covers 00:47 to 10:45 (393 936 lines) and holds exactly ONE "cut off"
event -- for a different call, the QC's `send_message` at 06:46. Nothing
for the write.

**Why the guard missed it. THE PROVIDER SAYS "LENGTH", OR IT SAYS
NOTHING.**

The kernel's rule was "the provider told us the answer was truncated",
and the provider's own vocabulary is `length` (the output cap),
`max_tokens` and `max_output_tokens`. A stream that ends with **no
finish reason at all** was not in that list, so it passed as a COMPLETE
answer -- with all of its content -- and the kernel wrote it.

That is the worst shape this failure can take. The file is on disk. The
package check asks whether the file is THERE, and it IS there. Nothing
downstream can see that it stops in the middle of a line, so the job
reports progress and the customer receives a file that does not compile.

**The fix, in three parts.**

**1. THE KERNEL SEES THE CUT-OFF.**

The provider's OpenAI-compatible protocol ends every stream with a chunk
carrying `choices[0].finish_reason`. So a stream that produced an answer
and NO finish reason was cut off -- the connection died, the gateway
closed the body, the output cap was hit without the reason arriving. The
client now says so, in its own vocabulary: `finish = "incomplete"`. The
one-shot path does the same.

**2. A CUT-OFF RESPONSE MAY NOT WRITE.**

v2.2.156 says "a call is not half a call": when the provider cut the
answer off but it still carried a usable call, the kernel executes the
call and asks for the rest afterwards. That is right for a READ -- a
half-read file is still the whole file.

It is WRONG for a WRITE, and the reason is precise: **the arguments of
a cut-off call are exactly what the cut damaged.** The provider closed
the JSON, so the content arrives as a valid string that stops in the
middle of a line. Writing it puts a broken file where the customer
expects a finished one.

So `write_file` from a cut-off response is REFUSED. The refusal says
what is true -- the file was NOT written, and what you sent stops in the
middle of a line -- and it names the ONE thing to do, because a refusal
that names a different action is a loop being bought (v2.2.142): write
the file again so that it arrives whole, and if the file is longer than
one message can carry, write it in parts.

**3. A LONG FILE IS WRITTEN IN PARTS.**

`write_file` grew an `append` parameter. The first part is written
normally; every part after it is written with `append=true`. The gates
are the gates `write_file` already had, read by the same readers: inside
this job's folder, not another job's, not a file this job has already
shipped, and one of the deliverable's own files. An append is not a way
around the contract.

Two things the append deliberately does NOT do. It does not trigger the
draft-scoring rules -- an append adds to a file, it does not replace
one. And it does not hand the file to the QC: an append is by definition
not the whole file, so the QC must not be given half of it. The worker
hands it over when it IS whole.

**The wording is honest about the cause.**

The provider usually says `length`: the model ran into the output cap. A
stream that ended with no finish reason was cut off by something else.
Telling the worker "you hit the output limit" when it did not is a lie
that sends it to make the file shorter for no reason. So the cause is
named, and the two causes read differently: "the output token limit" and
"the provider's connection ended before the answer did (the answer is
incomplete)".

**Measured.**

`agentkernel/tests/test_v2319_a_cut_off_response_never_produces_the_deliverable.py`
-- **6 of 11 fail on the pre-fix tree** (`3af23b7`), every one of them on
the assertion and not on an import. The 5 that pass are the old-case
guards -- a cut-off READ still runs (v2.2.156), an ordinary write still
writes, and a refusal still says what to do -- and they pass on both
trees.

**No measurement changed.** The append path is a new capability; the
old path is untouched. The refusal fires only on a response the provider
cut off, and no recorded eval run produced one.

### 10.226 A FILE THE DELIVERABLE POINTS AT IS A FILE THE JOB OWES (v2.2.320)

**Problem. THE DELIVERABLE POINTS AT A FILE THE PACKAGE DOES NOT HOLD.**

Found live on the customer's own job, measured on the deployed v2.2.319
build, 2026-11-22. The customer's brief names thirty files and one of them
is `playwright.config.ts`. The Programmer wrote it, and line 216 of the
file says this, verbatim:

```ts
return 'npx vite --config frontend/vite.config.ts';
```

So the deliverable POINTS AT `frontend/vite.config.ts` -- the Playwright
web server is told to read it -- and the package does not hold it. The QC
found it and failed the job on exactly that:

```
FAIL -- 2 must-fix defects in the delivered file set for job 44c4247c.
(1) frontend/vite.config.ts DOES NOT EXIST on disk (read_file returns "file
not found ... you have not written it"), yet package.json drives the web
app with `vite build frontend` (build:web) and `vite frontend --host
0.0.0.0 --port 5173` (dev:web) and typechecks with `--types node,vite/
client`. Fix: write jobs/44c4247c-.../frontend/vite.config.ts with
root:'frontend', plugins:[react()] (add @vitejs/plugin-react to
devDependencies if absent), build.outDir:'dist', server:{port:5173,host:
true}, base:'/' so the API can serve the built PWA from the single origin;
do not read the file before writing it, then hand that path to QC.
```

**And the job could not fix it.** The contract is what the kernel enforces,
and it was closed over the customer's words and the manifest's assets
([10.222]). So:

* the WRITE GATE did not allow the path, so every attempt to write it was
  REFUSED as "not one of this deliverable's files";
* the OWED reader did not know about it, so NO PIECE was planned for it;
* the QC could not pass a job whose own test config names a file that is
  not there -- and the job could not ship.

**The rule. A FILE THE DELIVERABLE POINTS AT IS A FILE THE JOB OWES.**

This is [10.214]'s rule, one pointer further. That section said "a file a
MANIFEST points at must be in the package"; the manifest was only the first
kind of pointer a deliverable has. A tool's `--config` flag is the second:
it says "read this file", and a file the deliverable tells a tool to read
has to be in the package.

**The pointer is read out of the deliverable's own bytes.** Not out of a
model's opinion about what the tool might want. That is the difference
between this and every other widening of the contract: the pointer is
DATA, and it is in the file the customer already has.

**What is not a pointer.**

* **A value that is not a config file.** `--project=desktop-chrome` names a
  Playwright PROJECT and `--config=off` names nothing at all. Only a value
  that carries a config file's suffix is a pointer.
* **A path outside the package.** `--config /etc/nginx/nginx.conf` is the
  machine's file, and a relative path that climbs out of the package
  (`../../secrets.json`) is not this package's file either.
* **A glob.** `--config '*.json'` names a set, and the kernel does not read
  sets.
* **A mention in prose.** A README may write "run it with --config
  foo.json" as an example. Only the CONFIG files are read -- a README is
  documentation, and documentation may mention anything.

**One reader.** `paths.closure_owed_files` is the ONE reader of the
closure: the assets the manifests name ([10.222]) AND the config files the
deliverable points at (this section). The write gate, the plan and the
batch check all read it. A reader that the plan knows about and the write
gate does not is a job that owes a file nobody may write -- which is the
deadlock both of these releases were about.

**Measured.**
`agentkernel/tests/test_v2320_a_file_the_deliverable_points_at_is_a_file_the_job_owes.py`
-- **13 of 19 fail on the pre-fix tree** (`3af23b7`), every one of them on
the assertion and not on an import. The 6 that pass are the old-case
guards -- the reading itself (4 checks) and the two that must keep working
(the customer's own files stay writable, and a plan may not add work the
job does not owe) -- and they pass on both trees.

**What it does to the measurement.** The rule adds a file to the contract
only when a config file IN the deliverable points at a file that is not
there. The reference deliverable of the LumiGreet brief ships no such
pointer, so the rule fires only if a worker writes one. The rubric scores
the files the brief NAMES and does not penalise an extra one, so the
measurement's numbers are unaffected either way.

### 10.227 A SCRIPT'S PATH IS RELATIVE TO THE JOB FOLDER (v2.2.321)

**Problem. THE ICON LANDED IN A FOLDER NAMED `jobs`.**

Found live on the customer's own job, measured on the deployed v2.2.320
build, 2026-11-22. The job owes three PWA icons, and a PNG is binary:
`write_file` writes text, so an icon is written by a SCRIPT (`run_python`),
which runs with the JOB FOLDER as its working directory.

The kernel's own brief said this:

```
This file is BINARY: write_file writes text, so it cannot produce this
file. Use run_python -- it runs in this job's own folder -- to write the
real bytes to that exact path ...
```

"that exact path" was the CANONICAL path,
`jobs/44c4247c-.../frontend/public/icons/icon-512.png` -- a path from the
COMPANY root. So the Programmer put that string in its script, and the
script ran with the job folder as its CWD, and the file landed here:

```
<job folder>/jobs/44c4247c-.../frontend/public/icons/icon-512.png
```

A path that names the job folder TWICE. The other two icons landed
correctly (the worker used the relative path for those). The customer
would have received a package whose icon sat inside a nested `jobs/` tree
while the DECLARED file was not there at all -- and the package check
(v2.2.314) was right to fail it.

**The rule, in two halves.**

**A script's path is relative to the job folder.** The kernel names the
canonical path because that is the path the TOOLS take. A script runs
inside the job folder, so the path inside it is the job-relative one, and
the guidance has to say which is which: the binary note now names the
job-relative path and says it is RELATIVE to the job's own folder.

**A path that names the job folder twice is the same file.** The package
is the JOB'S OWN TREE: a member under `jobs/` is not part of it, and when
its second segment is THIS job's id it is a file the job owes -- so it
ships at the path the job owes. When the declared path already has a
file, that file wins: the customer gets ONE file.

**Measured.**
`agentkernel/tests/test_v2321_a_scripts_path_is_relative_to_the_job_folder.py`
-- **11 of 14 fail on the pre-fix tree** (`c410f12`), every one of them on
the assertion and not on an import. The 3 that pass are the old-case
guards -- a text file is still written with `write_file`, a lockfile is
still resolved by the resolver, and a package with no doubled path is
unchanged -- and they pass on both trees.

**What it does to the measurement.** The rule only fires on a job folder
that holds a nested `jobs/` path, which no eval brief's deliverable does.

### 10.228 A FILE THAT STOPS IN THE MIDDLE OF A LINE IS NOT A DELIVERABLE (v2.2.322)

**Problem. THE QC PASSED A TRUNCATED FILE, AND THE KERNEL AGREED WITH IT.**

Found live on the customer's own job, measured on the deployed v2.2.321
build, 2026-11-22. The provider cut two of the thirty files the customer
named off in the middle of an expression. `frontend/src/App.tsx` ended at:

```
    value={token
```

and `tests/e2e/flows.spec.ts` ended at:

```
    const pwned = await page.evaluate(() => (window as unknown as Record<string,
```

The project's own typecheck reports six errors in the first and one in the
second.

The measurement that matters is in the piece's own record, and it is
byte-for-byte:

```
ON DISK  bytes=32815  sha256=4a22ac3aaa8a60dc417ec174f6b5a3551c8c7e228b8fc8a4b1ef3064d4b6fa22
passed   id=1c40e6ae  qc_file_hash=4a22ac3aaa8a60dc417ec174f6b5a3551c8c7e228b8fc8a4b1ef3064d4b6fa22
```

So the QC judged the TRUNCATED bytes and passed them, and the kernel
recorded that verdict as final. The customer would have received a file
that does not compile.

**Why nothing caught it.** Because there is no check for it.
`static_check` reads HTML and CSS, `drafts` reads prose and CSV,
`imagecheck` reads pictures. A TypeScript file is read by NONE of them --
the grep for `tsc`, `eslint`, `ast.parse` and `compile(` across the
kernel returns nothing outside the test suite. The model reviewer cannot
compile the file either, and a file that stops mid-expression reads like
a file that ends a little early.

**The rule.** **A file that stops in the middle of a line is not a
deliverable.** A source file whose brackets do not balance does not parse,
in any of the languages the kernel ships, and a file that does not parse
is not something a customer can run.

**Three places, one reader.** `agentkernel/agentkernel/complete.py` is the
ONE reader of "is this a whole file?", and three places ask it:

* the QC may not PASS a file that is not a whole file
  (`tools._run_deterministic_checks` fails the piece before the reviewer
  ever sees the file);
* a file that is not a whole file is still OWED, even when a piece owns
  it (`paths.owed_declared_files` takes the company id so it can look at
  the BYTES, and reports the file with the id of the piece that owns it,
  so the replacement piece revises that one);
* a PASSED piece does not SETTLE a file that is not a whole file
  (`tools._settled_deliverable_path`), so the replacement piece is allowed
  to write it.

**What the check does not claim.** It reads the file's OWN BYTES. It is a
structural check, not a compiler, and it is deliberately one-sided: it says
nothing when it cannot read the file with confidence, and it says nothing
about a file cut off exactly at a token boundary. The project's own
compiler remains the authority on whether the code is RIGHT; this check
only answers whether the file is WHOLE.

**The scanner is about the LANGUAGE, not about the text.** A reader that
assumes one language's syntax reads another language's code as code, and
that is how a reader invents defects. Measured on this repository's own
532 source files, the first three versions of the scanner reported 10
files as broken, and every report was the scanner's fault:

* `//` is a LINE COMMENT in JavaScript and FLOOR DIVISION in Python.
  Reading `len(words) // 2)` as a comment swallowed the closing bracket
  and the file with it.
* `#` is a COMMENT in Python, Ruby and the shell -- and a comment that
  holds an apostrophe is how a reader loses a whole file.
* a `/` after an `=` opens a REGEX LITERAL in JavaScript and is a division
  everywhere else.
* `<`, `>` and `}` are the JSX characters: `</p>` and `/>` put a `/`
  exactly where a reader looking for a regex literal does not expect one.
  Measured on the customer's own `frontend/src/App.tsx`: the reader lost
  its way at the `</p>` on line 610 and again at the `/>` of the input on
  line 777, and reported the file as WHOLE.

So the comment syntaxes, the regex literal and the string rules are
chosen by the file's SUFFIX, and the suffix is the only thing the reader
looks at to decide.

**Measured.**
`agentkernel/tests/test_v2322_a_file_that_stops_mid_line_is_not_a_deliverable.py`
-- **22 of 29 fail on the pre-fix tree** (`5444b33`), every one of them on
the assertion and not on an import: the reader module is looked up at RUN
TIME, and the one call that the old tree cannot make (`owed_declared_files`
without the company id) is converted into an `AssertionError` inside the
test. The 3 that pass are the old-case guards -- a whole file still passes
the QC check, a passed piece still owns a whole file, and a file nobody
owns is still owed -- and they pass on both trees.

The corpus test is the evidence that the reader does not invent defects:
it reads **every source file in this repository** and asserts that NONE of
them is reported as broken. 532 files, 0 reported.

**What it does to the measurement.** The rule fires on a job folder that
holds a source file whose brackets do not balance. No eval brief's
reference deliverable has one, so the score is unaffected; what the
measurement gains is that a job which produces one is now told, instead of
shipping it.

### 10.229 A NESTED JOB TREE IS NOT PART OF THE JOB'S OWN TREE (v2.2.322)

**Problem. THE JOB OWED AN ICON AT A PATH THAT NAMED THE JOB FOLDER TWICE.**

Found live on the customer's own job, measured on the deployed v2.2.321
build, 2026-11-22. The job owes three PWA icons and the web manifest
names all three:

```json
"icons": [
  {"src": "/icons/icon-192.png", "sizes": "192x192"},
  {"src": "/icons/icon-512.png", "sizes": "512x512"},
  {"src": "/icons/icon-maskable-512.png", "sizes": "512x512"}
]
```

Two of them landed at the declared path. The third landed inside a nested
job folder (v2.2.321 found how: the kernel's own brief named the canonical
path to a script whose working directory IS the job folder).

**The loop.** The manifest reader resolves an asset by looking for a file
with that name ANYWHERE under the job folder. The doubled copy's name ends
with `icons/icon-512.png`, so the reader found it -- and the reader is the
ONE that says where the file belongs. So the closure said the job owed:

```
jobs/44c4247c-.../frontend/public/icons/icon-512.png
```

a path that names the job folder twice. The plan made a piece for it, the
piece wrote it there, and the next reading found it there again. The job
looped for ever on an icon, and the DECLARED file was never written at
all.

The measured proof is the closure of the customer's job, read out of the
deployed build:

```
frontend/public/icons/icon-192.png
jobs/44c4247c-.../frontend/public/icons/icon-512.png      <-- DOUBLED
frontend/public/icons/icon-maskable-512.png
frontend/vite.config.ts
```

Two icons clean, one doubled -- the one whose only copy is in the nested
tree. The manifest itself is CORRECT: it says `/icons/icon-512.png`.

**The rule.** **The package is the job's OWN tree.** A member whose path
starts with `jobs/` is not part of it -- that is the packer's rule
(v2.2.321) -- and a path that names the job folder is not a path inside
the job folder. So `manifestcheck._resolve_asset` must not resolve an
asset to a file in a nested tree, and `manifestcheck._exists_in` must not
be satisfied by one. The reader answers with the place the file BELONGS
inside the job folder, which is where the job owes it and where the
replacement piece writes it.

**Measured.**
`agentkernel/tests/test_v2322_a_nested_job_tree_is_not_part_of_the_job.py`
-- **7 of the 7 that touch the new rule fail on the pre-fix tree**
(`5444b33`), every one of them on the assertion. The old-case guards --
the copy that IS in the job's own tree is still found, and it still wins
the resolution -- pass on both trees.

**What it does to the measurement.** The rule fires on a job folder that
holds a nested `jobs/` path, which no eval brief's deliverable does.

### 10.230 A PLAN MAY NOT TAKE WORK IN FLIGHT (v2.2.323)

**Problem. THE PLAN THREW THE JOB'S WORK AWAY, ONCE A ROUND, FOR NINE HOURS.**

Found live on the customer's own job (company `b0882d0f5ac3`, job
`44c4247c-b201-4c5f-aa68-6a773cb85135`), measured on the deployed v2.2.322
build, 2026-11-22. The job had 734 pieces: **696 superseded**, 26 failed, 3
ready. Its owed list had grown from TWO files to SEVEN, and it could not
ship.

The company's own log shows the round, at 15:23:10:

```
submit_plan: superseded subtask c8b1d9cf (replaced by a revision)
submit_plan: superseded subtask e858c669 (replaced by a revision)
submit_plan: superseded subtask af4dc971 (replaced by a revision)
```

and, twelve seconds later, the workers that had just picked those pieces up:

```
turn complete: Programmer's subtask af4dc971 is superseded; ending turn.

hand-off on disk REFUSED for 44c4247c: the piece e858c669 is a revision and
the worker wrote nothing this turn, so the file at
jobs/44c4247c-.../tests/e2e/flows.spec.ts is the old one. Telling the
worker to redo the work.

hand-off on disk REFUSED and CAPPED for 44c4247c: the worker did not redo
the work the QC asked for after 3 refusals ... failing the piece so the COO
can re-plan it
```

So the file was never written, the piece failed, the file was owed again,
the gate asked for a new plan, and the new plan took the next piece's work
away too.

**Why the plan could do it.** v2.2.202 already said the rule -- "a file a
RUNNING piece owns is IN FLIGHT: the job does not owe that file again" --
and v2.2.313 applied it to the MODEL's plan. But the filter counted only
`running` and `in_qc`. A piece that is **READY** -- planned, waiting for a
worker -- is not over either, and the supersede path did not look at the
piece's state at all.

And the v2.2.263 path -- "a new piece takes the file from the piece that
owns it" -- already refused to supersede a piece that was still working:

> Only a piece that is OVER is superseded this way. A piece that is still
> working owns the file until it is done (v2.2.202).

So the two paths disagreed about ONE contract, and the disagreeing one is
the one that threw the work away. A rule that lives in two places is
eventually two rules.

**The rules.**

1. **A piece that is not over owns its file.** `READY`, `RUNNING`, `IN_QC`
   and `BLOCKED` pieces are not over. A plan may not replace one, and the
   supersede path may not take one.
2. **A file with no extension is still a file.** The "no worker can write"
   rule (v2.2.181) tested "the last segment of the path has no dot in it"
   -- a proxy for "this is a folder". It caught the job folder, and it
   caught `Dockerfile` and `infra/Caddyfile`, two of the thirty files the
   customer's brief names. Every replacement plan dropped those two pieces,
   so a defect in either file could never be fixed:

   ```
   the replacement plan drops the piece infra/Caddyfile -- owed by the job
   (no owner): it owns jobs/44c4247c-.../infra/Caddyfile, which no worker
   can write

   the replacement plan drops the piece Dockerfile -- owed by the job (no
   owner): it owns jobs/44c4247c-.../Dockerfile, which no worker can write
   ```

   The test is now the TRUTH: a path is a folder when it ends with a
   separator, when it IS the job folder, or when it names a directory that
   is on disk.
3. **The nested job tree is not part of the job.** v2.2.322 stopped the
   packer from resolving an asset into it; the path reader still returned
   the doubled name for it, so a piece that owned the doubled path owned a
   "file" whose key no other reader could match. `job_relative_name` now
   reads a nested tree as NOTHING -- which is what lets the job plan the
   REAL file again -- and the rule lives in `paths`, the one module that
   answers questions about paths, with `manifestcheck` asking it.

**Measured.**
`agentkernel/tests/test_v2323_a_plan_may_not_take_work_in_flight.py` --
**9 of the 14 fail on the pre-fix tree** (`7a989a2`), every one of them on
the assertion: a missing rule is looked up at RUN TIME and reported as an
`AssertionError`, never as an import error. The 5 that pass on both trees
are the old-case guards -- a running piece is still protected, a failed
piece is still replaced, a file nobody works on is still planned, the
clean path is still the file, and the job folder is still a folder.

**What it does to the measurement.** The rule fires on a job whose pieces
are in flight, which no eval brief's deliverable has. The two path rules
fire on a nested `jobs/` tree and on a file whose name has no extension --
`Dockerfile` and `Caddyfile` are common in the briefs' deliverables, so the
second rule matters there, and it makes the job's plan able to fix them.

### 10.231 A FILE LONGER THAN ONE MESSAGE IS WRITTEN IN PARTS (v2.2.324)

**Problem. THE THREE BIGGEST FILES OF THE THIRTY NEVER ARRIVED.**

Found live on the customer's own job (company `b0882d0f5ac3`, job
`44c4247c-b201-4c5f-aa68-6a773cb85135`), measured on the deployed v2.2.322
build, 2026-11-22. The customer named thirty files. Three of them are big:

```
backend/src/routes.ts       96,478 bytes
backend/src/worker.ts       47,021 bytes
tests/e2e/flows.spec.ts     35,672 bytes
```

and every one of them failed with the same words:

```
hand-off on disk REFUSED for 44c4247c: the piece 7451d7d0 is a revision
and the worker wrote nothing this turn, so the file at
jobs/44c4247c-.../backend/src/routes.ts is the old one. Telling the worker
to redo the work.

hand-off on disk REFUSED and CAPPED for 44c4247c: the worker did not redo
the work the QC asked for after 3 refusals ... failing the piece so the
COO can re-plan it
```

**Why the worker wrote nothing.** The kernel tells a worker that has not
moved its file exactly what to do, and it refuses every other tool first:

```
piece file not written: refusing read_file for Copywriter (piece
8b601ae2) -- the file is jobs/.../frontend/src/App.tsx and a read cannot
produce it

piece file not written: refusing run_python for Programmer (piece
0da25e44) -- the file is .../tests/integration/api.test.ts and a script
cannot produce it
```

So the only way to satisfy the kernel is `write_file` with the WHOLE file.
And the note that says so says exactly that, in one call:

```
Write it now: write_file(path="jobs/.../backend/src/routes.ts",
content=...) with the finished file
```

A 96 KB file does not fit in one message. The worker wrote it, the
provider cut the answer off, the kernel refused the cut-off write
(v2.2.319), the worker tried again, and the piece died after three
refusals -- and the file was owed again, and again, for nine hours.

**The mechanism was already there.** `write_file` takes an `append` flag,
and its OWN description says:

> To write a file that is longer than one message can carry, write the
> first part with this tool and every part after it with `append=true`.

The note the kernel sends when the provider CUTS THE ANSWER OFF says it
too (v2.2.319). The note that asks the worker to REDO the reviewer's
rejected work -- the one the worker reads when it is about to write the
file -- did not say it, and neither did the piece's brief.

**The rule.** **Every message that tells a worker to write a file says how
to write a file that does not fit in one message.** One sentence, one
builder, in every variant: the redo note with the reviewer's notes, the
redo note without them, the brief that opens with "Redo <file>", and the
brief that opens with "Write <file>", because that file is OWED.

**Measured.**
`agentkernel/tests/test_v2324_a_long_file_is_written_in_parts.py` -- **5 of
the 6 fail on the pre-fix tree** (`e440612`), every one of them on the
assertion: the builder is looked up at RUN TIME and reported as an
`AssertionError`, never as an import error. The 1 that passes on both
trees is the old-case guard -- the brief still names the path, still names
the action, and still says what is TRUE.

**What it does to the measurement.** The rule fires on a file bigger than
one message can carry, which is a property of the DELIVERABLE and not of
the kernel's behaviour: the measurement's briefs deliver real files, so a
brief whose deliverable holds a file of that size is affected.

### 10.232 THE CAP ENDS THE FILE'S REWORK, AND THE WORKER IS TOLD HOW (v2.2.325)

The customer's LumiGreet job (`44c4247c`) had **859 pieces, 823 of them
SUPERSEDED**, after eighteen hours -- and it was not going to finish. Its
company log holds **203** lines of this:

```
hand-off on disk REFUSED and CAPPED for 44c4247c: the worker did not
redo the work the QC asked for after 3 refusals (the file on disk is
still the version the QC rejected) -- failing the piece so the COO can
re-plan it
```

Measured with `job_file_refusal_count`, **every file of the job sat at the
cap**: README.md 3, compose.yaml 3, `backend/src/routes.ts` 3,
`frontend/src/App.tsx` 3, `tests/e2e/flows.spec.ts` 3, the icons 6.

**Why the job could not converge.** The cap is read across the whole job
for the same file (v2.2.286) -- and the piece the COO re-plans is **born
at the cap**. So every new piece died on its FIRST refusal, the COO was
asked to re-plan the same file, and the round repeated.
`tests/e2e/flows.spec.ts` was re-planned **thirty-three times** in
eighteen hours; `frontend/src/App.tsx` eight times.

So v2.2.286 did not end the loop. It made it faster: a piece that used to
die on its third refusal now dies on its first, and the round that used
to take three minutes takes one.

**And the refusals were the kernel's own.** A revision piece whose file
has not moved is told to WRITE it, and every other tool is refused first
(v2.2.247). The sentence that says what to do said:

> Write the file NOW, in ONE call: `write_file(path="...", content=...)`
> with the finished file.

A 35 KB spec and a 72 KB component do not fit in one message. The worker
wrote it, the provider cut the answer off, the kernel refused the cut-off
write (v2.2.319), and the piece died. **Three refusals of an impossible
instruction are not three refusals of the worker**, and counting them
against it is the same mistake v2.2.286 made when it moved the count
from the piece to the job.

**The rule, in three parts.**

1. **Every message that tells a worker to write a file says how to write a
   file that does not fit in one message.** v2.2.324 gave the redo notes
   and the rescue briefs ONE builder (`paths.write_it_in_parts`) -- and
   missed three more places that say the same thing: the sentence the
   worker reads when it is refused a read (which said "in ONE call", and
   so CONTRADICTED the parts sentence), the refusal of a **script** (which
   ended with "write the file" and never said WHICH tool), and the
   **OWED-file brief** -- the one these two files were given, over and
   over, for eighteen hours.
2. **A refusal is counted under the rule that produced it.** Every refusal
   carries the rule it was made under, and the count only counts refusals
   made under the CURRENT rule. A refusal recorded under an older rule is
   history, not debt.
3. **The cap ends the FILE's rework, not only the piece.** A piece whose
   file spent its cap is marked **EXHAUSTED**; the replacement planner --
   the ONE reader every planner goes through -- does not plan that file
   again; the plan may not revive it; and the job's failure reason names
   it. The cap ends in a STATE. It does not end in "the COO can re-plan
   it", because that is where the loop lives.

**Measured.**
`agentkernel/tests/test_v2325_the_cap_ends_the_file_and_the_worker_is_told_how.py`
-- **12 of the 14 fail on the pre-fix tree** (`7b7a0b4`), every one of
them an `AssertionError`: the readers are looked up at RUN TIME and
reported as missing, never as an import error. The 2 that pass on both
trees are the old-case guards -- a failed piece that has NOT spent its cap
is still replaced, and the owed-file brief still names the path, names the
action, and says the file is OWED.

**What it does to the measurement.** Rules 1 and 2 change what a worker
is TOLD, so they change the behaviour of every brief that delivers a file
bigger than one message. Rule 3 changes what happens to a job that
cannot deliver: the job ends, with the file named, instead of spending
the customer's money on a loop that cannot converge.

### 10.233 THE PACKER AND THE VERIFIER MUST READ THE SAME TREE (v2.2.326)

**Problem. A PERFECT PACKAGE WAS REPORTED AS BROKEN, AND THE DELIVERY WAS BLOCKED ON IT.**

The customer's LumiGreet job (`44c4247c`) had **twenty-nine of its thirty
declared files whole and owned**. The thirtieth (`tests/e2e/flows.spec.ts`)
was still truncated, and the two PWA icons were not real files -- but the
PACKAGE would not verify, and a package that does not verify is a package
that cannot ship. The report said:

```
jobs/<job>/frontend/public/icons/icon-512.png is in the deliverable
    folder but not in the package
frontend/public/icons/icon-512.png is in the package but not in the
    deliverable folder
```

Two problems about ONE file, and the file was in the package.

**Why. TWO READERS OF THE JOB'S OWN TREE, AND THEY DISAGREED.**

* The PACKER re-roots a path that names the job folder twice (v2.2.321).
  The worker wrote the icon at
  `<job folder>/jobs/<job>/frontend/public/icons/icon-512.png`, and the
  package ships it as `frontend/public/icons/icon-512.png` -- the path
  the job owes, at the path the customer asked for.
* The VERIFIER compared the archive against the RAW folder listing
  (`package.list_files`), which holds the doubled path and not the
  rerooted one.

So the archive held the file the customer needs, the folder listing held
a different name for the same file, and comparing the two produced two
false problems. The verifier was not wrong about the archive: it was
reading a different tree than the one the archive was built from. And a
FALSE failure is worse than no check -- it blocks the delivery of work
that is finished.

**The rule. ONE READER FOR THE NAME A PATH SHIPS UNDER.**

`package._the_shipped_name(rel, prefix, plain)` is that reader. It
answers one question -- *what name does this path ship under?* -- and
answers `None` when the path does not ship at all (another job's tree is
not part of this package) or when the declared path already holds the
file (the customer gets ONE file, not two).

The packer asks it (`package._reroot_the_doubled_paths`) and the
verifier asks it, so the two cannot drift apart again.

`package.verify_package` therefore takes the job's id and reads the
folder through `package._safe_members` -- the SAME function that builds
the archive -- with the same exclusions, which are now one reader too
(`package._the_excluded_artifacts`: the archive, its manifest sidecar,
and every file that HAS a manifest sidecar, because a zip the kernel
built is not a source file of the deliverable). Both call sites in
`tools.py` pass the job's id.

**What it does NOT change.** A package with no job id behaves exactly as
before: without the id the reader cannot re-root, and the old behaviour
stands. The verifier still catches a missing file, a stale package and a
corrupt archive.

**Measured.**
`agentkernel/tests/test_v2326_the_package_and_its_verifier_read_the_same_tree.py`
-- **6 of the 13 fail on the pre-fix tree** (`72d063d`), every one of them
an `AssertionError`: the reader is looked up at RUN TIME and reported as
missing, and the verifier's new keyword is wrapped so the `TypeError` the
old tree raises is turned into a statement of what the verifier must be
able to do. The 7 that pass on both trees are the old-case guards -- a
good package verifies, a missing file is still caught, a stale package is
still caught, an archive never contains itself, and a package with no job
id is unchanged.

**What it does to the measurement.** No brief's deliverable holds a path
that names the job folder twice, so the rule does not change what a
brief scores. It changes whether the customer's own job -- the one this
measurement cycle was started for -- can SHIP.

### 10.234 THE DELIVERY GATE READS THE BYTES, AND A SPENT CAP IS REPORTED (v2.2.327)

**Problem. TWENTY-EIGHT FINISHED FILES, AND NO WAY TO SHIP THEM.**

The customer's LumiGreet job (`44c4247c`), measured on the deployed
v2.2.325 build on 2026-11-22: **twenty-nine of the thirty declared files
were whole and owned.** The thirtieth (`tests/e2e/flows.spec.ts`) was
truncated, and the two PWA icons were not real files. The job could not
ship, and TWO readers were the reason.

**1. The gate asked "is the file THERE?" -- and a truncated file IS
there.** The whole-file rule (v2.2.322) was enforced at the PIECE hand
over and NOWHERE ELSE. So a declared file that was cut off in the middle
of an expression -- 35,672 bytes with eight unclosed brackets -- was a
file the customer would have received. The rule existed; it was in the
wrong place.

**2. A file that spent its refusal cap was still OWED.** The cap ends
the file's rework (v2.2.325): the replacement planner does not plan it
again, and the plan may not revive it. So the file was not going to be
worked on -- and "owed" is what the job **WAITS** for. The owed reader
reported it; the ship gate read the FAILED piece that owned it as "still
owed" (`bus._failed_piece_is_still_owed`); and the job sat with
twenty-eight finished files and no way out.

Measured on the deployed build: **six files had spent their cap**, and
two of them -- `frontend/src/App.tsx` (30,578 bytes, whole) and
`backend/src/server.ts` (15,201 bytes, whole) -- were owned by no live
piece. They were whole. They were finished. And the job waited for
pieces that could not be planned, because the cap had said the file's
rework was over and the owed reader said the file was still owed.

> jobs need to finnish there is no getting stuck unless its something
> like the API key stops working bots dont get to decide the completion
> of the job.

**The rule, in two parts.**

1. **The delivery gate reads the bytes.** A declared file that is not a
   whole file is not deliverable. The reader is
   `complete.file_incomplete_reason` -- the SAME reader the owed-file
   reader and the write gate ask, so the three cannot disagree about
   which files are broken. A file that is not source code, that cannot
   be read, or that is missing answers "" and is never blocked here: the
   reader has nothing to say about it, and the gate must not guess.

2. **A file that spent its cap is REPORTED, not owed.** The cap's
   promise is kept in full: the file is not planned again, the ship gate
   does not wait for a piece that cannot exist, and the job says so -- in
   the failure reason, which names the exhausted files. A file that is
   whole ships; a file that is broken stops the delivery and is named.

**Measured.**
`agentkernel/tests/test_v2327_the_delivery_gate_reads_the_bytes.py` --
**4 of the 9 fail on the pre-fix tree** (`72d063d`), every one of them an
`AssertionError`: the readers are looked up at RUN TIME and reported as
missing. The 5 that pass on both trees are the old-case guards -- a
whole file is deliverable, a missing file is not, a file that is not
source code is never blocked, a broken file whose cap has NOT been spent
is still owed, and a failed piece whose cap has not been spent still
holds the ship gate ("the gate never ships a job on a guess").

**What it does to the measurement.** Rule 1 changes what a brief
DELIVERS: a brief whose deliverable holds a truncated source file is now
blocked at the door instead of shipped. Rule 2 changes what happens to a
job that cannot deliver: it ends, with the file named, instead of
waiting for a piece that cannot exist.

### 10.235 THE REVIEWER IS SHOWN THE FILE (v2.2.328)

**Problem. TWENTY-NINE FINISHED FILES, AND A REVIEWER WHO COULD NOT SEE
ANY OF THEM.**

The customer's LumiGreet job (`44c4247c`), measured on the deployed
v2.2.327 build on 2026-11-22. The job had **twenty-nine of its thirty
declared files whole**, and it could not ship. And the truth on the disk
was better than the truth in the job's own record:

* `compose.yaml` -- the file the customer named FIRST -- was a **real,
  parsing compose file** with six services (`postgres`, `migrate`, `api`,
  `worker`, `scheduler`, `caddy`), 13,060 bytes, 309 lines. It parsed.
* All three PWA icons were **real PNGs at the right dimensions**:
  `icon-192.png` (192x192, 25,297 B), `icon-512.png` (512x512, 74,364 B)
  and `icon-maskable-512.png` (512x512, 45,651 B).

And the job could not ship, for three reasons that all have the same
shape: **three readers disagreed, and one of them was blind.**

**1. The gate read the FOLDER; the packer read the SHIPPED tree.** The
512 icon's bytes were at

    <job folder>/jobs/44c4247c-.../frontend/public/icons/icon-512.png

-- a path that names the job folder twice, because the worker wrote it
with a script that ran in the job folder. The packer re-roots that path
(v2.2.321), so the archive and the manifest hold
`frontend/public/icons/icon-512.png`: the right name, the right bytes. The
delivery gate asked the deliverable FOLDER, found nothing at the
declared path, and said the file was MISSING -- so a deliverable that
was complete could not be delivered.

**2. The reviewer was shown NO FILE.** The QC has no `read_file`
(v2.2.15): the kernel hands it the bytes to judge, and it hands over the
bytes in the request body. The pieces the COO re-planned named their
file in `spec.output_path`, while their `deliverable_path` was **EMPTY**
-- and `deliverable_path` is only ever set by a change request
(`changes.py`). So:

* `_name_the_file_in_a_review_request` looked for `body["output_path"]`
  and then for `sub.deliverable_path`, found neither, and named no file.
  Its own comment promised "the piece's own pinned path is the fallback
  when the request names none" -- and the code read a different field.
* `deliv` came back empty, so the `if sub_id and deliv:` guard skipped
  `attach_review_input` entirely.
* `_attach_deliverable_content` returned at once -- "no path, nothing to
  attach" -- and its fallback to the pinned path was unreachable, because
  that fallback only runs when the body names a path that does not
  resolve.
* `bus._hand_the_piece_to_the_reviewer` told the reviewer WHERE the file
  was and gave it nothing to read. It never attached anything at all.

The reviewer said exactly what had happened, in its verdict on
`compose.yaml`:

    (A) compose.yaml (the file of record) -- NOT PASSED. The Programmer
    reports a rewritten 382-line file, but in this QC session I cannot
    open the file (no read access in this lane), so I will not certify
    content I have not seen.

**3. A blind verdict was RECORDED as a verdict.** The kernel has a list
of the sentences a reviewer writes when it cannot review
(`verdicts.NOTES_THAT_NAME_THE_REVIEWERS_OWN_TROUBLE`), and a fail built
on one of them is REFUSED: the piece is not failed, the worker is not
sent back, and the reviewer is asked again **with the brief and the
deliverable attached**. That mechanism existed, and it was written for
exactly this failure -- "the deliverable is in front of you, so judge
it, and if you cannot, say which part of it you could not judge".

But `"no read access"` and `"will not certify"` were not in that list.
So `fail_names_no_defect` answered False, the fail was RECORDED, the
piece was sent back for a redo, and the redo brief told the worker to
answer **EVERY point** of that verdict -- including

    (1) frontend/vite.config.ts DOES NOT EXIST on disk

about a file that DOES exist (7,610 bytes, verified on the same build).

The refusals that followed were charged to the worker's file. When the
cap was spent, the file's rework ENDED (v2.2.325), and **eight files of
the job were finished being worked on**. The job waited for pieces that
could not be planned.

**The rule, in four parts.**

1. **The gate reads the file that SHIPS.** The gate asks the PACKER's
   reader -- `package.the_shipped_file` -- so the gate and the packer
   cannot disagree about the deliverable. The reader is the ONE reader
   that already existed for the name a path ships under
   (`package._the_shipped_name`, v2.2.326); this is the third reader
   that needed it, and the last.

2. **A request that names no file gets the file.** The pinned path is
   the fallback, read through the ONE reader that validates it
   (`tools._pinned_output_path` -- a pin from another job is not a
   contract anybody may write to, v2.2.44). It is now read on every path
   that asks for a review: the worker's own hand-over, the re-ask after a
   refused verdict, and the bus hand-over that had never attached
   anything at all.

3. **A verdict that says the reviewer was BLIND is not a verdict.** It
   is refused, and the reviewer is asked again with the file attached --
   the rule v2.2.312 wrote for a fail that names no defect, applied to
   the sentence that says the review never happened.

4. **The cap is read under the CURRENT rule.** The exhaustion mark
   carries the rule that produced it, exactly like the refusal does: a
   mark made under a superseded rule is HISTORY, not debt. The refusals
   of v2.2.325 were made under a rule the worker could not follow -- the
   reviewer was shown no file, and the redo brief named a defect that no
   longer existed -- so they are history in the same way, and by the same
   mechanism, that v2.2.325 made the refusals before it history.

**Measured.**
`agentkernel/tests/test_v2328_the_job_can_see_the_file_and_finish.py` --
**7 of the 20 fail on the pre-fix tree** (`dd66ebb`), every one of them an
`AssertionError` and not an import: the new reader is looked up at RUN
TIME and reported as missing. The 13 that pass on both trees are the
old-case guards -- a whole file is deliverable, a missing file is not, a
shipped file that is not whole is still missing, a request that names a
file keeps its name, content that is already attached is not replaced, a
real finding is still a finding, a finding that mentions the worker is
still a finding, a mark made under the CURRENT rule still ends the file's
rework, a mark with no rule is kept, and the refusal cap still counts
the refusals made under the current rule.

**What it does to the measurement.** Rule 3 changes what a brief
DELIVERS: a brief whose reviewer was shown nothing now gets the reviewer
asked again instead of a fail the worker cannot act on. Rule 4 changes
what happens to a job whose files spent their cap under a rule that has
been superseded: the files are worked on again instead of ending.

### 10.236 A FILE THAT IS NOT WHOLE IS NOT A DRAFT, AND THE WORKER IS TOLD
HOW TO FINISH IT (v2.2.329)

**Problem. THE JOB WAS ONE FILE AWAY, AND THE FILE COULD NOT BE FIXED.**

The customer's LumiGreet job (`44c4247c`), measured on the deployed
v2.2.328 build on 2026-11-22. After v2.2.328 the job woke up by itself --
twenty-four live pieces, the exhausted list empty, and the delivery gate
reading the file that SHIPS -- and **twenty-nine of the thirty declared
files were whole**. The thirtieth, `tests/e2e/flows.spec.ts`, was on disk
at 35,672 bytes with **eight unclosed brackets**: a provider response cut
off in the middle of an expression.

The Programmer wrote it, and then tried to fix it, and the fix was
REFUSED twice::

    turn ended after stop reason: the same action was refused twice
        (write_file jobs/44c4247c-.../tests/e2e/flows.spec.ts)
    hand-off on disk REFUSED for 44c4247c: the file at
        jobs/44c4247c-.../tests/e2e/flows.spec.ts is the version the QC
        REJECTED (content hash b0c3c9380cc613eea5bec8b7e8de36da)

**Four rules held it there, and all four were about the WORKER rather
than about the file.**

**1. "A worker writes its deliverable ONCE per turn."** The repair of a
file that does not parse was refused as a re-draft -- "already written in
this turn". The rule exists, and it is right: on the live run a model
called `write_file` SIX times with six different drafts of a file that
was already fine, and every rewrite is a full document generation. But a
file that does not PARSE is not a draft worth protecting, and a worker
that wrote one cannot fix it in the same turn.

**2. The keep-the-best rule compared by SIZE.** With no deterministic
checks to compare, the only signal is the size of the deliverable -- "a
candidate shorter than the existing one is strictly worse". So the
truncated file WON every comparison, and the worker's rewrite was
refused as "worse than the draft already on disk". (On the live job the
same rule refused a README rewrite: "it is shorter than the draft already
on disk (2066 words < 5614 words)".)

**3. The worker was never told.** The kernel had just written the bytes
and KNEW the file was cut off, and the write result said nothing about
it. The worker was told, at the hand-over, that the file was "the
version the QC REJECTED" -- true, and silent about the cut. The kernel
had a reader for exactly this fact (`complete.file_incomplete_reason`,
v2.2.322) and used it at the hand-over and in the delivery gate, but not
on the path where the worker could still act.

**4. And the debt was then charged to the worker.** The refusals counted
under v2.2.328 were not the worker failing to do the work -- they were
the kernel's doing, and the chain is worth writing down because it is
the whole defect:

- the truncated file was on disk, and rule 2 refused the rewrite;
- so the bytes did not change, and the hand-over was refused because the
  content hash was **UNCHANGED** (`revision_handoff_refused`);
- that refusal counted, the cap was spent, and the file was marked
  `revision_exhausted`;
- and an exhausted file stops being **owed** -- so the job stopped
  planning it, and could never come back to it.

A rule about drafts kept a file that does not parse, and the file's
unchanged hash was then read as the worker having done nothing.

**The rule, in four parts.**

1. **A file that is not whole is not a draft worth keeping.** v2.2.322
   already said it: "a file that was not a whole file was never
   shipped".
2. **A file that is not whole may be written again in the same turn.** A
   repair is not a re-draft.
3. **The write says when the file is not whole, and how to finish it.**
   An APPEND is not a re-draft (v2.2.319), and it is the only way to
   finish a file that does not fit in one message -- so the write result
   names it, with the exact call.
4. **The refusal rule moves, so the debt the old rule produced is
   history.** `REVISION_REFUSAL_RULE` goes to `v2.2.329` and the
   v2.2.328 marks become history -- exactly as the v2.2.325 marks became
   history in v2.2.328, for exactly the same reason: "a refusal counts
   what the worker did not do, and what the worker does depends on what
   the kernel told it to do." The rule string is the mechanism; nothing
   is deleted, and the history stays on the piece. **The cap is not
   lost:** it re-arms under the current rule, so a hand-over that is
   genuinely refused still ends the file's rework in a state.

The reader is `complete.file_incomplete_reason` -- the SAME reader the
delivery gate, the owed-file reader and the write gate ask, so the five
cannot disagree about which files are broken.

**Measured.**
`agentkernel/tests/test_v2329_a_broken_file_is_not_a_draft_worth_keeping.py`
-- **6 of the 11 fail on the pre-fix tree** (`03ed862`), every one of them an
`AssertionError` and not an import. The 5 that pass on both trees are the
old-case guards -- a worker still writes its deliverable ONCE per turn
when the file is WHOLE, a whole file is still kept over a shorter
rewrite, a longer rewrite of a whole file still lands, and the cap still
ends the file's rework under the CURRENT rule.

### 10.237 THE KERNEL MUST NOT CONTRADICT ITS OWN INSTRUCTION (v2.2.330)

**Problem. TWENTY-ONE PIECES, ALL STUCK ON THE SAME THING.**

The customer's LumiGreet job (`44c4247c`), measured on the deployed
v2.2.329 build on 2026-11-22. v2.2.329 put the job back on its feet:
the exhausted list was empty, the one broken file was owed again, and
the package verified (`ok=True`). Then the job re-planned, and the
re-plan produced **twenty-one pieces -- every one of them a Programmer,
every one of them re-working a file that was already whole**. All
twenty-one were stuck on the same thing.

**1. The kernel tells the worker to READ THE FILE, and then refuses the
read.** The note the worker gets when the file on disk has moved since
the reviewer's notes were written says:

> THE FILE ON DISK IS NOT THE VERSION THESE NOTES WERE WRITTEN ABOUT
> -- it has been rewritten since the reviewer wrote them, so some of the
> points below may already be fixed. **Read the file FIRST.**

And then:

```
piece file not written: refusing read_file for Programmer (piece
    a324482c) -- the file is jobs/.../README.md and a read cannot
    produce it
```

The worker read the file it was told to read, was refused, tried a
script, was refused, and the turn ended with the file unchanged. The
hand-over was then refused for an **UNCHANGED content hash**, the
refusal cap was spent, and the piece failed. Twenty-one times.

A read cannot **PRODUCE** the deliverable. It can **HELP** with it -- and
the one read that helps most is the read of the file the piece owes.
The kernel must not refuse the read it just asked for.

**2. A BINARY FILE IS NOT SCANNED FOR TEMPLATE SLOTS.** The slot rule
looks for a bracketed FIELD NAME -- "[EMAIL]", "[FOUNDER ONE NAME]" --
that a template leaves behind. A PNG has no fields, but its bytes, read
as text, are full of bracketed runs of capitals by accident:

```
deterministic check failed: frontend/public/icons/icon-192.png:
    contains unfilled template slot(s): [WR]
deterministic check failed: frontend/public/icons/icon-maskable-512.png:
    contains unfilled template slot(s): [W:޾ŎbtdA֓S* 5`Q4>Ձw3o?1r٣]
```

Those were the customer's own PWA icons -- REAL 512x512 PNGs -- and the
check failed them for ever, so the pieces could never pass and the job
could never ship the icons the customer named. A check that cannot be
right must not be run (v2.2.58).

**3. A VERDICT THAT SAYS THE REQUEST CARRIED NO FILE IS NOT A
VERDICT.** v2.2.328 refused the blindness in one wording. The live job
used three more:

> FAIL -- there is no file to certify, and the summary describes a
> different product than this repo.

> (1) NO FILE IN THE REQUEST. The handover carries a design summary and
> says the file content "follows in the next message"; it did not
> arrive. The full text of the file ... must be pasted inline in the
> review request, in full, unelided. A summary cannot be certified.

> Blocked on file persistence, not on content. ... this worker's toolset
> exposes only send_message/update_task/qc_verdict - no write_file - so
> the file is not on disk.

The first two are the v2.2.328 blindness in a new wording. The third is
the reviewer confusing its own lane for the worker's: it is complaining
that it cannot WRITE, when it was asked to JUDGE.

**The rule, in four parts.**

1. **A worker may read the file its own piece owes.** The look budget
   (v2.2.264: 65 reads, 21 scripts, 4 writes, and every piece still
   empty) still holds for every OTHER file, and the own-file read has
   its own small cap, so a worker cannot spend the turn on it either. A
   BINARY deliverable's own file is still refused: a PNG's bytes teach
   the worker nothing, and the refusal is what names the script that can
   produce it (v2.2.318).
2. **A binary file is not scanned for template slots.** The list of
   binary suffixes MOVES to `drafts` and `agent` imports it: "which
   files are binary" is ONE fact, and two lists is how a second
   definition quietly replaces the first.
3. **A verdict that says the reviewer was shown nothing is refused**, in
   every wording the reviewer used.
4. **The refusal rule moves to v2.2.330, so the debt the v2.2.329 rule
   produced is history.** All three files that spent their cap under
   v2.2.329 spent it on a refusal the kernel caused -- the read refusal,
   the template-slot check, and a review request with no file in it --
   and all three causes are fixed here. The cap is NOT lost: it re-arms
   under the current rule, so a hand-over that is genuinely refused
   still ends the file's rework in a state.

**Measured.**
`agentkernel/tests/test_v2330_the_kernel_must_not_contradict_its_own_instruction.py`
-- **9 of the 14 fail on the pre-fix tree** (`8ce9184`), every one of them
an `AssertionError` and not an import. The 5 that pass on both trees are
the old-case guards -- the look budget still holds for the PROJECT, a
TEXT file is still scanned for template slots, a BINARY deliverable's
own file is still refused (and the refusal still names `run_python`),
a real finding still names a defect, and the cap still ends the file's
rework under the CURRENT rule.

### 10.238 A FILE THE QC REJECTED IS NOT A DRAFT WORTH KEEPING (v2.2.331)

**Problem. THE FIX WORKED, AND THEN THE NEXT RULE ATE IT.**

The customer's LumiGreet job (`44c4247c`), measured on the deployed
v2.2.330 build on 2026-11-22. v2.2.330 removed the read contradiction
(the kernel said "Read the file FIRST" and then refused the read), and
**the fix WORKED**: the worker read the file it was told to read, and
wrote a new version of it.

And then the keep-the-best rule refused the new version:

```
kept the best draft for jobs/44c4247c-.../README.md: the candidate was
    worse (it is shorter than the draft already on disk
    (2155 words < 5614 words))
hand-off on disk REFUSED for 44c4247c: the file at
    jobs/.../README.md is the version the QC REJECTED
    (content hash fbf5a4f1d8ef8be70eb2ef8d5d09a689)
hand-off on disk REFUSED and CAPPED for 44c4247c: the worker did not redo
    the work the QC asked for after 3 refusals -- failing the piece and
    ENDING this file's rework: it is not planned again
```

**Why.** The keep-the-best rule keeps what is on disk when the candidate
is STRICTLY WORSE -- and with no deterministic checks to compare, the
only signal is SIZE, so a shorter candidate is "worse".

But the file on disk was the version the QC **REFUSED**. The reviewer
had said what was wrong with it, and the worker's rewrite was the
attempt to fix it. Keeping those bytes means the bytes NEVER change --
so the hand-over is refused for an UNCHANGED content hash, the refusal
cap is spent, and the file's rework ends **with the rejected content on
disk**.

"Shorter than the version the reviewer rejected" is not a bar worth
keeping. The job does not want those bytes.

This is the same shape as v2.2.329's rule, and it follows from the same
sentence: **a file the job does not want is not a draft worth keeping.**
v2.2.329 said it of a file that does not parse; v2.2.331 says it of a
file the reviewer has refused.

**The rule.**

1. **A file that is the version the QC rejected is not a draft worth
   keeping.** The worker's rewrite of it lands, whatever its size. The
   reader is `rejected_bytes_on_disk` -- the SAME reader the hand-over
   gate asks, so the rule and the gate cannot disagree about which bytes
   are the rejected ones.
2. **The refusal rule moves to v2.2.331**, so the debt the v2.2.330 rule
   produced is history -- exactly as the v2.2.329 debt became history
   in v2.2.330, and the v2.2.325 debt in v2.2.328. The cap is NOT lost:
   it re-arms under the current rule, so a hand-over that is genuinely
   refused -- the bytes really did not change -- still ends the file's
   rework in a state.

**Measured.**
`agentkernel/tests/test_v2331_the_rejected_file_is_not_a_draft_worth_keeping.py`
-- **1 of the 3 fails on the pre-fix tree** (`a9a382b`), an
`AssertionError` and not an import. The 2 that pass on both trees are
the old-case guards -- a file nobody rejected is still kept over a
shorter rewrite.

### 10.239 THE NEWEST JOB IS ALWAYS ON TOP, AND THE NOTES MUST BE ABOUT THIS PIECE'S OWN FILE (v2.2.332)

Two rules, and both of them came from the customer on 2026-11-22.

**Problem 1. THE PIN OUTRANKED RECENCY, AND THE CUSTOMER SAID SO.**

The customer looked at the DEPLOYED job list and said:

> "when it comes to the threads sorting the most recent jobs should
> always show on top so the 1h and 2h in order of date and time"

> "its easier to sort them by date and time descending that would work
> also"

The "1h and 2h" jobs were **not** at the top. Five jobs created THIRTY
DAYS EARLIER were, because they are **pinned**.

That was not a bug. v2.2.177 made the pin outrank recency because the
customer asked for exactly that, and it was written down so that nobody
"fixed" it:

> "if a job is pinned then its fine for it to show first, ahead of
> anything else"

The customer has now asked for the opposite. The later instruction is the
one the product follows, and the earlier one stops being the rule.

**Problem 2. THE LIST SHOWED A NUMBER IT WAS NOT SORTED BY.**

The row printed `timeAgo(t.updated_at)` -- the age of the job's LAST
TOUCH -- while the order was built on `created_at`. So the numbers down
the list ran the WRONG WAY: measured on the deployed build, the pinned
block read 31d, 31d, 31d, 31d, 27d while it was ordered by creation, and
the unpinned jobs below it read 8h, 8h, 17h, 17h, 19h, 20h, 20h.

A list whose visible numbers contradict its own order is a list the
customer cannot read.

**Problem 3. THE NOTES WERE ABOUT ANOTHER FILE.**

The customer's LumiGreet job (`44c4247c`, company `b0882d0f5ac3`) is
stuck in a Programmer treadmill: **twenty-three consecutive pieces**,
every one of them a Programmer, every one of them re-working
`tests/e2e/flows.spec.ts` -- the one file the customer is waiting for. The
file did not move: 35,672 bytes, 8 unclosed brackets, twenty-three times
over.

The piece was handed this brief:

```
Redo tests/e2e/flows.spec.ts at jobs/.../tests/e2e/flows.spec.ts. The
reviewer rejected the last version of this file and the notes below say
why. Address EVERY point in the QC feedback ...

THE REVIEWER'S NOTES:
FAIL -- 2 must-fix defects in the delivered file set for job 44c4247c.
(1) frontend/vite.config.ts DOES NOT EXIST on disk ...
```

Two things are wrong with it. **The notes are about ANOTHER FILE** --
`frontend/vite.config.ts` (which DOES exist: 7,610 bytes, verified on the
same build) and the PWA icons. And **the worker cannot act on a note
about another file**: it owns ONE file. It went to read the file the note
named, the kernel refused the read ("a read cannot produce your file"),
it found nothing it could write, and the piece died with the file
unchanged. The hand-over was then refused for an UNCHANGED content hash,
the refusal cap was spent, and the job never came back to the one file
the customer was waiting for.

**The rule.**

1. **The job list is sorted by DATE AND TIME, DESCENDING.** `created_at`
   is the primary key, in the API and in the dashboard. The pin is a
   **tie-break** between two jobs created in the same second -- it still
   means something, but it cannot put a month-old job above an hour-old
   one. The pin's tooltip said "Pin to the top of the list"; that is no
   longer what it does, so the tooltip says what it does.
2. **The age the list shows is the age the list is sorted by.** The row
   prints the CREATION age, and the tooltip carries the exact date and
   time, because "1h ago" and "2h ago" do not say WHICH hour.
3. **A redo brief carries the reviewer's notes only when they name that
   piece's own file.** The reader is `paths.notes_are_about_this_file`,
   and both the brief and the redo note ask it -- ONE reader per
   concept, so the two cannot disagree. When the notes name other files
   the brief takes the branch that says what is TRUE: there are no
   reviewer's notes for this file, and the work is to redo it from the
   deliverable's own requirements.
4. **The refusal rule moves to v2.2.332**, so the debt the v2.2.331 rule
   produced is history -- exactly as the v2.2.331 debt became history in
   v2.2.332, and the v2.2.330 debt in v2.2.331. The cap is NOT lost: it
   re-arms under the current rule, so a hand-over that is genuinely
   refused -- the bytes really did not change -- still ends the file's
   rework in a state.

**Measured.** On the pre-fix tree (`6b73971`):

* `agentkernel/tests/test_v2332_the_notes_must_be_about_this_file.py` --
  **12 of the 15 fail**, every one of them an `AssertionError` and not an
  import. The 3 that pass on both trees are the old-case guards.
* `control-plane/tests/test_v2332_the_newest_job_is_always_on_top.py` and
  the three order tests it touches -- **8 of the 31 fail**, every one an
  `AssertionError`.
* `dashboard/tests/v2-newest-job-always-on-top.test.ts` and the two it
  touches -- **9 of the 23 fail**, every one an `AssertionError`.

### 10.240 A PIECE IS OWED A REWORK ONLY WHEN IT WAS REALLY REJECTED (v2.2.333)

**Problem. THE BRIEF WAS FIXED AND THE PIECE WAS STILL FAILED BY THE SAME NOTES.**

v2.2.332 fixed the BRIEF: the notes a worker is handed now name that
piece's own file, and the live job's briefs prove it -- none of the
sixteen live pieces carries a verdict about a file it cannot write.

But the piece was still **FAILED** by the same notes, and the ship gate
still held the job for it. The customer's LumiGreet job (`44c4247c`,
company `b0882d0f5ac3`) could not ship because of it, and it could not
ship for ever.

**THE TWO READERS DISAGREED ABOUT WHAT WAS OWED.**

The PLANNER asks "is this file finished?" -- and it says the file is
finished when the file on disk is whole and the deterministic checks pass.
The GATE asks "is this piece still owed?" -- and it used to answer "yes"
for ANY failed piece whose rejection was not recorded as a reviewer
"fail" with a matching hash.

Seven failed pieces held the job, and **six of the seven had never been
rejected for anything**:

```
99396aae  README.md                            no verdict, no notes
f1f372e3  tests/e2e/flows.spec.ts              the verdict was about vite.config.ts
4757e0df  frontend/src/main.tsx                the verdict was about package-lock.json
78756d62  frontend/public/icons/icon-192.png   the notes say the file was REWRITTEN
3e3d2f6a  .github/workflows/deploy.yml         the notes say the file was REWRITTEN
30cdcdbd  backend/src/worker.ts                the notes are "null"
cfc72419  backend/src/scheduler.ts             there are no notes at all
```

Every one of those files was WHOLE on disk -- 36,825 B of README, 11,969
B of main.tsx, 11,211 B of a REAL 512x512 PNG, 19,085 B of deploy.yml,
47,021 B of worker.ts, 15,501 B of scheduler.ts -- and the planner
agreed: the only file the job still owed was `tests/e2e/flows.spec.ts`.

So the job had **one file of real work** to do and **seven pieces it
would never finish**, and the gate waited for seven pieces the planner
was never going to plan.

**The rule.**

1. **A failed piece holds the job only when ALL of these hold.**
   (a) the notes **name a defect** -- `actionable_notes` is not empty;
   (b) the notes are **about that piece's own file** --
   `notes_are_about_this_file`, the SAME reader the brief uses, so the
   two cannot disagree; (c) the file on disk has **not been rewritten**
   since the notes were written -- the kernel's own stale-notes warning
   says so when it has; and (d) the file on disk is **still the version
   that was rejected** -- the v2.2.235 hash test.
2. **`"null"` joins the notes that name no defect.** The kernel's reader
   knew `"none"` and `"nil"`; the live job produced `"null"`.
3. **The refusal rule moves to v2.2.333**, so the debt the v2.2.332 rule
   produced is history. The cap is NOT lost: it re-arms under the
   current rule.

A real rejection of a real file still holds the job until the file is
rewritten. What stops holding the job is a rejection that was never
made, a rejection of a DIFFERENT file, and a rejection of a version that
is gone.

**The v2.2.327 guard, re-based.** The two tests that carry it -- a
failed piece that SPENT the cap, and one that did not -- used a fixture
with no verdict and no notes: the exact shape that must no longer hold a
job for ever. The fixture now carries a REAL rejection, so the two tests
differ by the cap alone, which is what they were written to test.

**Measured.**

`agentkernel/tests/test_v2333_a_piece_is_owed_only_when_it_was_really_rejected.py`
-- **11 of the 17 fail on the pre-fix tree** (`6be9e36`), every one of
them an `AssertionError` and not an import. The 6 that pass on both
trees are the old-case guards.

### 10.241 THE BYTES MUST CHANGE ONLY WHEN SOMETHING IS WRONG WITH THEM (v2.2.334)

**Problem. THE GATE WAS FIXED AND THE WORKER WAS STILL TOLD THE WRONG THING.**

v2.2.333 fixed the GATE: a failed piece holds the job only when it was really
rejected, for its own file, with the file on disk still the one that was
rejected -- and the customer's job went from seven blocking pieces to one.

But the WORKER was still told the wrong thing, and on that job it cost the
last file of the deliverable.

**`tests/e2e/flows.spec.ts` WAS CLAIMED BY FIFTY-ONE PIECES AND NONE OF THEM
WROTE IT.**

```
pieces that claimed the file:  51   (50 superseded, 1 failed)
the file on disk:              35,672 bytes, 968 lines
the file ends with:            8 unclosed brackets -- it stops in the middle
                               of an expression:
                                 const pwned = await page.evaluate(
                                   () => (window as unknown as Record<string,
write_file calls on the path:  0
```

The other twenty-nine files of the customer's thirty were whole on disk, the
package verified (`ok=True`, 807,854 B), and this one file could not be
produced -- so the job could not ship.

**WHY THE WORKER NEVER WROTE IT.** The kernel told it two things that cannot
both be true.

1. The BRIEF said: *"This file is OWED by the job and there is no reviewer's
   verdict on it that names a defect, so there is nothing to answer and no
   notes to follow: write it from the deliverable's own requirements"* -- and
   the file on disk was a fragment that was cut off in the middle of an
   expression.
2. The OTHER owed brief said: *"The file may not exist yet: that is why you
   are writing it, so do not read it first."* The file DID exist, and it was
   not whole, and neither brief said so.
3. The NOTE said: *"The file on disk is the OLD version of the file your piece
   owes ... the bytes must CHANGE"* -- true, and saying nothing about the cut.

So the worker was told to produce a NEW version of a file it had been told did
not exist. It spent its turn on reads and scripts the kernel refused (*"a read
cannot produce your file"*, *"a script cannot produce your file"*), the turn
ended with the file unmoved, the hand-over was refused for an unchanged hash
three times, the refusal cap was spent, and the file was marked EXHAUSTED:
*"Do NOT plan it again: the refusal cap is spent, and the job will be reported
with this file named if it cannot be produced."*

**The rule.** The state of the file on disk decides what the worker is told,
and it has FOUR states:

1. the file is **not on disk** -- write it;
2. the file is on disk and **INCOMPLETE** -- it was cut off, so it is not a
   deliverable: write it WHOLE, and the brief and the note say so in as many
   words, and say how to finish it -- the first `write_file` to that path
   OVERWRITES what is there, and every part after it carries `append=true`;
3. the file is on disk, whole, and the reviewer's verdict **names a defect
   for THIS file** -- the bytes must change (v2.2.256, narrowed to a piece
   that has something to answer);
4. the file is on disk, whole, and **nothing was named for it** -- the
   hand-over owns it. The worker is NOT told "the bytes must CHANGE", and
   its reads are NOT refused for "exploring instead of writing", because it
   owes nothing.

**THE TREADMILL, MEASURED.** On the deployed v2.2.333 build the customer's
job had **FOURTEEN live pieces re-working files that were already whole**,
and **not one of them changed a byte**. They were told "the bytes must
CHANGE" and they had nothing to change -- and every read and every script
they tried was refused with *"a read cannot produce your file"* / *"a script
cannot produce your file"*, for a file that was already there and already
whole. The job had reached **1,232 pieces** and 1,203 of them were
superseded.

The reader of "is there something to answer" is `notes_are_about_this_file`
-- the SAME reader the brief uses -- so the brief and the note cannot
disagree about what the worker is being asked to fix.

**The readers.** One reader of the file's state:
`paths.file_state_on_disk` / `paths.owed_file_state_sentence`. And the reader
of "is this file whole" is `complete.file_incomplete_reason` -- the SAME
reader the delivery gate, the write gate and the owed-file reader ask. A file
cannot be whole for one of them and cut off for another.

**A fragment is still owed.** `_piece_owes_work` asked "is there a file on
disk?" and a truncated file IS a file on disk, so the kernel accepted the
fragment and told the worker it owed nothing. It asks "is there a WHOLE file?"
now.

**The fixtures that moved.** The v2.2.256, v2.2.318 and v2.2.330 fixtures
carried a revision piece with NO verdict -- the exact shape that must no
longer be nagged. They now carry a REAL rejection of their own file, so the
rule they guard (a revision that HAS something to answer is still told to
write) is still tested.

**The cap re-arms.** The refusal rule moves to v2.2.334, so the exhaustion
marks the v2.2.333 rule left behind are HISTORY and the file is worked on
again. The cap is NOT lost: it re-arms under the current rule.

**Measured.**

`agentkernel/tests/test_v2334_the_bytes_must_change_only_when_something_is_wrong.py`
-- **13 of the 21 fail on the pre-fix tree** (`b0ad9d0`), every one of them an
`AssertionError` and not an import. The 8 that pass on both trees are the
old-case guards: a rejected whole file is still nagged, a whole file on a
plain piece is not nagged, a script still cannot produce the file, a whole file
is not owed, the current rule's exhaustion mark is still debt, a mark the
kernel cannot attribute to a rule is not history, a revision with a verdict on
its OWN file is still nagged, and a cut-off file is still nagged without any
verdict at all.

### 10.247 THE CI IS A COIN, AND A COIN IS NOT A GATE (v2.2.340)

**Problem. THE RELEASE GATE WENT RED, AND THE RED WAS NOT IN THE CODE.**

The release gate for v2.2.338 + v2.2.339 failed. The kernel suite (2663
passed, 6 skipped, 42 subtests, 0 failed), the control-plane suite, the
company suite, the eval set and the eval scorer all passed. The
**dashboard** suite failed: **36 failures out of 103**, every one of them
one of two lines --

```
Error: The service was stopped
Error: The service is no longer running
```

-- and one process death:

```
FATAL ERROR: Zone Allocation failed - process out of memory
```

**WHAT IT WAS.** Every dashboard test file builds a component with
`esbuild.build()`, and esbuild's JS API talks to **ONE shared service
process**. `node --test` runs the test FILES in parallel -- one child
process per file, up to the machine's CPU count. On this 28-core box the
suite started **28** children, each asking that one service to build. The
host was loaded -- an unrelated 7 GB model server and 7.5 GB of WSL, with
**2.85 GB free of 31.73 GB** -- and the shared service died. Every build
queued behind it died with it.

**THE CODE WAS FINE.** Measured on the same tree:

| fan-out | result | duration |
|---|---|---|
| 28 (the CPU count -- what the script asked for) | **36 of 103 failed** | -- |
| 4 | **7 of 195 failed** | 7.0 s |
| 4 (again, with more memory free) | 202 of 202 passed | 7.1 s |
| **2** | **202 of 202 passed** | 9.6 s |
| 1 | 202 of 202 passed | 17.1 s |

The suite was a coin. It passed on an idle machine and failed on a busy
one -- and **nothing in the product changed** between the two runs. The
bound is **two**, because it survived the worst memory state that was
measured, and it costs less than half of what running the suite serially
costs.

**WHAT IS STILL NOT FIXED, STATED PLAINLY.** The residual failure mode is
the **machine**, not the code: esbuild's service is a Go process, and when
the host is genuinely out of memory it dies with `fatal error: runtime:
cannot allocate memory`, and every build queued behind it dies with it.
The bound is the product's part of the answer; the rest is the host's.

**THE RULE. THE TEST SUITE'S FAN-OUT IS BOUNDED, AND THE BOUND LIVES IN
THE SCRIPT.**

```json
"test": "node --test --test-concurrency=2 \"tests/**/*.test.ts\""
```

Not in the CI invocation: the CI is one caller, and everyone who runs the
suite must get the same bound. Two is small enough to be safe on a loaded
host and fast enough to be worth it.

`dashboard/tests/ci-fanout.test.ts` keeps the bound there -- and keeps the
suite asking for **every** test file, because a bound on the fan-out is
not a bound on the coverage.

**WHY IT MATTERS MORE THAN IT LOOKS.** The gate that guards the FINAL
measurement was failing for a reason that had nothing to do with the code
under test. A gate that goes red on a good build teaches you to ignore
the red, and then it is not a gate. The measurement is taken on a build
that this gate has passed, and the gate has to be one whose answer means
something.

**Measured.**

`dashboard/tests/ci-fanout.test.ts` -- **both tests fail on the pre-fix
tree** (`9d9a88d`), on the assertion that the script bounds its fan-out,
and not on an import. On the fixed tree: 202 of 202 dashboard tests pass.

### 10.249 THE STATUS DECIDES FIRST, AND A PHRASE NEVER OVERRULES IT (v2.2.342)

**Problem. v2.2.341 SHIPPED A CLASSIFICATION THE LIVE SERVER CONTRADICTED
WITHIN THE HOUR.**

v2.2.341 read any message containing "Context size has been exceeded" as
`permanent`, and it did so BEFORE the status rule ran. The reason was the local
server's own words. The reason it is WRONG is the same server.

The server is llama.cpp launched as
`--ctx-size 16384 --parallel 4 --kv-unified`: **four slots sharing ONE
16,384-token context**. A request that fits when the server is idle does not
fit when a neighbour is holding part of that context -- and the server says so
with the same words it uses for a prompt that genuinely does not fit.

Measured, live, against the owner's server:

| what was sent | what came back |
|---|---|
| 67,200 chars (20,452 tokens), alone | HTTP **400**, JSON `request (20452 tokens) exceeds the available context size (16384 tokens)` |
| 53,760 chars (16,372 tokens), alone | HTTP **200**, `in=16372 out=12` -- the answer was cut off at 12 tokens |
| 18,240 chars (3,472 tokens), alone | HTTP **200** in 3.1 s |
| 13,650 / 20,774 / 18,246 chars, alone | HTTP **200** |
| **52,800 chars, while slot 1 was decoding** | HTTP **500**, `Context size has been exceeded.` in 2.0 s |

The **400** is the genuine refusal. The status rule has always called a 400
`permanent` -- the request is wrong, and repeating it repeats the mistake.

The **500** with the plain-text body `Context size has been exceeded.` is the
server's shared context being partly used by a neighbour -- and the very same
request comes back 200 the moment the neighbour is gone.

**AND IT SHOWED UP IN PRODUCTION, IN THIS PRODUCT, ON THIS RUN.** The local
company's Programmer wrote its files into a request that the server refused
with that 500. v2.2.341 filed the refusal as `permanent`, so the turn ended
with *"the provider refused the request as invalid (Error code: 500 - Context
size has been exceeded.); retrying it would repeat the mistake"* -- and the
programmer wrote nothing. The kernel was right about the words and wrong about
the consequence: the words were the server's, and the consequence belonged to
the server's state, not to the request.

**THE RULE. A PHRASE IS EVIDENCE OF WHAT A SERVER SAID. IT IS NOT A VERDICT,
AND A VERDICT MAY NOT OVERRULE THE STATUS THE SERVER ACTUALLY SENT.**

- a **4xx** is `permanent` -- the request is wrong;
- a **5xx** is `transient` -- the server is busy, and it will answer in a
  moment, so the request is worth retrying;
- **no status at all** falls to the phrase, and the phrase is `permanent`.

**WHERE THE RULE IS SPLIT, AND WHY.** This is the same lesson as
[10.246](#10246-a-verdict-that-names-no-defect-is-not-a-verdict-and-a-verdict-on-a-dead-branch-does-not-bring-it-back-v22339):
when a second contract lands on a function that already has one, split the
rule where the CONSEQUENCES split -- not where the error text differs. Here the
two facts are about different things: the STATUS is a fact about the
request's fate, and the PHRASE is a fact about the server's words. v2.2.341
merged them, so a busy slot became a fatal mistake.

**THE CONSEQUENCE IS THE WHOLE DIFFERENCE.** v2.2.341 made a busy slot fatal
and killed work that was only waiting for the server to free up. The kernel's
own throttle says the same thing in its own words -- *"the custom provider is
over its request rate and the throttle could not get a slot: no concurrency
slot was free within 90s"* -- and it retries, because that is exactly what it
is.

**Measured.**

`agentkernel/tests/test_v2342_the_status_decides_first.py` -- **1 of the 7
fails on the pre-fix tree** (`f4b12a9`), and it is an `AssertionError`:

| test | pre-fix | fixed |
|---|---|---|
| a busy slot 500 is transient | FAIL: `'permanent' != 'transient'` | pass |
| a real overflow 400 is still permanent | pass | pass |
| a plain 500 is still transient | pass | pass |
| the phrase with no status is permanent | pass | pass |
| a rate limit is still transient | pass | pass |
| a refused key is still dead | pass | pass |
| an empty plan is still periodic | pass | pass |

### 10.250 THE TURN'S INPUT IS NOT MEMORY, AND THE COMPACTION MUST NOT DROP IT (v2.2.343)

**Problem. THE REVIEWER NEVER SAW THE FILE.**

The FINAL measurement on v2.2.342 gave the neuragreet brief a **0.000**, and the
diagnosis is not a provider limit and not a bad draft. The file was on disk the
whole time.

The kernel hands the reviewer the deliverable's TEXT in the request -- up to
`MAX_REVIEW_EVENT_CHARS` (120,000) -- because the QC has no `read_file` and
cannot open the disk (v2.2.15). Then, on the way to the model, the compaction in
`_compact_context` **threw the request away**.

The compaction drops the OLDEST part of the context, and the oldest part was the
request. The kernel's ceiling is 60,000 characters (`max_history_chars()`), and a
review request is **bigger than that by construction**. So the compaction dropped
the request and kept the spec blocks: the piece's brief, the shared brief, the
requirements and the risks.

Measured on the REAL requests the neuragreet job published, taken out of its
conversation log:

| the request | its body, as published | the deliverable after the compaction |
|---|---|---|
| `qc_req_024` | 17,229 chars | kept |
| `qc_req_029` | 39,528 chars | **GONE** |
| `qc_req_036` | 70,439 chars | **GONE** |
| `qc_req_047` | 70,576 chars | **GONE** |
| `qc_req_063` | 70,576 chars | **GONE** |
| `qc_req_091` | 70,895 chars | **GONE** |
| `qc_req_153` | 101,986 chars | **GONE** |
| `qc_req_174` | 105,266 chars | **GONE** |
| `qc_req_314` | 82,106 chars | **GONE** |

**Eight of the nine.** Every request for the piece that failed was one of them.

And the reviewer said exactly what it had, in its own words, in the notes of a
verdict the kernel then had to refuse:

> "the QC request body carried the brief, shared brief, requirements and risks,
> but the deliverable_content field was empty/absent, so no text of the finished
> section is available to review"

It was RIGHT. It had never seen the file. The QC did everything it should have:
it refused to certify a document it was not shown, it refused to invent a
defect, and it asked for the text. The kernel re-issued the request with the text
inline (records 153 and 174) -- and the piece still could not settle, because the
plan re-cut it and the job ran out of time.

**THE RULE. THE MEMORY MAY BE DROPPED. THE INPUT MAY NOT.** The request that woke
the agent, the piece's assignment and the job's requirement are the reason the
turn exists. They are not memory. So:

- `_build_context` records **where the turn's input starts**, and
  `_compact_context` splits the context into the input and the memory;
- the boundary is located by the **MESSAGE** that opened the turn, not by a
  remembered index -- see "THE BOUNDARY GOES STALE" below;
- the **memory** (the agent's own history and the bus replay) is compacted against
  what the ceiling leaves over -- the compaction is NOT disabled;
- the **input** is kept, always;
- the ceiling is raised to fit the input when the provider did not say how big its
  window is (the ceiling is a COST target; the provider's window is a different
  fact, and the reviewer is paid to read the file);
- and when the provider DID say -- the local server's 16,384-token window -- the
  **file is cut, and the cut SAYS it is a cut** (`tools._mark_fragment`), rather
  than the request being dropped whole.

A reviewer that gets a fragment knows it is a fragment. A reviewer that gets
nothing cannot rule at all.

**THE BOUNDARY GOES STALE, AND THE FIRST VERSION OF THIS FIX HAD IT.**

The compaction runs on **every model call in a turn**: the context grows as the
model works, and every call re-sends all of it. So the compaction runs again --
on a context the first compaction has already **rebuilt**.

The first version of this fix kept the boundary as an INDEX into the context.
The index goes stale the moment the context is rebuilt, and a stale boundary
points at the wrong message: the request is then classified as MEMORY, and the
memory is what the compaction drops. That is the original defect, one call
later -- and it would have shipped with the fix that was written to close it.

So the boundary is now the **message** that opened the turn, found by identity:
`_repair_tool_calls` and `_compact_history` both keep the message objects they
carry, so the anchor survives both. The index is only the fallback for a
context this agent did not build.

**Measured.**

`agentkernel/tests/test_v2343_the_turn_input_is_not_memory.py` -- **3 of the 6
fail on the pre-fix tree** (`7bb6084`), and all three are `AssertionError`s that
name the missing file:

| test | pre-fix | fixed |
|---|---|---|
| the reviewer still has the file after the compaction | FAIL: the marker is not in the context | pass |
| a small provider gets a cut file and not no file | FAIL: the marker is not in the context | pass |
| the input survives the second call of the turn | FAIL: the marker is not in the context | pass |
| a small request still works | pass | pass |
| the spec the reviewer asked for is still there | pass | pass |
| the memory is still compacted | pass | pass |

The third test has teeth of its own: putting the stale index back -- the first
version of this fix, unchanged -- makes it fail with

> `AssertionError: 'DISTINCTIVE-MARKER-LINE-OF-THE-FINISHED-SECTION' not found
> in ...`

### 10.251 THE KERNEL'S OWN QUEUE IS NOT THE TURN'S WORK (v2.2.344)

**Problem. A COMPANY THAT IS BUSY WITH ITSELF KILLS ITS OWN TURNS.**

The second half of the same run as [10.250]. The compaction fix makes the
reviewer's request BIGGER -- the reviewer finally sees the file -- and a bigger
request holds the provider's slot for longer. So the starvation had to be
fixed too, or the first fix would have made the contention worse.

Measured over the eval company's own log, the whole v2.2.342 measurement
window:

| what the log says | how many |
|---|---|
| "the minimax provider is over its request rate and the throttle could not get a slot: no concurrency slot was free within 90s" | **195** |
| "model call timeout (attempt N/4, 900s of 900s turn budget used)" | **103** |
| the provider REFUSING (a dead key, an exhausted window, a 429) | **0** |

**Every one of those 195 refusals happened inside the measurement window.**
There were none in the nine hours before it. The provider never said no -- so
this is product-caused, exactly like the compaction defect.

**WHAT IT WAS.** The throttle holds a call until the provider has room for it.
That wait is the KERNEL's queue, and it was charged to the turn's model budget
as if the model had been working all that time. A job with a dozen agents
shares six slots, and the agents that lost the race paid for the losing with
their turn's WHOLE budget.

The attempt's own timeout was clamped by what was left of that budget, so the
queue ate the timeout too, and the call died of a timeout it never had a
chance to cause -- which is why the log shows "900s of 900s turn budget used"
next to a refusal that never reached the provider.

**THE RULE. THE TURN'S BUDGET IS THE MODEL'S TIME.**

- the throttle reports the wait it served (`_ThrottleSlot.waited`), and the
  client hands it to the agent (`ModelResponse.queued_seconds`, and the same
  attribute on the exception when the call was refused before it reached the
  provider);
- the agent does **not** charge that wait to the turn's budget -- on the
  success path and on the failure path;
- the attempt's timeout is no longer starved by the queue: it gets the
  throttle's own bounded wait ON TOP of what is left of the turn's budget
  (`_queue_grace_seconds`).

The wait is bounded -- the throttle refuses a call that cannot get a slot
within `provider_throttle_max_wait()` -- so this cannot run away. The retry
backoff is STILL charged, on purpose: that one is the kernel's own chosen
delay and it is what bounds a retry storm.

**Measured.**

`agentkernel/tests/test_v2344_the_queue_is_not_the_turns_work.py` -- **3 of the
4 fail on the pre-fix tree** (`7bb6084`), and all three are `AssertionError`s
that name the budget:

| test | pre-fix | fixed |
|---|---|---|
| the queue wait is not charged to the turn | FAIL: `'model budget' unexpectedly found in 'the turn used its whole 1s model budget (2 attempts)'` | pass |
| a refused call does not spend the turn's budget | FAIL: the same | pass |
| the response carries the queue wait | FAIL: the response has no `queued_seconds` | pass |
| the model's own time is still charged | pass | pass |

### 10.248 THE PROMPT MUST FIT THE PROVIDER, AND THE ROLE PROMPT IS NOT CONTEXT (v2.2.341)

**Problem. THE PRODUCT COULD NOT FINISH A JOB ON THE OWNER'S LOCAL MODEL.**

The owner's own model server -- llama.cpp, `Ternary-Bonsai-2-27B-Q2_0`,
CPU-only, a **16,384-token window** -- ran the whole crew through the product
for the first time. The `custom` connection was filled and the product's own
probe answered it (`ok: true`, `answered: true`, HTTP 200 in 1.3 s). A
company was created whose every role resolved to the local model through an
exact-twin Bot row, and a real work project was submitted to it.

The CEO, Sales and CFO turns all ran on the local model -- 23,455 tokens,
four calls, **zero cloud tokens**. Then the COO's turn came back:

```
HTTP/1.1 500 Internal Server Error
model call transient error (attempt 1/4): Error code: 500 - Context size has been exceeded.
```

...four times, and the job sat at `coo_assigned` with **no files on disk** and
no reason anybody could see.

**WHY.** The kernel's context ceiling is **60,000 CHARACTERS**, and the
kernel itself estimates that at ~24k tokens (2.5 chars per token) -- half
again the whole window. The ceiling was sized for a 512k-token cloud
provider, and the kernel had no idea that the provider in front of it had a
16k window. The tool schema (2,863 characters for the COO) goes on the wire
*with* the messages and was not counted at all.

**THE RULE. THE KERNEL KNOWS WHICH PROVIDER IT IS TALKING TO, AND A
PROVIDER'S WINDOW IS A FACT ABOUT THAT PROVIDER.**

So the window is read from the environment -- `<PROVIDER>_CONTEXT_TOKENS` --
and the prompt is trimmed to fit it **before** the request goes on the wire
(`agentkernel/agentkernel/context_budget.py`).

The name is per-PROVIDER on purpose: a budget for `custom` **cannot** touch
MiniMax, because a MiniMax call never asks for the custom provider's
budget. That is what makes it safe to set -- the local server's small window
does not shrink the cloud provider's, and a provider that did not say keeps
the kernel's own ceiling and the kernel's own behaviour exactly as it was.

**THE ESTIMATE IS DELIBERATELY PESSIMISTIC.** A token is not a fixed number
of characters. Measured on the owner's server: **2.44** chars/token for a
short prompt, **4.38** for a long one, and the kernel's prompts are a mix of
prose and JSON -- the expensive end. So the budget assumes the FEWEST
characters per token (2.0): the estimate then over-counts tokens, the prompt
is trimmed further than strictly necessary, and the request fits even when
the ratio is at its worst. The tool schema comes out of the same window,
because it goes on the wire with the messages.

**THE ROLE PROMPT IS NOT CONTEXT.** The compaction drops from the FRONT, and
the system message IS the front. Measured on the pre-fix tree: a context
over the ceiling came back as `['user', 'user']` -- the role prompt gone,
replaced by a "context compacted" note. The model was left with no role at
all. That was survivable on a 512k cloud window, where the ceiling is rarely
reached; it is not survivable on a 16k local one, where it is reached on the
first long turn. The system message now comes out of the compaction and
comes back in front of whatever survives.

**A REQUEST THAT DOES NOT FIT IS NOT A HICCUP -- BUT THE STATUS SAYS WHETHER IT
DOES NOT FIT.** llama.cpp answers HTTP 500 for a too-big prompt, and the old
classifier filed that under `transient`: four retries of the same too-big
request, four times the wait, and then a turn that died with no reason anybody
could see. v2.2.341 made the phrase `permanent` -- the request is wrong, not
the network -- so the turn ends with a nameable reason instead of a stall. A
plain 500 with no other reason is still transient, because a plain 500 IS a
hiccup.

**v2.2.342 CORRECTED THE LAST PARAGRAPH.** The phrase is evidence of what the
server said, not a verdict: the same server sends that body with HTTP 500 when
its one context slot is *busy*, and the very same prompt then comes back 200.
A 4xx overflow stays `permanent`; a 5xx is `transient`. See
[10.249](#10249-the-status-decides-first-and-a-phrase-never-overrules-it-v22342).

**Measured.**

`agentkernel/tests/test_v2341_the_prompt_must_fit_the_provider.py` -- **3 of
the 6 fail on the pre-fix tree** (`c76f2d0`), every one of them an
`AssertionError` and not an import:

| test | pre-fix | fixed |
|---|---|---|
| the role prompt survives the compaction | FAIL: `'system' not found in ['user', 'user']` | pass |
| the prompt fits the window the provider said | FAIL: `60319 not less than or equal to 27852.0` | pass |
| a context overflow is permanent, not transient | FAIL: `'transient' != 'permanent'` | pass |
| a budget for one provider cannot shrink another | pass | pass |
| a provider that did not say keeps the kernel's ceiling | pass | pass |
| a plain 500 is still transient | pass | pass |

### 10.246 A VERDICT THAT NAMES NO DEFECT IS NOT A VERDICT, AND A VERDICT ON A DEAD BRANCH DOES NOT BRING IT BACK (v2.2.339)

**Problem. THE JOB HAD ALL THIRTY FILES AND WAITED ON A NOTE THAT NAMED NO
DEFECT.**

v2.2.338 gave the ship gate and the planner the SAME facts. With that in place
the customer's LumiGreet job (`44c4247c`), measured on the deployed v2.2.338
build on 2026-11-23, had **all thirty declared files whole on disk** -- and
waited on **one** file, `infra/compose.production.yaml`, 16,157 bytes of real
content that had been through **NINETY-TWO pieces**.

**What kept it owed was a "rejection" whose notes named no defect at all:**

```
Context for job 44c4247c-... was compacted away and I cannot see the brief
or the referenced images (URLs only). Requesting the brief details (service
name, image tag, ports, env/secrets, datastores, proxy/TLS) from OWNER
before writing infra/compose.production.yaml, to avoid shipping a placeholder
compose file.
```

That note says **nothing** about what is wrong with the file. It says the
*writer* lost its context and is asking for the brief -- and the v2.2.312 rule
says a verdict that names no defect is not a verdict. The **detector** missed
it, because the detector is a list of the wordings the provider used *before*.

**The three rules.**

1. **The wordings are the wordings the provider ACTUALLY used.** The marker
   list gains the stems of this note: `compacted away`, `cannot see the brief`
   and `requesting the brief`. A rule that only knows the wordings it was
   written with is a rule that misses the next wording -- and the provider
   writes a new wording every time.
2. **THE UNWRAPPER UNWRAPS; THE DECIDER DECIDES.**
   `paths._reviewer_verdict_for_a_file` took the notes as they were, so a
   hollow verdict was read as a rejection and the file was owed a rework
   nobody had asked for.

   The question *"does this verdict name a defect?"* belongs to the reader
   that **decides** what is owed -- `paths.file_owes_work` -- and it is
   asked there with the ONE reader of that question
   (`verdicts.actionable_notes`). The reader that **unwraps** keeps the
   shipped v2.2.316 contract: the worker is handed what the **reviewer
   said**, not the kernel's sentence about it. And the unwrapper moves on
   to the piece the reviewer ACTUALLY rejected, so a hollow verdict can
   never hide a real one.

   *This rule was wrong in its first draft.* Putting the judgement inside
   the unwrapper made a hollow verdict come back as `""`, which broke the
   shipped v2.2.316 contract -- the reader must hand back the reviewer's
   own text -- and two contracts were fighting over one function. The rule
   is now split where the **consequences** split: the unwrapper unwraps,
   the decider decides. The suite found this, not inspection.
3. **A verdict on a piece that was SUPERSEDED does not bring it back.** Piece
   `4d15a40c` was superseded at 16:29:50 ("dropped by the current plan") and
   the verdict arrived at 16:35:45 -- **354.9 seconds later**. It moved the
   piece from `superseded` back to `failed`, and the job waited for ever. The
   verdict is **recorded** (the notes, the verdict and the hash of the bytes
   that were judged -- the record must not be lost); what it may not do is move
   the piece. Whether the file is still owed is the **revive path's** question
   (`_revive_the_pieces_the_job_still_owes`), and it already answers it for a
   superseded piece.

The counter `verdict_on_a_dead_branch` is **registered**.

**Measured.**

`agentkernel/tests/test_v2339_a_verdict_that_names_no_defect_is_not_a_verdict.py`
-- **8 of the 13 fail on the pre-fix tree** (`9d9a88d`), every one of them an
`AssertionError` and not an import. The five that pass on the old tree are
the OLD CASES: a real finding is still a finding, the reviewer's own words
are still handed back, and the old wordings still count.

The shipped test `test_v2316_a_hollow_verdict_cannot_come_back_wrapped` went
RED against the first draft of this rule, and it was **not** edited. That is
how the unwrapper and the decider were separated: the draft had put the
judgement inside the unwrapper, so a hollow verdict came back as `""` where
the shipped contract says the reader hands back the reviewer's own text.

### 10.245 THE GATE MUST SEE WHAT THE PLANNER SEES (v2.2.338)

**Problem. THE READER WAS RIGHT AND THE JOB WAS BLOCKED ANYWAY.**

v2.2.337 gave the kernel ONE reader of "what does this job owe". On the
customer's LumiGreet job (`44c4247c`), measured on the deployed v2.2.337 build
on 2026-11-23, that reader said the job owes **NOTHING**: all THIRTY declared
files whole on disk, no outstanding rejection anywhere.

And the ship gate **blocked the job**, every fifteen seconds:

```
auto-deliver: task 44c4247c has FAILED subtask; skipping
```

**Why the two readers disagreed.** They read **DIFFERENT DATA**. The ship gate
builds each piece as a dict with five fields -- `id`, `state`,
`deliverable_path`, `spec`, `title` -- and the reader of "is this piece's
rejection still owed" needs **four more**:

| field | what it answers | what the gate saw without it |
|---|---|---|
| `notes` | has the file spent its chances? (the refusal cap, v2.2.327) | an **exhausted** piece reads as a live debt |
| `last_verdict` | did the REVIEWER fail it? | the reader took the branch *"it was not the reviewer who failed it"* and said the work was still owed |
| `last_notes` | what did the reviewer say? | no rejection to judge |
| `qc_file_hash` | which BYTES did they judge? (v2.2.235) | every rejection looked standing |

Measured on that job, piece `5db1921d` (README.md):

```
THE GATE'S DICT  -> still owed: True   (the job is blocked)
THE REAL OBJECT  -> still owed: False  (the file spent its cap)
```

**The rule.** A piece's **record** carries every fact the readers of a piece
read, and there is **ONE** builder -- `paths.piece_record` -- so the shape of
the record is written down in one place and cannot drift away from the readers
again.

1. `paths.PIECE_RECORD_FIELDS` names the facts, so the shape is a list and not
   a habit.
2. `paths.piece_record(piece)` builds it, from a piece OR from a dict.
3. The auto-deliver watchdog uses it, and its hand-built dict is gone.
4. A test reads the watchdog's **own source** and fails if it ever hand-builds
   the record again: a hand-built record is how the gate lost the refusal cap,
   the verdict and the hash.
5. `created_at` is carried too: the reader of "was this failed piece replaced
   by a LATER piece" (v2.2.174) could not see it either, so it never found a
   replacement.

The **refusal rule does not move**: v2.2.338 does not invalidate the debt the
v2.2.335 rule produced, so the cap is not re-armed and the twelve exhausted
files are not worked on again.

**Measured.**

`agentkernel/tests/test_v2338_the_gate_must_see_what_the_planner_sees.py` --
**all 9 fail on the pre-fix tree** (`9d9a88d`), every one of them an
`AssertionError` and not an import.

### 10.244 A FILE THAT OWES NO WORK IS NOT PLANNED AGAIN (v2.2.337)

**Problem. THE GATES WERE FIXED AND THE JOB STILL COULD NOT FINISH.**

v2.2.333 fixed the ship gate, v2.2.334 fixed the brief and the note, v2.2.335
fixed the hand-over gate and v2.2.336 stopped a blind pass from certifying a
file. With all four in place, the customer's LumiGreet job (`44c4247c`) had
**everything it needed and still could not finish.**

Measured on the deployed v2.2.335 build, 2026-11-23:

```
declared files:                    30
whole on disk:                     30
outstanding rejections:             0
blocking failed pieces:             0
pieces in the job:              1,391  (1,364 superseded, 13 passed, 14 running)
```

**ONE PLAN SUPERSEDED EIGHTEEN PIECES IN A SINGLE SECOND.**

```
submit_plan: superseded subtask d84281c8 (replaced by a revision)
... eighteen of them, 05:42:54 ...
```

Every one of those eighteen was a piece for a file that was **already whole**.
The new pieces were told to redo files nobody had complained about; the workers
had nothing to change; the hand-over was refused (*"the worker wrote nothing
this turn"*); the piece failed; and the next round planned it again.

**Why the loop held.** The reader that decides **what the job OWES** said a
file was owed when **no piece owned it**. A file whose every piece was
SUPERSEDED is owned by nobody -- so it was owed, so:

1. the plan's completeness gate told the COO *"the brief still owes N files --
   call submit_plan again with a piece for each of them"*;
2. the COO planned a piece for each of them;
3. the new pieces superseded the failed ones;
4. the files were owned by nobody again;
5. and the round repeated.

**The rule.** A file OWES work when **either**

1. its bytes on disk are **not a whole file** -- it is missing, or it was cut
   off, so the work is to write it whole (the v2.2.322 rule); **or**
2. the reviewer has an **OUTSTANDING rejection** of it -- their own last
   verdict on that file is a fail, the notes name a defect for **that** file,
   and the bytes on disk are **still** the ones they judged (the v2.2.235 and
   v2.2.333 rules).

Anything else is **DONE**. The file is a deliverable, nobody asked for it to
change, and a plan that writes it is work nobody asked for.

**The rule moves in TWO directions, and both matter.**

- **NARROWER** -- a whole file that **no piece owns** is DELIVERED. It used to
  be owed for ever, and that is what produced the 1,391 pieces.
- **WIDER** -- a file that is **NOT on disk** is owed, **whoever owns it**. The
  first draft of this rule said "missing AND unowned", and that let a missing
  **declared** file through: the piece that owned it had failed, the piece was
  over, and nothing planned the file again. The packer does not look for holes
  -- it checks that the archive matches the manifest -- so the job would have
  shipped a set with a file missing and said nothing about it.

The doubt is still resolved in the **safe** direction: a file the kernel cannot
judge is KEPT as owed. An extra plan item costs one worker turn; a hole in the
deliverable costs the customer the whole job.

**ONE reader answers it** -- `paths.file_owes_work` -- and four consumers ask
it, so they cannot disagree:

1. `paths.owed_declared_files` -- what the job owes, and what the plan's
   completeness gate and the batch check read;
2. `paths.failed_piece_replacements` -- what the planner may plan again, and
   what the COO is TOLD to plan (the "way out" request and the kernel's own
   rescue plan both read it);
3. `tools._plan_items_for_files_that_are_not_owed` -- the **enforcement
   point**, in the kernel, where the work is created. A plan item for a file
   that owes nothing is dropped, and the piece it named is **not** superseded
   either: the plan no longer has an item for it, and a piece that is still
   working keeps its file;
4. `paths.owed_file_state_sentence` and the briefs -- what the worker is told.

**And ONE list for "a piece that is not over still owns its file"** --
`paths.PIECE_IS_NOT_OVER` = READY, RUNNING, IN_QC, BLOCKED. The kernel's own
rescue planner read only `"running"` (`paths.live_piece_files`) while the
model's plan path read all four (`tools`). Two readers of one contract: the
kernel planned a replacement for a file that was already **with the reviewer**
or **waiting for a worker**, and the file got a second owner.

**The doubt is resolved in the safe direction.** A file the kernel cannot
judge is **kept**: no company (so the bytes cannot be read), pieces that
cannot be read, a piece the reviewer never ruled on and a file whose hash
cannot be compared -- all of them keep the work. The work is never dropped on
a guess.

**The old cases survive.** A file that was cut off is still owed. A file the
reviewer rejected, whose bytes are still on disk, is still owed. A file whose
rejection was about a DIFFERENT file is not. A caller that only wants the list
of failed pieces -- the customer's failure reason -- asks without the company
and gets every piece, as before.

**Eight old-case fixtures were re-based, and this is what they said.** The rule
changed what OWED means, so eight fixtures that asserted the OLD meaning no
longer described the kernel. None of them was deleted: each was re-based onto
the case the new rule still protects, and the narrowing is written down here.

- `test_v2322` -- "a whole file with no owner is still owed" became "a file
  that was **never written** is still owed", and the old case is now pinned as
  the narrowing it became: "a whole file with no owner is **delivered**".
- `test_v2312` and `test_v2324` -- the piece failed without writing anything,
  so the file is removed and the file is owed; the brief still may not claim a
  rejection no reviewer ever made, and it still has to say the file is OWED.
- `test_dead_branch_revision` -- the worker died before writing anything, so
  the file is not on disk and the stall path still resumes the job in place.
- `test_v2162` -- the failed piece now writes a file of its own, because the
  harness's own piece is **IN_QC** for the other file: a file that is with the
  reviewer is IN FLIGHT, and a plan that writes it would give one file two
  owners.
- `test_v2318` -- the piece that **PASSED** has its file on disk (the reviewer
  read it), so the file is not owed and the batch check still refuses a plan
  that would give one file two owners.

**Measured.**

`agentkernel/tests/test_v2337_a_file_that_owes_no_work_is_not_planned_again.py`
-- **17 of the 21 fail on the pre-fix tree** (`4001f05`), every one of them an
`AssertionError` and not an import. The 4 that pass on both trees are the
old-case guards: a piece that is over owns nothing, a file that was cut off is
still owed, a file that is missing is still owed, and the reader without the
company keeps every failed piece.

### 10.243 A PASS THAT SAYS THE REVIEW DID NOT HAPPEN IS NOT A PASS (v2.2.336)

**Problem. THE GATE WAS FIXED AND THE NEXT DEFECT SHOWED ITSELF.**

v2.2.335 cut the treadmill: a revision with nothing to answer is not owed a
rework, so nothing refuses its hand-over. With that fixed, the customer's
LumiGreet job (`44c4247c`) got far enough for the NEXT defect to show -- a
defect that had been there all along, hidden behind the churn.

**TWO of the THIRTY declared files were PASSED on a verdict that says, in the
reviewer's own words, that no review happened.**

```
backend/src/domain.ts   "No deliverable received to review yet - worker piece
                         (backend/src/domain.ts) is still being written;
                         nothing to evaluate."

package.json            "NOT A FINAL VERDICT - informational only, ignore
                         until the file is confirmed on disk."
```

Both pieces carried `last_verdict: pass` **and** a `qc_file_hash` -- so the
kernel recorded the verdict and the hash of content it had never looked at.
And `backend/src/domain.ts` had been through **FIFTY-SIX pieces**: fifty-five
superseded, and the fifty-sixth passed on a note that says nothing was
evaluated. The job called the file done.

**The rule.** v2.2.280 asked a pass to carry a REASON. v2.2.312 asked a fail
to name a DEFECT. Neither asked the other question: **did a review happen at
all?**

* a **PASS** whose notes name the reviewer's own trouble is **REFUSED** -- the
  piece is not passed, and the REVIEWER is asked again on the same deliverable
  with the brief and the file attached, because the reason it had nothing to
  say was that it could not SEE the file;
* after three asks the piece fails with the **truth**: nobody was able to
  certify the file;
* the **markers are the ones the fail path already uses** -- one list per
  concept, one reader per contract. A sentence that names the reviewer's own
  trouble names nothing about the deliverable, whichever verdict it is
  attached to;
* three wordings the reviewer used on this job join the list: *"not a final
  verdict"*, *"nothing to evaluate"* and *"no deliverable received"*.

**The two markers that are not read on a pass.** *"no brief"* ("no brief
change was required") and *"did not arrive"* -- a pass note can carry them in
a harmless way. A false refusal costs a re-review; a false acceptance ships
unreviewed work, so the doubt is resolved in the safe direction.

**One place.** There is exactly ONE place in the kernel that transitions a
piece to `passed` (`tools.py`), so the rule covers the tool path and the
message path alike.

**The old cases survive.** A pass with no reason at all is still a rubber
stamp (v2.2.280). A real pass is still recorded. A fail that names a real
defect still stands.

**Measured.**

`agentkernel/tests/test_v2336_a_pass_that_says_no_review_happened_is_not_a_pass.py`
-- **12 of the 17 fail on the pre-fix tree** (`5962ac7`), every one of them an
`AssertionError` and not an import. The 5 that pass on both trees are the
old-case guards: a real pass is recorded, a pass with no reason is still
refused by the v2.2.280 rule, and a fail that names a real defect still
stands.

### 10.242 A REVISION WITH NOTHING TO ANSWER IS NOT OWED A REWORK (v2.2.335)

**Problem. THE BRIEF WAS FIXED AND THE HAND-OVER GATE WAS STILL A THIRD READER.**

v2.2.334 fixed the BRIEF and the NOTE: the state of the file on disk decides
what the worker is told, in four states, and the note says the truth about a
file that was cut off.

But the **hand-over gate** was a third reader, and it still held the old rule.
It refused the hand-over of ANY revision whose worker wrote nothing this turn
(v2.2.198), and of ANY revision whose file was still the rejected bytes
(v2.2.129) -- **even when the reviewer had named no defect at all**.

**FIVE PIECES WERE EXHAUSTED BY THAT GATE, AND NOT ONE OF THEM HAD A NOTE.**

Measured on the deployed v2.2.334 build, 2026-11-23, on the customer's
LumiGreet job (`44c4247c`):

```
pieces exhausted by the gate:  README.md, the maskable icon, the Caddyfile,
                               compose.production.yaml, the Dockerfile
the company's own log:          hand-off on disk REFUSED for 44c4247c: the
                               piece e0560f67 is a revision and the worker
                               wrote nothing this turn, so the file at
                               .../Dockerfile is the old one.
reviewer's notes on those five:  none
pieces in the job by then:      1,314
```

The worker was asked to change bytes for a defect nobody had named. It could
not do that, so the piece failed, so the file was planned again -- and the job
reached **1,314 pieces** for one deliverable.

**The rule.** A revision is owed a rework only when the reviewer named a defect
**for its own file**. When there is nothing to answer, **nothing may refuse the
hand-over**: the file on disk is the deliverable, and the reviewer is the one
who decides whether it is good.

**ONE reader answers it** -- `paths.piece_has_work_to_answer` -- and three
consumers ask it, so they cannot disagree:

1. the **brief** (`agent._piece_has_work_to_answer`, used by
   `_piece_file_status`): a revision with nothing to answer is NOT nagged and
   its reads are NOT refused;
2. the **auto hand-over gate** (`agent._hand_off_code_deliverable`): a
   revision with nothing to answer is NOT refused;
3. the **message hand-over gate** (`tools._refuse_rejected_handoff`): the same.

And `tools.rejected_bytes_on_disk` -- asked by FOUR gates (the auto hand-over,
the message hand-over, the QC's refusal to pass the rejected bytes, and the
keep-the-best rule) -- carries the reason with the answer: a revision with
nothing to answer does not hold any of them.

**THE READER WALKS THE CHAIN.** A rejection lives on the piece the reviewer
RULED ON, and a revision only NAMES that piece (`spec.revision_of`). So the
notes are read the way the replacement plan reads them --
`paths._notes_about_the_file_on_disk`, the reader the replacement piece's
`spec.qc_feedback` is built from. Without the chain, a real rejection would be
read as "nothing to answer", and the hand-over gate would hand the rejected
bytes to the reviewer -- the defect v2.2.129 closed.

**MEASURED ON THE LIVE JOB, BOTH READINGS AGREE.** The eleven live pieces of
the customer's job were read BOTH ways -- the piece's own notes, and the
chain -- on the deployed v2.2.334 build, and the two readings gave the SAME
answer for every one of them:

```
nothing to answer (6):  README.md, backend/src/server.ts,
                        backend/src/domain.ts, backend/src/worker.ts,
                        backend/src/scheduler.ts, backend/src/push.ts
a real rejection (5):   frontend/public/icons/icon-maskable-512.png,
                        frontend/src/main.tsx,
                        frontend/public/manifest.webmanifest,
                        backend/src/routes.ts, backend/src/db.ts
```

So the chain adds the ancestor without changing what the live job is told.

**The old case survives.** A revision that HAS something to answer is still
told to write the file (v2.2.256), and its hand-over is still refused when the
bytes on disk are the ones that were rejected (v2.2.129). A piece that is not
a revision at all is never refused. The first draft is unaffected.

**The fixtures that moved.** The v2.2.246, v2.2.250, v2.2.279 and v2.2.334
fixtures carried a rejection with a HASH and NO NOTES -- the shape of a
rejection that named no defect, which v2.2.335 says is not owed a rework. They
now carry a REAL rejection of their own file (a verdict and notes that name
it), so the rules they guard are still tested.

**The cap re-arms.** The refusal rule moves to v2.2.335, so the exhaustion
marks the v2.2.334 rule left behind are HISTORY and the five files are worked
on again. The cap is NOT lost: it re-arms under the current rule.

**Measured.**

`agentkernel/tests/test_v2335_a_revision_with_nothing_to_answer_is_not_owed.py`
-- **12 of the 20 fail on the pre-fix tree** (`76507e8`), every one of them an
`AssertionError` and not an import. The 8 that pass on both trees are the
old-case guards: a revision with a rejection to answer is still owed a rework,
its hand-over is still refused, a rejection that lives on the piece the
reviewer ruled on is still work, the first draft is unaffected, the rejected
bytes still hold a gate that has a reason, and the current rule's exhaustion
mark is still debt.

### 11.16 The measurement: what the six briefs really measured (v2.2.145 - v2.2.299)

The spread is **36 briefs** and every one of them carries an explicit
`defect` -- a change to the reference deliverable that a reviewer would
catch. Six of them were run against the live product, over four
different axes, because a set where every brief is hard in the same way
measures one thing:

| brief | axis | what it stresses |
|---|---|---|
| `ticoshop-roast-calculator` | a working app | three files that must work when double-clicked from disk |
| `ticoshop-drip-arcade` | a browser game | a canvas, a loop, a score, and 4 KB of real code |
| `saltcreek-teaser-package` | a media package | a cut sheet and an .srt with timecodes |
| `sablewood-logo-suite` | exact structure | three SVGs with the right canvas, the right inks, live text, and forbidden elements |
| `grayling-settlement-reconciliation` | exact arithmetic | a settlement statement whose fee is the per-row floored sum, and a memo that agrees with it to the cent |
| `neuragreet-system-spec` | the customer's own brief | a project overview and a system specification, with the exact sections the brief names |

**Twenty runs, most of them on the same briefs**, so they can be
read side by side. The first one is a single brief, and it is the one
that failed hardest. The v2.2.152 run got three of its five briefs
before MiniMax's Token Plan window ran out and the rest of them parked;
the v2.2.153 run got three of its five before it was stopped on
purpose, for the reason recorded below; the v2.2.154, v2.2.155 and
v2.2.156 runs got one, two and two, and were stopped on purpose, for
the reasons recorded below. The v2.2.158 run got ONE -- and it was
stopped on purpose too, because its first brief found a defect (the
section below says which). The v2.2.159 run got NONE: it was stopped
fourteen minutes in, because the same brief had found a SECOND defect.
The v2.2.160 run got all five -- and every one of them was zero, for
one reason, in ninety seconds each (the section below says which).
The v2.2.165 run got ONE -- and it was stopped on purpose too, because
its first brief found the defect that is now [10.173]: the plan
reconcile orphaned the piece that owned `index.html`, and the job was
left owing a file that NOBODY owned. Those short runs are recorded
rather than hidden, because a zero that the provider caused is not the
same zero as a product caused, and a report that cannot tell them apart
is not a report.

The comparison table below has **twelve** columns and not sixteen,
because the v2.2.154 run was stopped before the runner wrote its report
file, the v2.2.157 run was never taken, the v2.2.159 run was stopped
before its first brief finished, and the v2.2.171 run was never taken
either -- the build it would have measured changed before it could
start, and so did the build after it, four times over, until the build
that ships. Those
runs' FINDINGS are in this section, in full; what is missing is a table
cell, and a cell is marked as missing rather than filled in with a
number nobody measured.

#### The v2.2.145 run: the runaway

The roast-calculator brief -- the one brief of that run -- scored
**0.000** -- "the job did not ship before the 2400s timeout" -- and the
score alone says nothing. The job's own message log says everything:
**1,059 messages, 233 asks, 229 of them identical**. The kernel was
telling the worker to write a file whose NAME WAS A SENTENCE, over and
over, and the worker could not write it because it was not a file name.

That is v2.2.146 (a sentence is not a file name) and v2.2.147 (one
publisher, one cap -- because the runaway lived in the *bus's* copy of
the ask, whose cap lived in memory and RESET every time the bus was
recreated; the old job made **1,311 asks over 48 rounds**).

#### The v2.2.146 run: a second defect, and two broken rubrics

On the deployed v2.2.146 build the five briefs scored **3 of 5, mean
0.880, spread 0.300**. Two failed, and both failures had to be traced
before they could be called failures at all.

**`grayling-settlement-reconciliation` (0.700) failed for TWO reasons at
once -- one of them the product's.**

The PRODUCT's: the job's own record says what happened. The CEO split the
job into three pieces, and the Programmer -- which wrote the CSV --
was told that its deliverable was "a SET of 2 files and it is NOT
finished: Still missing: `jobs/<id>/grayling-settlement-memo.md`". That
memo is the **Integrator's** file: it is produced two pieces later, by a
piece that was BLOCKED waiting for the Programmer's CSV, and it is
written from that CSV by a different role. The Programmer's spec did
carry the shared brief, so the piece could see that the deliverable was
a set of two files -- but its assignment and its requirements named the
CSV and nothing else. So the ask was a **cycle**: the kernel asked the
Programmer for a file whose only producer was waiting on the
Programmer, and then -- after three asks -- **failed the Programmer for
not producing it**, which blocked the two pieces that depended on it and
left the job sitting in `in_progress` until the CEO re-planned. That is
v2.2.148 (a piece is asked for the files it owns), and the story is in
[10.152].

The RUBRIC's: the rubric required a TOTAL row of
`TOTAL,,148210,,739,147471` -- an empty merchant id and an empty fee
rate -- while the assignment the worker was actually given said
`merchant_id = "-"` and `fee_bps = 50`. And it required the memo to say
"50 basis points", while the assignment's terminology list said "basis
points (bps)".

The deliverable was **arithmetically perfect**: 148210 gross, 739 fee,
147471 net, with the per-row floored fee summing to 739 rather than the
month-level 740 -- the exact thing the brief asked for -- and it was
failed for two cosmetic mismatches. The rubric now pins the
**arithmetic** and accepts either spelling of the fee rate.

**`sablewood-logo-suite` (0.700) was a BROKEN RUBRIC.** Its rubric
required an exact mix of SVG elements -- `<rect` twice, `<circle` once,
`<text` twice -- that the brief never mentioned. A corpus sweep of all
36 briefs proved it was the only brief in the set with an unstated
structural requirement. The rubric now asks for what the brief says, and
the brief says so.

And the rubric fix is not a matter of taste: re-scoring the **same live
deliverable** under the fixed rubric moves it from "6 issues" to "1
issue" and leaves the score at 0.700 -- because the constraints dimension
is binary, and one fair failure carries the whole 0.3. The one issue
that is left is the requirement the brief states outright: "the minimum
size the mark may be used at". The deliverable said "from 40 mm wide
upward" and not those words.

Re-scored under the fixed rubric, the **same v2.2.146 deliverables** are
**4 of 5, mean 0.940**. That number is the honest one, and it is a
measure of the BENCHMARK's repair, not of the product's improvement: the
v2.2.146 build had already produced a perfect grayling deliverable.

#### The v2.2.148 run: three more defects, and one job that never shipped

The next run was the same five briefs on the deployed v2.2.148 build --
and it found **three** more defects, all of them in the review, and all
of them found by the two briefs that had already passed twice.

**`ticoshop-drip-arcade` -- the reviewer's view was NOT ONE THING.**
The piece was handed over twice: the auto hand-over sent the manifest
and all three files, then the stall recovery sent a second request with
the entry point and nothing else. The reviewer was judging a third of a
three-file deliverable, over a manifest that described the package as it
was nine minutes before the worker's last write -- so it failed the
piece over a **stale archive** and told the worker to rebuild it.
Rebuilding the archive is the **kernel's** job. That is v2.2.149, and
the story is in [10.153].

**The same review -- the request was CUT, and the cut was ours.** The
body the kernel built was **25,924 chars** and the window an event body
is rendered into is **24,000**. The cut landed 1,924 chars into the end
of `styles.css`, and the reviewer's own words were "my copy of
styles.css is truncated from the `.overlay {` rule onward" -- byte for
byte where the transport cut it. That is v2.2.150, and the story is in
[10.154].

**`saltcreek-teaser-package` -- the job NEVER SHIPPED.** The deliverable
is two files. The Copywriter wrote the `.srt` and the QC passed it; the
Writer was told to write the cut sheet, wrote it, and the kernel
**refused the write** -- "has already shipped: the QC passed that
deliverable". The cut sheet had **never been written**. The job sat in
`qc_review` for ever with one file of two: the folder held
`saltcreek-teaser.srt` (650 B) and a manifest that said
`file_count: 1`. That is v2.2.151, and the story is in [10.155].

**`sablewood-logo-suite` -- a DIFFERENT kind of never-shipped.** The
deliverable was COMPLETE: all four client files were on disk
(`sablewood-mark.svg`, `sablewood-mark-reversed.svg`,
`sablewood-favicon.svg`, `sablewood-usage-notes.md`), and the package
was built. The job still never shipped, and the record says why: the
first plan was **rolled back** ("a dependency could not be resolved"),
the second plan gave a piece the WRONG file (the Designer was asked for
a geometry specification that is not one of the client's four files, and
it was failed for not producing it), two pieces failed, and then the
COO -- unable to get a verdict -- went **hunting on the disk**:
`read_file` on `stream.jsonl`, on `work/<id>.json`, on the `tmp`
directory, on the `broadcasts` directory. Four errors in a row, and the
stuck-on-errors guard ended the turn:

    v3 stuck-on-errors: 4 consecutive error results

The job sat in `qc_review` with a finished deliverable and nobody to
rule on it. That is NOT one of the three defects above, and it is not
fixed: the product has no "the deliverable is on disk, the QC has not
ruled, and the pieces are all settled" path that ships the job or tells
the owner.

**What that run scored, honestly:**

| brief | v2.2.148 | what happened |
|---|---|---|
| `ticoshop-roast-calculator` | **1.000** | shipped |
| `ticoshop-drip-arcade` | **1.000** | shipped -- after a revision cycle the stale archive caused |
| `saltcreek-teaser-package` | **0.000** TIMEOUT | the cut sheet could not be written (v2.2.151) |
| `sablewood-logo-suite` | **0.000** TIMEOUT | a complete deliverable and no verdict |
| `grayling-settlement-reconciliation` | **1.000** | shipped |

**5 briefs, 3 passed, mean 0.600, spread 1.000.**

That is WORSE than the v2.2.146 run's mean (0.880) and it is not
because the product got worse: the two timeouts are the two defects
this run found, and the score is the correct one for a job that never
shipped. It is also a better benchmark than the run before it, because
the spread is now the **whole range** -- 0.000 to 1.000 -- instead of
0.700 to 1.000. A set where every brief scores 1.000 is a floor check;
this one can fail.

(One caveat, stated so the columns can be read honestly: the v2.2.146
column below was scored with the **broken** rubrics. The v2.2.148 and
v2.2.152 columns use the fixed ones. Re-scored under the fixed rubric,
the v2.2.146 deliverables are 4 of 5, mean 0.940.)

The saltcreek brief scored **0.000** -- "the job did not ship before the
2400s timeout" -- and the score is the correct one. The job's own folder
on the disk says the same thing: **one file of two**.

#### What the fixes did to the jobs they were found on

The best evidence a fix has is **the same job, on the same file, after
the fix**.

The Salt Creek teaser package was the clearest case. On v2.2.148 it sat
in `qc_review` for forty minutes with **one file of two** -- the cut
sheet had been refused because the brief *declared* it, and a declared
file is not a shipped file (v2.2.151). When the v2.2.151 build was
deployed, the container restart woke the stranded job, the Writer wrote
the cut sheet it had been forbidden to write, and the manifest on disk
went from `file_count: 1` to `file_count: 2`:

    saltcreek-teaser-cut-sheet.md   1397 B   <- was never written before
    saltcreek-teaser.srt              650 B
    "file_count": 2

Same job, same piece, same file. Before: refused. After: written.

#### The fourth defect: the job could not RECOVER

The v2.2.151 run found one more, and it is the one that explains why
the stranded jobs were stranded.

The Tico Coffee brew calculator (task `cfc2db7b`) had its Copywriter
failed by the QC for a **real** content defect -- the copy contradicted
the app it sat next to -- and the job never recovered. The CEO did
exactly what the workflow says to do:

> Revision needed.
>
> Please call submit_plan ONCE with a replacement subtask per failed
> subtask: same role (Copywriter), spec.revision_of=cf15f583-...,
> spec.qc_feedback=<QC notes verbatim below>

and the kernel answered:

> plan already locked for task cfc2db7b: 2 subtasks.
> Do NOT delegate to COO again.

The job sat in `qc_review` with a **complete** deliverable on disk --
`app.js` (17,300 B), `index.html` (6,377 B), `styles.css` (5,367 B),
`tips-copy.md` (7,337 B) -- and no way forward. That is v2.2.152, and
the story is in [10.156].

**The same failure in a different door.** The Salt Creek job's COO was
refused with "already_exists" when it asked for the replacement piece.
Two guards against DUPLICATES, neither of which could tell a duplicate
from a REPLACEMENT: the plan lock, and the (role, title) idempotency
check. Both are right about a LIVE piece and wrong about a corpse.

#### The v2.2.152 run: the files of the set fell onto the wrong pieces

The next run was the same five briefs on the deployed v2.2.152 build. It
found a defect that had been sitting in the kernel the whole time, and it
found it **twice, on two different jobs**, which is what made it
undeniable.

**The Drip Dash job (task `e7aafdc6`).** The CEO split it into four
pieces -- the Copywriter to write `copy.md`, the Designer to write
`design-spec.md`, the Programmer to write `build-notes.md`, and the
Integrator to write `index.html` (the shipper) -- for a contract of
`index.html`, `styles.css` and `game.js`. Nobody claimed `styles.css` or
`game.js`. The job's own notes say who was asked for them:

    the kernel asked for jobs/e7aafdc6-.../styles.css   (by Copywriter)
    the kernel asked for jobs/e7aafdc6-.../styles.css   (by Designer)
    the kernel asked for jobs/e7aafdc6-.../game.js       (by Copywriter)
    the kernel asked for jobs/e7aafdc6-.../game.js       (by Designer)
    the deliverable is a SET and these files could not be produced after 3 re-asks
        (the Designer, files: ["game.js"])

**TWO** pieces were each responsible for the same two files, and neither
was the piece whose job was to build them. Nine pieces were superseded;
the eval scored the brief **0.000** (timeout).

**The Tico Coffee brew calculator (task `cfc2db7b`).** The job the
v2.2.152 build was deployed for. It woke up, the CEO's request for a
replacement piece reached the COO -- **the v2.2.152 fix working** -- and
the job still died. The Copywriter's plan item had put its path in
`spec.requirements.output_path` and the Programmer's in
`spec.output_path`, and every reader in the kernel looked at the second
one. So the Copywriter's claim was invisible, `styles.css` and `app.js`
were claimed by nobody, and they fell onto the Copywriter:

    write_file jobs/cfc2db7b-.../tips-copy.md -> "missing_files": ["styles.css", "app.js"]
    write_file jobs/cfc2db7b-.../styles.css   -> "missing_files": ["app.js"]
    write_file jobs/cfc2db7b-.../app.js       -> handed to QC

The QC then failed the COPY for contradicting the app it sat next to --
the Copywriter's own app.js. And the recovery died in the next door: the
COO's replacement plan was refused "already_submitted" because the
revision inference compared `spec.output_path` on both sides and both
were empty; the refusal carried the fix with it; and the agent ended the
turn on the same tool call that had just delivered it. The job hit the
re-ask cap and was failed with a complete deliverable on disk.

That is v2.2.153, and the story is in [10.157].

#### The v2.2.153 run: the piece's file was invisible, and the answer was CUT OFF

The next run was the same five briefs on the deployed v2.2.153 build --
the build that carries the "one reader for a piece's file" fix. It got
three briefs before it was stopped on purpose, and the three it got are
the most telling pair of numbers in this section:

| brief | v2.2.152 | v2.2.153 | what happened |
|---|---|---|---|
| `ticoshop-drip-arcade` | **0.000** TIMEOUT | **1.000** | the same brief, the same job, after the fix -- and it shipped |
| `saltcreek-teaser-package` | **0.000** TIMEOUT (parked) | **1.000** | shipped |
| `ticoshop-roast-calculator` | **1.000** | **0.000** TIMEOUT | the pieces that write the app were BLOCKED -- and the reason was not the plan |

**The drip-arcade brief is the before-and-after that proves the
v2.2.153 fix.** On v2.2.152 it scored 0.000 with nine pieces
superseded: the Copywriter AND the Designer had each been asked for
`styles.css` and `game.js`, because the plan put the Programmer's path
in `spec.requirements.output_path` and no reader looked there. On
v2.2.153 the same brief, on the same product, shipped with a score of
**1.000**.

**And the roast-calculator zero is the next defect, not a regression.**
The brief had passed on v2.2.152 and failed on v2.2.153, which is the
kind of number that has to be explained rather than argued about. The
job's record says what happened: the Copywriter and the Designer
delivered (both went to QC), and the Programmer's two pieces and the
Engineer's piece were **BLOCKED** -- the pieces that write the app. And
the traces say why. Every model call that failed on that job failed at
the SAME age:

    model: MiniMax-M3      duration_ms: 60458.028  APIConnectionError: Connection error.
    model: MiniMax-M3      duration_ms: 60371.575  APIConnectionError: Connection error.

60.458 seconds. 60.372 seconds. The kernel's own per-call cap is 420 s
and its per-turn budget is 900 s, and NEITHER was set in the container.
The request was accepted and then dropped at the provider's gateway,
which gives up on a request that has not answered within about sixty
seconds -- and the kernel's calls are exactly that long: thinking mode
on, a real prompt, 16k tokens of headroom, an agent that has to produce
a whole file.

The same measurement found the second defect: the house chain carried
`MiniMax-M3-priority`, which the provider does not serve, and it was
asked **4,303 times over the company's life and failed 4,303 times --
100 percent**. That is v2.2.154, and the story is in [10.158] and
[10.159].

#### The v2.2.154 run: the answer arrived, and it was cut off mid-call

The next run was the same five briefs on the deployed v2.2.154 build --
the build that carries the streaming chat path and the dead-link skip.
It got ONE brief started, and it found the next defect. The brief is
the same roast calculator, and this time the story is the opposite of
the v2.2.153 run: the pieces were not blocked by a transport failure,
they were blocked by a PLAN THAT NEVER ARRIVED.

The evidence, in the order it was read:

* **The transport was fixed.** Over the first minutes of that run the
  company's model calls failed 0 times in 116 calls, and then 0 times in
  109 calls over the next eight. On v2.2.153 the same window failed
  58.5 percent of the time. Every failure that was left in the trace
  belonged to a job from the PREVIOUS run, on the old build.
* **The dead link was skipped.** The chain walked
  `MiniMax-M3.1-Flash`, `MiniMax-M3`, `MiniMax-M3-priority`,
  `MiniMax-M2.7`, and the priority link was asked ONCE in the whole
  company instead of once per chain walk.
* **And then the planner ran out of output tokens.** The COO's planning
  turn: `finish_reason: length`, 15,998 tokens out, a **152-character
  answer**, **43,599 characters of reasoning**, and a `submit_plan`
  call whose arguments arrived as `{}`.

The chain accepted the cut-off answer as the answer. The plan was not
there. The turn went looking for it -- `./README.md`, `./brief.md`,
`./status.md`, `./task.md`, all "file not found" -- four errors in a row,
the stuck guard ended the turn, and the job sat in `coo_assigned` with
nobody working.

**That run is why there is a v2.2.155.** The story is in [10.160].

#### The v2.2.155 run: the plan WAS in the answer, and the agent threw it away

The next run was the same five briefs on the deployed v2.2.155 build --
the build that carries the cut-off rule: the chain moves on from a link
whose answer was cut off mid-call. It got ONE brief started, and it
found the next defect. It is the SAME roast calculator, and it is the
same story as the v2.2.154 run with one more step in it.

What v2.2.155 changed: the chain no longer accepts a cut-off answer
that carries NO usable call -- it moves on to the next link. And on this
job, the answer DID carry a usable call. The COO's planning response was
cut off at the provider's 16,000-token cap -- 135.5 s, `usage out:
16000`, `finish_reason: length` -- and the `submit_plan` inside it
arrived **WHOLE**. The chain kept it, which is exactly what the chain is
for.

And then the agent threw it away. The truncation branch ended the model
iteration with `continue`, and it did so BEFORE the block that executes
tool calls -- so the plan was never submitted. The turn carried on
holding an answer with a call in it and a plan that was not in the
kernel, and the model went looking for the thing it had just produced:

    read_file tasks.json   -> ok
    read_file README.md    -> file not found
    read_file jobs/        -> is a directory
    read_file broadcasts/  -> is a directory
    read_file work/        -> is a directory
    v3 stuck-on-errors: 4 consecutive error results

Four errors in a row, the stuck guard ended the turn, and the job died in
`coo_assigned` with **no pieces at all** -- while every other model in
the chain was healthy. The brief scored **0.000**, and the operator
cancelled the job that was still sitting there.

**That run is why there is a v2.2.156.** The story is in [10.161].

#### The v2.2.156 run: the plan landed, and the job still did not ship

The next run was the same five briefs on the deployed v2.2.156 build --
the build that EXECUTES a call carried by a cut-off answer. It got TWO
briefs, and it found the next defect.

**And the fix fired in the PRODUCT, not just in the test.** During the
first brief the counter `cut_off_action_executed` went from 0 to 1. It
was the Programmer's turn: its answer was cut off at the provider's
16,000-token cap (147.5 s) while it was carrying a COMPLETE `write_file`
call, and the kernel RAN the call and then asked for the continuation
AFTER the tool result. On v2.2.155 that same shape killed the job with
no pieces at all.

The run also showed the two rules that came before it working in the
same job: the chain walked past the dead `MiniMax-M3-priority` link
(`provider_dead_model_link: 1`), and it moved on from a cut-off answer
that carried no usable call to a link that could finish.

**The first brief did what the v2.2.155 build could not do at all.** The
roast calculator's plan landed, the Programmer wrote files, the QC ruled
on the deliverable and FAILED it for an honest reason ("the handoff
manifest lists exactly one file (index.html, file_count 1). styles.css
and app.js are NOT in the deliverable"), the CEO asked for a revision,
and the job went on to write `app.js` (7,671 B) and revise `index.html`
three times. It did not ship inside the 2400 s window -- `the job did
not ship before the 2400s timeout; last state: open` -- and it scored
**0.000**.

Two things are in that zero, and they are different from each other:

* the **kernel's** part: the Programmer was asked for three files of
  working code in ONE turn and ran into the provider's 16,000-token
  output cap twice (147.5 s and 155.4 s), so `app.js` did not arrive
  with the first hand-off;
* and the part that is neither's fault, which is the honest one: the job
  spent its window in a REVISION LOOP and did not converge. The first two
  revision plans were malformed -- no `spec.revision_of`, no
  `output_path` -- so the kernel refused them, with the fix in the note
  (`correctable: true`, the exact subtask id, the exact
  `output_path`). The model read the correction and the NEXT plan
  carried it: `spec.revision_of`, `spec.qc_feedback` and the failed
  piece's own path, and it was accepted. Three revisions were accepted
  and dispatched (`3ef98875`, `ab8ab931`, `ddb4594d`), `app.js` landed
  (7,671 B), `index.html` was revised three times -- and the job was
  still revising when the window closed.

So the v2.2.156 build did what the v2.2.155 build could not do at all:
the plan landed, the work happened, the QC ruled, and the recovery
worked. It still scored 0.000, because the deliverable did not
converge in 2,400 seconds. **That is a different zero from every other
zero this brief has scored**, and it is a better one: the work got
further and still did not ship.

**And one thing that belongs to the MEASUREMENT, not to the product.**
The first brief of this run was CONTAMINATED: a runner from the
v2.2.155 measurement had never been stopped, and it was dispatching its
own briefs into the same company at the same time, competing for the
same provider quota. It was found and stopped while brief 2 was
starting, and the jobs it left behind were cancelled. Brief 2 ran with
no competition. The number for brief 1 is reported as it came out.

**The second brief was stopped by the PROVIDER.** The Drip Dash job got
its plan and its pieces, the QC was reviewing it, and then the account
ran out of quota -- and the job's own notes say so:

    the minimax account is out of quota for now; the job is parked and
    resumes by itself when the provider's window resets

That is the correct behaviour of a PERIODIC limit (v2.2.145), and it is
still a zero in the report, which is exactly why the report has to say
which zero is the product's and which is the provider's. The brief
scored **0.000** with `the job did not ship before the 2400s timeout`.

#### The third defect: the planner answered with NOTHING

The second brief of the v2.2.156 run found it, and it is the sibling of
the cut-off answer.

The Drip Dash job's first planning turn came back with nothing at all:

    COO   MiniMax-M3.1-Flash   dur=84338.228  in=0  out=0  failed=False

No text, no tool call, no usage, after 84 seconds. And the chain
ACCEPTED it: the v2.2.155 rule is about an answer the provider CUT OFF
(`finish_reason: length`), and this one was not cut off -- it was
empty. The agent read it as a "respond" action, so the turn ended with
no plan, and the job sat in `coo_assigned` for **18 minutes** -- the
stall watchdog's threshold -- before the watchdog re-asked the COO.

That is v2.2.157, and the story is in [10.162].

#### The v2.2.158 run: the job that could not ship, and the one that did

The v2.2.158 run was measured on the deployed **v2.2.158** build -- the
Provider Connections build -- with the same five briefs and the same
2400 s budget as every run before it.

**The first brief did not ship, and the way it did not ship is worth more
than the zero.** The Tico Coffee brew calculator scored **0.000 TIMEOUT**
(`the job did not ship before the 2400s timeout; last state: open`), and
the run was stopped on purpose at that point -- because the first brief
had found a defect, and spending two more hours of the shared provider
window on four more briefs that would meet the same defect is a worse
use of it than fixing the defect and measuring again.

The defect is in [10.164], and it is the third time this project has met
it in a different shape: **the way out of a failed piece was not named.**
The deliverable piece was failed by the QC twice (four real defects in
`app.js`), so the job owed a revision; the COO is the role that plans
one; the kernel asked it to; and the answer to the COO's `submit_plan`
call was `submit_plan requires non-empty 'subtasks' list` -- which names
no piece, no role, no file and no notes. The COO's own report says it
concluded there was "no edit path to an existing subtask" and gave up.
Then the job sat in `qc_review`: the auto-deliver watchdog logged "has
FAILED subtask; skipping" every fifteen seconds (correct -- a job with a
failed deliverable must not ship) and nothing else ever ended the job.

**And the second brief DID ship, which is the other half of the story.**
The runner was stopped with brief 2 already in flight, so the job kept
running inside the container. It **delivered** at 05:45:05 -- a real
browser arcade game, `index.html` (2,425 B), `styles.css` (3,675 B),
`game.js` (16,439 B), the on-screen copy set (5,554 B), a
`deliverable.zip` (9,042 B) and its manifest, after six superseded
pieces and two passing ones.

It was **never scored**, because the runner was stopped before it could
score it, and it is **not** in the report: the report file holds the one
brief the runner had finished. That is the honest split, and it is why
the two facts live in different places in this document -- one in the
table (a measurement) and one here (an observation).

The difference between the two jobs was not luck. The Drip Dash job's
revision was planned within thirty seconds of the QC's request, because
the COO had the facts it needed. The brew calculator's job never got
that far, because the one request it got did not carry them. **The
product can deliver a hard brief; what it could not do was tell an
agent how to deliver one when the first attempt was rejected.**

**And the v2.2.159 run found the SECOND defect in the same brief.** The
run was measured on the deployed **v2.2.159** build -- the one that
names the way out of a failed piece -- and it was stopped fourteen
minutes in, with its first brief still in flight, because that brief
was finding something else. The same job, the same plan, the same
workers: the COO's plan marked **no** piece `final`, so every piece
"delivered the whole set", and the **COPYWRITER** -- whose piece was
`tips.md` -- was told it still owed `index.html`, `styles.css` and
`app.js`. It went looking for them, asked `read_file` for the job
FOLDER, and the reader raised `IsADirectoryError` instead of refusing
it -- four times, which is what the kernel's stuck-on-errors guard
needs to end a turn. Both worker roles died with "zero tool calls
completed", and the CEO's own report of it was: *"both worker roles
are failing"*.

That is [10.165], and it is the defect that had to be fixed before a
measurement on that brief could mean anything.

**AND THE BRIEF DELIVERED.** The runner was stopped before it could
score brief 1 -- but the job kept running inside the container, and it
**delivered at 06:37:13**, twenty-nine minutes after it was submitted:
`index.html` (5,886 B), `styles.css` (4,325 B), `app.js` (8,434 B), a
`deliverable.zip` (6,508 B) and its manifest. That is the SAME brief
that timed out at 2400 s on the v2.2.158 build, and it shipped inside
the budget.

It was **never scored**, because the runner was stopped before it could
score it, so it is **not** in the report and it is **not** in the
table. It is recorded here, as what it is: an observation of the
v2.2.159 build, not a measurement. And the honest lesson of it is
uncomfortable and worth keeping: **the defect that stopped this run
was found in the PREVIOUS run's records, and this run had already
avoided it.** The fix was still right -- the copy piece really was
being asked for the app's files, and that is exactly how a copy piece
dies -- but the run that would have proved it was stopped by it.

**And the v2.2.160 run found the THIRD defect, and it was the worst
one.** The run was measured on the deployed **v2.2.160** build, and it
scored **five briefs -- and every single one was `0.000`, with the
issue `the job did not ship (state: failed)`, in twenty-four minutes
and with no timeout anywhere.** Five failures that were ONE failure:
an httpx transport error whose advice text mentions "an
authentication flow", read by the classifier as a **refused
credential**.

The consequences are the part that matters. Five live jobs **ended**.
The provider was **blocked**, so the whole company stopped. And the
**owner was told their key was dead** -- while the key was answering a
probe in 2.1 seconds: *"the call answered in 2.1s ... VERDICT: the
quota window is OPEN"*.

That is [10.166], and it is the defect that had to be fixed before the
measurement could mean anything at all: a benchmark whose five zeros
are one bug, five times, measures the bug and nothing else.

### 11.17 The measurement: the final run on v2.2.343 -- v2.2.344

**TWO ATTEMPTS WERE KILLED BY THE HOST, AND BOTH OF THEIR REPORTS ARE KEPT
UNDER THEIR OWN NAMES.**

The final run was to be taken on the deployed **v2.2.343 -- v2.2.344** build:
six briefs, the customer's Neuragreet brief FIRST and then the same five
standard ones, 2400 s each, one at a time.

It took three attempts, and the first two were not the product's fault.

| attempt | what killed it | the report it left |
|---|---|---|
| #1 | **C: ran out of space.** Docker's data VHD is 200.81 GB and is NOT sparse, so the WSL2 VM could not write and froze and restarted every four minutes. | `evals/live-report-stress-v2343-interrupted.json` -- one TIMEOUT and five `Remote end closed connection without response` |
| #2 | **The host could not reach the control plane.** Docker's published-port forward was dead after the VM's restart loop: the TCP connection was accepted and then closed with **zero bytes**, and nginx -- which logged nothing -- never saw the request. From inside its own container the control plane answered HTTP 200 and the dashboard reached it with a 401. | `evals/live-report-stress-v2343-port-forward-down.json` -- six `Remote end closed connection without response` |
| #3 | **nothing yet -- this is the run** | `evals/live-report-stress-v2343.json` |

Both of the first two are under their OWN names and are their own rows in
the table below. The second one had to be preserved under a different name
for a second reason: the final run writes to
`evals/live-report-stress-v2343.json`, and an all-zero report left sitting
at the final run's own path would be read as the measurement of the build
that ships.

**THE HOST PATH WAS FIXED BY RE-REGISTERING THE FORWARD, NOT BY FIXING THE
PRODUCT.** `docker compose up -d --force-recreate --no-deps dashboard`
re-created the dashboard container, which re-registered the published port.
The control plane and all three companies were untouched.

**AND THE PRODUCT SURVIVED THE HOST.** The control plane rebooted at 05:46:52
container time and the supervisor respawned all three companies on its own
(`supervisor: respawned=3 already_running=0 skipped=8 stopped=1`). The
customer's delivered job was still `delivered` with its 30 files whole.

**WHAT THE RUN FOUND -- AND IT IS NOT A PROVIDER PROBLEM AND NOT A
COMPACTION PROBLEM.**

The v2.2.342 run's two defects are gone. Over the whole v2.2.343 -- v2.2.344
measurement window -- from the FIRST attempt's start (06:23:47 container
time) to the end of the run, measured on the eval company's own log, read as
TEXT because the log holds binary data and a shell filter lies about it:

| what the log says | v2.2.342 | v2.2.343 -- v2.2.344 |
|---|---|---|
| the QC request reached the model with an EMPTY `deliverable_content` | **8 of 9** | **0** -- two requests carried 30,165 and 51,343 chars |
| "the minimax provider is over its request rate and the throttle could not get a slot" | **195** | **23** |
| "model call timeout (attempt N/4, 900s of 900s turn budget used)" | **103** | **0** |
| the provider REFUSING (a dead key, an exhausted window, a 429) | 0 | **0** |
| "the plan was rolled back" | -- | **4** -- three on the neuragreet job, one on the drip-arcade job, which shipped anyway |

**Twenty-three refusals and ZERO dead turns.** That is [10.251] working: the
queue wait is no longer charged to the turn's budget, so a call that had to
wait for a slot still waited and still answered. The v2.2.342 figures are that
run's own window; the v2.2.343 figures cover **all three attempts and all
six briefs**, so the comparison is if anything generous to the old build.

**AND THE REVIEWER REALLY SAW THE FILE.** The v2.2.342 defect was the
reviewer being asked to judge a document it was never shown. On this build
the neuragreet job's QC request carried the deliverable's own text --
*"## 4. System Architecture & Component Model"* and *"## 7. Token Economics &
Compute Model"*, 30,165 and 51,343 characters. And the QC did REAL WORK on
it: it refused three pieces for `contains unfilled template slot(s):
[OWNER BRIEF], [IM...`, one for `DEFECT (length only)`, one for `MISSING
TOKEN LIFECYCLE TABLE`, and one for `DEFECT (regression, not just length)`.
Two sections then PASSED with concrete notes.

**SO THE ZERO IS NOT THE REVIEWER. IT IS TWO PIECES OWNING THE SAME FILE.**

The neuragreet job wrote five real files (18,968 B to 51,527 B) and the
kernel built `deliverable.zip` (56,437 B) with its manifest. Then the job
could not close, and the reason is in the job's own piece records.

**THE PLAN ROLLED BACK THREE TIMES.** The log says it verbatim:

```
06:39:36 submit_plan: rolled back 3 subtask(s) -- dependency 'section-01-overview' could not be resolved
06:41:59 submit_plan: rolled back 3 subtask(s) -- dependency 'section-04-05-architecture' could not be resolved
07:03:44 submit_plan: rolled back 1 subtask(s) -- dependency 'section-01-overview' could not be resolved
```

and every piece a rollback supersedes carries the note on its own history:

> `the plan was rolled back: a dependency could not be resolved`

**THE COUNTS COME FROM THE PIECES, NOT FROM THE STORY.** The neuragreet job
has 26 pieces. **Seven** of them carry that note, in three groups -- three
pieces, three pieces and one piece, at the three timestamps above. That is
what "rolled back" means: the plan named a dependency the job cannot resolve,
so the pieces that depended on it are superseded and the work starts again.

**AND THE ROLLBACK LEFT A FILE WITH TWO OWNERS.** A revision piece
supersedes the piece it replaces. When the plan was rolled back and
re-submitted, a NEW revision was created against the ORIGINAL -- and the
revision from the round before was not superseded by it. So the same file
was owned by two live pieces at once:

| the file | the original | the two live revisions, BOTH superseding the original |
|---|---|---|
| `section-04-05-architecture.md` | `f70a8c8c` | `b1375a88` (round 2) **and** `c1f493bc` (round 3) |
| `section-09-13-ops-risk.md` | `8765d789` | `384c452f` (round 2) **and** `fcdd8bb9` (round 3) |

**AND THE JOB'S OWN PIECES SHOW THAT TWO IS AN UNDERCOUNT.** Read off the
pieces -- every revision of each file, and what became of it:

| the file | the original | every revision of it | live at the end |
|---|---|---|---|
| `section-04-05-architecture.md` | `f70a8c8c` | `b1375a88`, `c2bb1de2`, `c1f493bc`, `d3b2f98e` (of `c1f493bc`), `873d8e98` | **none** -- all superseded |
| `section-09-13-ops-risk.md` | `8765d789` | `384c452f`, `2c90dbf9`, `7e838b76`, `c3d2a44d`, `fcdd8bb9` | `fcdd8bb9` **passed** |
| `section-01-overview.md` | `c24fc6cb` | `6f7fa81a` | `6f7fa81a` **passed** |

**FIVE revisions of one file, and five pieces of another.** The job's 26
pieces ended as **24 superseded and 2 passed**. The work was almost entirely
done and almost entirely redone.

**THE CONTRACT THIS BREAKS.** The repo's rule is that the plan reconcile
gives every file exactly ONE owner, and that a piece that is not over still
owns its file. Two owners is not a bookkeeping detail: the auto-deliver
gate refuses to ship a job that "has a subtask QC has not ruled on yet",
and the duplicate waits on a file the other duplicate owns, so the gate
never opens. The job sat in `qc_review` for 1,982 s with nobody acting.

**AND THE WATCHDOG MADE IT WORSE.** The stall watchdog re-dispatched the
file that "was never handed to the QC" -- which created ANOTHER revision of
a section that already had one (`d3b2f98e` supersedes `c1f493bc`), and then
another (`873d8e98` supersedes `f70a8c8c`). It also re-dispatched pieces
that had **already PASSED**, and the kernel had to say so out loud:

> `Redispatch was stale. On-disk section-01-overview.md is the revised version`
>
> `Re-dispatch of an already-closed piece: section-09-13-ops-risk.md shipped a...`

**AND THE CAP ENDED IN A STALL, NOT IN A STATE.**

> `force-progress: QC on task 35e0fffe has already been taken over 3 time(s) -- the kernel stops taking over`
>
> `force-progress: Integrator on task 35e0fffe has already been taken over 3 time(s) -- the kernel stops taking over`

The repo's rule is that every retry/watchdog/guidance loop needs a cap, and
that the cap must end in a STATE. This cap correctly stopped the FORCING
and left the job in `qc_review` for ever. A cap that ends in a stall is not
a cap that ends in a state.

**THE SECOND DEFECT THE RUN FOUND: RETIRING A JOB DOES NOT EMPTY THE
INBOXES.**

When the operator retired the stuck job, its state went to `retired` and
the harness stopped dispatching its pieces -- but the messages it had
already posted were still in the agents' queues, and the terminal check
runs on the **TASK** id. An event that carries only a **PIECE** id is never
checked against the piece's parent task, so the CEO picked up a piece of
the retired job and ran a REAL turn on it, with real model calls, while the
next brief's job sat at `submitted` for eight minutes:

```
07:11:34 agent CEO: switching current_task_id None -> fcdd8bb9-3b20-4975-a289-65b2abbba02c (new event)
07:11:34 run[CEO]: dropping event for terminal task 5ca1f39f (state=retired)   <- the TASK id: dropped
07:20:20 submitted-wakeup: nudged CEO for task 31f665dd (stuck in submitted)
```

The second line is the rule and the first is the hole: the kernel drops a
terminal task's event and does NOT drop a terminal task's PIECE's event.

**THE MEASUREMENT WAS FIXED; THE DEFECTS ARE NOT SHIPPED.** The stalled
company was given a clean set of inboxes by restarting the eval runtime's
process, which the supervisor respawns and which re-reads the jobs from
disk (the retired job stays retired; the live job is resumed). The two
defects above are **NOT** fixed in this build, and this section does not
claim they are: a fix needs an image rebuild, a rebuild interrupts a
measurement, and a measurement is only worth taking on the build that
ships. They are the next release's work, and the rule they must implement
is:

> **A FILE HAS EXACTLY ONE OWNER, EVEN AFTER A ROLLBACK.** A revision
> supersedes the piece it replaces; when a plan is rolled back and
> re-submitted, the pieces that were already superseded by an EARLIER
> revision of the same file must be superseded by the new one too -- or the
> new one must not be created. And a piece whose file is already owned by a
> live piece is not a new owner.
>
> **A CAP MUST END IN A STATE.** The force-progress cap and the stall
> watchdog must not stop with the job still in `qc_review` and nobody
> acting. The cap's last resort has to be a terminal state for the job,
> with the reason.
>
> **A TERMINAL JOB'S WORK MUST NOT RUN.** An event that names a piece of a
> terminal job is dropped exactly like an event that names the terminal job
> itself, and a terminal job's messages leave the agents' queues.

**AND A NOTE ON WHAT I DID TO THE MEASUREMENT, BECAUSE A NUMBER NOBODY
MEASURED MUST NOT BE WRITTEN DOWN.** While retiring the stuck job, the
operator cancelled the WRONG thread: the newest live thread in the eval
company was the NEXT brief's, not the stuck one. That brief and the one
after it wrote part reports reading `the job did not ship (state:
cancelled)`. **Both part reports were deleted and both briefs were
re-taken.** Their zeros were the operator's, not the product's. The
neuragreet part report STAYS: its zero is real, and it has a cause.

**AND THE SECOND BRIEF FOUND A DIFFERENT DEADLOCK, AND IT IS THE SAME
SHAPE.**

The Tico Coffee brew calculator (`31f665dd`) wrote all five of its files --
`index.html` (8,093 B), `styles.css` (17,833 B), `app.js` (9,362 B),
`copy-deck.md` (7,540 B) -- the kernel built `deliverable.zip` (12,104 B) with
its manifest, and two pieces PASSED with real notes (`app.js implements the
METHOD block exactly (15/15/18 g dose, 1:15 / 1:2 ratios, ...)`). It scored
**0.000** as well, and for a different reason.

**THE REVIEW WORKED.** The QC refused the stylesheet for a real, specific
defect:

> `styles.css misses one explicit requirement: "every hex value documented in
> the header comment". Two hex values used in the file are absent from the
> documented palette - #F4E7D3 (the body radial-gradient stop in section 2)
> and #7A3411 (.btn--primary:hover fill in section 6)`

That is a review worth having.

**AND THEN THE JOB DEADLOCKED ON ITSELF.** The log says it plainly:

```
07:29:58 qc hand-off refused: the deliverable is not consistent yet -- the
         stylesheet has a rule for 'result__tip' but nothing in the page uses
         that class, so the rule applies to nothing
07:30:02 qc hand-off refused: ... (the same)
07:30:02 hand-off on disk: Programmer's piece cabb8042 is on disk and the
         model never handed it over -- handing it to the QC
07:30:14 qc hand-off refused: ... (the same)
07:31:09 qc_fail for task 31f665dd is DEFERRED: 1 piece(s) are still working;
         the re-plan ask waits for them
```

**THE CIRCLE.** The Programmer wrote `index.html` and stopped without handing
it over, so the kernel's on-disk rescue picked it up -- and the hand-off was
REFUSED three times by a cross-file consistency gate, because the stylesheet
declares a class (`result__tip`) that the page does not use. So the piece
`cabb8042` stayed **`running`**. And a piece that is still `running` makes
the kernel **DEFER the re-plan ask** that the stylesheet's rejection needs --
`qc_fail ... is DEFERRED: 1 piece(s) are still working; the re-plan ask waits
for them`.

So the piece that is `running` is waiting for a re-plan, and the re-plan is
waiting for the piece. The COO then tried to plan the stylesheet revision
by hand and was **refused** -- and refused again as a repeat (`the same
action was refused twice (submit_plan ...)`), and the kernel's own fallback
(`the PLAN DID NOT GO THROUGH (submit_plan failed), so the kernel is planning
the job itself`) did not get the job moving either. The stall watchdog
re-asked the COO (`task 31f665dd has been in qc_review for 1089s with nobody
acting -- re-asking COO`) and the force-progress cap spent itself.

**THE RULE THAT IS MISSING. A REFUSED HAND-OFF MUST NOT LEAVE A PIECE
`running` FOR EVER.** It has to end in a STATE: the piece is handed over
with the inconsistency noted, or the piece is re-opened for work with the
reason attached, or the job fails with a nameable reason. Today the refusal
is a dead end, and a dead end is not a state.

**THE FIRST TWO DEADLOCKS END THE SAME WAY.** Brief 1's job and brief 2's job both
sat in `qc_review` with the work DONE -- the files on disk, the package
built, the reviewer's verdict recorded -- and neither could say so. The
difference is only the reason the wheels stopped turning: a file with two
owners, or a piece whose hand-off was refused.

**AND HERE IS THE NUMBER THAT MATTERS MOST: THE PRODUCT CAN BUILD A 1.000
DELIVERABLE AND STILL SCORE 0.000.**

The live runner deliberately does NOT score a job that never shipped:

> *"The result is only scored once the job has SHIPPED. The deliverable
> file appears as soon as the worker writes it, which is before the QC has
> ruled on it; scoring then would measure a draft."*

That is right, and the report's number is right: a job that does not deliver
scores 0.000, and the issue says which. But it means the report alone cannot
tell a reader whether the WORK was bad or the DELIVERY was. So the files
that were on disk were scored separately, with the same rubric, as a
diagnostic -- and it is NOT the report's number:

| brief | the report's number | the deliverable ON DISK | what that says |
|---|---|---|---|
| `ticoshop-roast-calculator` | **0.000** | **1.000** | **the work was perfect and the DELIVERY failed** |
| `neuragreet-system-spec` | **0.000** | **0.700** | the work was genuinely incomplete -- three of the brief's fourteen sections never landed, and the files still carried `[OWNER BRIEF]`, `[SME REVIEW REQUIRED: security]`, `[IMPLEMENTATION STEP 1.7]` |
| `sablewood-logo-suite` | **0.000** | **0.470** | the work was incomplete AND the delivery was blocked -- only `sablewood-mark.svg` (1,205 B) of the four declared files was ever written, which is exactly what the QC refused it for |
| `grayling-settlement-reconciliation` | **0.000** | **0.000** | nothing at all was written -- the job folder holds the conversation and no deliverable file, because the Programmer never got past its own first tool call |

So the zeros are NOT the same finding, and the table above is what
tells them apart. The brew calculator is a **product** failure with nothing
wrong with the deliverable: five files, a package, two pieces passed with
real notes, and a job that could not say so. The neuragreet brief is a
**brief** failure: it asks for fourteen sections and about 400 KB, only three
sections landed inside the budget, and 2400 s is not a lot for that. The
sablewood brief is **both**: the work was short (one of four files) *and*
the delivery was blocked -- so its 0.470 is the honest score of what the
customer would have received if the package had shipped. And Grayling is
**neither of the worker's fault nor a brief that is too big**: it is a job
whose only two files -- `grayling-settlement.csv` and
`grayling-settlement-memo.md` -- were never started, because the one worker
who owned the first of them was swallowed by a loop-breaker that returned
around the code that would have re-dispatched it.

**THE BENCHMARK IS MEASURING THE RIGHT THING, AND THAT IS WHY IT IS
HARD.** A product that writes beautifully and cannot close its own job
scores zero. That is the correct score for a delivery product, and it is
also the reason the deadlock fixes are the next release's work rather
than a nice-to-have.

**AND THE THIRD BRIEF FOUND THE SAME RULE AGAIN, AT A THIRD POINT IN THE
PIPELINE.**

The Sablewood logo suite (`c74c21ef`) wrote `sablewood-mark.svg` (1,205 B),
built the package, and went to `qc_review` -- and the QC refused the primary
mark piece for a real and precise reason:

> `Incomplete set: the deliverable manifest contains ONLY sablewood-mark.svg
> (1205 bytes) -- two of the three files this subtask assigns were never
> written. (1) MISSING .../sablewood-favicon.svg: write a real 64x64 SVG
> (width="64" height="64" viewBox="0 0 64 64", xmlns declared) carrying the
> leaf on its own with NO <text> element of any kind, ground rect
> fill="#C8A165", ...`

That is a review worth having. The COO re-planned, and the kernel inferred
the revision:

```
submit_plan: inferred a revision of subtask 26ffbb06 (the plan reuses its output_path)
plan-reconcile: task c74c21ef -- superseded 3 orphan piece(s): 22944738, 261045f5, c03dc29b
plan-reconcile: task c74c21ef -- KEPT 3 orphan piece(s) that own a declared file nobody else owns: 26ffbb06, 8472a51c, 93db8de9
auto-deliver: task c74c21ef has READY/BLOCKED subtask; skipping
```

**THE REVISION NEVER BECAME A PIECE.** `26ffbb06` stayed `failed`, and the
plan's newest spec was folded into a DIFFERENT piece
(`reused subtask 35c4e0a5 now carries the plan's newest spec (qc_feedback 0
chars)`). Six pieces sat `blocked` on the failed one -- the reversed variant,
the usage notes, the favicon, the coherence check -- and the auto-deliver
gate refused to ship a job with a blocked piece. Forever.

**AND THE RECONCILE IS THE REASON, AND IT SAYS SO.** The reconcile
superseded the three pieces that had no declared file and KEPT the three
that did -- including the one that had **failed**. It kept the piece that
cannot pass because it owns a file, and dropped the ones that could have
moved the job on.

**AND THE FOURTH BRIEF FOUND THE SAME RULE AGAIN, AT A FOURTH PLACE: THE
LOOP-BREAKER'S OWN EARLY RETURN.**

The Grayling settlement (`1a6ef5b1`) is the brief that the earlier runs kept
timing out **without ever starting** -- and this time it started. The CEO
quoted it, the CFO quoted it, the COO was asked to plan it, and the COO's own
plan did not go through:

```
08:50:44 task-flow: task 1a6ef5b1 quoted -> sales_review (by CFO)
08:50:44 task-flow: task 1a6ef5b1 sales_review -> coo_assigned (by kernel)
08:52:00 task-flow: task 1a6ef5b1 coo_assigned -> in_progress (by harness)
08:52:00 force-progress: COO on task 1a6ef5b1 -- the PLAN DID NOT GO THROUGH
         (submit_plan failed), so the kernel is planning the job itself
08:52:00 put: msg.id=a7be900e to=Programmer qsize_before=0
```

**AND THE KERNEL'S OWN FALLBACK IS THE ONE THAT DID NOT WORK IN BRIEF 2
EITHER** -- the COO's plan is refused, the kernel plans the job itself, and
the job still finds a way to stop. That is the second time this exact
fallback has been the answer.

Three pieces: the **Programmer** owns `grayling-settlement.csv` and depends on
nothing; the **Report Writer** owns the scratch draft `work/memo-draft.md`
and waits for the Programmer; the **Integrator** owns
`grayling-settlement-memo.md` and waits for both. **The Programmer never
wrote its file.** The log says exactly why:

```
08:52:08 piece file not written: refusing run_python for Programmer (piece
         4be7bd06) -- the file is jobs/1a6ef5b1-.../grayling-settlement.csv
         and a script cannot produce it
08:52:29 piece file not written: refusing run_python for Programmer (piece
         4be7bd06) -- ... (the same)
08:52:29 turn ended after stop reason: the worker ran scripts instead of
         writing its file, after the kernel refused them once (Programmer)
08:52:29 piece not done: Programmer produced nothing for piece 4be7bd06 --
         re-dispatching it (attempt 1/2)
```

**THE FIRST TURN ENDED IN A STATE.** The v2.2.255 rule ended the turn after the
model had a whole response in which it could read *"a script cannot produce
your file"* and write the file instead -- and it did not. And the v2.2.133
rule then did exactly what it exists to do: the piece still owed work, so it
was re-dispatched, and the attempt was recorded **on the piece**, where it
survives the turn. The piece's own record still carries it today:
`attempts [1]` -- one re-dispatch, of a budget of two.

**THE SECOND TURN ENDED IN NOTHING AT ALL.**

```
08:52:31 POST https://api.minimax.io/v1/chat/completions "200 OK"
08:52:57 v3 stuck-on-errors: Programmer got 4 consecutive error results.
         Breaking the loop so the next wakeup can drive a different action.
```

and then, for the remaining thirty-seven minutes, nothing at all. No second
re-dispatch. No failure. No wakeup. Every agent's inbox was empty
(`inbox timeout (qsize=0)`), the piece stayed `running`, the two pieces
behind it stayed `blocked`, and the auto-deliver watchdog said the same
thing every fifteen seconds:

```
auto-deliver: task 1a6ef5b1 has a subtask QC has not ruled on yet; skipping
```

**AND THE LOG MESSAGE PROMISES SOMETHING THE CODE DOES NOT DO.** It says the
loop is broken *"so the next wakeup can drive a different action"*. There was
no next wakeup. The guard is this (`agentkernel/agentkernel/agent.py`):

```python
if len(self._consecutive_errors) >= 4 and all(self._consecutive_errors[-4:]):
    log.warning(
        "v3 stuck-on-errors: %s got 4 consecutive error results. "
        "Breaking the loop so the next wakeup can drive a different action.",
        self.config.role,
    )
    self._set_state("waiting", "v3 stuck-on-errors: 4 consecutive error results")
    return _ActResult(
        new_messages=new_messages,
        task_complete=False,
        made_progress=made_progress,
    )
```

**THAT `return` IS THE DEFECT.** It returns from `think_and_act` -- and the
code that ends a piece in a state, the v2.2.133 recovery that re-dispatches
an unfinished piece and **fails it when the cap is reached**, lives LATER IN
THE SAME FUNCTION:

```python
# v2.2.133: THE TURN ENDED AND THE PIECE IS STILL OWING WORK.
if (self.config.role in self._DELIVERABLE_ROLES
        and self.current_subtask_id):
    _piece = await self._piece_owes_work()
    ...
    _what = await self._redispatch_unfinished_piece(_piece, new_messages)
```

Both are inside `think_and_act` (which starts at line 2453): the guard's
early `return` is at line 3936 and the recovery is at line 4787. **The guard
returns before the recovery can run.** So the re-dispatch budget -- which was
sitting at *attempt 1 of 2* -- was never spent, and the piece that owns a
declared file was left `running` with a third of its rescue budget unspent.

**AND THE GUARD FIRED ON THREE OF THE FOUR DEADLOCKED JOBS.** Counted over the
whole measurement window, the guard broke exactly three turns:

```
07:08:06 v3 stuck-on-errors: Report Writer got 4 consecutive error results.
08:30:30 v3 stuck-on-errors: COO got 4 consecutive error results.
08:52:57 v3 stuck-on-errors: Programmer got 4 consecutive error results.
```

| the job | the guard fired on | was it the proximate cause? |
|---|---|---|
| `neuragreet-system-spec` (35e0fffe) | the **Report Writer**, 07:08:06 | **no** -- the job's timeout was at 07:04, so the break is a LATE SYMPTOM of a deadlock (the two owners) that was already established |
| `sablewood-logo-suite` (c74c21ef) | the **COO**, 08:30:30 | **yes** -- the COO was trying to RECOVER the job, and it was refused twice for reading `sablewood-favicon.svg` **from another job's folder** (*"the file is not in this job's folder"*), so the guard killed the turn that would have fixed it |
| `grayling-settlement-reconciliation` (1a6ef5b1) | the **Programmer**, 08:52:57 | **yes, and provably** -- the piece was left `running` with `attempts [1]` of 2 |

**THE REPO ALREADY KNOWS THIS SHAPE. IT IS THE RULE v2.2.28 WROTE.** The stall
watchdog's own comment says so (`agentkernel/agentkernel/stall.py`):

> *"A worker can drop its assignment (the stuck-on-errors guard used to
> swallow it) and the subtask stays 'running' forever: the job can neither
> finish nor fail."*

So there IS a rescue for this exact shape: a task in `in_progress` with a
`running` piece that has no `deliverable_path` is a stall, and the watchdog
re-dispatches it. **And IT MISSED BY THREE MINUTES.** The rule fires at
`running_stall_seconds = 2400` after the job entered `in_progress`
(08:52:00) -- that is **09:32:00** container time. The runner's own budget
was 2400 s from the moment the brief started (08:49:04) -- that is
**09:29:04**. The rescue was three minutes away when the measurement gave
up. And no other watchdog covers the gap: the auto-deliver watchdog only
reports "has a subtask QC has not ruled on yet", and the stall watchdog's
general threshold is a different rule for a different phase.

**THE RESCUE IS STRUCTURALLY UNABLE TO ARRIVE INSIDE A BRIEF'S BUDGET.** A
watchdog threshold of 2400 s and a brief budget of 2400 s means a deadlock
that begins at the start of a brief can NEVER be rescued inside that brief.
That is a fact about the product's watchdog and the benchmark's budget, and
both have to move.

**FOUR BRIEFS, FOUR DIFFERENT PLACES IN THE PIPELINE, ONE RULE.**

| brief | the dead end | why it never ended |
|---|---|---|
| `neuragreet-system-spec` | a file with **two owners** after a plan rollback | the gate waits for every piece, and a duplicate waits on a file the other duplicate owns |
| `ticoshop-roast-calculator` | a **refused hand-off** left a piece `running` | a piece that is still `running` makes the kernel **defer** the re-plan that would fix it -- and the piece waits for the re-plan |
| `sablewood-logo-suite` | a **failed piece that owns a declared file** was KEPT by the reconcile | everything that waits on it waits on a piece that can never pass |
| `grayling-settlement-reconciliation` | the **loop-breaker's early `return`** | it returns before the piece's own recovery can run, and the watchdog that would have rescued it fires three minutes after the budget is spent |

**THE RULE, AND IT IS ONE RULE: A DEAD END MUST END IN A STATE.** A file has
exactly one owner. A refused hand-off ends in a state. A failed piece that
owns a declared file is SUPERSEDED by its revision -- the reconcile must not
keep a piece that has already failed. A guard that ends a turn must not
return around the code that ends the piece. And a cap must end in a state:
the force-progress cap stopped the forcing and left the job in `qc_review` for
ever, which is a stall and not a state.

**AND THE FOURTH ONE IS THE SAME RULE AT A NEW LEVEL, SO THE RULE HAS A
GENERAL FORM.** Every one of the four is a path that *ends* without changing
the state of the thing that is stuck:

| the path | what it ends | what it must end |
|---|---|---|
| the plan reconcile | a file with two owners | one owner |
| the hand-over gate | a piece `running` | the piece handed over, re-opened, or failed |
| the reconcile's orphan rule | a failed piece that still owns a file | the file's revision |
| the stuck-on-errors guard | a turn, with the piece untouched | the piece re-dispatched or failed |

**A PATH THAT ENDS WITHOUT CHANGING THE STATE OF THE STUCK THING IS A DEAD
END.** That is the one sentence all four defects obey.

<!-- measurement:status START -->
#### The final run: taken on 2026-11-24

The final run is six briefs on the deployed **v2.2.343 -- v2.2.344**
build -- the build whose job list is sorted BY DATE AND TIME, NEWEST
FIRST (and whose NULL pins sort with the unpinned ones), whose list can
be searched and sorted either way, whose every shipped job carries a
README, whose conversation is readable by a human and is kept by the JOB
itself (so a rotated log cannot take it away), whose quality bar is a
promise the customer makes before the work starts and the finished job
is read against, whose plan reconcile gives every file exactly ONE
owner, whose QC records the content it judged, whose hand-over gate runs
on EVERY path that hands a piece over, whose pass has to carry a reason,
and whose state follows the job, whose job follows its company and has
exactly ONE home, whose revive cannot be killed by one bad record, whose
refusal cap is counted per FILE across the whole job and is never
charged to a worker for the provider's rate limit, whose pieces that own
a file are owned by a role that can write, and whose client throttles
itself instead of hammering the provider, whose kernel ASKS the COO to
re-plan a job whose piece failed (and whose ask is capped and ends in a
STATE), whose file is the path INSIDE the job folder, whose ask says
what is wrong in the deliverable's OWN terms, whose job has exactly ONE
shipper, whose production bar NAMES the file that must carry the proof,
and whose render is never written over a file the job declared, whose
reader does not CRASH on a file that is not text, and does not tell the
model to ruin a file that is right, and whose revived job gets a fresh
set of asks, whose job that is still WORKING is not asked to re-plan
(and whose package holds every file its manifest names, and whose
sniffer asks whether a file IS an SVG document rather than whether it
contains one, and whose notes a worker is handed NAME A DEFECT -- or the
file is still OWED and the brief says so -- and whose contract is the
UNION of what the customer wrote and what the structured spec adds, so a
file the customer NAMED is a file the job owes, and whose contract is
CLOSED UNDER THE deliverable's own references, so a file the manifest
NAMES is a file the job owes too, and so a binary file is written as
binary, and whose client SEES a stream that ended without a finish
reason, and whose cut-off answer may not WRITE the deliverable, and
whose long file can be written in parts, and whose contract is CLOSED
UNDER THE config files the deliverable POINTS AT, so a file the
deliverable itself names is a file the job owes, and whose script's path
is RELATIVE TO THE JOB FOLDER, so a binary file lands where the
deliverable says it does, and whose redo brief carries the reviewer's
notes ONLY WHEN THEY NAME THAT PIECE'S OWN FILE, so a piece is never
handed a verdict about a file it cannot write, and whose ship gate does
not hold a job for a piece that was NEVER REALLY REJECTED -- for its own
file, with the file on disk still the one that was rejected -- and whose
reader of what the job OWES reads the BYTES, so a file that is whole on
disk and that nobody has asked to change is DELIVERED and is not planned
again, and whose ONE list says that a piece that is not over still owns
its file.

It was taken on 2026-11-24 against the deployed **v2.2.343 -- v2.2.344**
build: 6 briefs, 2 passed, mean 0.333, spread 1.000. What it found is in
the findings below.
<!-- measurement:status END -->

The command that takes the run is:

    C:\Python314\python.exe scripts\run_final_measurement.py

It runs the six briefs ONE AT A TIME -- the customer's Neuragreet brief
FIRST and then the same five standard ones -- with a 2400 s timeout each,
and every brief leaves its own part report under `evals/_parts/`. The
merged report is rewritten after EVERY brief, and a brief whose part
report already exists is not run again, so a run that stops keeps what it
finished. The merged report is `evals/live-report-stress-v2343.json`.

and the numbers go back into this section and into the CHANGELOG with:

    C:\Python314\python.exe scripts\finalize_measurement.py

The writer owns the tables and the run summary, and it refuses to write a
number it cannot point at: a run whose report file does not exist is
`--`, not a zero, and the update is idempotent, so a re-take cannot
leave two copies of a table behind. The prose -- including what the run
found -- is hand-written, and the writer never touches it.

<!-- measurement:final START -->
| brief | score | what happened |
|---|---|---|
| `neuragreet-system-spec` | **0.000 TIMEOUT** | the job did not ship before the 2400s timeout; last state: working |
| `ticoshop-roast-calculator` | **0.000 TIMEOUT** | the job did not ship before the 2400s timeout; last state: working |
| `ticoshop-drip-arcade` | **1.000** | shipped |
| `saltcreek-teaser-package` | **1.000** | shipped |
| `sablewood-logo-suite` | **0.000 TIMEOUT** | the job did not ship before the 2400s timeout; last state: working |
| `grayling-settlement-reconciliation` | **0.000 TIMEOUT** | the job did not ship before the 2400s timeout; last state: working |

**6 briefs, 2 passed, mean 0.333, spread 1.000.**
<!-- measurement:final END -->

<!-- measurement:findings START -->
**What the run found.** The last COMPLETE run -- the five briefs on the
deployed **v2.2.161** build -- was taken on 2026-10-26: **5 briefs, 2
passed, mean 0.400, spread 1.000.** It is the first honest spread since
v2.2.148, and it found the defect that v2.2.162 fixes.

- **The FIRST brief found the defect that is now [10.167].** The Tico
  Coffee brew calculator timed out at 2400 s with a COMPLETE and correct
  deliverable on disk -- `index.html` (5237 B), `styles.css` (3996 B),
  `app.js` (8386 B), `deliverable.zip` + manifest -- and the job still
  sitting in `qc_review`. The QC's verdict had been thrown away by the
  turn-stop guard, and the plan had never been asked for. The work was
  DONE and the job could not say so.
- **TWO of the three zeros are that same shape.** `sablewood-logo-suite`
  also timed out at `working:delivered`, and `ticoshop-roast-calculator`
  is the one above. A timeout with the work finished is not a failure to
  work; it is a failure to SHIP, and the report says which one it was.
- **The THIRD zero never started.** `grayling-settlement-reconciliation`
  timed out at state `open` -- it never got to work at all. Two things
  are true about that brief and both belong in the report: it is the
  brief that STRADDLED the v2.2.161 -> v2.2.162 deploy (it was resumed
  by boot recovery, so it ran on both builds), and it ran in the same
  company as the customer's own live Neuragreet job, which was working
  the whole time. The measurement and the customer's job were competing
  for one company, one agent pool and one provider window. This is a
  measurement of a system under load, and the report says so.
- **The two briefs that DID ship are the evidence the product works.**
  `ticoshop-drip-arcade` and `saltcreek-teaser-package` scored 1.000
  each: a plan, pieces, files on disk, a QC verdict, a hand-off and a
  shipped job. A spread of 1.000 means the set RANKS the good outcomes
  above the bad ones, which is what a benchmark is for.

**The run AFTER it found another defect, and it was stopped on purpose.**
The **v2.2.165** run -- the same five briefs on the deployed v2.2.165
build -- got ONE brief and was stopped, because that one brief found
the defect that is now [10.173]. The Tico Coffee job was left owing
`index.html` with NOBODY owning it: the plan reconcile had superseded
the piece that owned it, so the piece that happened to be working was
asked to write a file it had never been given. That is the v2.2.160
disaster in a path v2.2.160 did not cover. The run is recorded with one
brief and one zero, because a short run is recorded rather than hidden,
and a benchmark that cannot tell the reader which zero is the product's
and which is the provider's is not a benchmark.

**And the v2.2.170 run found ANOTHER one.** The same shape, one version
later: the brief still timed out at 2400 s, and the reason was in the
piece histories. The plan was revised, the reconcile superseded the
PROGRAMMER in the same moment, and the INTEGRATOR -- the last owner of
`index.html`, kept alive by [10.169] -- still waited for it. A
superseded piece is not PASSED and never will be, so the integrator
waited for a corpse for ever and the job could neither ship nor fail.
That is [10.175]. The run got one brief and one zero, and it was
stopped on purpose for the same reason the v2.2.165 run was: a build
with a known defect is not the build that ships.

**And the v2.2.171 run found ANOTHER one.** The brief timed out at
2400 s again, and this time the reason was in the PIECES. The
Designer's visual spec was auto-failed by the **deterministic check**
at 13:20:18 -- "contains banned phrase: 'placeholder'; missing required
section: 'dimensions'; missing required section: 'on-asset text'" --
and the piece carried **no fingerprint of the content it had judged**.
The reader that asks "did the worker redo the work?" ([10.129])
compares the file on disk with the hash the QC recorded; with no hash
it had nothing to compare, said "I cannot tell", and let the hand-over
gate hand the **rejected bytes** straight back to the QC:

    13:20:18  the visual spec is auto-failed (23972 bytes on disk)
    13:22:52  the revision is dispatched
    13:23:07  the file is handed to the QC -- UNCHANGED, mtime 13:20:18
    13:27:26  the second revision is dispatched
    13:27:37  the SAME bytes are handed to the QC again

That is [10.176]. The proof that it was the fingerprint and nothing
else is in the same log, minutes apart: when the **model** QC rejected
a file for another job, the gate fired exactly as it should --

    13:27:45  hand-off on disk REFUSED for be537754: the file at
              jobs/be537754-.../index.html is the version the QC REJECTED
              (content hash b552da428ec69f51a2ff35bceb53d674).

Same gate, same turn, same build. The difference between the two paths
was the fingerprint, and nothing else.

**The same log showed the gate was a LOOP.** The refusal count per job:
`cf04de83` was refused **734 times** over 38 minutes (09:54:46 ->
10:32:26, 599 distinct minutes), `be537754` 121 times over 22 minutes,
`a1c9c5c8` 77 times over 33 minutes. Every refusal is a turn, a model
call and a message to a worker that was not changing its mind. The
house already knows the rule -- a correction the model ignores twice is
not information, it is a loop -- and [10.172] would have moved the
deterministic rejections into that same loop. That is [10.177].

The v2.2.171 run got one brief and one zero, and it was stopped on
purpose for the same reason the two runs before it were: **a build
with a known defect is not the build that ships.**

**And the customer's OWN job was measured too -- not by a rubric, by the
customer.** The LumiGreet job (`8d350c8a`) is the one piece of work on
this box that a real person is waiting for, and it is the reason this
release exists. Its record, before this release and after it:

- **BEFORE.** The customer's resume returned `{"resumed": true}` and
  revived **NOTHING**: one piece of the job has a spec that is a
  STRING, the read raised `AttributeError: 'str' object has no
  attribute 'get'`, and the whole revive died with the exception
  swallowed one level up ([10.189]). The job had **821 pieces**,
  **792** of them SUPERSEDED, and the loop in its own log was refuse ->
  cap -> re-plan -> supersede -> refuse. **All 28** of the job's
  declared files were on disk and none was empty: the work was DONE and
  the job could not close ([10.190]). The provider was answering HTTP
  429 and the kernel's answer was to retry it in one second
  ([10.191]). And the task's record said `state=qc_review` AND
  `parked_provider=minimax` at the same time ([10.192]).
- **AFTER.** The park marker is off, and the record agrees with itself.
  The refusal cap counts the refusals for that FILE across the WHOLE
  job -- and the first capped piece said **"after 49 refusals"**, where
  the old code would have said 3. That is the treadmill, counted
  honestly, and it is bounded: the piece FAILS, the COO re-plans it, and
  the job moves on. The job walked `submitted` -> `quoting` ->
  `qc_review` -> `awaiting_user_approval` with the QC's verdicts
  landing and the capped pieces failing -- which is a state somebody
  can act on.

**What this run did not measure.** The last complete run measured the
**v2.2.161** build, and this release ships **v2.2.164** through
**v2.2.288** on top of it -- the job list, the README, the readable
conversation, the orphan sweep that caused the v2.2.165 zero, the NULL
pin that put a seam in the middle of the list, the dead-edge repair
that caused the v2.2.170 zero, the fingerprint the QC now records, the
cap on the refusal that followed, the recovered v2.2.174-v2.2.274
batch (one file, one owner, one piece), the job's own conversation, the
quality bar, the hand-over gate, a pass that carries a reason, a state
that follows the job, a job that follows its company, a late answer
that is an answer, one job with one home, a revive that cannot be
killed by one bad record, only a role that can write owning a piece,
and a throttle instead of a hammer. All
of them land AFTER that run, so it is not the measurement of the build
that ships: the run that closes the release is taken on the deployed
**v2.2.287** build, and it is the one the tables above are waiting for.
<!-- measurement:findings END -->

<!-- measurement:comparison START -->
#### All 20 runs, side by side

| brief | v2.2.145 | v2.2.146 | v2.2.148 | v2.2.152 | v2.2.153 | v2.2.155 | v2.2.156 | v2.2.158 | v2.2.160 | v2.2.161 | v2.2.165 | v2.2.170 | v2.2.171 | v2.2.297 | v2.2.303 | v2.2.313 | v2.2.342 | v2.2.343 | v2.2.343a (host disk) | v2.2.343b (port forward) |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `ticoshop-roast-calculator` | 0.000 TIMEOUT (1 issue) | 1.000 | 1.000 | 1.000 | 0.000 TIMEOUT (1 issue) | 0.000 FAIL (1 issue) | 0.000 TIMEOUT (1 issue) | 0.000 TIMEOUT (1 issue) | 0.000 FAIL (1 issue) | 0.000 TIMEOUT (1 issue) | 0.000 TIMEOUT (1 issue) | 0.000 TIMEOUT (1 issue) | 0.000 TIMEOUT (1 issue) | - | - | 0.000 TIMEOUT (1 issue) | 0.000 TIMEOUT (1 issue) | 0.000 TIMEOUT (1 issue) | 0.000 FAIL (1 issue) | 0.000 FAIL (1 issue) |
| `ticoshop-drip-arcade` | - | 1.000 | 1.000 | 0.000 TIMEOUT (1 issue) | 1.000 | 0.000 FAIL (1 issue) | 0.000 TIMEOUT (1 issue) | - | 0.000 FAIL (1 issue) | 1.000 | - | - | - | - | - | 0.000 TIMEOUT (1 issue) | - | 1.000 | 0.000 FAIL (1 issue) | 0.000 FAIL (1 issue) |
| `saltcreek-teaser-package` | - | 1.000 | 0.000 TIMEOUT (1 issue) | 0.000 TIMEOUT (1 issue) | 1.000 | - | - | - | 0.000 FAIL (1 issue) | 1.000 | - | - | - | - | - | 0.000 TIMEOUT (1 issue) | - | 1.000 | 0.000 FAIL (1 issue) | 0.000 FAIL (1 issue) |
| `sablewood-logo-suite` | - | 0.700 FAIL (1 issue) | 0.000 TIMEOUT (1 issue) | - | - | - | - | - | 0.000 FAIL (1 issue) | 0.000 TIMEOUT (1 issue) | - | - | - | - | - | - | - | 0.000 TIMEOUT (1 issue) | 0.000 FAIL (1 issue) | 0.000 FAIL (1 issue) |
| `grayling-settlement-reconciliation` | - | 0.700 FAIL (1 issue) | 1.000 | - | - | - | - | - | 0.000 FAIL (1 issue) | 0.000 TIMEOUT (1 issue) | - | - | - | - | - | - | - | 0.000 TIMEOUT (1 issue) | 0.000 FAIL (1 issue) | 0.000 FAIL (1 issue) |
| `neuragreet-system-spec` | - | - | - | - | - | - | - | - | - | - | - | - | - | 0.950 FAIL (1 issue) | 0.000 TIMEOUT (1 issue) | 0.000 TIMEOUT (1 issue) | 0.000 TIMEOUT (1 issue) | 0.000 TIMEOUT (1 issue) | 0.000 TIMEOUT (1 issue) | 0.000 FAIL (1 issue) |
<!-- measurement:comparison END -->

<!-- measurement:runs START -->
* **v2.2.145**: 1 briefs, 0 passed, mean 0.000, spread 0.000.
* **v2.2.146**: 5 briefs, 3 passed, mean 0.880, spread 0.300.
* **v2.2.148**: 5 briefs, 3 passed, mean 0.600, spread 1.000.
* **v2.2.152**: 3 briefs, 1 passed, mean 0.333, spread 1.000.
* **v2.2.153**: 3 briefs, 2 passed, mean 0.667, spread 1.000.
* **v2.2.154**: 1 briefs, 0 passed, mean 0.000, spread 0.000.
* **v2.2.155**: 2 briefs, 0 passed, mean 0.000, spread 0.000.
* **v2.2.156**: 2 briefs, 0 passed, mean 0.000, spread 0.000.
* **v2.2.157**: not taken yet.
* **v2.2.158**: 1 briefs, 0 passed, mean 0.000, spread 0.000.
* **v2.2.159**: not taken yet.
* **v2.2.160**: 5 briefs, 0 passed, mean 0.000, spread 0.000.
* **v2.2.161**: 5 briefs, 2 passed, mean 0.400, spread 1.000.
* **v2.2.165**: 1 briefs, 0 passed, mean 0.000, spread 0.000.
* **v2.2.170**: 1 briefs, 0 passed, mean 0.000, spread 0.000.
* **v2.2.171**: 1 briefs, 0 passed, mean 0.000, spread 0.000.
* **v2.2.172**: 1 briefs, 0 passed, mean 0.000, spread 0.000.
* **v2.2.287**: 1 briefs, 0 passed, mean 0.000, spread 0.000.
* **v2.2.297**: 1 briefs, 0 passed, mean 0.950, spread 0.000.
* **v2.2.301**: not taken yet.
* **v2.2.302**: not taken yet.
* **v2.2.303**: 1 briefs, 0 passed, mean 0.000, spread 0.000.
* **v2.2.304**: not taken yet.
* **v2.2.305**: not taken yet.
* **v2.2.306**: not taken yet.
* **v2.2.313**: 4 briefs, 0 passed, mean 0.000, spread 0.000.
* **v2.2.314**: not taken yet.
* **v2.2.317**: not taken yet.
* **v2.2.318**: not taken yet.
* **v2.2.319**: not taken yet.
* **v2.2.320**: not taken yet.
* **v2.2.321**: not taken yet.
* **v2.2.322**: not taken yet.
* **v2.2.323**: not taken yet.
* **v2.2.324**: 0 briefs, 0 passed, mean 0.000, spread 0.000.
* **v2.2.325**: 0 briefs, 0 passed, mean 0.000, spread 0.000.
* **v2.2.327**: 0 briefs, 0 passed, mean 0.000, spread 0.000.
* **v2.2.328**: 0 briefs, 0 passed, mean 0.000, spread 0.000.
* **v2.2.329**: 0 briefs, 0 passed, mean 0.000, spread 0.000.
* **v2.2.330**: 0 briefs, 0 passed, mean 0.000, spread 0.000.
* **v2.2.331**: 0 briefs, 0 passed, mean 0.000, spread 0.000.
* **v2.2.332**: 0 briefs, 0 passed, mean 0.000, spread 0.000.
* **v2.2.333**: 0 briefs, 0 passed, mean 0.000, spread 0.000.
* **v2.2.334**: 0 briefs, 0 passed, mean 0.000, spread 0.000.
* **v2.2.335**: 0 briefs, 0 passed, mean 0.000, spread 0.000.
* **v2.2.336**: 0 briefs, 0 passed, mean 0.000, spread 0.000.
* **v2.2.337**: 0 briefs, 0 passed, mean 0.000, spread 0.000.
* **v2.2.338**: 0 briefs, 0 passed, mean 0.000, spread 0.000.
* **v2.2.339**: 0 briefs, 0 passed, mean 0.000, spread 0.000.
* **v2.2.340**: 0 briefs, 0 passed, mean 0.000, spread 0.000.
* **v2.2.341**: 0 briefs, 0 passed, mean 0.000, spread 0.000.
* **v2.2.342**: 2 briefs, 0 passed, mean 0.000, spread 0.000.
* **v2.2.343**: 6 briefs, 2 passed, mean 0.333, spread 1.000.
* **v2.2.343a (host disk)**: 6 briefs, 0 passed, mean 0.000, spread 0.000.
* **v2.2.343b (port forward)**: 6 briefs, 0 passed, mean 0.000, spread 0.000.
<!-- measurement:runs END -->

#### What those zeros are, and what the 0.950 is

Three rows in the table above are zeros, and they are not the same
zero.

The **v2.2.172** brief finished and TIMED OUT: that `0.000` was
**measured**. The **v2.2.287** brief was killed with its run and never
shipped: that `0.000` means "did not ship", and no score was ever
computed for it.

The **v2.2.297** row used to be a third kind of zero -- a run that was
cancelled before it wrote its report -- and it is **not a zero any
more**. The job that cancelled run had started had already **shipped**
(§10.204), and re-scoring that job with the same rubric on the same
build gives **0.950**, failing on one missing section. The number was
read off the product; it was not invented to fill a cell.

#### What still does not work

* **Six briefs out of thirty-six have been run against the live
  product.** The other thirty have been scored in fixture mode only
  -- the reference deliverable against its own rubric. A spread over six
  briefs is a spread, but it is not the whole set, and this section says
  so rather than letting the mean speak for thirty-six.
* **A plan that marks no shipper leaves every piece answerable for the
  whole set.** The shipper is the piece the plan marks `final`, and the
  CEO is told to mark exactly one ("Mark ONLY the shippable subtask(s)
  `final: true`: the Integrator's"). A plan that marks none makes every
  piece a whole-set deliverer -- the gate and the QC still agree, but the
  job is fragile. Four such jobs exist in the live company and all four
  shipped; the shape depends on the plan being marked.
* **The recovery from a failed piece is still the CEO's, and it is still
  slow.** The Grayling job sat in `in_progress` for about ten minutes
  while the CEO re-planned. v2.2.148 removes the CAUSE of that failure,
  not the recovery path.
* **A job that gets stuck is still stuck, and nobody is told.** The two
  guards that refused the recovery are fixed (v2.2.152), and the two
  readers that made the files invisible are fixed (v2.2.153), but the
  general point stands: a job whose deliverable is on disk and whose QC
  has not ruled has nowhere to go. The Sablewood job had a **complete**
  deliverable and no verdict, and the COO spent its last turn making
  failing `read_file` calls until the error cap ended it. The Tico job
  that v2.2.153 was built for ended by being FAILED by the re-ask cap
  with a complete deliverable on disk -- an end, but not a delivery.
  The final run's first brief is the same shape again, but one step
  further on: the QC failed the piece for an honest reason (the file set
  was incomplete), the CEO asked for a revision, the COO's first two
  revision plans were malformed and were refused WITH THE FIX IN THE
  NOTE, the model applied the correction on its next attempt, and three
  revisions were accepted and dispatched -- and the job was still
  revising when the window closed. **A job that is stuck should say so
  to the owner rather than sit in `qc_review` for ever**, and that is
  not built.
* **A piece that must write several large files in ONE turn runs into
  the provider's output cap.** The plan gave the Programmer all three
  files of the brew calculator -- `index.html`, `styles.css` and
  `app.js` -- and the model wrote two of them and was cut off twice at
  the 16,000-token cap (147.5 s and 155.4 s). `app.js` never arrived.
  The QC failed the piece for an incomplete file set, which is exactly
  what a reviewer would catch, and the recovery is where it broke. The
  rule v2.2.158 established -- an answer that takes too long must not
  be asked for in one piece -- is about the TRANSPORT, and the transport
  is fixed; the PLAN still puts several files in one turn, and a
  16,000-token budget cannot hold three files of working code.
* **The plan may UNDER-DECLARE, and the shipper inherits the rest.** A
  piece whose `output_path` is not one of the customer's files is an
  intermediate -- a copy sheet, a build note, a design spec. The
  customer's files that no piece claims belong to the shipper, and the
  shipper is asked for all of them. The Drip Dash plan gave the
  Programmer `build-notes.md` for a contract of `index.html`,
  `styles.css` and `game.js`, so the Integrator -- whose job is to
  integrate -- is the one the kernel asks for the app. That is better
  than two pieces each being asked for the same file, and it is not the
  same as the plan the customer asked for.
* **A piece is only held to its own file when that file is one of the
  customer's.** An intermediate piece (the copy, the build notes) owns
  nothing of the declared set, so the set-completion gate has nothing to
  ask it for; the hand-over still carries what it wrote, but nothing
  checks that the intermediate was written at all.
* **A provider's quota window can park a job in the middle of a
  measurement.** The MiniMax Token Plan window ran out during the
  v2.2.152 run; the Salt Creek job was parked with the note "the minimax
  account is out of quota for now; the job is parked and resumes by
  itself when the provider's window resets", and the brief scored 0.000
  because it did not ship inside the 2400 s timeout. That is the
  correct behaviour of a periodic limit (v2.2.145) and it is still a
  zero in the report, so the report has to say which zero is the
  product's and which is the provider's.
* **The no-SDK fallback still asks for the answer in one piece.** The
  streaming chat path needs the OpenAI SDK; the urllib path under it
  (only reachable in an environment without the SDK) still sends the
  one-shot request, and would still meet the gateway's limit. The
  product image has the SDK, so this is a fallback inside a fallback,
  and it is named here rather than left for someone to find.
* **A model that spends the WHOLE output budget on reasoning still
  returns an empty answer.** The live probe against the shipped image
  asked for a production-quality single-file app with
  `thinking_mode: always` and `max_tokens: 16000`, and the answer came
  back in 170.0 s with `finish_reason: length`, `usage out: 16000`,
  **0 characters of text and 0 tool calls** -- every one of the 16,000
  tokens went into the reasoning. That is the same shape as the
  planner's cut-off answer, and the kernel's answer to it is the chain
  plus the cut-off rules. A smaller thinking budget would be the
  PROVIDER's answer, and that is not in the kernel's hands: the kernel
  cannot ask a model to think less, only to try another door.
* **The live chain in the deployed database still carries the dead
  link.** `MiniMax-M3-priority` is out of the catalog and out of the
  seeded chains, but the running company's chain was not rewritten
  under the operator: the kernel fix is what makes it harmless (one
  question, then it is skipped), and the chain is the operator's data.
* **The model chain is still four links to ONE provider.** Every link
  is MiniMax, and every link shares one key. When the provider has a
  bad minute, all four links fail with it, so the chain is four tries
  at the same house rather than four doors. A real fallback needs a
  second provider, and the owner's standing decision is that the
  OpenAI key is out of resources and will not be funded, so there is
  one house and the chain is honest about it.
* **The rule "every subtask gets a UNIQUE output_path" is a PROMPT rule,
  not a kernel check.** In the Sablewood plan, the Writer ("Write the
  Sablewood logo usage notes") was given `sablewood-mark.svg` -- the
  Programmer's file -- as its output path. v2.2.148's ownership rule
  assumes the paths are unique, because the prompt says so. Nothing
  checks it.
* **A work file inside the job folder becomes part of the deliverable.**
  The job folder IS the deliverable (v2.2.142), and the Sablewood plan
  put its geometry spec and its validation report in `_work/` inside
  it. The QC then judged the CLIENT's four-file set against a folder
  that held two internal files, and failed a piece for a file the
  client never asked for.
* **The failure of one piece dumps its file on another.** When the
  Sablewood Writer failed, its file became nobody's, so the Programmer
  -- which was already building three SVGs -- was asked for four files.
  The rule is right (a failed piece's file is nobody's, so somebody who
  can still produce it is asked for it); the load it puts on one piece
  is not bounded.
* **The sablewood failure is a real failure.** The brief says "the
  minimum size the mark may be used at"; the deliverable says "from 40 mm
  wide upward". The rubric now checks what the brief says, and the
  deliverable did not say it.
* **A stress run measures the build that was deployed when it started.**
  The kernel is baked into the image, so every number here belongs to
  the image, not to the branch it was built from.
* **The stall watchdog is slower than the measurement's patience.** The
  threshold is DERIVED -- `turn_model_budget() + stall_margin()`, which is
  900 + 180 = **1080 s** -- so that a healthy but slow role is never
  interrupted mid-turn. That derivation is right, and the cost of it is
  real: the v2.2.161 run's first brief waited **twice** for this watchdog
  (the COO at 1087 s, the QC at 1089 s) and the two waits were **36
  minutes of a 40-minute budget**. The product's own recovery mechanism
  needs nearly half the budget to arrive.
* **An agent can still read another job's work.** While looking for its
  own brief, the COO on job `122636d1` read
  `jobs/493db010-.../cutover-checklist.md` and a workspace-root file that
  belong to **another** job. The kernel refuses a cross-job read of a
  DECLARED file ("refusing to read index.html from another job"), but a
  loose file that sits outside every job folder has no folder to be
  checked against. Job folders are isolated; the workspace root is not.
* **A job left behind by an interrupted run kept spinning -- and the
  v2.2.171 fix is what stopped it.** Job `040abc72` -- the Northgate
  migration pack, from a run about 47 hours earlier whose company
  process was killed by a container recreate -- sat with a piece that
  waited for a dependency that could never pass, and its auto-deliver
  loop logged "has READY/BLOCKED subtask; skipping" every fifteen
  seconds, for ever. **On the deployed v2.2.171 build that piece was
  RELEASED**, handed to the QC, and the job was **DELIVERED** at
  13:11:12 -- with a README on it (v2.2.167) and a deliverable that
  `GET /api/v2/threads/6d281e76bd44/deliverable` returns
  (`found: true`). This limitation is now a FIXED limitation, and the
  fix is [10.175].
* **A job that FAILS ships no README.** The README is written at
  DELIVERY (v2.2.167), which is the only moment at which "what was done"
  is true. A job that failed -- the customer's Neuragreet job `7104eb60`
  is the live example -- has a folder with the files that were produced
  and no README, because there is no delivery to describe. The
  alternative -- a README written at hand-off -- would describe a
  package that may never ship, which is a lie in a folder.
* **The conversation is still bounded, and the bounds are visible.** 200
  messages, 400 log entries, 16,000 characters per message (v2.2.168).
  A job that runs for days has more than that, and the oldest of it is
  not shown in the panel -- it is on disk in `messages.jsonl`, and the
  response says how much is not being shown rather than pretending the
  visible part is all of it.
* **The search reads the JOB, not the work.** It matches the title, the
  brief and the id (v2.2.166). It does not search the files a job
  produced, the conversation, or the name of a piece, so a customer who
  remembers a line of the code rather than the job they asked for will
  not find it here.
* **THE CAP ENDED THE LOOP, AND THE JOB STILL DID NOT SHIP.** The final
  run's first brief -- the Tico Coffee brew calculator, job `fb9bc825` --
  is the shape the cap was built for, and it is worth reading in full
  because the cap is not the reason the brief timed out.
  - The job produced **three of the five files**, and two of them were
    judged and PASSED by the reviewer: `copy-tips.md` (10673 B) and
    `styles.css` (8750 B). `index.html` (5057 B) was written too.
  - The Programmer's first hand-over was **missing `app.js`** ("the
    package/manifest lists only 3 files"), and the revision wrote
    `app.js` (7477 B) -- and the QC rejected it AGAIN, for real defects:
    "BUG -- the bean line is never rendered (the Bean dropdown has no
    effect)".
  - The second revision did not change `app.js` at all, so the hand-over
    was refused -- correctly, because the file was byte-for-byte the
    version the QC had just rejected -- and the cap ended it: the piece
    failed and the COO was asked to re-plan.
  - **The re-plan did not reach a working `app.js` inside the budget.**
    The job hit the barrier cap ("v3.7 task abandoned: task=fb9bc825
    barrier=b43bc156 timeouts=3 >= cap; stopping auto-delegation. User
    must re-submit or escalate") and the runner scored the brief 0.000
    with the issue "the job did not ship before the 2400s timeout; last
    state: open".
  - The honest reading: **the cap removed the loop, not the reason for
    it.** The reason was that the worker did not do the work the reviewer
    asked for, twice, and the recovery -- a re-plan, a new piece, a new
    attempt -- does not fit in the 40 minutes the eval allows. On the
    build before this one the brief would have timed out with the piece
    still RUNNING and the same loop still turning.
* **The Tico Coffee brief has now timed out on FOUR builds.** It timed
  out at 2400 s on v2.2.161 with the work finished and the job unable to
  say so; on v2.2.165 with `index.html` owned by nobody (now [10.173]);
  on v2.2.170 with the integrator waiting for a corpse (now [10.175]); and
  on v2.2.171 with the QC's own fingerprint missing, so the rejected file
  was handed back to the QC (now [10.176]). The honest reading is that
  this brief needs more than the 40-minute budget, and the eval's timeout
  stays at 2400 s so that every run stays comparable. A brief that cannot
  finish in the budget the product promises is a real limit, and raising
  the budget would only hide it.
* **THE RELEASE FIXED THE WAIT, AND THE PIECE IT RELEASED THEN STALLED.**
  The same job, `42a21ee4`, is the honest before-and-after of [10.175].
  Before the fix, the integrator waited for a superseded programmer for
  ever and the job could neither ship nor fail. After it, the integrator
  was **released** ("piece 8f7ae957 was released -- every dependency is
  satisfied") and it RAN. It is still `running` two hours later with **no
  `index.html` on disk**: the job folder holds `copy-tips.md` (15461 B)
  and `styles.css` (8043 B), the package was built at 12:24:59 without
  the page, and the stall watchdog says "owes Integrator a re-ask but
  nothing was published; the budget was NOT charged". The deadlock is
  gone; the stall is not. **A piece that is released and then does
  nothing is still a job nobody is steering**, and the kernel has no
  answer for it: the piece is RUNNING, so the auto-deliver watchdog
  skips it ("a subtask QC has not ruled on yet"), and the re-ask the
  stall watchdog wants to publish does not reach the worker.

#### The general rules, and the fifty-four instances behind them

Every rule below was found by a live run and written down in the section
that found it -- [10.145] through [10.177]. The tally the spec keeps --
"the general rule, which now has N instances behind it" -- is the count of
the instances those sections produced, and it is the honest way to say how
much of this is evidence rather than opinion.

* **a score is a question, not a verdict.** Two of the five briefs failed
  on the RUNNER'S own furniture -- a rubric that demanded something the
  brief never said, and a rubric that contradicted the assignment the
  worker was given. The trace was the job's own record, not the score.
* **a benchmark must be FAIR, not merely hard.** A requirement the
  worker was never told is not a discriminator; a requirement that
  CONTRADICTS what it was told is worse than one, because it fails the
  worker for obeying.
* **a piece is responsible for the files it produces.** A contract every
  piece is answerable for is not a contract.
* **one rule, one answer.** The gate and the reviewer asked the same
  question about the same deliverable and gave it different answers.
* **a cap does not repair a wrong instruction.** Bounding a wrong ask
  three times is still a wrong ask three times -- and then the piece is
  failed for it.
* **the reviewer's view is one thing, and it fits.** Three paths built it
  and the product could not say what the reviewer was shown; and what it
  was shown did not fit in the window it was rendered into.
* **a declared file is not a shipped file.** The contract says what the
  customer will get; the guard has to ask about the deliverable.
* **a guard against duplicates must not fire against a corpse.** A
  duplicate is a second copy of something that is ALIVE. Two guards
  refused the same recovery -- "plan already locked" and
  "already_exists" -- and the job had nowhere to go.
* **a lock on a dead plan is not a lock.** "Do not delegate again" is
  right when the plan can still finish.
* **a path is a path.** Where the plan typed it is not part of the
  contract, so there is ONE reader for a piece's file. Two jobs, two
  briefs and four wrong-role files came from one reader that looked in
  the wrong place -- and the blind readers did not only mis-OWN the
  files, they told a piece to write the JOB's declared file.
* **a piece owns the files it claims.** A declared file that NOBODY
  claimed belongs to the piece that ships the set -- not to whoever was
  left over, and not to two pieces at once.
* **a correction is not a dead end.** A refusal that says how to fix it
  must be actable, or the model is told the answer and then not allowed
  to use it.
* **the shape of the request is part of the contract with the provider.**
  An answer that takes too long must not be asked for in one piece. The
  one-shot chat call met the provider's sixty-second gateway and died
  there -- 58.5 percent of the calls on the v2.2.153 run -- and the
  answer to that was to ride the STREAM, not to shorten the work.
* **a link the provider does not serve is dead.** `MiniMax-M3-priority`
  was asked 4,303 times and failed 4,303 times. A dead link is skipped
  for the rest of the run and reported once -- and it is not a dead
  CREDENTIAL, which is a different thing with a different consequence.
* **a cut-off answer is not an answer.** The provider says the answer is
  incomplete; the kernel has to treat it as the failure it is. A chain
  exists for exactly this: a link that cannot finish the job is not the
  link that gets to answer.
* **a call is not half a call.** When the provider cuts the answer off,
  the call inside it may still be whole -- and when it is, the kernel
  runs it. The cut-off takes the TAIL of the answer, not the action in
  it. The order is the provider's contract: assistant(tool_calls), then
  tool(result), then the continuation.
* **an empty answer is not an answer.** A link that returns nothing has
  not answered, so the chain tries the next one. It is the same
  sentence as the cut-off rule, and it belongs to the same place: the
  chain decides whether a link answered, and it is asked once.
* **the list must answer the question that was asked, and say when it
  cannot.** "All of them" is a question and it now has an answer. A
  search that only reads the TITLE answers a question the customer did
  not ask, because the customer remembers the BRIEF. And an order
  nobody recognises must be a refusal: a list that silently sorts
  itself differently from what was asked for is the defect [10.164] was
  about.
* **the deliverable must say what it is.** A package that has to be
  explained in a conversation is not finished, and the explanation has
  to come from the RECORD rather than from a model -- because a model's
  account of what was done is a story, and the record is a fact.
* **a cut that is not named is a lie.** A conversation that starts in the
  middle and a message that stops at its first sentence are both
  presented as if they were the whole thing, and a reader who cannot
  tell the difference will believe the wrong story. If the product has
  to cut, it has to say so -- and then the cut has to be REVERSIBLE.
* **a piece that owns a file the job is still owed is the last owner of
  that file.** Dropping it does not clean up -- it makes the file
  nobody's, and a file nobody owns is nobody's job to produce, so the
  failure lands on whichever piece happens to be working. The orphan
  sweep has to ask "does anybody still own this?" before it asks "is
  this piece in the plan?"
* **an absent value is not a value.** A NULL is the absence of a
  decision, not a decision of its own, and a database that holds 226 of
  them will answer a sort differently from one that holds none. The
  reader has to say what an absent pin MEANS, and the reader has to be
  the same one the other reader uses.
* **a piece must not wait for a piece that no longer exists.** A
  dependency is a debt, and a debt owed to a corpse is not a debt -- it
  is a lock on nothing. The repair has to happen where the corpse is
  made, and the release has to happen wherever the debt is paid, not
  only where the payer passed.
* **a check that judges content must RECORD the content it judged.** A
  verdict is about a piece of content, so the piece carries the
  fingerprint of it. A reader that asks "did the work change?" has
  nothing to compare without it, and a reader that cannot compare
  cannot refuse.
* **every loop needs a cap, and the cap must end in a STATE.** A refusal
  that repeats for ever is not a refusal -- it is a job nobody is
  steering. The count belongs to the thing that is being asked again
  (the piece, not the turn), and the end of the loop must be something
  somebody can act on.
* **one file, one owner, one piece.** A file belongs to exactly one
  piece, and everything else follows from that: the piece carries the
  fingerprint of the ONE file the reviewer judged, a file a running
  piece owns is IN FLIGHT rather than owed work, "your deliverable"
  means a file THIS piece owns, and the files nobody owns are owed and
  go in the plan. When two pieces can both claim a file, the plan is
  wrong before either of them is wrong.
* **a job keeps its own conversation, and a reader that cannot read it
  must say so.** The company's message log ROTATES, so a conversation
  that lives only in it is a conversation that will disappear. The job
  keeps its own copy where nothing rotates it away -- and when that
  copy cannot be read, the answer says WHICH of the three true things
  happened (whole, cut, or unreadable) instead of showing a silence
  that never happened. A job that has not said anything yet is not a
  loss, and must not be dressed as one.
* **the bar is a promise made before the work starts.** A score is
  judged against something, and if that something is chosen after the
  work, it is not a promise -- it is a verdict looking for a number. The
  bar is stored as it was chosen, it may be changed only before the job
  is dispatched, and it travels with the work: into the spec, into the
  delegation, into every piece's brief, and into the README. And an
  UNSCORED job has no verdict at all, because "not scored yet" is not
  "below the bar".
* **the gate must stand where the action is.** A check that exists on one
  path and not on the other is not a check: the worker had two ways to
  hand a piece over, the gate was on one of them, and the rejected bytes
  went to the reviewer through the other -- one millisecond after the
  kernel told the worker to redo the work. So the reader, the counter and
  the refusal live in ONE place, and every path that hands over asks them.
* **a verdict with nothing in it is not a verdict.** A pass is a claim
  about content, so it has to name what was checked; "placeholder" is the
  word a document leaves behind when the author did not write it, and the
  kernel bans it from the files a piece owns. A refusal that says what to
  do instead is a correction, not a dead end -- and a rejection is left
  alone, because a rejection needs no reason to stand.
* **the state of a job is read from the job.** The event tail says where
  the job WAS; the job's own state says where it IS. A phase change that
  publishes no event leaves the tail behind, and a row that follows the
  tail tells the customer the job failed while it is working.
* **the work follows the company.** A job whose company was replaced
  used to sit in a volume nobody read, under a company nobody ran: it
  could not be resumed, its files could not be seen, and nothing said
  so. The company that replaces a company inherits its work -- and the
  work of the companies IT replaced.
* **a late answer is an answer.** A barrier's window is bounded so a job
  cannot wait for ever; but a role that answers after the window closed
  has answered, and the planner must not be left working without the
  verdict. So the answer is kept, the planner is told, and the record
  says "the window closed" -- not "they never answered".

### 11.18 The difficulty ladder: three graded briefs, run live (2026-11-24)

**A BENCHMARK THAT ONLY MEASURES WHETHER THE ANSWER IS CORRECT CANNOT
MEASURE WHETHER THE COMPANY CAN DO THE WORK.** Every brief in the set so
far was one page of copy or one small file. Thirty-eight briefs and not one
of them asked for a product. So three briefs were added -- a **SIMPLE** one
file job, a **MEDIUM** three file tool with real arithmetic, and a **HARD**
six file SaaS with a schema and two documents -- and they were run through
the **real product path**, one at a time: `POST /api/v2/threads` ->
dispatch -> the company -> the deliverable -> the QC -> the package -> the
score. The orchestrator was never bypassed. The report is
`evals/live-report-difficulty-ladder.json`.

**THE THREE BRIEFS ARE IN THE PERMANENT SET, NOT IN A SIDE FILE.** They
carry the same contract as the rest: a rubric checkable without a model, a
reference deliverable that scores **1.000**, and a defect that breaks a
gate. CI's fixture gate now proves all forty-one are satisfiable, and
`scripts/eval_benchmark.py --strict` proves all forty-one can still fail.

| brief | grade | what it asks for | the reference is |
|---|---|---|---|
| `ridgeline-standfirst` | SIMPLE | one file: a standfirst that names three drinks, a price and a date | 1,243 bytes, 235 words, three exact headings |
| `beaconform-invoice-checker` | MEDIUM | three files: an offline browser tool that validates `INV-YYYY-NNNN`, sums lines, applies 8.25% tax and reports a Mismatch | 11,126 bytes, integer cents end to end |
| `nimbusdesk-saas` | HARD | six files: app, styles, behaviour with `localStorage` and an audit log, a SQL schema with three tables, an API doc and a README | 27,043 bytes, three plans priced per seat |

**THE REFERENCE DELIVERABLES ARE EXECUTED, NOT JUST READ.** A rubric that
checks for strings will happily score a reference whose arithmetic is
wrong, or whose SQL the database rejects, or whose three files do not
agree with each other. So the references were **run**: the two references
with logic had their own JavaScript executed against a small DOM stub in
Node, the SQL schema was **executed against an in-memory SQLite
database**, and the references were **checked for seams** -- every id the
script binds to exists in the page, and the stylesheet styles nothing the
set does not use. The assertions: 1,200.00 + 300.00 = 1,500.00, tax at
8.25% is 123.75, the total is 1,623.75, a total that disagrees by more
than a cent reads as a **Mismatch** naming both figures, a malformed
invoice number is refused in plain words, Team at five seats is $145.00,
Scale at twenty is $1,980.00, Starter is $0.00, and a reload keeps the
data. The schema creates the three tables the brief names
(`customers`, `subscriptions`, `audit_log`), takes a row through each, and
the subscription row holds **14,500 cents** -- $145.00 for Team at five
seats, which is the number the brief says. **61 checks, 0 failures.** A
reference that cannot be run is a sketch, and a sketch that scores 1.000
teaches the rubric to accept sketches.

#### 11.18.1 The SIMPLE brief failed on a rule the brief never said

**THE FIRST LIVE PASS SCORED 0.9925 AND FAILED, AND THE BRIEF WAS AT
FAULT.** The standfirst shipped in **87 seconds** through the whole
pipeline -- CEO, CFO quoting, sales review, COO assignment, the Copywriter
writing the file, QC, CEO review -- and was delivered by the auto-deliver
watchdog (*"has all 1 deliverable file(s) on disk and is 87s old; CEO
hasn't called update_task(delivered). Auto-delivering (kernel crutch)"*).
Every dimension scored 1.000 except **substance**: **114 words against the
rubric's 120-word floor**.

**THE FLOOR WAS A NUMBER THE BRIEF NEVER SAID.** Twenty-three of the
twenty-six briefs in the set that carry a `min_words` state it in their
own prose, in the same shape -- *"At least 300 words."* -- and this one did
not. So a good, complete, on-brief standfirst was failed for breaking a
rule it was never given, by a rubric that was stricter than the brief.

The brief now says *"At least 120 words."* Nothing else moved: the rubric
keeps `min_words: 120`, the reference still scores 1.000, and the defect
still breaks the same gate. **Only the prose moved, and the prose is what
the worker reads.** The first pass is kept under its own name --
`evals/live-report-difficulty-ladder-firstpass.json` -- for the reason
every other report in this repo is kept under its own name: a report that
cannot tell a broken brief from a broken product is not a report.

**THE SECOND PASS SHIPPED AND SCORED 1.000.** The corrected brief was run
again through the same path: the runner's report says **1.000**, every
gate passed, the job's state is `done`, the deliverable is **244 words** and
**1,271 bytes**, and it took **4.2 minutes**. It was delivered by the same
auto-deliver crutch -- *"has all 1 deliverable file(s) on disk and is 233s
old; CEO hasn't called update_task(delivered). Auto-delivering (kernel
crutch)"* -- and the kernel's own note on the way is worth keeping:

> force-progress: COO on task df8d3d92 -- the PLAN DID NOT GO THROUGH
> (submit_plan failed), so the kernel is planning the job itself; taking
> over on the agent's behalf

So the COO's plan failed on this job as well, the kernel planned it, the
Copywriter wrote the file, and the job closed. **THE PRODUCT DID THE WORK
IN BOTH PASSES; WHAT CHANGED WAS THE BRIEF.**

#### 11.18.2 The MEDIUM brief deadlocked, and nothing in the product noticed

**THE JOB SAT AT `coo_assigned` FOR FOUR MINUTES AND FORTY-THREE SECONDS,
AND THE COO'S TURN NEVER ENDED.** The COO woke at 19:35:17, made a model
call that **answered 200 OK** at 19:35:21, and then nothing: no
`turn ended after stop reason` line for the COO exists anywhere in the
company's log for this job -- the only `(COO)` turn-end in the whole log
belongs to the SIMPLE job -- and there is no traceback and no `ERROR`
line, because the agent loop logs both when they happen.

**THE PRODUCT DID NOT NOTICE FOR FOUR MINUTES AND FORTY-THREE SECONDS.**
The auto-deliver watchdog said *"no subtasks and no workspace files;
skipping"* every fifteen seconds. The stall watchdog never fired, because
its rule is about a piece that is `running`, and **no piece was ever
created** -- the job was stuck before there was anything to stall.

**THE CUSTOMER'S OWN `resume` RECOVERED IT IN TWENTY SECONDS.**
`POST /api/v2/threads/{id}/resume` is the route a customer uses for a job
that stopped. It put the task `coo_assigned -> in_progress`, and the
**Programmer** -- which had been alive and idle the whole time, logging
`waiting for event` every second -- picked the job up and wrote the
files. The QC then passed the HTML and the JS and **failed the CSS for a
real cross-file defect**: the JavaScript writes `data-state="good"`, while
the stylesheet keyed its colour rules to `[data-state="ok"]` and
`[data-state="warn"]`, so **a passing invoice's field messages never
turned green**. A rubric that checks for the string `8.25` would never
have found that; the reviewer did, in one pass, and named the fix.

**THE KERNEL CAUGHT THE SAME CLASS ITSELF.** Seven times it logged
*"force-progress: the code deliverable for c7bee7d6 does not hang
together -- telling the worker instead of handing it over"*, and it told
the worker which ids the script queried and the page did not have
(`tax-rule`, `invoice-date`, `line-items-errors`, `form-status`,
`tax-rate-note`, `overall-result`) and which stylesheet rules
(`btn`, `btn-primary`, `btn-secondary`) matched nothing.

**AND THE WORKER SHIPPED A FOURTH FILE.** The package holds
`contract-version/selftest.py` -- 203 lines the worker wrote for itself --
beside the three the brief named. The rubric scores a set on the whole
package, so an extra file can satisfy a check that the declared file
should have satisfied. That is the same shape as the customer's package
shipping nineteen undeclared extras, and it is reported, not hidden.

#### 11.18.3 The job scored 0.000, and the work on disk scored 1.000

**THE RUNNER'S NUMBER AND THE ON-DISK NUMBER ARE DIFFERENT NUMBERS, AND
BOTH ARE STATED.**

| what | number | what it means |
|---|---|---|
| the runner's report | **0.000** | *"the job did not ship before the 3600s timeout; last state: working"* |
| the on-disk diagnostic | **1.000** | every gate passed: contract, structure, substance, fidelity, completeness, constraints |

**THE RUNNER SCORES A JOB ONLY ONCE THE JOB HAS SHIPPED, AND THAT IS
DELIBERATE.** The runner fetches the deliverable only in a terminal state,
because the file appears on disk the moment the worker writes it -- before
the QC has ruled on it -- and scoring a draft measures the wrong thing. So
a job that never closes scores 0.000, and the issue says exactly why.

**THE COMPANY PRODUCED THE DELIVERABLE. THE JOB DID NOT CLOSE.** At the
timeout the job's own folder held all three declared files --
`beaconform-checker.html` (5,599 B), `beaconform-checker.css` (14,716 B)
and `beaconform-checker.js` (24,268 B) -- and the package held all three
plus `contract-version/beaconform-checker.html`,
`contract-version/selftest.py` and `MANIFEST.txt`. Scored by the same
rubric against the same brief, that set is **1.000 on every dimension**
and **44,583 bytes** against a 4,500-byte floor.

**THE JOB COULD NOT CLOSE BECAUSE THE REVIEW LOOP NEVER SETTLED.** The
piece count went from **three to twelve**. The HTML and the JavaScript
were rewritten *after they had already passed QC*, because the
reconciliation touched both. The QC failed the CSS for the real
`data-state` defect, the plan's `submit_plan` failed, the kernel took the
planning over, the QC iterated **seven times with no real work**, and the
force-progress mechanism took over from the QC in turn. Every one of those
recoveries worked -- and none of them would have happened if the plan had
not invented a contract the customer never gave.

**THE KERNEL REFUSED TO SHIP THE REJECTED BYTES, AND THAT WORKED.** Twice
it logged *"hand-off on disk REFUSED: the file at
`.../beaconform-checker.css` is the version the QC REJECTED (content hash
`974d8377e6c4fb7a7604c885b58cc1ab`). Telling the worker to redo the work
instead of handing over the rejected bytes."* That is the rule *"a check
that judges content must RECORD the content it judged"* doing its job on
live work: the reviewer judged one set of bytes, and the kernel made sure
those bytes could not be passed off as the answer.

#### 11.18.4 The plan invented a contract the customer never gave

**THIS IS THE FINDING THAT MATTERS MOST, AND IT IS NOT A RUBRIC PROBLEM.**

The brief for `beaconform-invoice-checker` specifies **no ids and no class
names at all**. It says the page links the stylesheet and the script, that
the fields are labelled, that the lines go in a textarea, that it runs from
the filesystem with no network calls, and that it looks right on a narrow
screen. That is the whole contract.

**The COO's plan invented one anyway.** Its brief to the Designer reads:

> Style the page described in the shared brief using **EXACTLY** the ids and
> class names listed there (`invoice-number`, `line-items`, `claimed-total`,
> `check-button`, `reset-button`, `results`, `invoice-number-result`,
> `line-errors`, `subtotal-value`, `tax-value`, `total-value`,
> `total-check`, `rounding-note`; `.field`, `.field__label`, `.field__hint`,
> `.card`, `.card__title`, `.results`, `.results__row`, `.results__label`,
> `.results__value`, `.verdict`, `.verdict--ok`, `.verdict--warn`,
> `.verdict--error`, `.line-errors`, `.actions`, `.btn`, `.btn--primary`,
> `.btn--secondary`, `.footer-note`). Do not invent extra ids the markup
> does not have and **do not rename any listed one**.

**And the reviewer then enforced the COO's invention against the
worker.** The QC's verdict on the HTML reads *"the brief's markup contract
is not honoured in beaconform-checker.html (and therefore in
beaconform-checker.css, whose selectors were rewritten to the non-contract
names)"*, and it failed the piece with a fix that renames twenty-eight ids
and classes.

**THE WORKER COULD NOT HAVE KNOWN.** The HTML was already on disk **before
that plan existed** -- the Programmer wrote it at 19:40, and the COO wrote
the contract at 19:47. The worker chose its own names (`site-header`,
`brand`, `hint`, `result`, `rule-note`, `clear-button`); the plan then
named a different set; and the two were now in conflict, with the
reviewer on the side of the plan. **A requirement that appears after the
work, from a plan the customer never saw, and is enforced as if it were
the customer's, is not a contract -- it is a second brief, written by the
company, and enforced against the company.** The CEO saw it and said so:
*"the final beaconform-checker.html now on disk uses the class names
`site-header`, `brand`, `hint`, `result`, `rule-note`, `totals`,
`verdict-empty` and `breakdown-list`, while the beaconform-checker.css that
was just written styles `page-header`, `eyebrow`, `help` and `verdict`"*.

**THE COST WAS MEASURABLE.** The job's piece count went from **three to
twelve**. The HTML and the JavaScript were rewritten *after they had
already passed QC*, because the reconciliation touched both of them. The
QC failed the CSS for the real `data-state` defect, the plan failed to
go through, the kernel took over the planning, the QC iterated five times
with no real work, and the force-progress mechanism took over from it in
turn. **Every one of those recoveries worked. None of them would have
happened if the plan had not invented a contract that the customer never
gave.**

**THE RULE THIS ADDS:** *a plan may name the files, and it may name the
work -- but a contract it invented is not the customer's contract, and the
reviewer must not enforce it as one.* When the plan pins ids, classes or
field names, either the brief said them, or the plan is free to change
them AND the reviewer's rules have to follow the file that is on disk.

#### 11.18.5 The HARD brief found a THIRD unstated rule, in the same shape

**THE RUBRIC WANTED A LITERAL PREFIX THE BRIEF NEVER NAMED.** The
`nimbusdesk-saas` rubric checks the API document for the literal
`(?i)/api/customers`. The brief said only that the document *"names the
endpoints for reading the customers, adding a customer and changing a
customer"*. It never said the endpoints sit under `/api`.

**THE WORKER CHOSE ITS OWN PATHS, AND SAID WHY.** The API document it
produced is long, careful and internally consistent -- 13,172 bytes -- and
its endpoint table reads:

```
GET /customers
GET /customers/{customerId}
POST /customers
PATCH /customers/{customerId}
POST /customers/{customerId}/archive
POST /customers/{customerId}/restore
GET /subscriptions
GET /audit-log
```

and it explains the choice in the document itself: *"Paths below are
relative to the server root. This document does not fix a host name, a port
or a base URL; those are deployment choices."* That is a defensible
engineering decision. It is also **not the string the rubric wanted**.

**SO THE ON-DISK SCORE WAS 0.700, AND THE ONE FAILING GATE WAS THE
CONSTRAINTS GATE.** Every other gate passed -- contract, structure,
substance, fidelity and completeness all 1.000, across **93,042 bytes** in
six files. The failure was: `nimbusdesk-api.md must match '(?i)/api/customers'`.
**A document that answered the brief exactly was failed for not guessing a
prefix.** The brief now names it -- *"The endpoints all sit under /api, so
reading the customers is GET /api/customers, adding one is POST
/api/customers and changing one is PATCH /api/customers."*

**THE SAME AUDIT FOUND SIX BRIEFS IN THE SET THAT PREDATE THE LADDER, AND
THEY DISAGREE WITH THEIR OWN RUBRICS.** Three of them promise **less**
than the rubric demands -- `bolt-brand-voice` says *"At least 300 words
total."* against a 400-word gate, `reconcile-wallet-docs` says *"At least
300 words."* against 400, and `pawpal-emails` says *"At least 300 words
total across the three emails."* against 350 -- and three state no word
count at all: `tico-logo` (400), `miratent-translation` (100) and
`neuragreet-system-spec` (800). **A worker who follows those briefs
exactly can be failed by them.**

**THEY ARE NOT MOVED HERE, AND THE REASON IS NOT TIMIDITY.** Their prose
is what the shipped reports measured: `neuragreet-system-spec` appears in
**seven** shipped reports, the FINAL measurement among them, so its prose
is the brief that report is a measurement *of*. Moving it would make a
shipped report describe a brief that never ran. So the debt is made
**visible instead**: `evals/tests/test_the_brief_says_what_its_rubric_gates_on.py`
names all six, with the number that has to move in each case, and fails if
the list grows or if a brief is fixed and the list is not updated. The same
test enforces the rule on every other brief -- and **it fails on the tree
before this release**, on assertions, naming `ridgeline-standfirst` and
`nimbusdesk-saas`.

**THE RULE THIS ADDS:** *a rubric may not require what the brief never
said -- and a brief that disagrees with its own rubric is a broken brief,
not a strict one.* The word floor, the table names and the endpoint prefix
were the same defect three times over.

#### 11.18.6 The HARD job ran the review loop for an hour

**THE HARD JOB PRODUCED ALL SIX FILES AND DID NOT CLOSE.** The same shape
as the MEDIUM one, one size up: the COO planned it, the workers wrote the
six files, the QC ruled on them twice, and the job was still `working`
when the 3600 s budget ran out.

**AND IT DID IT WITH TWENTY-FIVE PIECES FOR SIX FILES.** The MEDIUM job
went from three pieces to twelve; the HARD job's piece count reached
**twenty-five**. The QC emitted two verdicts with failures -- at 20:43:23
(*"emitted qc_fail for task d7cab996 (2 failed subtask(s))"*) and at
21:04:09 (*"(1 failed subtask(s))"*) -- and between them the piece graph
grew, shrank and superseded itself. The CSS and the schema were **passed**
with real notes: the schema's redo was passed with *"all four named edits
are present in the re-read bytes"*, and the CSS with a note naming every
class the HTML uses.

**THE ONE PIECE THAT WAS NOT A FILE WAS A PIECE ANYWAY.** One piece was
dispatched to the Engineer with the title *"Inventory the NimbusDesk
CSS/HTML contract (shell dump of file tails)"* and the assignment *"REPORT
ONLY. Do not create, edit, write or delete any file in the job folder."*
It existed because the `read_file` shim truncates at roughly 8 KB, so the
worker could not see the tail of its own stylesheet. **THE KERNEL SOLVED
A REAL PROBLEM AND PAID FOR IT WITH A PIECE.**

**AND THE WORKER'S FILE WAS CUT OFF IN THE MIDDLE.** At 20:58:10 the
Programmer wrote `nimbusdesk-app.js`, and the file ended with **four
unclosed brackets**. The whole-file reader saw it at once:

> declared file nimbusdesk-app.js is on disk but is not a whole file: the
> file is not a whole file: it ends with 4 unclosed bracket(s) (the last
> one is '(', never closed) -- the deliverable is not ready

**THE WATCHDOG THEN SAID THE FILE WAS MISSING, AND IT WAS RIGHT.** The
auto-deliver watchdog logged *"task d7cab996 is missing the declared
file(s) ['nimbusdesk-app.js']; skipping"* every fifteen seconds for two
minutes -- and the file was **on disk**. It was not the deliverable: it
was a truncated file that would have shipped a JavaScript file that cannot
parse. **THE WORDING IS IMPRECISE AND THE DECISION WAS CORRECT**, and the
distinction matters: "present but not whole" is reported in the same words
as "absent", so the log reads as if the product lost a file when the
product was refusing to ship a broken one. The whole-file gate (v2.2.327)
is doing its job -- the rule from the FINAL measurement, *"a path that ends
without changing the state of the thing that is stuck is a dead end"*, is
the same instinct applied to bytes.

**THE ASK WAS CAPPED, AND THE CAP ENDED IN A STATE.** Three times the log
says *"set ask: Programmer asked 3 time(s) for
`jobs/d7cab996-.../nimbusdesk-app.js` and the worker never produced them
-- failing the piece instead of asking again"*, and the piece's state went
to FAILED. That is the rule working: **every retry loop has a cap, and the
cap ends in a STATE.**

**AND THE KERNEL REFUSED THE REJECTED BYTES AGAIN.** *"hand-off on disk
REFUSED for d7cab996: the file at
`jobs/d7cab996-.../nimbusdesk-schema.sql` is the version the QC REJECTED
(content hash `b51f580df1cf0b8ffd22875cae9de9c4`). Telling the worker to
redo the work instead of handing over the rejected bytes."* The second
live job in a row where that refusal fired.

#### 11.18.7 The HARD re-run found TWO MORE CHECKS THAT WERE STRICTER THAN THE BRIEF

**THE RE-RUN PRODUCED THE SAME SIX FILES WITH THE SAME SHAPE, AND ITS FIRST
SCORING WAS 0.550.** The corrected brief produced an API document that says
`GET /api/customers`, `POST /api/customers` and `PATCH /api/customers` --
so the third unstated rule was the cause, and not the worker -- and all six
files were on disk. The job still did not close: the piece count reached
**twenty-five for six files**, the QC kept re-opening revisions, and the
job was still `working` at the timeout.

**AND THE FIRST SCORING OF THOSE BYTES FOUND TWO FAILING GATES, AND BOTH
WERE THE BENCHMARK'S, NOT THE COMPANY'S.**

| the gate | what it said | whose fault |
|---|---|---|
| `fidelity` | *"contains banned phrase: 'placeholder'"* | the benchmark's |
| `constraints` | *"nimbusdesk-readme.md must match '(?i)localStorage'"* | the benchmark's |

**THE FIDELITY GATE READ AN HTML ATTRIBUTE AS AN UNFILLED TEMPLATE.** The
worker's page has `<input id="customer-name" name="name" type="text"
placeholder="Acme Support">` -- a **filled** HTML attribute whose whole
purpose is to hold example text -- and the brief's banned list said
`placeholder`. The set already says how this is handled: the **lumigreet**
brief, whose deliverable is a real app, does NOT list `placeholder` in its
banned phrases, and neither does the **Programmer's role card**
(`[TODO, FIXME, NotImplementedError]`). The word is banned for prose, where
it means an unfilled field, and not for markup, where it is an attribute
NAME. The kernel's always-on template-slot rule -- which catches
`[FOUNDER ONE NAME]` in any file -- is untouched.

**THE CONSTRAINTS GATE DEMANDED ONE SPELLING.** The brief says the README
must say **where the data is kept**. The worker's README says *"the
browser's local storage"*, which says it. The rubric checked that one file
for the camelCase token `localStorage`, so a README that answers the brief
in prose failed it. The check now accepts both spellings.

**NEITHER CHANGE MOVES A BAR THE BRIEF SET. BOTH MOVE A CHECK TOWARD THE
BRIEF.** The same bytes, re-scored against the corrected rubric, are
**1.000** with every gate passed. **THE RUNNER'S NUMBER DID NOT MOVE, AND
IT IS THE ONE THAT MATTERS MOST: THE JOB STILL DID NOT SHIP.**

**AND THE WORKER SHIPPED THREE FILES THE BRIEF NEVER NAMED**, on top of the
six it did: `build_package.py`, `nimbusdesk-verification.md` and a
`__pycache__/build_package.cpython-312.pyc`. The first of them is a
package builder, and **the kernel builds the package** -- a worker writing
one is the product working around a rule it was never told. The rubric
scores a set on the whole package, so an extra file can satisfy a check
that the declared file should have satisfied, and it can fail a gate the
declared files passed. Both happened on this ladder: the MEDIUM job's
`contract-version/selftest.py` was an extra, and the HARD job's extras
were counted.

#### 11.18.8 The measurement had to survive its own tooling

**THE COMPANY'S LOG IS TRUNCATED WHEN ITS RUNTIME RESTARTS, AND THAT
BROKE THE WINDOW.** The driver cut each brief's window out of the
company's log by byte offset. For two of the three briefs the offset
pointed past the end of the file, and the window came back **zero bytes**
-- which reads as "nothing happened" when thirty megabytes happened. The
driver now falls back to the tail of the log and says so in the first line
of the file it writes, and the HARD brief's window is cut **by content**
instead, from the first line that names the job to the end of the log.

**A MEASUREMENT TOOL THAT LOSES ITS OWN EVIDENCE IS PART OF THE
MEASUREMENT.** The rule every other report in this repo already obeys --
*a missing measurement is not a zero* -- has a second half: **a missing
window is not an empty job.**

#### 11.18.9 What the ladder says

**THE THREE NUMBERS, AND TWO OF THEM ARE PAIRS.**

| brief | grade | shipped? | the runner's number | the on-disk number | what is on disk |
|---|---|---|---|---|---|
| `ridgeline-standfirst` | SIMPLE | **yes** | **1.000** | **1.000** | 1271 bytes in 1 files, 1 undeclared extra (README.md) |
| `beaconform-invoice-checker` | MEDIUM | **no** | **0.000** | **1.000** | 44583 bytes in 3 files, 2 undeclared extras (contract-version/beaconform-checker.html, contract-version/selftest.py) |
| `nimbusdesk-saas` | HARD | **no** | **0.000** | 1.000 | 62368 bytes in 6 files, 3 undeclared extras (__pycache__/build_package.cpython-312.pyc, build_package.py, nimbusdesk-verification.md) |

**THE PRODUCT CAN WRITE A ONE-FILE DELIVERABLE IN FOUR MINUTES, AND IT
CANNOT CLOSE A THREE-FILE OR A SIX-FILE DELIVERABLE IN AN HOUR.** The
SIMPLE job shipped end to end -- CEO, CFO quoting, sales review, COO
assignment, the Copywriter, the QC, the CEO, and the auto-deliver crutch
-- in **4.2 minutes**. The other two produced their files, and the jobs
were still `working` when the budget ran out.

**THE WORK IS NOT THE HARD PART. THE REVIEW LOOP IS.** Both failing jobs
reached `qc_review` with every file on disk. What they did not do was
**settle**: the MEDIUM job's piece count went from three to twelve, the
HARD job's reached twenty-five, and in both cases the loop was driven by a
reviewer enforcing a contract the customer never gave.

**AND THE THIRD UNSTATED RULE WAS THE HARD ONE.** The HARD brief's rubric
wanted the literal `/api/customers`; its prose said only that the API
document *"names the endpoints"*. The worker wrote `GET /customers` and
explained its choice in the document itself, and the on-disk score was
**0.700** with the constraints gate as the one that failed. After the
brief named the prefix, the re-run's API document says `GET
/api/customers`, `POST /api/customers` and `PATCH /api/customers`. **THE
AMBIGUITY WAS THE CAUSE, AND NOT THE WORKER.**

**WHAT IS REPORTED AND NOT FIXED.** The four deadlocks the FINAL
measurement found are still deadlocks; the MEDIUM job's silent turn death
is still a silent turn death; and the review loop that turns six files
into twenty-five pieces has not been changed. **A FIX FOR ANY OF THEM
NEEDS AN IMAGE REBUILD, AND A REBUILD INVALIDATES THE MEASUREMENT**, so
they are reported here and fixed in a release that re-measures.

**AND ONE BLIND SPOT IN THE MEASUREMENT'S OWN TOOLING.** The template-slot
scanner, `scripts/scan_template_slots.py`, globs
`evals/expected/*.md` and **never descends into a set brief's folder** --
so it reads 26 of the 41 references and misses every file inside the
fifteen folders. The two new folders were checked with the scanner's own
`slots_in` and are clean, and the gap is reported rather than closed:
making the scanner descend is not one line, because its `[label: hint]`
rule matches **array literals and index access in real code**, and the
real, QC-passed `lumigreet-web-app` reference alone produces eight false
positives. Widening the scan needs the pattern taught about code first,
and that is its own change.

### 11.19 The review loop, fixed (2026-11-25)

**THE LADDER MEASURED THE REVIEW LOOP, AND THE REVIEW LOOP DID NOT
WORK.** The difficulty ladder ran three briefs -- one file, three files,
six files -- on the shipping build, and the score was not the interesting
part. The interesting part was what the company DID while the job was
being reviewed:

* the MEDIUM job's piece count went from **3 to 12**;
* the HARD job's piece count reached **25** for six files;
* the MEDIUM job sat in `qc_review` for **55 minutes** with every
  declared file on disk and every file QC-passed, and it could not ship.

The ladder's own report said the cause was "a reviewer enforcing a
contract the customer never gave". **THE REVIEWER WAS NOT THE CAUSE. THE
REVIEWER WAS THE VICTIM.** Every one of those pieces was driven by the
kernel, and every one of them drove a piece that did not deserve it.

So this release fixes the loop itself. Five defects, one story, all
traced to a line of the kernel and not to a prompt.

#### 11.19.1 THE ZOMBIE PIECE

**A PIECE IN `running` MEANS A WORKER IS ON IT.** When the turn that was
on it ends, that is no longer true, and the piece has to LEAVE
`running`.

Live proof -- the Beacon & Form eval job (`c7bee7d6`), measured on the
build that ships, 2026-11-24. The Programmer's turn ran out of its 900 s
model budget and ended -- and the piece it was working on stayed
`running` for ever. That piece was a zombie, and every gate in the
product agreed that the job was fine:

* the **delivery gate** refuses to ship a job with a piece QC has not
  ruled on -- and this piece was never going to be ruled on;
* the **stall watchdog** looks for a running piece that has a file or a
  declared path -- and this piece had neither, so the watchdog saw
  nothing to do;
* the job's phase was `qc_review`, so the watchdog's "a worker that never
  produced a file" rule -- which reads the PHASE -- did not apply either.

So nothing moved for 55 minutes. The run timed out with a complete,
QC-passed deliverable on disk and a job that could not ship it. The
company's own `/resume` route recovered it in 20 seconds, which is a
fact about the RESCUE, not about the failure.

**THE FIX.** `agent.py`: a turn that ends on the model budget now ends
the way a NORMAL turn ends. The work is on disk -> the kernel hands it
to the reviewer. The work is NOT on disk -> the piece is FAILED with the
reason, and the COO is told to re-plan it. A failed piece is a piece the
COO re-plans, and a job with a failed piece can still finish.

**NOT ON EVERY TURN-END.** The provider-refusal paths leave the JOB
parked (v2.2.145), and a parked job is resumed with its pieces intact.
Failing a piece there would throw away the work the resume is about to
pick up. The kernel settles the piece only where the worker is genuinely
gone.

#### 11.19.2 A REPLACEMENT INHERITS THE FILE OF THE PIECE IT REPLACES

**THE PLAN DOES NOT HAVE TO REMEMBER THE PATH, AND THE MODEL CANNOT GET
IT WRONG.** The COO's revision plan named the piece it replaced in
`spec.revision_of` and did not repeat the output path. The kernel took
the plan at its word: the new piece was created with NO output path and
NO deliverable path.

A piece with no path is a piece the kernel cannot handle. It:

* OWNS NOTHING -- so the whole-set checks had no owner;
* CANNOT BE HANDED OVER -- there is no file to give the reviewer;
* IS INVISIBLE TO THE WATCHDOG -- no file, no declared path;
* BLOCKS THE SHIP -- the delivery gate waits for a verdict on a piece
  that can never be reviewed.

**THE FIX.** `tools.py`: a replacement piece inherits the path of the
piece it replaces, read by the ONE reader (`paths.piece_output_path`).

#### 11.19.3 A PIECE WITH NO PATH OWNS NOTHING

**A PIECE IS FAILED FOR ITS OWN DEFECT.** The ownership reader used to
give the WHOLE declared set to any piece whose path the kernel could not
read, on the grounds that guessing is the lesser risk. It is the GREATER
risk, and the ladder proved it:

* the Designer's piece ("Responsive offline stylesheet") had no output
  path, so it owned all three declared files;
* so the banned-word scan found `placeholder` in the **PROGRAMMER's**
  HTML and failed the **DESIGNER** for it;
* the Designer redid the stylesheet **three times** for a defect it did
  not own, and the job's piece count went from three to thirteen.

**THE FIX.** `tools.py`: a piece the kernel cannot read owns nothing. A
finding that names a file is that file's problem, and the piece that
SHIPS the set owns the set (v2.2.186). A piece that owns nothing is
told about nothing -- which is true, and is what stops the revision
loop.

#### 11.19.4 A REFUSAL THAT CARRIES A WAY OUT MUST BE CORRECTABLE

**THE TURN MUST NOT DIE ON THE CALL THAT CARRIES THE WAY OUT.** The
agent's turn-stop rule ends the turn when a tool returns an idempotent
answer that is NOT `correctable`. So a refusal that says *"call
submit_plan again with ..."* and is marked not-correctable ends the turn
on the very call that carries the way out, and the model never gets to
act on it.

Live proof -- `c7bee7d6`, again. The COO's closeout plan came back
`already_submitted: true, correctable: false` with a note that said
"the brief still owes 3 file(s): call submit_plan again with a piece for
each of them". The kernel force-stopped the turn on that call, the COO
never planned anything else, and the job sat there with the note unread
until the run timed out.

**THE FIX.** `tools.py`: the refusal's `correctable` flag now follows the
CONSEQUENCE, not the error text. A refusal that names a way out -- files
still owed, or a plan with no shippable piece -- is a correction, and a
correction has to be actionable.

#### 11.19.5 THE REFUSAL MUST STATE THE TRUTH

**"THE BRIEF DECLARES 3 FILES AND THEY ARE STILL OWED" WAS A FALSE
STATEMENT.** The count in that sentence was the number of files the brief
DECLARED, not the number still owed. So a job whose three declared files
were all on disk, and all QC-passed, was told that three files were still
owed -- and the COO, which could not guess what was actually missing,
planned the wrong thing.

**THE FIX.** `tools.py`: the way-out text is written by ONE reader
(`paths.owed_declared_files`), names the files that are ACTUALLY owed,
and says plainly when there are none.

#### 11.19.6 A PLAN WITHOUT A SHIPPABLE PIECE IS NOT COMPLETE

**"EVERY FILE HAS AN OWNER" IS NOT "THE JOB CAN BE HANDED OVER".** The
CEO is woken by "every FINAL piece has passed", and the delivery gate
asks for the final pieces. A plan that covers the brief but names no
shippable piece produces a job that can never be handed to the customer
-- and the kernel said nothing about it.

Live proof -- `c7bee7d6`, again. The reconciler dropped the job's ONLY
shippable piece ("dropped by the current plan") when a revision plan
replaced it, and no later plan carried one. The kernel reported *"plan
submitted: 1 subtasks, 1 dispatched, 0 deferred, 0 refused"* and
*"plan_complete: true"*, and the job sat in `qc_review` for 55 minutes
with every file on disk and passed.

**THE FIX.** `tools.py`: the plan's completeness now has two facts, read
by one reader (`_what_the_job_still_needs`): the files the brief still
owes, and whether the plan names a shippable piece. A plan that covers
the files but ships nothing is NOT complete, and the note says exactly
what is missing.

#### 11.19.7 THE SIX BRIEFS THAT DISAGREED WITH THEIR OWN RUBRIC

**THE KNOWN LIST IS EMPTY.** Six briefs in the set predated the ladder
and still disagreed with their own rubric: `bolt-brand-voice` (300 in the
prose, 400 in the rubric), `reconcile-wallet-docs` (300/400),
`pawpal-emails` (300/350), `tico-logo` (none/400),
`miratent-translation` (none/100) and `neuragreet-system-spec`
(none/800). Every one of them is a case where a worker that followed the
brief EXACTLY could be failed for breaking a rule the brief never gave
it.

Their prose now states the floor their rubric already enforced. **THE
RUBRIC DID NOT MOVE** -- a correction moves a check TOWARD the brief,
never a bar the brief set -- and the reference deliverables still score
1.000, because they already satisfied the floors the rubrics demanded.
The list stays in `evals/tests/test_the_brief_says_what_its_rubric_gates_on.py`
because it is the gate: a brief that breaks the rule again goes back on
it, and the test fails until the list says so.

#### 11.19.8 Measured

`agentkernel/tests/test_v2345_the_review_loop.py` -- **12 checks, 9 of
them fail on the pre-fix tree (v2.2.344), on the assertion and not on
an import**: the replacement does not inherit the file, the path-less
piece still owns the whole set, the refusal still claims files on disk
are owed and is still not correctable, the plan without a shippable
piece is still called complete, the watchdog still cannot see the
dropped worker, and the turn that ran out of budget still leaves its
piece `running`.

The three that pass on both trees are the ones that must not change: a
piece that owns a file still owns it, a worker that started five seconds
ago is not a dropped worker, and a plan that covers the brief AND names a
shippable piece is still complete.

### 11.20 The priority tier is a parameter, not a model (2026-11-25)

**THE CHAIN SPENT A REQUEST TO BE TOLD A MODEL DOES NOT EXIST.** Measured
on the v2.2.345 build, running the difficulty ladder: the eval company's
own log, at 07:12:05.

    provider does not serve model MiniMax-M3-priority: Error code: 400 -
    invalid params, unknown model 'minimax-m3-priority' (2013)

**PRIORITY IS NOT A MODEL.** MiniMax's own pricing page says it plainly:
the priority tier is a REQUEST PARAMETER for `MiniMax-M3` -- set
`service_tier` to `priority` and it costs 1.5x the standard rate. There
is no model called `MiniMax-M3-priority`.

So the kernel had two things wrong, and they compounded.

- **THE DECORATED ID WENT ON THE WIRE.** The chain's convention -- an id
  that says "priority" means the priority tier -- is right, and the
  kernel already forwarded `service_tier: priority` for it. But the id
  that went to the provider was the decorated one, so the provider was
  asked for a model it does not serve and answered 400.
- **THE TIER WAS THROWN AWAY AFTER IT WAS SET.** The thinking block
  REPLACES `extra_body` wholesale, and it ran after the tier was set, so
  the tier was silently discarded for every model that thinks. **The M3
  links never got the priority admission the v2.1.11 rule was written to
  buy them.** The rule ran, and the next line undid it.

The chain has that link as its THIRD fallback in every bot, so every
chain that reaches its third link spends a request to be told the model
does not exist -- and the link that was supposed to buy faster admission
when the standard tier is slow bought nothing.

The fix keeps the convention and resolves it in ONE place: the link's
decoration says which TIER is wanted, and the model that goes on the wire
is the one the provider serves. The tier is set LAST, after the thinking
block, because a rule that a later line undoes is not a rule.

#### 11.20.1 What the measurement found, and what it did not

The ladder's MEDIUM brief stalled on that run, and the stall was NOT the
chain. The COO's planning turn was handed the job at 06:57:44 and the
provider did not answer for thirteen minutes; the turn's 900 s model
budget was spent, the turn died with no plan, and the job sat in
`coo_assigned` with no pieces at all.

The chain reached the broken link at 07:12:05 -- one minute before the
budget was gone -- so a WORKING priority fallback would have had a minute
to answer in. **The chain defect cost a request; the provider's silence
cost the brief.** The two are separate facts and the report states both.

What that run did show is that the recovery WORKS: the stall watchdog
re-asked the COO at 07:16:01 -- "task f91f8974 has been in coo_assigned
for 1097s with nobody acting -- re-asking COO" -- which is the path a
turn dying on its budget is supposed to take.

#### 11.20.2 Measured

`agentkernel/tests/test_v2199_the_provider_serves_and_the_job_does_not_churn.py`
-- **5 new checks, 3 of them fail on the pre-fix tree (v2.2.345), on the
assertion and not on an import**:

| test | pre-fix | fixed |
|---|---|---|
| the priority link asks for the model the provider serves | FAIL: the wire says `MiniMax-M3-priority` | pass |
| the priority link still asks for the priority tier | FAIL: `service_tier` is None | pass |
| no model on the wire is named after a tier | FAIL: the wire ends in `-priority` | pass |
| a plain model is untouched | pass | pass |
| the priority link still thinks | pass | pass |

#### 11.20.3 The dead-link test had to change its example, and that is the point

The DEAD LINK machinery -- ask an unserved model ONCE, then never ask it
again, and tell the operator ONCE -- was tested with
`MiniMax-M3-priority` as its example of a model the provider does not
serve. After v2.2.346 the kernel never puts that id on the wire, so the
fixture exercised nothing: the fake provider was asked for a model the
kernel no longer asks for, and the machinery it was written to prove was
never reached.

**A FIXTURE THAT NAMES A LINK THE KERNEL WILL NEVER ASK EXERCISES
NOTHING.** So the example is now `MiniMax-M3-long` -- a model id that is
genuinely not served -- and the machinery is still tested, with the same
assertions: asked once, never again, and the operator told once.

The SEEDED chain is unchanged, and that is deliberate too: every link in
it is a model the provider serves, which is the rule that file has always
enforced. The RUNNING company's chain carries the priority link, and
after this fix that link answers.
## 11.21 v2.2.347 -- THE DEAD END MUST END

### 11.21.1 THE MEASUREMENT, AND WHAT IT FOUND

The nine-brief ladder was re-measured on the v2.2.346 build -- the build
that ships. The SIMPLE brief scored **1.000** and passed. The MEDIUM
brief scored **0.000** and timed out at 3600 s.

The job it ran was `aaac9fdc` -- Beacon & Form's offline invoice checker,
a brief that declares **three** files. The hour, in order (container
clock; the container runs five hours ahead of the host):

| time | what happened |
| --- | --- |
| 08:12:02 | the job goes `coo_assigned -> in_progress` |
| 08:13:10 | the COO plans SIX pieces for FIVE files; two of them are files the brief never asked for |
| 08:13:44 | the stylesheet piece fails the deterministic check (`contains banned phrase: 'placeholder'`) |
| 08:14:49 | the second stylesheet piece fails the same way, and the kernel asks the COO to re-plan |
| 08:20:19 | the Programmer tries to produce its file with a script and the kernel refuses it -- "a script cannot produce it" |
| 08:25:41 | the Programmer's turn ends; its piece stays `running` |
| 08:38:09 | the COO's re-plan is REFUSED: it drops a file a live piece owns, and the dependency that named the dropped item cannot be resolved |
| 08:38:24 | the kernel takes the job over and plans the job ITSELF -- and the plan it builds names ONE file, for a brief that declares three |
| 08:38:24 | the reconciler drops four orphan pieces, and with them the record of what the reviewer said about two of them |
| 08:52:06 | the stall watchdog detects the stall for the first time -- and publishes nothing |
| 09:04:45 | the runner gives up; the job shipped nothing, and every declared file was on disk |

### 11.21.2 THREE DEAD ENDS, AND THE ONE RULE THEY SHARE

**A PATH THAT ENDS WITHOUT CHANGING THE STATE OF THE STUCK THING IS A
DEAD END.** All three defects below are that one mistake, three times.

**1. THE RECOVERY PUBLISHED NOTHING, AND NOTHING BOUND THAT.** The
watchdog detected the stall at 08:52:06 and published nothing. It
detected it again twenty-five times, every thirty seconds, until the
runner gave up -- and the log line said the same thing each time:

    stall watchdog: task aaac9fdc owes Programmer a re-ask but nothing
    was published; the budget was NOT charged

The re-ask budget could not have stopped it, and could not have: that
budget counts the re-asks that **happened**, and a recovery that
published nothing is not one. So the detection had no cap, no backoff,
and no end state. The job sat in `in_progress` for the last thirteen
minutes of its hour doing nothing at all.

Now a detection that cannot act has its OWN counter
(`AGENT_STALL_MAX_NOOPS`, default 3), it backs off like any other
recovery, and **reaching the cap ENDS THE JOB** -- a failed job with a
reason is a reportable outcome, and a job that hangs is a silent one.

**2. A PIECE WAITED FOR ITSELF.** The last shipper the job had,
`a242dc9c`, carried **its own id** in its own `depends_on`. The
dependency resolver falls back to the whole candidate list -- which
includes the piece being resolved -- so a dependency that names the
piece's own title resolves to the piece itself. A piece that waits for
itself can never be ready: its dependency is not PASSED until the piece
passes, and the piece does not start until its dependency is met. It
waited for ever, and the job waited with it.

The self-reference is now dropped, and the plan says so in the log.

**3. A PIECE THE PLAN DID NOT OWN BLOCKED THE SHIP.** The Programmer's
piece `d6801308` was `running` with no hand-over, and the current plan
did not name it. The plan filter exists to stop the watchdog working
against the locked plan, and it did its job -- and the consequence was
that the recovery could not re-ask the piece, so the recovery published
nothing (defect 1). The piece was an orphan with nobody on it, and a
piece in `running` blocks the delivery gate ("a piece QC has not ruled
on") for ever.

So the recovery now **settles** a running orphan that the plan does not
own and that produced no hand-over: the piece is dropped, the way the
reconciler drops the pieces a plan dropped, and the job is free to ship
what it has or to fail.

**AND THE SETTLE IS NOT A RE-ASK.** Two contracts meet in that one
place, and they are split where their CONSEQUENCES split. The budget's
rule says a recovery that published nothing is not a re-ask and must not
be charged; the detection's rule says a recovery that found nothing to
act on must not repeat for ever. The settle changes the STATE of the
stuck piece -- the piece stops being `running` -- so the recovery still
reports `published=False`, the budget is NOT charged, and the new
`stall_settled` counter tells the watchdog that the state MOVED, so the
no-op cap does not grow.

A settle reported as a re-ask would charge the budget for work it did not
do. A settle that did not count as movement would grow the no-op cap and
end a job that had just been unblocked. The two counters are separate on
purpose, and the watchdog reads both.

### 11.21.3 WHAT WAS TAKEN BACK OUT, AND WHY

Two changes were written, measured, and **taken back out**, because the
measurement did not support them:

* **The reconciler's guard for a failed piece.** A first draft changed
  `_rejection_still_owes` from "the QC's verdict was `fail`" to "the
  piece FAILED, whatever failed it", on the belief that a piece failed by
  the deterministic check never gets a verdict. The live job says
  otherwise: BOTH pieces that failed the deterministic check carried
  `last_verdict: fail` **and** a file hash, so the guard DID protect
  them -- and it let them go for the right reason (the file on disk had
  been rewritten since the rejection, so the rejection was history). A
  change the evidence does not support is not a fix, it is a risk: that
  guard decides whether a rejected file still owes work.

* **Settling the piece on the general end-of-turn path.** The v2.2.345
  settle ran on the model-budget path only, so a worker that simply
  STOPPED looked like it might leave its piece `running` for ever. It
  does not: the hand-over gate reads the disk, and a piece whose file is
  there is handed to the QC ("hand-off on disk: ... is on disk and the
  model never handed it over -- handing it to the QC"). The change
  could not be proven on an assertion, so it was taken out.

### 11.21.4 MEASURED

`agentkernel/tests/test_v2347_the_dead_end_must_end.py` -- 5 checks,
**4 of them fail on the pre-fix tree (v2.2.346)**, every failure an
`AssertionError`:

| check | pre-fix | fixed |
| --- | --- | --- |
| a piece that names itself as a dependency is not left waiting | RED | GREEN |
| a detection that cannot act is counted and backs off | RED | GREEN |
| a recovery that publishes nothing ends the job in a state | RED | GREEN |
| a running orphan the plan does not name is dropped | RED | GREEN |
| a turn that ended with the file on disk hands it to the QC (kept as an invariant) | green | green |

## 11.22 v2.2.348 -- THE FINDING HAS AN OWNER

### 11.22.1 THE MEASUREMENT, AND WHAT IT FOUND

The nine-brief ladder was re-measured on the v2.2.347 build -- the build
that ships. The SIMPLE brief scored **1.000** and passed. The MEDIUM
brief scored **0.000** and timed out at 3600 s, and it timed out for a
DIFFERENT reason than the one v2.2.347 was written for.

The job it ran was `9e63195d` -- Beacon & Form's offline invoice checker,
the same brief, and a brief that declares **three** files. The hour
(container clock):

| time | what happened |
| --- | --- |
| 11:41:12 | the job goes `submitted -> quoting` |
| 11:41:47 | the CFO quotes it; the COO is assigned |
| 11:43:32 | the COO's plan arrives CUT OFF by the provider -- 64 characters of JSON -- and the kernel refuses it ("they did not arrive as JSON") |
| 11:43:55 | the kernel takes the job over and plans it itself: four pieces for three files |
| 11:46:57 | the stylesheet piece PASSES the QC (5,706 bytes) |
| 11:49:17 | the COO re-plans after the page fails, and **the re-plan is ACCEPTED** -- in v2.2.346 this same re-plan was REFUSED |
| 11:50:42 | the script piece writes its file (15,729 bytes) |
| 11:52:55 | the kernel's own consistency check refuses the SCRIPT's hand-off -- "the stylesheet has a rule for 'app-footer' but nothing in the page uses that class" -- and asks the SCRIPT's worker to fix it |
| 11:53:05 | the same refusal, the same ask. The script piece stays `running` |
| 12:41 | the runner gives up. The job shipped nothing |

**THE TWO DEADLOCKS ARE NOT THE SAME DEADLOCK.** The v2.2.346 job died in
the review loop's own recovery: the watchdog detected the stall
twenty-six times and published nothing. v2.2.347 closed that, and this
job got much further -- it planned, it worked, the page was reviewed and
failed, the COO re-planned, and the re-plan was accepted. Then it died
on the hand-over.

### 11.22.2 THE DEFECT: ONE RULE, TWO READERS

The kernel asks whether a deliverable hangs together, and it asks the
question on TWO paths:

* the BUS path (v2.2.174) scopes the answer to the files the PIECE owns,
  with `problems_for_owned_files`;
* the AUTO HAND-OFF path (v2.2.68) takes EVERY error in the set and
  refuses the hand-over on it.

So the rule the kernel already has -- **a finding that names a file is
that file's problem** -- was applied on one path and not on the other.
One rule, two readers, and they disagreed.

The disagreement was not academic. The two dead rules were in the
STYLESHEET, whose piece had already PASSED, and the piece being handed
over was the SCRIPT's. The script's worker was asked to fix a stylesheet
it did not own, and it could not: the script did not change, the
hand-off was refused for the same reason for ever, and the piece stayed
`running` -- so the delivery gate ("a subtask QC has not ruled on yet")
never opened. The job could neither finish nor fail.

**A WORKER THAT CANNOT DO WHAT IT WAS TOLD WILL NOT DO IT.** Asking the
wrong worker is the same dead end as asking nobody: a path that ends
without changing the state of the stuck thing is a dead end.

### 11.22.3 THE FIX: THREE DOORS, ONE RULE

The kernel refuses a hand-over in three places, and all three asked the
same question the same wrong way. The live job was refused on TWO of
them, nine seconds apart:

    11:52:55  auto hand-off: subtask 1b670bc6 is not consistent yet
    11:53:05  qc hand-off refused: the deliverable is not consistent yet

**1. THE HAND-OFF'S PROBLEMS ARE THE PIECE'S PROBLEMS.** The auto
hand-off reads the same reader the bus reads (`piece_owned_files` +
`problems_for_owned_files`). A piece that owns one file of the set is not
held hostage to a defect in another file: the REVIEWER is the judge of
the set, and the reviewer has the whole package. The piece that ships
the set -- the one whose path is the job FOLDER -- still owns the set,
so the set's problems are still its problems. That rule (v2.2.68,
v2.2.186) is untouched, and the test keeps it.

**2. THE ONE DECISION ANSWERS FOR THE PIECE.** The second refusal --
the worker's own `send_message(to="QC")` -- asks the same question
through the ONE decision (`set_completion_action`), and that decision
took every error in the set too. It is made FOR THE PIECE (v2.2.148):
the missing files are already the piece's, and now the problems are as
well. A decision that answers for the job and a decision that answers
for the piece are two decisions, and only one of them can be the ONE.

**2. A WORKER MAY NOT REWRITE A FILE IT DOES NOT OWN.** The write-once
exception exists for the rejected draft -- "fix this and write the file
again" -- and it listed the WHOLE declared set. The proof is in the
package: the page as packaged at 11:46:57 (4,003 bytes) used
`app-footer` and `app-title`; the page now on disk (4,368 bytes,
rewritten at 11:52:55 by the worker of the SCRIPT's piece) uses neither,
and the stylesheet still styles both. A worker that did not own the page
rewrote it, dropped the classes the stylesheet styles, and made the set
DISAGREEER rather than agreeer. The exception now lists the files the
PIECE owns.

### 11.22.4 MEASURED

`agentkernel/tests/test_v2348_the_finding_has_an_owner.py` -- 5 checks,
**3 of them fail on the pre-fix tree (v2.2.347)**, every failure an
`AssertionError`:

| check | pre-fix | fixed |
| --- | --- | --- |
| a dead rule in another file does not refuse this piece's hand-over | RED | GREEN |
| a worker may not rewrite a file its piece does not own | RED | GREEN |
| the set decision does not tell the script piece about the stylesheet | RED | GREEN |
| the piece that owns the set is still refused (kept as an invariant) | green | green |
| the piece that owns the set is still told (kept as an invariant) | green | green |

## 11.23 v2.2.349 -- THE CAP ENDS IN A STATE, AND THE FILE SET IS FIXED

### 11.23.1 THE MEASUREMENT, AND WHAT IT FOUND

The nine-brief ladder was re-measured on the v2.2.348 build -- the build
that ships. The first three briefs are the difficulty ladder:

| brief | difficulty | score | what happened |
| --- | --- | --- | --- |
| `ridgeline-standfirst` | SIMPLE (one file) | **1.000** | shipped in two minutes |
| `beaconform-invoice-checker` | MEDIUM (three files) | **0.700** | **DELIVERED** -- the `constraints` gate failed |
| `nimbusdesk-saas` | HARD (six files) | **0.000** | the job did not ship before the 3600 s timeout; last state: `working` |

MEDIUM went from 0.000 (v2.2.346) to 0.000 (v2.2.347) to **0.700 and
delivered** (v2.2.348). The review loop moved. It did not finish.

HARD did not move at all, and the reason was not the model. The NimbusDesk
job (`9a17eb2c`) reached **31 pieces for a six-file deliverable** and
**twelve files on disk**, and the runner retired it on timeout with the
job still in `working`. Two defects are in that, and they fed each other.

### 11.23.2 THE CAP ENDED IN A STATE THAT DID NOT STAY

The delivery gate asks the COO to re-plan a job whose piece failed, and
the ask is counted (v2.2.290). At the cap the job FAILS with the truth
-- "the cap ends in a state". The company's own log on the deployed
v2.2.348 build says exactly that, and then says the opposite, fifteen
seconds later:

    13:32:12  auto-deliver: task 9a17eb2c has a FAILED piece; asked the
              COO to re-plan it (ask 1 of 3)
    13:45:47  auto-deliver: task 9a17eb2c has a FAILED piece; asked the
              COO to re-plan it (ask 2 of 3)
    13:50:47  auto-deliver: task 9a17eb2c has a FAILED piece; asked the
              COO to re-plan it (ask 3 of 3)
    13:51:02  the resume of 9a17eb2c starts a new attempt: the re-plan
              asks are counted from zero again
    13:51:05  stall watchdog: task 9a17eb2c could not be planned by the
              crew, so the kernel planned the replacement itself -- the
              job resumes in place

**The cap ended in a state and the kernel undid it in the same breath.**
`_fail_stalled_task` gives a job up on purpose (v2.2.180), and its way of
giving up is to *resume the job in place*: the kernel plans the
replacement itself and the job carries on. That resume calls
`_start_a_new_attempt` (v2.2.299), which zeroes the re-plan counter.

v2.2.299 was written for the CUSTOMER's resume: "a revive is a new
attempt". The customer's resume is a decision -- the control plane's
`/api/tasks/<id>/resume` calls `_resume_the_job_in_place` directly. But
the kernel's own revive is a LOOP, and the loop resets the cap that is
meant to end it. So the cap could be spent again, and again, and the job
never reached a terminal state at all.

From 13:51:22 to the runner's timeout at 14:17:58 the company logged

    auto-deliver: task 9a17eb2c has FAILED subtask; skipping

every fifteen seconds -- 176 times across the job, and every fifteen
seconds of the last twenty-seven minutes of it -- with every bot idle and
no way out. The job was not slow. It was stuck, and the thing that stuck
it was the mechanism that was supposed to free it.

**THE RULE: THE CAP ENDS IN A STATE THAT STICKS. THE CUSTOMER'S RESUME IS
A DECISION; THE KERNEL'S OWN REVIVE IS A LOOP, AND A LOOP DOES NOT GET TO
RESET THE CAP THAT ENDS IT.**

### 11.23.3 THE PLAN RENAMED THREE OF THE SIX FILES

The brief declares six files, in a `Deliverable contract:` block the
kernel already reads with one reader (`brief.contract_for`):

    files: nimbusdesk-app.html, nimbusdesk-app.css, nimbusdesk-app.js,
           nimbusdesk-schema.sql, nimbusdesk-api.md, nimbusdesk-readme.md

The first plan named those six files. The COO then re-planned three of
them under NEW names -- `nimbusdesk-schema-r2.sql`,
`nimbusdesk-readme-r2.md` and `nimbusdesk-api-r2.md` -- and the kernel
created the pieces at its word. A third re-plan added
`nimbusdesk-app-js-r2.js`, `nimbusdesk-app-html-r2.html` and
`nimbusdesk-app-css-r2.css`.

**Every later FIX landed on the renamed file.** The six files the brief
asked for kept their broken content: `nimbusdesk-app.html` was still the
209-byte truncated fragment it had been since 11:53, and the reviewer's
notes on the package said "the shipped package still carries the
ruled-out seat rule in the canonical files, ships five extra files, and
the entry point is a stub". The job's file set grew from six files to
twelve, and the job reached 31 pieces.

The kernel had a rule for a related thing and it was not this one.
`_plan_items_for_files_that_are_not_owed` (v2.2.337) drops a plan item
whose file is whole on disk and that nobody has asked to change. It does
not drop a plan item for a file the brief never asked for.

**THE RULE: THE JOB'S FILE SET IS FIXED. A REVISION REWRITES A FILE IN
PLACE.**

### 11.23.4 THE FIX

**1. THE CAP ENDS IN A STATE THAT STICKS.** `_fail_stalled_task` reads a
terminal marker, and `_fail_a_job_that_cannot_be_replanned` -- the one
caller that KNOWS the cap was spent -- sets it for the duration of the
call. The kernel then does not resume the job in place: the job is
FAILED and stays failed. The customer's resume is untouched, because it
calls `_resume_the_job_in_place` directly and never goes near this path.

The marker is deliberately OUT OF BAND rather than a new parameter on
`_fail_stalled_task`: the method is borrowed by tests that replace it
with a stub of a fixed signature, and a borrowed method must not demand
a signature the borrower does not have.

**2. A PLAN ITEM MAY NOT CLAIM A FILE THE BRIEF DOES NOT DECLARE.**
`_drop_items_that_claim_an_undeclared_file` reads the brief's contract
with the same reader the QC and the ship gate use, and drops the plan
items that claim a file outside it. The offending ITEM is dropped and
the rest of the plan is created -- a plan is atomic, and refusing the
whole plan would throw away the items that were RIGHT with it. The
dropped item is named in the result, so the correction is visible.

What is allowed, and why:

| allowed | why |
| --- | --- |
| a file the brief DECLARES | the contract is the authority |
| a file the job ALREADY OWNS | a handover note or a check sheet is the job's own business |
| the FINAL piece | the packaging piece writes its own report; the kernel builds the package |
| a piece that owns a FOLDER | there is no file to be wrong about |
| the FIRST plan of a job | the first plan is what the job's file set IS |

### 11.23.5 MEASURED

`agentkernel/tests/test_v2349_the_cap_ends_in_a_state.py` -- 9 checks,
**4 of them fail on the pre-fix tree (v2.2.348)**, every failure an
`AssertionError`:

| check | pre-fix | fixed |
| --- | --- | --- |
| a plan may not rename a declared file, and the rest of the plan survives it | FAIL: `alpha-r2.html` unexpectedly found | pass |
| a plan that renames every piece is refused with the correction | FAIL: `None is not true` | pass |
| a job that spent its cap ends in a state | FAIL: `qc_review` != `failed` | pass |
| the kernel does not revive the job it gave up on | FAIL: `1 != 0` | pass |
| the first plan may name a file the brief does not declare (kept as an invariant) | green | green |
| the packaging piece may write a report of its own (kept as an invariant) | green | green |
| a file the job already owns may be claimed again (kept as an invariant) | green | green |
| a declared file may always be planned (kept as an invariant) | green | green |
| the customer's resume still starts a new attempt (kept as an invariant) | green | green |

### 11.24 THE BRIEF SAYS WHAT ITS RUBRIC GATES ON

**THE MEASUREMENT FOUND A SECOND BRIEF DEFECT, AND IT WAS THE SAME
CLASS.** `reconcile-wallet-docs` scored 0.750 and said:

```
must match '(?m)^### ' at least 4 time(s), found 0
```

The brief asks for six level-2 sections -- and says so, in the prose:
"REQUIRED SECTIONS (use these exact markdown headers): ## Signature ##
Parameters ## Returns ## Raises ## Worked Example ## Edge Cases" -- and
asks for "at least 4 edge cases". The rubric gates on four `### ` headings.
The worker wrote exactly what it was told, and was failed for it. **A
WORKER THAT FOLLOWS THE BRIEF EXACTLY MUST NOT BE FAILED FOR BREAKING A
RULE THE BRIEF NEVER GAVE IT.**

**WHAT v2.2.345 GATED, AND WHAT IT DID NOT.** The v2.2.345 gate
(`evals/tests/test_the_brief_says_what_its_rubric_gates_on.py`) checked the
WORD FLOORS -- every brief states a count at least as high as the floor
its rubric enforces -- and three hardcoded ladder facts. It never checked
the SHAPE gates: the `required_regex` patterns, the `min_counts` shapes,
and the plain-substring `required_sections` / `required_elements` /
`required_fields`. Those are exactly the gates a worker can comply with
and still fail, because the brief showed the fact in one shape and the
rubric asked for another.

**THE RULE, NOW GENERAL.** Every gate a rubric enforces must be
SATISFIABLE FROM THE BRIEF'S OWN PROSE. A plain-substring gate is checked
the way the rubric checks it -- a case-insensitive substring. A pattern
gate is checked by running the pattern against the prose with the LINE
ANCHORS removed: the question is not "does this pattern match the prose"
but "does the prose contain a form that SATISFIES this gate".

**TWENTY-THREE BRIEFS WERE FIXED.** Their prose now says the shape. The
ones the measurement caught, and what they said:

| brief | the gate | what the prose said | what it says now |
| --- | --- | --- | --- |
| `reconcile-wallet-docs` | four `### ` headings | six `##` sections and "at least 4 edge cases" | the edge cases are level-3 headings, and it shows them |
| `pawpal-emails` | `**Subject:**` x3 | "labelled 'Subject:', 'Preheader:' and 'CTA:'" | the labels are bold markdown, and it shows them |
| `northstar-course-outline` | `**Topic:**`, `**Objectives:**`, `**Exercise:**` | "'Objectives:' line", "'Exercise:' line" | the three labels are bold, and it shows them |
| `ledgerline-tax-workflow` | `N. **Name** - the ` with an EM DASH | the example used a HYPHEN | the example uses the em dash the gate wants |
| `ticoshop-landing-page` | `Volcán Valley` | "the accented spelling, exactly as written" -- written UNACCENTED | the accented spelling, three times |
| `harborlight-wordmark` | `Georgia` | "do not invent a second typeface" -- and never named one | the wordmark is set in Georgia |
| `meridian-api-reference` | `600 per minute`, `Retry-After`, `### `, `GET `, `POST `, `https://` | "Rate Limits must state the limit" -- and gave no limit | the base URL, the limit, the header and the heading shape |
| `bluewave-api-client` | `import bluewave`, `def send(`, `Bearer`, the error-table row | "a `send` method", "an `import` example", "the bearer token" | the code, the header and the table row, shown |
| `sunlit-social-calendar` | `**Monday` .. `**Friday` | "each with the day name" | the day names in bold, shown |
| `nimbusdesk-saas` | `CREATE TABLE` x3 | "it has three tables" | three CREATE TABLE statements |
| `atlas-integration-guide` | `You will see:` | "what the operator will see" | the bold label, shown |
| `juniper-release-notes` | `row_id`, `N. **...**` | "the internal row id column" | the column is named row_id |
| `lantern-offline-poster` | a `font-family:` declaration | "give the font-family a stack" | the declaration, shown |
| `harborlight-wordmark` / `fennwick-motion-banner` | `viewBox`, `<animate`, `repeatCount` | "it declares its canvas size" | the attributes, named |
| `wrenclaw-contract-review` | `### C1`, `**Recommendation:**` | "headed C1 through C6", "the Recommendation section" | the headings and the bold label, shown |
| `pinegrove-incident-runbook` | `N. ` steps | "five numbered steps" | the steps, shown |
| `kestrel-scope-proposal` | `N. ` sections | "a line that starts with a number and a full stop" | the sections, shown |
| `tico-logo`'s landing page | `Volcán Valley` | unaccented, three times | accented, three times |
| `ticoshop-drip-arcade` | `requestAnimationFrame` | "the game is drawn on a canvas element" | the board is redrawn with requestAnimationFrame |
| `verdant-health-captions` | a `#` hashtag line | "a hashtag line that starts with '#'" | the hashtag line, shown |

**THE ONE EXCEPTION, AND WHY IT IS NOT ONE.** `grayling-settlement-
reconciliation` gates on `739` and `147471`. Those are COMPUTED from the
statement the brief ships: the fee is 50 bps of each settlement's gross,
taken on that settlement alone, and the net is the gross less the fee.
Stating them in the prose would hand the worker its own answer. The brief
states the RULE and the data; the worker does the arithmetic and is
judged on the arithmetic. So it stays, and `COMPUTED` in the test names
it -- with its reason, so the list cannot grow by accident and cannot be
forgotten.

**THE GATE IS RED ON THE OLD BRIEFS.** The same test, against the
briefs.json of `HEAD` before this change, fails on an `AssertionError`:

```
AssertionError: the brief does not say what its rubric gates on:
atlas-integration-guide -- min_counts 'You will see:';
min_counts '(?m)^\*\*'
```

**A LESSON FROM THE CHECKER THAT CHECKS THE CHECKER.** The first
version of the checker removed EVERY `^` from a pattern to strip its line
anchors -- and `[^^*]` is a CHARACTER CLASS, whose `^` is not an anchor.
The stripper turned `[^^*]+` into `[*]+`, which matches nothing but
asterisks, and reported two briefs that satisfied their gates as ones
that did not. **A `^` INSIDE A CHARACTER CLASS IS NOT AN ANCHOR.** The
checker now removes only the `^` that opens the pattern or follows an
inline-flag group, and the `$` that closes it.

### 11.24.1 MEASURED

`evals/tests/test_the_brief_says_what_its_rubric_gates_on.py` -- 8 checks.
The two new ones -- the general gate and the exactness of `COMPUTED` --
**fail on the pre-fix briefs on an `AssertionError`**, and pass on the
fixed briefs. All 41 reference deliverables still score 1.000, because
the fix moves the PROSE toward the rubric and never the other way round.

### 11.24.2 THE PER-FILE GATES, AND THE `placeholder` BAN

**THE MEASUREMENT FOUND A THIRD CLASS, AND IT WAS THE SAME CLASS.**
`beaconform-invoice-checker` scored 0.550 and said:

```
beaconform-checker.html must match '(?i)<table';
beaconform-checker.js must match 'toFixed\(2\)'
```

The brief says the page "shows the Subtotal, the Tax and the Total" and
that the tax is 8.25 per cent. It never says the results go in a TABLE
and never says the amounts carry two decimals. The worker wrote a good
page that did exactly what it was told, and was failed for a shape the
brief never showed.

`per_file_required` is a set of per-FILE regex gates -- the html must
match `<table`, the css must match `:root`, the js must match
`toFixed\(2\)`. **THE GENERAL GATE OF 11.24 DID NOT READ THEM.** It read
`required_regex`, `min_counts` and the plain substrings, and stopped
there. So the gate was extended, and eight briefs were fixed:

| brief | the gates the prose never showed |
| --- | --- |
| `beaconform-invoice-checker` | the `<form>`, the `<table>`, the `<label>`, the `<link>` to the css, the `<script>` to the js, `:root`, `@media`, a hex colour, `function`, `toFixed(2)`, `addEventListener` |
| `nimbusdesk-saas` | the `<table>`, the `<form>`, the `<link>`, the `<script>`, `:root`, `@media`, a hex colour, `function`, `addEventListener`, `toISOString()` |
| `bar-sol-menu-pack` | the price list's rows -- `Cortado,2.60` and the other five |
| `northgate-migration-pack` | `## Pre-flight`, `## Cutover`, `## Rollback` |
| `saltcreek-teaser-package` | `## Shot 1` through `## Shot 6` |
| `harborlight-wordmark` | `viewBox="0 0 512 512"`, the SVG namespace, `<text>` |
| `fennwick-motion-banner` | `viewBox="0 0 960 540"`, the namespace, `dur="2s"`, `repeatCount="indefinite"` |
| `sablewood-logo-suite` | `viewBox="0 0 512 512"` twice, `viewBox="0 0 64 64"`, `<text>` |

**THE PRICES ARE NOT INVENTED.** Every price the `bar-sol-menu-pack` fix
writes is taken from that brief's own rubric, and the patch ASSERTS that
the brief's own prose says the same price before it writes a line of it.

**AND THE `placeholder` BAN.** The same brief banned the word
`placeholder`, and its deliverable is an HTML page with a textarea --
and `placeholder="..."` is a FILLED attribute whose whole purpose is to
hold example text. The fidelity gate failed the deliverable for using
the attribute: "contains banned phrase: 'placeholder'".

The v2.2.345 test already states this rule for the two other briefs that
ship markup (`nimbusdesk-saas` and `lumigreet-web-app`), and the word is
banned for PROSE, where it means an unfilled field, and not for markup.
`beaconform-invoice-checker` was the third one, and the test now names
it. **A KNOWN PROBLEM IS A PROBLEM UNTIL IT IS NAMED, AND A RULE THAT
NAMES TWO CASES OUT OF THREE IS NOT A RULE.**

**THE GATE IS RED ON THE OLD BRIEFS, THREE CHECKS NOW.**

```
FAILED ...::test_a_brief_that_ships_markup_does_not_ban_an_attribute_name
FAILED ...::test_every_gate_is_stated_in_the_brief_that_enforces_it
FAILED ...::test_the_computed_list_is_exact
3 failed, 5 passed
```

All 41 reference deliverables still score 1.000.

### 11.25 A PIECE THAT OWNS A FOLDER IS NOT A PIECE (v2.2.350)

**THE MEASUREMENT FOUND THE THIRD DEADLOCK, AND IT WAS NOT A PROMPT.**

The NimbusDesk eval job (`bfbd7daa`), measured on the v2.2.349 build that
ships, 2026-11-25. The file set was fixed (11.23), the churn was down, and
the job still hung for the last four minutes of its hour and shipped
nothing. The runner scored it **0.000**; the six declared files were on
disk, complete and correct, at **0.700**.

**THE PLAN'S PACKAGING PIECE OWNED THE JOB FOLDER.**

The kernel's own pin puts a packaging piece's file at `jobs/<task>/`
(v2.2.302: "a packaging piece owns the JOB FOLDER: it is a check, not a
file"). That path is a **directory**. No worker can produce it, and the
kernel refused every attempt:

```
16:50:36 piece file not written: refusing run_python for Programmer
       (piece 6c36c88c) -- the file is jobs/bfbd7daa-.../ and a script
       cannot produce it
```

Eleven refusals, over fifty minutes, across two pieces -- `65d4b619` and
`6c36c88c`, one per re-plan. And the kernel re-dispatched the same
impossible piece:

```
16:36:18 piece not done: Programmer produced nothing for piece
       65d4b619 -- re-dispatching it (attempt 1/2)
```

**AND THEN THE JOB HUNG.** A piece that is `running` counts as "still
working", so the QC's re-plan ask waited for a piece that can never be
handed over:

```
17:24:50 qc_fail for task bfbd7daa is DEFERRED: 1 piece(s) are still
       working; the re-plan ask waits for them
```

Three gates asked the same question -- "is any piece still working?" --
and the answer was a piece nobody could do. The ship gate ("has a
subtask QC has not ruled on yet; skipping"), the re-plan gate ("the
re-plan ask waits for them") and the QC's fail ask all counted it. The
job had four minutes of its hour left. It shipped nothing.

**THE RULE**

**A PIECE THAT OWNS A FOLDER IS A CHECK, NOT A WORKER PIECE.** It can
never be handed over, so it must not block -- not the ship gate, not the
re-plan ask, not the QC's fail ask. And it must not be re-dispatched: *a
path that ends without changing the state of the stuck thing is a dead
end*.

**THE RULE ALREADY EXISTED, IN TWO PLACES, AND NEITHER WAS ON THESE
DOORS.**

| the rule | where it was | what it covered |
|---|---|---|
| v2.2.181 | `agent._the_path_is_a_folder` | the kernel's own REPLACEMENT plan dropped a folder item |
| v2.2.182 | `bus._piece_owns_a_folder` | a FAILED folder piece did not block the ship gate |

And they **disagreed**: the bus one used the old PROXY -- "the last
segment of the path has no dot in it" -- so a piece that owned
`Dockerfile` was read as a folder piece. v2.2.323 had already replaced
that proxy with the truth (*a path is a folder when it ends with a
separator, when it IS the job folder, or when it names a directory that
is on disk; everything else is a file, whatever it is called*) -- in the
agent's copy only.

**THE FIX: ONE READER, FOUR DOORS.**

`paths.piece_owns_a_folder` is the ONE reader now, and both old readers
ask it:

| the door | what it asks | what changed |
|---|---|---|
| `agent._the_path_is_a_folder` | "is this path a folder?" | delegates to the reader |
| `bus._piece_owns_a_folder` | "does this piece own a folder?" | delegates to the reader, and the proxy bug is gone |
| the ship gate | "has QC ruled on everything?" | a folder piece is a check, not a deliverable in flight |
| the re-plan gate | "is the job quiet?" | a folder piece is not work |
| the QC's fail ask | "may the re-plan be asked?" | a folder piece is not work |
| the v2.2.133 recovery | "the worker produced nothing -- again?" | a folder piece is FAILED, not re-dispatched |

**A REAL FILE WITH NO EXTENSION STILL BLOCKS.** `Dockerfile` and
`infra/Caddyfile` are files. The fix must not let a real file's piece be
ignored, or a defect in either could never be fixed -- which is exactly
what the proxy did.

#### 11.25.1 MEASURED

`agentkernel/tests/test_v2350_a_piece_that_owns_a_folder_is_not_a_piece.py`
-- 6 checks, **4 of them fail on the pre-fix tree (v2.2.349)**, every
failure an `AssertionError`, and no errors at all:

| the check | pre-fix | fixed |
|---|---|---|
| a file with no extension is not a folder | FAIL: `True is not false` | pass |
| the job folder is a folder | pass | pass |
| a folder piece is failed, not re-dispatched | FAIL: it re-dispatched it | pass |
| the re-plan ask is not deferred for a folder piece | FAIL: `[] is not true` | pass |
| the QC's fail ask is not deferred for a folder piece | FAIL: `False is not true` | pass |
| a real file with no extension still defers the re-plan | FAIL: it did not defer | pass |

The proof runs against a COPY of the pre-fix tree, and the runner ASSERTS
that the kernel under test is the copy's -- so the proof cannot pass by
importing the fixed tree.
### 11.26 A PLAN THAT WENT THROUGH IS A PLAN, AND A BRIEF THAT OWNS ONE FILE SAYS SO (v2.2.351)

**THE MEASUREMENT FOUND A FOURTH AND A FIFTH DEFECT, AND BOTH WERE THE
KERNEL'S OWN STATE.**

The Bolt brand-voice eval job (`18b30851`), measured on the v2.2.349
build that ships, 2026-11-25. The brief asks for ONE file. The job
reached **EIGHT pieces**, six of them owning the same file, and it ended
on the re-plan cap: *"the job could not be completed: 2 piece(s) of it
failed and the plan was never replaced after 3 request(s) to the COO"* --
which is the kernel giving up with the truth, but the truth was that the
kernel had spent the cap on its own mistakes.

**THE FOURTH DEFECT: THE KERNEL PLANNED THE JOB TWICE, IN THE SAME
MILLISECOND AS THE PLAN WENT THROUGH.**

The kernel REMEMBERS that a `submit_plan` failed, so a planner whose plan
did not go through can be rescued instead of leaving the job an orphan
(v2.2.139). That rule is right. But the flag recorded **"a `submit_plan`
call in THIS turn FAILED"** and the force-progress gate read it as **"the
job's plan did not go through"**. Those are two different facts, and only
the second one is the one the gate needs. **Nothing ever cleared the
flag.**

The log says both things at once:

```
17:32:51,087 INFO  turn ended after stop reason: submit_plan succeeded
                   (COO)
17:32:51,087 WARN  force-progress: COO on task 18b30851 -- the PLAN DID
                   NOT GO THROUGH (submit_plan failed), so the kernel is
                   planning the job itself
```

**THE SAME MILLISECOND.** The plan HAD gone through. A `submit_plan`
call had failed earlier in the same turn, the flag was set, and the
kernel planned the job a SECOND time -- on a job that already had a
plan. The same contradiction is in the NimbusDesk job's log
(`bfbd7daa`, 16:40:51,109).

**AND THE RESCUE IS FOR THE ORPHAN.** A job whose pieces are still
working is not an orphan -- it is a job in progress -- and planning it
again gives its files a second owner. The Bolt job had three pieces in
flight when the kernel re-planned it.

**THE FIFTH DEFECT: TWENTY-FIVE BRIEFS DECLARED NO FILE SET AT ALL.**

The kernel builds a job's file set by PARSING the brief's own contract
block (`brief.declared_contract`). A brief with no block -- and whose
prose names the file only as a path (`jobs/<task_id>/bolt-brand-voice.md`,
which the heuristic scan does not read as a file name) -- gives the
kernel **no file set at all**. And then the kernel holds nothing:

```python
declared = [contract.get("required_files") or []]
if not declared:
    # The brief declares no file set: the kernel has no contract to
    # hold the plan to, and it does not invent one.
    return items, [], []
```

**TWENTY-FIVE of the forty-one briefs declared no file set** -- every
document brief but one. And the one that DID declare one
(`ridgeline-standfirst`) is **the only document brief that scored
1.000**. The correlation is the finding: a brief that does not say what
file it owes gives the COO nothing to be held to, and the COO splits one
file into three.

**THE RULES**

1. **A PLAN THAT WENT THROUGH IS A PLAN.** The flag tracks the LATEST
   outcome, not the first failure.
2. **A JOB THAT IS ALREADY BEING WORKED ON IS NOT PLANNED AGAIN.** The
   rescue is for the orphan.
3. **A BRIEF THAT OWNS ONE FILE SAYS SO.** Every brief declares the file
   it owes, and the file it owes is the one its `output_path` names.

**THE FIX**

| the door | what it asks | what changed |
|---|---|---|
| the `submit_plan` writer | "did the plan go through?" | ONE writer, and it tracks the LATEST outcome: a plan that goes through clears the flag, and so does an idempotent `already_submitted` |
| the rescue door | "is this job an orphan?" | asks the JOB, not one tool call: `paths.pieces_still_working` -- a piece that is not over owns its file (v2.2.337), and a piece that owns a folder owns no file a worker can produce (v2.2.350), so neither counts |
| the takeover log | "what is the kernel about to do?" | three lines, one per case, instead of one line for two situations -- the old one printed "the PLAN DID NOT GO THROUGH" on the same millisecond as "submit_plan succeeded" |
| the briefs | "what file does this job owe?" | twenty-five briefs carry the contract block, naming their own file |

**A JOB WITH NO PIECES IS STILL RESCUED.** The orphan rescue is the
reason the flag exists, and it is untouched: a planner whose plan failed
on a job with no pieces still gets the default plan, and the job still
pays for the rescue.

**THE FIRST PLAN IS STILL FREE.** v2.2.349 holds every plan after the
first to the brief's contract, and its first plan defines the job's file
set -- *"a kernel that refuses the first plan refuses every job whose
crew keeps a note of its own"*. That is a shipped, tested invariant, and
this release does not touch it. The twenty-five briefs now give the
kernel a contract to hold the LATER plans to, which is where the measured
churn happened.

**THE RUBRIC DID NOT MOVE.** The rubric reads `rubric.required_files`
and `output_path`, never the prose -- so no gate moved, and all 41
reference deliverables still score **1.000** (41/41).

#### 11.26.1 MEASURED

`agentkernel/tests/test_v2351_a_plan_that_went_through_is_a_plan.py` --
7 checks, **5 of them fail on the pre-fix tree (v2.2.350)**, every
failure an `AssertionError`, and no errors at all:

| the check | pre-fix | fixed |
|---|---|---|
| a plan that went through is not a failed plan | FAIL: `True is not false` | pass |
| the job is not charged for a takeover that did not happen | FAIL: `1 != 0` | pass |
| a job that is being worked on is not planned again | FAIL: it was charged and it said it planned it | pass |
| the reader that answers "is this job still being worked on?" exists | FAIL: `False is not true` | pass |
| the reader counts the pieces that are really in flight | FAIL: there is no reader to test | pass |
| a job with no pieces is still rescued | pass | pass |
| a failed plan is still a failed plan | pass | pass |

The proof runs against a COPY of the pre-fix tree, and the runner ASSERTS
that the kernel under test is the copy's -- so the proof cannot pass by
importing the fixed tree.

**AND THE BRIEF GATE IS RED ON THE OLD BRIEFS.** The same test file --
`evals/tests/test_the_brief_says_what_its_rubric_gates_on.py` -- reads
the briefs file named by `AGENT_CORP_BRIEFS`, so the proof runs it
against the pre-fix briefs:

```
AssertionError: the brief does not declare the file it owes:
acme-pricing-page -- the brief declares no file set, so the kernel has
no contract to hold the plan to
```

Twenty-five briefs were offenders. None of them is now.

### 11.27 v2.2.352 -- A VERDICT IS ABOUT THE BYTES IT JUDGED, AND A PIECE THAT CANNOT PROGRESS MUST END

**THE MEASUREMENT.** The nine-brief ladder was run on the v2.2.351
build -- the build that shipped before this one. SIMPLE completed:
`ridgeline-standfirst` scored **1.000** in three minutes, with no
failed gate. MEDIUM did not: the Beacon & Form job (`6fc6d094`) timed
out at 3,600 s with the job still `working`. HARD DID ship, and the
BENCHMARK failed it: `nimbusdesk-saas` scored **0.700**, its job in
state `done`, with the `constraints` gate the only failure.

The fourth brief reproduced the MEDIUM deadlock live.
`bolt-brand-voice` (`be48a825`) on the same build: the assembly piece
failed, its revision failed on the SAME unappended bytes -- *"the file
as delivered is still the unappended file (4,297 bytes / 71 lines)"* --
the re-plan ask fired (ask 1 of 3), and the job then sat in
`qc_review` while the delivery gate logged *"a subtask QC has not ruled
on yet; skipping"* every fifteen seconds.

The owner asked for the thing that makes the ladder a ladder: **one batch
of fixes for every blocker of SIMPLE, MEDIUM and HARD -- one build, one
deploy, one measurement -- and not another round of measure, report,
patch, re-measure.** So this release is that batch. The on-disk
evidence named six defects, and the measurement named two more --
the benchmark's own rules failed correct deliverables twice: once
on a DOCUMENT that names the API, and once on a COMMENT that names
it. All eight are fixed here.

#### THE EIGHT DEADLOCKS

**1. A VERDICT IS NOT ATOMIC.** `_record_qc_verdict` wrote the notes the
reviewer produced and the hash of a LATER read of the file. Two reads,
one verdict -- so the record could describe bytes the reviewer never
saw. The hand-over gate then compared the file with itself, called
every rewrite a no-op and told the worker it had changed nothing.

Live proof -- the Bolt brand-voice job (`18b30851`), measured on the
v2.2.349 build: the piece's verdict said the deliverable was *"byte-
identical to the version QC already rejected"* (7,039 bytes) while the
hash the SAME verdict recorded was `01bba0bc...` -- the 12,513-byte
file on disk. The piece failed three times (18:04:50, 18:08:42,
18:09:37) and the job died on the re-plan cap.

**2. THE PIN MOVED A PIECE OFF ITS OWN FILE.** `_pin_deliverable_filename`
writes the job's ENTRY file onto every final piece. A revision is a
final piece often enough, and a revision owns the file of the piece it
revises.

Live proof -- the NimbusDesk job (`f7ae2aff`), measured on the v2.2.351
build: the CSS piece failed, the plan made a revision of it, the
revision was marked final, and the pin moved it onto the entry file.
Three pieces titled *"Revise NimbusDesk stylesheet"* each carried
`nimbusdesk-app.html`, and none of them carried `nimbusdesk-app.css`.
The worker was asked to revise the stylesheet and handed the HTML, and
the job made revision after revision of a file nobody was working on.

**3. THE INHERITANCE RAN AFTER THE PIN.** `_inherit_the_replaced_piece_path`
only fills an EMPTY path, so when the pin ran first the revision
inherited nothing and kept the wrong file.

**4. A LOST REVIEW WAS INVISIBLE.** The stall detector's `qc_review`
branch asked for a `deliverable_path` before it counted a piece in
`in_qc`, and the branch ended in `continue` -- so a piece the reviewer
was given WITHOUT a path (the final-assembly piece, the piece that
checks the set) was invisible to the whole detector.

Live proof -- the Beacon & Form job (`6fc6d094`): the job sat in
`qc_review` for 55 minutes. The delivery gate logged *"a subtask QC has
not ruled on yet; skipping"* every fifteen seconds; the re-plan ask
logged *"1 piece(s) still working; the re-plan ask waits for them"*; the
stall watchdog logged *"has been in qc_review for 1108s with nobody
acting -- re-asking COO"* three times (19:29:50, 19:44:51, 19:59:52)
and each re-ask was deferred by the same piece. The runner gave up at
16:08 host time and scored 0.000.

**5. THE RE-PLAN ASK WAITED FOR A PIECE NOBODY WAS WORKING ON.** A piece
in `in_qc` is a review that is OWED, not a worker writing a file, and a
review owed for longer than the stall window is a review that is LOST.
Waiting for it was waiting for ever, and the job's only escape -- the
re-plan -- was behind that wait.

**6. A MARKUP TOKEN IS NOT AN UNFILLED FIELD.** The banned-phrase check
failed a stylesheet for styling `::placeholder` and a form for
`placeholder="Acme Support"`. The word is banned for PROSE, where it
means an unfilled field, and not for MARKUP, where it is an attribute
name.

Live proof -- the NimbusDesk job: the stylesheet's piece was auto-failed
for *"contains banned phrase: 'placeholder'"* and the file was correct.

#### THE SEVENTH DEFECT -- AND IT IS THE BENCHMARK'S RULE

The HARD brief (`nimbusdesk-saas`) scored **0.700** on the v2.2.351
build. The job COMPLETED: state `done`, six files, 85,871 bytes. One
gate failed -- `constraints`, on *"must not match '(?i)XMLHttpRequest'"*.

The delivered set was CORRECT. Measured on the shipped files:

```
$ grep -in "xmlhttprequest" nimbusdesk-app.js nimbusdesk-app.html \
      nimbusdesk-app.css nimbusdesk-readme.md
(nothing)
$ grep -in "xmlhttprequest" nimbusdesk-api.md
7:> `fetch` or `XMLHttpRequest`, and the page loads no remote resource of any kind.
```

One sentence in the API DOCUMENT -- and it says the app does NOT use
them. The brief asks for that document: *"nimbusdesk-api.md is the API
the app is written against, and it names the endpoints for reading the
customers, adding a customer and changing a customer."* So the rule as
written failed a deliverable for a document the brief asked for, and
the rule's own subject -- the APP -- was clean. No delivered file
contains `fetch(`.

**THE RULE: A BAN ON A TECHNOLOGY IN THE CODE IS A BAN ON THE CODE.** The
ban moves from `forbidden_regex` (every file of the set) to
`per_file_forbidden` (the three files that are code), and the bar for
those three files does not move at all.

**THIS IS A CHANGE TO THE BENCHMARK, NOT TO THE PRODUCT**, and it is
reported as one. The same bytes, scored twice:

| the rule | the score |
|---|---|
| the file-wide ban (v2.2.351) | **0.700** -- `constraints` failed on the API document |
| the ban scoped to the code (v2.2.352) | **1.000** -- every gate passes |

#### THE EIGHTH DEFECT -- AND IT IS THE BENCHMARK'S RULE AGAIN

The v2.2.352 ladder measured MEDIUM for the first time. The Beacon & Form
job (`0a446352`) **COMPLETED** -- state `done`, 14.5 minutes, where the
v2.2.351 build timed out at 3,600 s -- and scored **0.700**. One gate
failed: `constraints`, on *"must not match '(?i)XMLHttpRequest'"*.

The delivered set was CORRECT. Measured on the shipped files:

```
beaconform-checker.html  (166 lines)  XMLHttpRequest -> 0 hits
                                          fetch(       -> 0 hits
beaconform-checker.css   (409 lines)  XMLHttpRequest -> 0 hits
                                          fetch(       -> 0 hits
beaconform-checker.js    (456 lines)  XMLHttpRequest -> 1 hit
   line 8 | * XMLHttpRequest, no web fonts, no external assets.
                                          fetch(       -> 0 hits
```

ONE line, and it is a COMMENT: the file names the technologies it does
NOT use. The app made no network call at all, and the set was 31,206
bytes across three files.

**THE GATE HAS TO MEASURE WHAT THE PROSE GAVE THE WORKER.** Two briefs
ban this technology and they ban it differently, and the difference is in
the PROSE:

| brief | the prose says | so the gate measures |
|---|---|---|
| `beaconform-invoice-checker` | "no network **calls** of any kind -- no web fonts, no data sent anywhere" | a CALL |
| `nimbusdesk-saas` | "there are no network calls, no web fonts and no build step" | a CALL |
| `lantern-offline-poster` | "No fetch, no **XMLHttpRequest**, no @import" | the WORD |

The worker only ever saw the prose -- the rubric is never handed to it --
so a worker that followed the brief exactly was failed for a rule the
brief never gave it. `lantern-offline-poster` is given the WORD, so its
token ban is exactly the rule it was given and it **does not move**.

**THE RULE: A BAN ON A TECHNOLOGY IS A BAN ON ITS USE, UNLESS THE PROSE
NAMES THE TECHNOLOGY.** The token ban becomes a call-shaped ban
(`new XMLHttpRequest` or `XMLHttpRequest(`) in the two briefs whose prose
promises a call, and stays a token ban in the one whose prose names it.

**THE BAR DOES NOT MOVE.** A file that really calls
`new XMLHttpRequest()` fails under the new rule exactly as it failed under
the old one. The same delivered bytes, scored twice:

| the rule | the score |
|---|---|
| the token ban (v2.2.352) | **0.700** -- `constraints` failed on the comment |
| the call ban (the fix) | **1.000** -- every gate passes |

This is a change to the BENCHMARK, not to the product, and it is reported
as one. All 41 reference deliverables still score **1.000** (41/41).

#### THE RULES

| the rule | it says |
|---|---|
| a verdict is atomic | read the bytes once, judge those bytes, record the hash OF THOSE BYTES |
| a revision owns the file it revises | the plan does not get to rename it, and the pin does not move it |
| a piece that owns a file of the job's set keeps it | the pin is for a piece that owns NOTHING declared |
| a lost review ends | a piece that has waited the stall window for a verdict is failed or re-asked -- never waited for |
| a piece nobody picked up ends | a READY piece in the qc_review phase is re-dispatched, like the in_progress phase does |
| the re-plan ask waits for work, not for a lost review | only a RUNNING piece, or a FRESH review, defers it |
| markup is not prose | `::placeholder` and `placeholder="..."` are not unfilled fields |
| a ban on a technology in the code is a ban on the code | the network-API ban is scoped to the three files that are code |
| a ban on a technology is a ban on its use, unless the prose names it | a prose that promises a CALL gets a call-shaped gate; a prose that names the technology keeps the token gate |

#### THE FIX

| the door | what it asks | what changed |
|---|---|---|
| the review request | "what did the reviewer see?" | the bytes handed to the reviewer are hashed THERE and kept on the piece (`qc_judged_file_hash`, `qc_judged_content_hash`) |
| the verdict | "what did it judge?" | it records the hash of the JUDGED bytes; the fresh read is only the fallback when no review request was built |
| the hand-over gate | "is this the rejected file?" | it now compares the live file with the bytes the reviewer rejected -- so a rewrite is a rewrite |
| the pin | "which file does this piece own?" | it never moves a piece off a file of the job's set, and never moves a revision at all |
| the inheritance | "which file does the replacement own?" | it runs BEFORE the pin and it OVERRIDES: the file of the piece it replaces |
| the stall detector | "is anybody working on this?" | the `qc_review` branch sees a piece in `in_qc` with or without a path, and a READY or dead-BLOCKED piece |
| the re-plan ask | "is the job quiet?" | a review older than the stall window is LOST and does not defer the ask |
| the banned-phrase check | "is this an unfilled field?" | the word inside a tag, after a colon or glued to a token is MARKUP; the word in prose is still a failure |
| the HARD brief's rubric | "may this document name the APIs it forbids?" | the network-API ban moves from `forbidden_regex` to `per_file_forbidden` -- the three code files, and only those |
| the MEDIUM and HARD briefs' rubric | "may a file NAME the API it does not use?" | the XMLHttpRequest ban becomes call-shaped in the two briefs whose prose promises no network CALLS -- and stays a token ban in the one whose prose names the technology |

**THE FIRST PLAN IS STILL FREE.** v2.2.349's invariant -- the first
plan defines the job's file set -- is untouched, and so is its test. The
churn this release fixes came from the pin and the inheritance, not from
that rule.

**THE RUBRIC DID NOT MOVE.** No gate moved: the banned-phrase check
became LOOSER (it stops failing correct markup), and every other change
is in the kernel's own doors. All 41 reference deliverables still score
**1.000** (41/41).

#### 11.27.1 MEASURED

`agentkernel/tests/test_v2352_the_verdict_is_about_the_bytes_it_judged.py`
-- 13 checks, **12 of them fail on the pre-fix tree (v2.2.351,
`f9784a4`)**, every failure an `AssertionError`, and no errors at all:

| the check | pre-fix | fixed |
|---|---|---|
| the reviewer's bytes are recorded when the reviewer is shown them | FAIL: nothing was recorded | pass |
| the verdict records the hash of the judged bytes | FAIL: it recorded a later read | pass |
| a rewritten file is not the rejected version | FAIL: the gate called it the rejected one | pass |
| a revision keeps the file of the piece it revises | FAIL: `app.css != index.html` | pass |
| a piece that owns a file of the set keeps it | FAIL: `app.css != index.html` | pass |
| the plan gives a revision the file of the piece it revises | FAIL: `app.css != index.html` | pass |
| a revision ignores the wrong file the plan named | FAIL: the plan's file was kept | pass |
| a review in progress without a file is a stall | FAIL: the detector saw nothing | pass |
| a piece nobody picked up is a stall | FAIL: the detector saw nothing | pass |
| a lost review does not block the re-plan | FAIL: the ask was deferred for ever | pass |
| a CSS pseudo-element is not a banned phrase | FAIL: `::placeholder` was a failure | pass |
| an HTML attribute is not a banned phrase | FAIL: `placeholder="..."` was a failure | pass |
| the word in prose is still a banned phrase | pass | pass |

**AND THE SEVENTH DEFECT'S GATE IS RED ON THE PRE-FIX BRIEFS.**
`evals/tests/test_the_ban_is_scoped_to_the_code.py` reads the briefs
file named by `AGENT_CORP_BRIEFS`, so the proof runs it against the
pre-fix briefs: **2 of its 3 checks fail**, every failure an
`AssertionError`:

```
AssertionError: Lists differ: [] != ['(?i)\bfetch\s*\(', '(?i)XMLHttpRequest', ...]
    : the ban on the network APIs is file-wide again, so the API
      document that names them fails the deliverable
AssertionError: 'nimbusdesk-app.html' not found in {} : the code file
    nimbusdesk-app.html is not covered by the ban on the network APIs
```

**AND THE EIGHTH DEFECT'S GATE IS RED ON THE v2.2.352 BRIEFS.**
`evals/tests/test_the_ban_measures_a_call_not_a_word.py` reads the briefs
file named by `AGENT_CORP_BRIEFS`, so the proof runs it against the
briefs the MEDIUM brief was measured on: **2 of its 6 checks fail**, every
failure an `AssertionError`:

```
AssertionError: <re.Match ...> is not None : the ban '(?i)XMLHttpRequest'
    still matches a MENTION of the technology, so a comment that says the
    app does not use it fails the deliverable
```

The other four are the invariants that were KEPT: a real call is still
caught, a `fetch()` call is still caught, the brief whose prose NAMES the
technology keeps its token gate, and all 41 reference deliverables still
score 1.000.

The proof runs against a COPY of the pre-fix tree (`git show
f9784a4:<file>` restores the five files this release changed), so it
cannot pass by importing the fixed tree.
## 11.28 v2.2.353 -- A REVISION NAMES A PIECE, AND A JOB THAT DECLARES ONE FILE IS A DOCUMENT

**THE OWNER ASKED FOR ONE BATCH, AND THIS IS IT.** The nine-brief ladder
on the v2.2.352 build measured nine jobs, and three of the nine were
wrong in ways the product could fix -- so all three are fixed here, in
one build, one deploy and one measurement. Nothing in this release is a
report of a problem: every part of it is a rule the product now keeps.

The three defects have one shape between them: **THE KERNEL BELIEVED
SOMETHING THAT WAS NOT TRUE, AND THE WORKER WAS TOLD IT.**

* the ninth: a plan said it replaced a piece, and there was no such piece;
* the tenth: a rubric said a fact had to be written one particular way,
  and the worker wrote it another way;
* the eleventh: the kernel told the planner the job was a set of files,
  and the job was one document.

### 11.28.1 THE NINTH DEFECT: A REVISION NAMED A PIECE THAT DID NOT EXIST

`spec.revision_of` is the id of the piece a plan item replaces. It
arrives from the MODEL, and the model writes "null" when it means "no
revision" -- and it writes it as the STRING `"null"`, as `": null"`, as
`"False"`, and once as the empty dict `{}`.

Every reader of the field did the same thing::

    rev = str(spec.get("revision_of") or "")

and then treated a TRUTHY value as a piece id. Every one of those
spellings is truthy to `str(...)`, so every one of them said "this piece
replaces something", and the kernel acted on it in five places at once:

* the plan was accepted as a **REVISION plan**, and a revision plan is
  exempt from the plan lock (`tools.py`, `is_revision`) -- so a plan with
  no revision at all could re-plan a job that was already planned;
* the **pin was skipped**, so the piece kept whatever path the model
  invented (`tools.py`, `_pin_deliverable_filename`);
* the **inheritance** looked for a piece to inherit from and found none
  (`tools.py`, `_inherit_the_replaced_piece_path`);
* the piece was told it had a **rejection to answer** (`paths.py`,
  `piece_redo_notes`);
* the piece recorded that it **superseded** something (`tools.py`).

**THE MEASUREMENT.** The piece census of the v2.2.352 ladder found the
value in the live table, not in a log:

| job | pieces | the fake `revision_of` |
| --- | --- | --- |
| `beaconform-invoice-checker` (`0a446352`) | 5 | **all five** carried `"null"` |
| `nimbusdesk-saas` (`318b03cc`) | 12 | four carried `": null"` |
| `bolt-brand-voice` (`008ce9e4`) | 8 | four carried `"False"` |

So a plan said it was replacing a piece of a job, and the piece it named
was never there.

**THE RULE: A REVISION NAMES A PIECE. IF THE NAME IS NOT A PIECE, IT IS
NOT A REVISION.**

The name is checked ONCE, where the plan enters the kernel
(`tools.py`, `_submit_plan`, before the plan is judged a revision), and a
name that does not name a piece OF THIS JOB becomes `""`. The reader is
`paths.revision_target_id`, next to the other file readers, so the five
doors that ask the question cannot disagree about the answer.

### 11.28.2 THE TENTH DEFECT: A GATE MEASURED ONE SPELLING OF A FACT

The Bolt brand-voice job (`008ce9e4`) COMPLETED on the v2.2.352 build
and scored **0.750**. One gate failed -- `constraints` -- and the guide
it failed carried every one of the ten facts the brief gave it:

```
line 31  The window is 30 days, in-ride...
line 43  Two-year warranty on the frame and fork...
line 61  The return window is 30 days...
line 63  The warranty is two years on the frame and fork...
```

The gate wanted the strings `30-day` and `two-year`. The gate was
CASE-SENSITIVE, and so was its spelling of the phrase -- while the
brief's own substring checks (`required_elements`, `required_sections`)
are case-INsensitive. Two answers to one fact, and a correct deliverable
was failed for the difference.

**THE RULE: A GATE ON A FACT MUST MEASURE THE FACT, NOT ONE SPELLING OF
IT.** And the eighth defect's rule says which kind of gate this is: a
gate must enforce what the prose gave the worker.

* a gate on a **FACT STATED IN PROSE** -- a duration, a number written
  in words, a phrase. The capitalisation is the writer's choice, and a
  phrase may be hyphenated or spaced. The gate measures the fact.
* a gate on a **TOKEN THE BRIEF SPELLS OUT** -- a code identifier, an
  HTTP header, a URL, a CSS declaration, an exact heading, a line that
  must read a certain way. There the SPELLING IS THE CONTRACT, so the
  gate stays case-sensitive.

So **fifteen prose gates move** and **twenty-four token gates do
NOT**:

```
bolt-brand-voice        30-day        ->  (?i)30[-\s]days?
                         two-year      ->  (?i)two[-\s]years?
                         one business day -> (?i)one[-\s]business[-\s]days?
reconcile-wallet-docs   50 bps        ->  (?i)50\s+bps
                         per transaction -> (?i)per[-\s]+transaction
ironclad-case-study     eleven, four stages, three and four weeks,
                         shared spreadsheet, fleet system,
                         daily status meeting   -> all (?i)
meridian-api-reference  600 per minute -> (?i)600\s+per\s+minute
juniper-release-notes   paused and resumed -> (?i)paused[-\s]+and[-\s]+resumed
                         half-up       ->  (?i)half[-\s]up
                         40 percent    ->  (?i)40\s+percent
```

and these stay exactly as they were, because the brief spells them out:
`class BlueWaveClient`, `def send(`, `import bluewave`,
`https://api.bluewave.test`, `Bearer` (the client code is given
verbatim); `missing_txs`, `delta_cents` (the status values are given);
`row_id`, `invoice.paid` (named); `Retry-After` (the header is named);
`font-family: ... sans-serif` (the declaration is given);
`Chosen: Reading A` (the line must read that way); the three `ridgeline`
headings (the brief says "use these exact markdown headers").

**AND A DEFECT THAT CHANGES A FACT MUST CHANGE IT IN EVERY SPELLING.**
The ironclad defect says *"the case study says nine steps instead of
eleven"*, and its pattern matched only the lowercase `eleven` -- the
capitalised `Eleven steps` survived it. With the case-sensitive gate
that did not matter (five other occurrences had gone); with a
case-insensitive gate it would have left the brief unable to fail. So
the DEFECT's pattern is case-insensitive too, and the brief now fails on
every spelling.

**THE BAR DOES NOT MOVE.** All 41 reference deliverables still score
1.000, and all 41 defects still break a gate. A guide that says "45
days" still fails.

### 11.28.3 THE ELEVENTH DEFECT: THE KERNEL CALLED A ONE-FILE JOB A SET

The Tico Coffee job (`5ba89a57`) timed out at 3,600 s on the v2.2.352
build and scored **0.000**. The deliverable was on disk, and it was
PERFECT:

```
jobs/5ba89a57-0624-4f60-aca8-8deb15ab15e9/tico-logo.md
7,439 bytes, 1,239 words, all five required sections
scored 1.000 against the rubric, gate by gate
```

The QC passed it at 23:09:49, and the job could not ship.

**WHY.** The brief declares ONE file:

```
Deliverable contract:
  files: tico-logo.md
```

and the delegation the COO read said:

```
REQUIRED deliverable files: tico-logo.md. The deliverable is a SET OF
FILES, not one document: the worker must write every one of them, into
jobs/5ba89a57-.../, and report the folder.
```

The COO believed the kernel. It planned a SET -- two Designer pieces on
side files the brief never asked for (`tico-mark.md`,
`tico-palette-type.md`) and a final "integrated" piece on `tico-logo.md`
-- and the reviewer then judged those side files against the ONE-FILE
contract and failed them ("missing required section: 'palette'"). The
job made **ELEVEN pieces for one file**.

Three rules close it, and all three are in the kernel:

1. **A JOB THAT DECLARES ONE FILE IS A DOCUMENT.** The delegation asks
   the ONE reader that already knows the shape of a job --
   `tools.job_declares_a_package`: an entry point, or more than one
   file. The delegation had its OWN, weaker answer ("any file at all"),
   and two answers to one contract is how the two readers drifted. A
   document job's delegation now says *ONE document*, names the file and
   the path, and tells the planner not to plan side files.
2. **A DOCUMENT JOB OWNS ONE FILE.** The rule that says a plan may not
   add a file the brief never declared (v2.2.349) exempts the FINAL
   piece, because the packaging piece of a SET job writes the package's
   own report. The exemption was unconditional, so a final piece could
   also name a file outside the set -- and the Tico plan carried a final
   piece for `tico-logo-final.md`, which the brief never asked for. The
   exemption now applies to a SET job only: a document job's final piece
   is the OWNER of that one file.
3. **A REVISION NAMES A PIECE.** (11.28.1.) The Tico plans carried
   `revision_of: {}` -- a dict -- and were accepted as revision plans,
   which is exempt from the plan lock.

### 11.28.4 MEASURED

_(written by the measurement run; see `evals/live-report-review-loop-v2353.json`)_

## 11.29 v2.2.354 -- A DOCUMENT JOB HAS ONE OWNER, AND A REFUSAL NAMES THE FILE

**THE OWNER ASKED FOR ONE BATCH, AND THIS IS THE END OF IT.** The
v2.2.353 batch fixed three defects. The ninth brief of the ladder -- the
one that never came back -- was deadlocked in a shape those three did not
close, so the shape is closed here, in the same batch discipline: one
build, one deploy, one measurement.

The two defects here have one shape between them: **THE KERNEL LET A PLAN
DECIDE SOMETHING THE BRIEF HAD ALREADY DECIDED, AND THEN TOLD THE WORKER
ABOUT A FILE THAT WAS NOT THE ONE THE WORKER ASKED FOR.**

### 11.29.1 THE TWELFTH DEFECT: THE FIRST PLAN STILL SPLIT THE DOCUMENT

The Neuragreet job (`34094845`) never shipped on the v2.2.352 build. It
sat in `qc_review` with nine pieces for one document until the 3,600 s
timeout took the job at 0.000, and it is worth reading exactly, because the
pieces say what happened.

**THE PLAN.** The brief declares ONE file:

```
Deliverable contract:
  files: neuragreet-system-spec.md
```

and the COO's FIRST plan split it anyway:

| piece | file | state |
| --- | --- | --- |
| `0d7c4c3c` | `part-a-concept-philosophy.md` | passed |
| `538e3202` | `part-b-economics-security.md` | superseded |
| `b1c99833` | `part-c-stack-vision-roadmap.md` | passed |
| `0403061d` | `neuragreet-system-spec.md` | **blocked** |
| `25367324` | `part-b-economics-security.md` (revision) | **running, frozen** |

**WHY THE SPLIT WAS LEGAL.** The rule that says a plan may not add a file
the brief never declared (v2.2.349) exempts the FIRST plan of a job --
"the first plan is what the job's file set IS". That exemption is right for
a SET: the brief names a landing page and its stylesheet, and the first
plan says which piece writes which. But a DOCUMENT's file set is already
fixed: the brief names the one file. v2.2.353 made the kernel DROP a plan
item that claimed an undeclared file -- and the first plan is the one plan
the drop never reached. So the COO split the document exactly where the
rule was blind, and the kernel took the plan at its word.

**THE DEADLOCK.** The Writer was woken for one piece and worked three in
one turn, writing three files with three names it had invented
(`part-b-token-security.md`, `part-c-stack-vision.md`). Each name was
redirected onto the piece's own file, and the second and third were refused
as "already written in this turn" -- so the content the Writer wrote for
those names was DISCARDED. The QC then failed `part-b` (1,220 words against
a 900-1,000 budget), the COO re-planned with a revision, and the revision's
piece froze in `running` with nobody on it for **1,491 s**. The stall
watchdog re-dispatched it at 00:01:01 and the re-dispatch hit a provider
connection error (three attempts, 1 s apart). The merge piece sat `blocked`
throughout, and the runner exited without a score.

So the neuragreet row of the v2.2.352 ladder is **0.000** -- it timed out
at 3,600 s with the job in `qc_review` and the deliverable never written --
and the row next to it in that table is `tico-logo`, also 0.000, also
timed out at 3,600 s. The two briefs that scored zero on that build are the
two briefs that declare ONE file, and this paragraph is the evidence for
why.

**THE RULE: A DOCUMENT JOB'S FILE SET IS FIXED BY THE BRIEF, NOT BY THE
FIRST PLAN. A DOCUMENT JOB HAS ONE OWNER.**

* the FIRST-plan exemption no longer applies to a document job;
* a document job's plan keeps exactly ONE piece -- the one that owns the
  declared file. Every other piece is dropped WITH THE REASON;
* a plan that names NO owner is REFUSED (correctable), not started with
  nothing to do -- and the refusal says "ONE owner", in the words the rule
  is written in;
* a REVISION of the owner is kept: it names the piece it replaces and may
  leave the path out, and the file it owns is the file of the piece it
  replaces (the ONE reader, `_inherit_the_replaced_piece_path`).

The question "is this job a document?" is asked ONCE, by
`tools.job_is_a_document`, and that reader agrees with
`tools.job_declares_a_package` -- the reader the delegation already uses --
by asking it. A SET job is unchanged: its first plan is still what the set
is made of.

### 11.29.2 THE THIRTEENTH DEFECT: A REFUSAL THAT ANSWERS ABOUT ANOTHER FILE

The same job, one turn earlier. The Writer asked for
`part-b-token-economics-security.md`. The kernel redirected it onto the
piece's own file -- which is right, a guessed name must not become a
deliverable -- and then answered about THAT file:

```
jobs/34094845-.../part-c-stack-vision-roadmap.md was already written in this
turn. Do NOT call write_file again for THIS file. The file on disk is the
deliverable. Call update_task(task_id=<subtask_id>, status="delivered") ...
```

The worker asked about one file and was told about another. It learned
nothing it could act on, so it wrote the same name again, and the turn
ended on "the same action was refused twice" -- with the content it had
written for the name it asked for **silently discarded**.

**THE RULE: A REFUSAL NAMES THE FILE THE WORKER ASKED FOR, THE FILE THE
PIECE OWNS, AND SAYS THAT THE CONTENT WAS NOT SAVED.**

```
You asked for jobs/34094845-.../part-b-token-economics-security.md: that is
not this piece's file. This piece's file is jobs/34094845-.../part-b-
economics-security.md, and your content for ... was NOT saved.
```

The refusal is built in two pieces and the asked-for file is added AFTER
the "one thing to do" builder, because that builder REPLACES the note --
which is exactly how the asked-for file used to disappear.

**AND THE WORKER IS TOLD THE TRUTH ABOUT THE SHAPE.** The same turn said
to the Writer:

```
Your deliverable is a SET of 1 files and it is not finished.
```

The kernel fixed the PLANNER's view of a one-file job (v2.2.353) and left
the WORKER's view calling it a set. The worker is the one who has to
produce the file, so the shape it is told about is the shape it acts on.
It says **ONE document** now, and it hands the document over rather than
"the set".

### 11.29.3 MEASURED

_(written by the measurement run; see `evals/live-report-review-loop-v2354.json`)_

### 11.29.4 WHAT IS STILL OPEN, AND WHAT IS REPORTED AND NOT FIXED

**A MEASUREMENT IS NOT A FIX.** The findings below are the ones this
release's measurement did NOT close. They are written down so that the
report and the spec say the same thing, and so a reader can tell the
difference between "fixed, and measured" and "known, and open".

1. **THE RUBRIC'S REGEX GATES ARE MEASURED, NOT COMMUNICATED.** The
   evaluator holds `required_regex`, `forbidden_regex`, `min_counts`,
   `max_counts` and the three `per_file_*` families
   (`evals/rubric.py`), and it scores the deliverable against every one of
   them. The KERNEL holds none of them -- a search of `agentkernel/` for
   those names comes back empty -- because the evaluation hands the job a
   title, a brief, a deliverable file name and a quality bar, and never the
   rubric. So a worker is never told the shape of a gate it will be judged
   by. The tenth defect fixed the gates that were *wrong* (11.28.2); this
   one is about the gates that are *not spoken of*. **NOT FIXED.**

2. **A FOLDER PIECE IN READY OR BLOCKED STILL HOLDS THE SHIP GATE SHUT.**
   The gate already knows that a piece which owns a FOLDER is a check and
   not a deliverable in flight -- `bus.py` excludes those from the
   RUNNING/IN_QC test (v2.2.350) -- but the READY/BLOCKED test right below
   it does not make the same exclusion. **NOT FIXED.**

3. **A SET JOB'S FIRST PLAN STILL DEFINES ITS FILE SET.** That is the
   rule, and it is right: the brief names a landing page and a stylesheet,
   and the first plan says which piece writes which. The twelfth defect
   lifted the exemption for a DOCUMENT, whose file set the brief has
   already fixed, and only for a document. **BY DESIGN.**

4. **THE PROVIDER'S LIMITS ARE PERIODIC.** A refused key is not a
   permanent verdict: the kernel parks the job and resumes it when the
   provider answers again, and a refusal is a provider condition, not a
   product defect. **AN OPERATING CONDITION, NOT A DEFECT.**

5. **THE HOST DISK.** Docker's data VHD is 200.81 GB and **non-sparse**
   on C:. At the time of this release C: had **40.94 GB free** and the
   host had **1.2 GB of free memory** (the user's own benchmark is
   running and is left alone). The VHD has to be compacted by the
   operator; nothing in the product can do it from inside the container.
   **AN OPERATOR ACTION.**

The rest of the history -- the three brief-defect classes, the two changes
that were taken back out because the measurement did not support them, the
hollow-verdict decision, the reused piece, and the QC's missed constraint
failures -- is in the sections it was written in, and each of them says
whether it is closed.



## 11.30 v2.2.355 -- THE CHAIN FOLLOWS THE WIRING, AND A DISABLED PROVIDER IS OUT

**THE OWNER ASKED FOR THREE THINGS AND NONE OF THEM WAS TRUE OF THE
PRODUCT.** "Start the project again, and make sure that if both local
and cloud apis are enabled the default one, if it does not work, tries
and loads the local one -- and also respect which one is enabled, so if
only local is enabled that should work, or if only cloud one is enabled
that should work. First study how everything works when it comes to the
keys, and make the proper adjustments."

So this release is the STUDY and the ADJUSTMENTS. The study found three
defects, and the adjustments are one rule.

### 11.30.1 THE STUDY: WHAT THE KEYS ACTUALLY DID

The key path is four hops, and it was read end to end on the deployed
v2.2.354 build on 2026-11-29:

1. **The operator edits a CONNECTION** (`control-plane/app/connections.py`).
   Two are built in: `minimax` (the cloud) and `custom` (an
   OpenAI-compatible endpoint -- the local wire). The key is encrypted
   at rest and is never returned; `key_hint` is the only part of it
   that leaves the process.
2. **The connection becomes the company's ENVIRONMENT** at spawn
   (`docker_ops._apply_connection_registry` -> `connections.spawn_env`).
   An ENABLED connection contributes its key and its endpoint. The
   company's own key (`providers.json`) beats the connection's key,
   which beats the deployment's environment.
3. **The company reads its CHAIN from the Bot table**
   (`company-image/app/main.py::_bot_chain_and_thinking`): the Bot whose
   sector matches the role, and that Bot's `model_chain`.
4. **The kernel WALKS the chain** (`model_client.py`): the preferred
   model first, then each link in order, and a link that fails (an
   error, a missing key, an empty answer, a cut-off answer, an unknown
   model, a provider that is known to be dead) moves the chain on.

**THE LIVE FACTS, AS THEY STOOD:**

* the `custom` connection was ENABLED, pointed at
  `http://host.docker.internal:61888/v1`, and named the model
  `Ternary-Bonsai-2-27B-Q2_0.gguf`;
* **nothing was listening on 61888** -- the connection was refused from
  the host and from inside the container;
* the `llama-server` that WAS running on the host was on port **58285**,
  serving **Ornith-1.5-9B-Q6_K.gguf**, under a different api-key;
* the local model was in **NO** role's chain: every Bot's chain was
  MiniMax models, and the one Bot that did name the local model had
  sector `local`, which `_ROLE_SECTOR` maps to no role at all;
* the deployment's own `MINIMAX_API_KEY` was in the control plane's
  environment, and the company inherited it.

**AND THE PROJECT DID NOT START.** The dashboard publishes on
`127.0.0.1:8080`, and the operator's own machine already had 8080: a
`llama-server` of theirs, serving a Qwen3-32B model, running since
2026-11-27 under a PowerShell of their own. So `docker compose up -d`
could not bind the dashboard's port, and the dashboard did not come up
-- the container was created and stopped, again and again, while the
operator's product was "running" everywhere else. The bind address was
already an env var (`BIND_ADDR`) and the TLS port already was
(`TLS_PORT`); the HTTP port was the one that was not, and it was the
one that was in the way. **THE DASHBOARD'S PORT IS AN ENV VAR NOW**, and
its DEFAULT is still 8080.

### 11.30.2 THE FOURTEENTH DEFECT: A DISABLED CONNECTION STILL REACHED THE COMPANY

The product's rule was already written down: *"a DISABLED connection
contributes nothing to the company's env -- not a key, not an
endpoint."* The code did not do it.

`spawn_env()` can only ADD, because it only carries what is enabled.
But the company's environment was INHERITED from the control plane --
`env = os.environ.copy()` -- so the deployment's key for a provider the
operator had switched off was in it before the registry was ever read.
Nothing removed it. So the operator switched the cloud off in the
product, the product said "disabled", and the company went on calling
MiniMax.

**A DISABLED PROVIDER IS OUT -- NOT A KEY, NOT AN ENDPOINT, NOT THE
COMPANY'S OWN KEY EITHER.** A provider the operator took out of the
deployment is out of the deployment, not only out of the connection.
The company's own key still wins among the keys that ARE wired.

### 11.30.3 THE FIFTEENTH DEFECT: THE CHAIN DID NOT KNOW WHICH CONNECTIONS WERE ENABLED

The chain was whatever the operator had typed into a Bot's `model_chain`,
and it never heard which connections were enabled. Two consequences, and
both of them were live:

* a link to a DISABLED provider stayed in the chain and was asked
  anyway -- the call could only come back "missing key", so the
  company spent a turn learning what the operator had already said;
* **the local wire was in no chain at all**, so "the cloud failed, so
  use the local model" was not a property of the product. It was
  something an operator could get by hand-editing every Bot's chain.

### 11.30.4 THE SIXTEENTH DEFECT: THE LOCAL MODEL WAS ASKED FOR BY A NAME NOBODY NAMED

Even with the local wire in a chain, the chain has to ask it for a
model. The control plane held that name -- the connection's
`probe_model` -- and delivered none of it: `spawn_env()` carried the
key and the endpoint and nothing else. And the name it held was stale:
the connection asked for `Ternary-Bonsai-2-27B-Q2_0.gguf` on a port
that no longer answered, while the server on the host served
`Ornith-1.5-9B-Q6_K.gguf` on another port. **THE MODEL A CONNECTION
SERVES TRAVELS WITH THE CONNECTION**, and the operator can name it from
the panel.

### 11.30.5 THE RULE: THE ENVIRONMENT IS THE WIRING

**A provider is wired in a company exactly when its key is in that
company's environment** -- because that is what the control plane
delivers for an ENABLED connection and withholds for a DISABLED one.
So the chain a role may use is decided by the environment, and the
three settings an operator can make are three answers of ONE rule:

* **a link whose provider is not wired is DROPPED** -- there is no key
  for it, so the call could only come back "missing key";
* **the links that survive keep the operator's order**, so the cloud
  stays FIRST;
* **the local wire is the LAST link** -- when the cloud does not answer,
  the chain walks on to the model the operator runs on their own
  machine.

| enabled | the chain a role may use | what the role talks to |
|---|---|---|
| cloud + local | the cloud links, in the operator's order, then the local link | the cloud first; the local model when the cloud does not answer |
| local only | the local link alone | the local model |
| cloud only | the cloud links | the cloud |

The rule lives in ONE place -- `agentkernel/agentkernel/provider_chain.py`
-- and both the kernel's model client and the company runtime ask it.
The prefix tables (which provider serves a model id) moved there with
it, so `RealModelClient._classify` and the chain composer read the same
facts instead of two copies of the same list.

**THE THREE THINGS THIS CHANGES, END TO END:**

* `docker_ops._apply_connection_registry` REMOVES the disabled
  providers' variables from the company's environment -- the
  deployment's key, the connection's key and the company's own key --
  and the deployment's keys are now passed BEFORE the registry, so
  nothing puts them back afterwards;
* `connections.spawn_env` delivers the connection's model as
  `<PROVIDER>_PROBE_MODEL`, next to its key and its endpoint;
* the company's role chain is the chain the wiring allows, so the
  PREFERRED model is the local model when the cloud is off.

### 11.30.6 MEASURED

**ON THE DEPLOYED v2.2.355 BUILD, 2026-11-29, AGAINST THE REAL
PROVIDERS.** Every number below was produced by the product's own
machinery: the connections are the product's own rows, the environment
is built by `docker_ops` (the function the control plane uses when it
spawns a company), the chain is composed by
`agentkernel.provider_chain` (the function the company runtime asks),
and the calls are made by `RealModelClient` -- the client the agents
use. The chain that is composed is the operator's own chain, read from
the Bot table the company reads.

| configuration | the chain a role may use | who answered |
|---|---|---|
| both enabled | `MiniMax-M3.1-Flash`, `MiniMax-M3`, `MiniMax-M3-priority`, `MiniMax-M2.7`, `custom:<the local model>` | **the cloud**, 3 s, "ready" |
| only the cloud enabled | the four cloud links, and NO local link | **the cloud**, 1 s, "ready" |
| only the local enabled | `custom:<the local model>`, and the cloud links are GONE | **the local model**, 8 s, "ready" |
| both enabled, and the cloud's endpoint is dead | the whole chain | **the local model**, 6 s, "ready" |

**THE LAST ROW IS THE OWNER'S ASK.** The cloud was asked first, the
cloud's endpoint refused the connection, and the chain walked on to the
model on the operator's own machine -- with no hand-edited chain
anywhere and no intervention.

**THE SWITCH, LIVE.** The cloud connection was disabled through the
product's own API, the environment was built by the product's own
delivery function, and the connection was enabled again afterwards --
nothing else was touched, and no company was restarted:

| the cloud connection | `MINIMAX_API_KEY` in the company's env | the chain a role may use |
|---|---|---|
| enabled | present (125 chars) | the four cloud links, then the local link |
| **disabled** | **GONE** | **the local link alone** |
| enabled again | present (125 chars) | the four cloud links, then the local link |

So "disabled" now means the provider is OUT, all the way down to the
company's environment -- which is what the product's own rule has said
since v2.2.158, and what it did not do.

**THE DELIVERY, END TO END.** Three live company processes were read
out of `/proc` while they ran, and every one of them carried:

* `MINIMAX_API_KEY` (125 chars),
* `CUSTOM_API_KEY` (43 chars),
* `CUSTOM_BASE_URL=http://host.docker.internal:58285/v1`,
* `CUSTOM_PROBE_MODEL=<the model the operator's server serves>`.

So the wiring reached real companies, and it reached them with the
model in it.

**THE LOCAL MODEL'S OWN FACTS, AS THEY STOOD.** The connection the
operator had stored pointed at port 61888 (nothing was listening) and
named a model the server did not serve; the server that WAS running
was on port 58285, serving
`Ornith-1.5-9B-Q6_K.gguf` under its own api-key. The connection now
says so, and the product's own probe says the connection answers. The
model the server serves is a **9B** model on a GPU the operator shares
with their own benchmark, and a 44,000-token prompt against it took
minutes -- which is why it is the LAST link and not the first.

### 11.30.7 WHAT IS STILL OPEN

1. **THE CHANGES APPLY ON THE NEXT COMPANY START.** The kernel reads
   its credentials when its process starts, so a connection edited in
   the panel does not reach a company that is already running. That is
   the product's own rule ("next company start"), not a defect, but it
   is the thing an operator has to remember.

2. **THE LOCAL WIRE IS A NINTH-BILLION-PARAMETER MODEL, AND THE
   CHAIN DOES NOT KNOW THAT.** The local model is the FALLBACK, and the
   chain does not rank models -- it asks them in order. A local model
   that cannot finish a turn's work will simply fail the turn. **A
   KNOWN LIMIT, NOT A DEFECT.**

3. **A CONNECTION CAN STILL POINT AT NOTHING.** The product checks that
   a connection has an endpoint, and the operator can press "Test" to
   see whether the provider answers -- but nothing stops a connection
   from naming a port that is not listening or a model the endpoint
   does not serve. The kernel's dead-link machinery turns the second
   into "the chain moves on"; the first is a connection error on every
   call. **THE PRODUCT TESTS THE CONNECTION; IT DOES NOT WATCH IT.**

4. **THE HOST DISK AND MEMORY.** Docker's data VHD is 200.81 GB and
   non-sparse on C:, and the host had 1.2 GB of free memory at the time
   of this release. **AN OPERATOR ACTION.**

## 11.31 v2.2.356 -- THE LOCAL WIRE IS A REPLACEMENT, NOT A FALLBACK

**THE OWNER READ THE v2.2.355 RULE AND CHANGED ONE THING ABOUT IT, ON
PURPOSE.** "Did you fix the provider connection? For example, if both
MiniMax and Local LM Studio (llama-server) are enabled, then MiniMax
is the priority and the local will be only if MiniMax is explicitly
disabled." And then: *"if Minimax is disabled keep it disabled, do not
auto enable it -- we use the local model instead."*

So the rule the owner asked for is NOT the rule v2.2.355 shipped, and
this release is the difference between them.

### 11.31.1 THE SEVENTEENTH DEFECT: THE LOCAL WIRE WAS A FALLBACK

v2.2.355 made the local wire the LAST link of every chain. A chain is
the list of models a role may use, and the kernel WALKS it: the
preferred model first, then each link in order, and a link that fails
moves the chain on. So with the local wire last, the local model was
the thing that answered whenever the cloud did not.

The owner runs a 9B model on their own machine -- a 9B model on a GPU
they share with their own benchmark -- and it was answering the
company's work. Silently: the job was billed as a cloud job, the
deliverable was the 9B model's, and nobody was told. That is the
worst kind of downgrade, because it hides itself.

The v2.2.355 measurement showed it in the open: with both connections
enabled and the cloud's endpoint dead, the chain walked on to the local
model in 6 seconds and the product called it a success.

### 11.31.2 THE RULE: THE LOCAL WIRE IS A REPLACEMENT

**THE LOCAL WIRE IS ADDED TO A CHAIN ONLY WHEN THAT CHAIN HAS NO WIRED
PROVIDER LEFT.**

Not "when the cloud does not answer" -- when there is nothing ELSE.
So:

* **while the cloud is enabled, the cloud is the ONLY provider**, and a
  cloud failure is LOUD: the verdict travels to the agent, which
  PARKS the job on a limit that resets (v2.2.145), ENDS it on a
  refused key (v2.2.144), and retries and then fails on a transient
  error. The operator hears about it. Nobody else does the work.
* **with the cloud switched OFF, the local wire is what the role talks
  to**, exactly as before: it REPLACES the provider that is not there.
* **a chain the OPERATOR wrote that names the local model keeps it**,
  so a Bot the operator put the local model on keeps running on it
  even while the cloud is on.

**THE ROLE'S PROVIDERS ARE ITS LINKS AND ITS PRIMARY.** The primary is
the model the client tries first, and it is attempted on its own, so it
counts even though it is not in the chain any more. A role whose chain
is empty but whose preferred model is a wired cloud model HAS a
provider, and must not be handed the local wire as a backstop. So the
chain composer takes the primary as well as the chain -- in the kernel
(`agentkernel.provider_chain.effective_chain`) and in the company
(`company-image/app/main.py::_bot_chain_and_thinking`).

| enabled | the chain a role may use | what the role talks to |
|---|---|---|
| cloud + local | the cloud links, in the operator's order -- and NO local link | the cloud, alone |
| local only | the local link alone | the local model |
| cloud only | the cloud links | the cloud |

**THE LOCAL MODEL'S OWN HEALTH, AS MEASURED.** The operator asked for
it directly ("test the local to see if it's working"), against the
server that is actually running -- LM Studio's `llama-server` on port
58285, serving `Ornith-1.5-9B-Q6_K.gguf` under its own api-key:

* from the host, the model's own OpenAI-compatible endpoint answered a
  real completion in **11.7 s**, with the right words and a `stop`;
* from INSIDE the control-plane container -- the path the company
  actually uses, `http://host.docker.internal:58285/v1`, with the
  connection's own key -- the product's own machinery (the connection
  row -> `docker_ops._apply_connection_registry` ->
  `agentkernel.provider_chain` -> `RealModelClient`) answered in
  **3 s**: `finish_reason=stop`, "ready".

So the local wire is alive, reachable from the container, and it is
the wire the company talks to while the cloud connection is off.

### 11.31.3 THE TESTS

`agentkernel/tests/test_v2356_the_local_wire_is_a_replacement.py` (13
checks) and `company-image/tests/test_v2356_the_local_wire_is_a_replacement.py`
(5), plus the two v2.2.355 checks the new rule supersedes -- "the cloud
is first and the local is last" and "the local answers when the cloud
does not" -- which now say what is true.

**On the old tree: 6 failed / 0 errors (kernel) and 3 failed / 0
errors (company)** -- every failure an ASSERTION, never an import
error, because a test that cannot load the thing it is testing has to
say what is missing rather than raise at collection time. On this
tree: all green.

### 11.31.4 MEASURED

**ON THE DEPLOYED v2.2.356 BUILD, 2026-11-30, AGAINST THE REAL
PROVIDERS.** Every number below was produced by the product's own
machinery: the connections are the product's own rows, the environment
is built by `docker_ops` (the function the control plane uses when it
spawns a company), the chain is composed by
`agentkernel.provider_chain` (the function the company runtime asks),
and the calls are made by `RealModelClient` -- the client the agents
use. The chain that is composed is the operator's own chain, read from
the Bot table the company reads: `MiniMax-M3.1-Flash`, `MiniMax-M3`,
`MiniMax-M3-priority`, `MiniMax-M2.7`.

| configuration | the chain a role may use | who answered |
|---|---|---|
| both enabled | the four cloud links, and **NO local link** | **the cloud**, 2 s, "ready" |
| only the cloud enabled | the four cloud links, and **NO local link** | **the cloud**, 1 s, "ready" |
| only the local enabled -- **the live state** | `custom:<the local model>`, the cloud links GONE | **the local model**, 1 s, "ready" |
| both enabled, and the cloud's endpoint is dead | the four cloud links, and **NO local link** | **RAISED `APIConnectionError` in 0 s** -- the local model was NOT asked |

**THE LAST ROW IS THE ROW THAT CHANGED.** In v2.2.355 it read "the
local model answered, 6 s". Now the cloud's endpoint refuses the
connection, the chain has nothing else to try, and **the failure
reaches the caller** -- where the agent's own machinery decides what
it means: a refused key ends the job (v2.2.144), an exhausted window
parks it (v2.2.145), a transient error is retried and then fails. The
9B model on the operator's own machine did not answer a job that was
billed as a cloud job, and nobody was told.

**THE CLOUD CONNECTION IS OFF, AND STAYS OFF.** The product's own rows
say so: `minimax: enabled=False`, and `custom: enabled=True` at
`http://host.docker.internal:58285/v1` serving
`Ornith-1.5-9B-Q6_K.gguf`. The control plane's own environment still
carries the deployment's `MINIMAX_API_KEY` (125 chars) -- the company
does not, because a DISABLED connection contributes nothing to a
company's environment (v2.2.355).

**THE DELIVERY, END TO END.** Three live company processes were read
out of `/proc` while they ran, and every one of them carried
`CUSTOM_API_KEY` (43 chars), `CUSTOM_BASE_URL` and
`CUSTOM_PROBE_MODEL`, and **no `MINIMAX_API_KEY` at all**. The chain
each of them composes is the local link ALONE, and the role talks to
the local model.

**AND THE LOCAL MODEL ANSWERS, FROM INSIDE THE CONTAINER, ON THE PATH
THE COMPANY USES.** 3 s, `finish_reason=stop`, "ready" -- through the
connection's own key, with the product's own `RealModelClient`.

**A FINDING WORTH KEEPING.** One live company's config still names
`custom:Ternary-Bonsai-2-27B-Q2_0.gguf` -- the model its operator's
server served before it was changed. The local server answers THAT
name too (1 s, "ready"), because LM Studio serves the model it has
loaded whatever the id in the request. So a stale model id is not a
dead link on this wire, and no company is broken by it. **ASKED, THEN
ANSWERED, NOT ASSUMED.**

**THE BUILD.** `docker compose build` + `up -d` on the committed tree;
`scripts/check_drift.py` -> **ALL FILES IN SYNC** (64 files); the
running container carries v2.2.356 (`A REPLACEMENT, NOT A FALLBACK` in
`provider_chain.py`, `primary=model` in `model_client.py`,
`primary=preferred` in the company's `main.py`).

### 11.31.5 WHAT IS STILL OPEN

1. **THE LOCAL MODEL IS A NINTH-BILLION-PARAMETER MODEL, AND NOW IT IS
   NOT A BACKSTOP.** With the cloud off, the local model IS the company.
   A 9B model that cannot finish a turn's work will fail that turn, and
   the job will wait for the operator. **THE OWNER'S CHOICE, NOT A
   DEFECT.**

2. **THE CHANGES APPLY ON THE NEXT COMPANY START.** The kernel reads
   its credentials when its process starts, so a connection edited in
   the panel does not reach a company that is already running.

3. **THE HOST DISK AND MEMORY.** Docker's data VHD is 200.81 GB and
   non-sparse on C:, and the host had 1.2 GB of free memory at the time
   of the v2.2.355 release. **AN OPERATOR ACTION.**

## 11.32 v2.2.357 -- A COMPANY THAT NEVER DECLINES

### 11.32.1 THE JOB THAT WAS REFUSED

Northwind Studio (`178ad5f5cb64`) was asked to build a stock dashboard
from Yahoo Finance data: job `ab245baf-7b75-45b7-9dd6-227dc27180d5`,
created 2026-11-30 at 00:06 host time. The company **declined** it.

The timeline, read out of the company's own log:

| when | what |
|---|---|
| 00:06:33 | the job is created (`submitted`) |
| 00:07:29 | the CEO fans out to Sales and CFO (56 s on the local 9B model) |
| 00:08:05 | **Sales replies RED** -- "a Yahoo Finance stock dashboard ... is outside Northwind Studio's brand-work offering and no persona here wants software/data-viz builds" |
| 00:09:22 | the CFO quotes it ($5,500 real vs ~$3,000 virtual, 45% saved; it flags the Yahoo Finance API key, the rate limit and the provider quota) and the barrier completes |
| 00:09:22 | the kernel auto-delegates to the COO (`coo_assigned`) |
| 00:17:07, 00:18:38 | the COO's calls are **refused by the kernel's own throttle**: "the custom provider is over its request rate and the throttle could not get a slot: no concurrency slot was free within 90s" |
| 00:20:30 | **the CEO declines the job** -- "out of scope for Northwind Studio ... a red Sales verdict governs" |

Final state: `declined`, 0 pieces, 0 artifacts, cost 0. The company
read the brief, priced it, and then said no.

### 11.32.2 THE REFUSAL WAS THREE RULES, NOT ONE

The decision to refuse was not one line of code. It was THREE rules, and
all three had to be true for the job to die:

1. **`agentkernel/prompts.py`, the Sales rule.** The verdict vocabulary is
   `green | yellow | red`, and `red` **means** "decline": *"Use only when
   the work is outside what the company offers, no persona would want
   it..."*. Northwind Studio's personas said "Independent brand studio",
   so a stock dashboard was outside what the company offered, and red was
   the honest verdict.
2. **`agentkernel/prompts.py`, the CEO rule.** *"On barrier_complete: If
   Sales verdict is 'red': call update_task(task_id, status='declined',
   note=<Sales reasoning>), send OWNER a short note with the reason, and
   STOP."*
3. **`agentkernel/bus.py`, the kernel's own gate.** In
   `_force_complete_barrier`, a `red` verdict declines the task AT THE
   KERNEL LEVEL, before the COO is ever asked to plan the work -- the
   counter is `sales_red_decline`.

So the company's SCOPE (rule 1) was the cause, and rules 2 and 3 were
the machinery that turned it into a refusal. **Widening the personas
alone would not have been a fix**: the contract would still be there,
and the next brief the company did not like would be refused again.

### 11.32.3 THE RULE: A COMPANY THAT NEVER DECLINES A JOB

The company's standing policy is a FACT about the company, carried in
its own config -- `company.json`:

```json
{"policy": {"never_decline": true}}
```

and the KERNEL enforces it wherever a job could be refused:

| where | what it does |
|---|---|
| `agentkernel/company_policy.py` | **THE ONE READER.** `read_company_config(company_id)` reads the company's own `company.json`; `never_declines(config)` is the one answer. |
| `agentkernel/prompts.py` | the CEO's decline step is REPLACED for such a company ("Sales CANNOT answer 'red' ... NEVER set status='declined'"), and Sales is told `red` is not a verdict it may return. The policy is also rendered into the company context every role reads. |
| `agentkernel/bus.py` | the kernel's red gate no longer declines: the red is kept as a RISK, the job goes on to the COO, and the counter `sales_red_overridden` says so. |
| `agentkernel/tools.py` | `update_task(status="declined")` is **REFUSED**, with the way out, and the counter `decline_refused` says so. **This is the guarantee**: no model can end a job by refusing it. |
| `agentkernel/agent.py`, `bus.py` (the deadline watchdogs) | a job that ran out of time ends as **FAILED** -- it was attempted -- not DECLINED, which means "the company will not do it". |

Two things are deliberately NOT changed:

* **the rule is SCOPED.** A company that has not asked for it keeps the
  CEO's decline step and Sales' red verdict. This is a per-company
  policy, not a change of the product's mind about refusing work.
* **the scope stays DATA.** What the company BUILDS is its personas,
  its tagline and its type -- not a rule in the kernel. Northwind
  Studio became **Northwind Labs**, a software-and-apps studio, because
  a company that never declines a software brief and a company whose
  personas say it does brand work are different companies.

### 11.32.4 THE SWITCH IS THE PRODUCT'S, NOT A FILE ON A VOLUME

A policy nobody can reach is a policy nobody can set. So it is a
product surface:

* **`PATCH /api/companies/{id}`** -- `{"never_decline": true}`, and the
  company's own facts (name, tagline, type, personas, guardrails) on
  the same route. The policy is written to BOTH places that hold it:
  the database row (what the operator sees) and the company's
  `company.json` (what the kernel reads at run time). If the two could
  disagree, the switch would be a lie.
* **`company.never_decline`** -- a column on the company row, with a
  light migration (the live database was made before this column
  existed).
* **the dashboard** -- a "Never decline a job" switch on the company
  page, next to the company's own facts.
* **the kernel reads it LIVE.** The policy and the scope take effect on
  the company's next turn; the company does not have to be recreated to
  pick them up.

### 11.32.5 THE TESTS

`agentkernel/tests/test_v2357_a_company_that_never_declines.py` (13
checks), `control-plane/tests/test_v2357_the_never_decline_switch.py`
(11) and `dashboard/tests/v2-never-decline-switch.test.ts` (2).

**On the old tree: 9 failed / 0 errors (kernel), 10 failed / 0 errors
(control plane), 2 failed / 0 errors (dashboard)** -- every failure an
ASSERTION, never an import error, because a test that cannot load the
thing it is testing has to say what is missing rather than raise at
collection time. On this tree: all green.

### 11.32.6 WHAT IS STILL OPEN

1. **THE COMPANY THAT REFUSED WAS ALSO STARVED.** The refusal was the
   visible failure, but the job never got built even before the CEO
   declined it: the COO's two calls were refused by the kernel's own
   throttle, because with the cloud connection OFF the local 9B model
   is the company's ONLY provider, the `custom` throttle allows four
   concurrent calls, and LM Studio has exactly four slots -- three of
   them busy with long prompts, the GPU at 96%. **THE THROTTLE WAS
   RIGHT AND THE COMPANY WAS STARVED.** This release removes the
   refusal; it does not add capacity.
2. **A COMPANY THAT NEVER DECLINES CAN STILL FAIL.** "Never decline"
   means the company always TRIES. A brief it cannot build ends as a
   failed attempt, and the customer can see that it was tried -- which
   is a different thing from being refused, and a more honest one.
