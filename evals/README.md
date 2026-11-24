# The eval set

41 briefs, a deterministic rubric, a runner, and CI.

## Why

Quality was never given a definition. Every check so far was a human
reading a file and deciding, which does not scale, does not produce a
number, and does not survive a rewrite of the kernel. The eval set makes
"did the company do the job well?" a question with an answer.

## What is here

| Path | What it is |
| --- | --- |
| `evals/briefs.json` | The 41 briefs. Each carries the brief text, the requirements, the rubric its deliverable is judged against, and its own **defect** — the realistic mistake a competent-but-imperfect deliverable would make — so every one of them can fail. |
| `evals/expected/` | The reference deliverable for each brief: 41 of them -- 26 documents and 15 folders -- one per brief. Seven are the **real, QC-passed** deliverables (six from the end-to-end verification run in `docs/verification/`, and the LumiGreet web app from the live job `8d350c8a`); the other thirty-four are reference outputs written to the same standard. |
| `evals/rubric.py` | The scorer. Six dimensions, every one objectively checkable. |
| `evals/run_eval.py` | The runner. Two modes: `fixture` and `live`. |
| `scripts/run_eval_spread.py` | The **spread** tool: runs briefs live and reports the distribution of the scores — the mean, the minimum, the maximum, the spread and the standard deviation. A set where everything scores 1.000 is a floor check, not a benchmark; this is how you find out which one you have. |
| `scripts/capture_on_disk.py` | The **on-disk diagnostic**: copies a job's own folder out of the container and scores it with the same rubric and the same brief. The runner scores a job only once it has **shipped**, so a job that never closes scores 0.000; this is the second number, and both are stated. |
| `scripts/finalize_difficulty_ladder.py` | Writes the ladder's two reports from the runner's own part files. A brief whose part file is missing is **not** written as a zero — a missing measurement is the absence of one, and the two are different facts. |
| `scripts/ci_run.py` | The CI. It runs the kernel suite, the fixture eval and the deploy-manifest check. A green run means the tree is green. |

> **CI is a command, not a service.** `python scripts/ci_run.py` is the
> whole pipeline — the kernel suite, the eval set in fixture mode, and
> the deploy-manifest check. No API key, no network, no container, and
> no hosted workflow.

## The rubric

| Dimension | What it checks | Gate? |
| --- | --- | --- |
| `contract` | the file is the file the brief asked for | yes |
| `structure` | every required section is present | yes |
| `substance` | it clears the minimum word count | yes |
| `fidelity` | no placeholder or banned filler | yes |
| `completeness` | every required field is there | no (weighted) |
| `constraints` | the brief's own hard constraints hold (no trailing whitespace, every link described, every section in order) | yes |

The first four are the kernel's own deterministic checks — the pinned
file, the role card's `required_sections`, `min_words` and
`no_banned_phrases`. The kernel does not score those, it **fails the
subtask** on them, so the rubric must not be more forgiving than the QC.
A file the kernel would reject cannot pass here.

`completeness` is the rubric's own dimension and stays weighted: it says
how much of what was asked for is actually there.

`constraints` is a GATE, and it is what makes the set able to rank. The
twenty-three older briefs were all satisfied by a competent answer, so
they measured nothing: nineteen of twenty live runs scored exactly
1.000. Five briefs were added (`kestrel-scope-proposal`,
`northgate-migration-pack`, `lantern-offline-poster`, `cobalt-launch-plan`,
`bar-sol-menu-pack`) whose constraints a merely competent answer
MISSES. Measured live against `gpt-4o`, those five spread **0.25-0.37**
(min 0.634, max 1.000, std dev 0.144) where the older five went
1.000 / 0.920 / 1.000 / 1.000 / 0.000. A spread is what a benchmark
needs; without one, a mean of 0.99 says "nothing is broken" and nothing
more.

The content rules come from `agentkernel.drafts.check_text` — the same
function the QC path uses. The rubric and the kernel cannot disagree
about what "good" means, because there is only one implementation.

That includes the rule that **a deliverable may not be an unfilled
template**. It is not one of the five banned words: a slot is a bracketed
field name (`[EMAIL]`, `[TOWN, MAINE]`, `[WHAT THEY DO: a hint]`), while a
note to a human in prose (`[pending client confirmation: …]`) is not a slot.
The rule is always on, for every role, and a role that legitimately
writes *about* templates can set `allow_template_slots: true` to opt out.

This rule exists because the rubric scored a blank press kit **1.000 on
every dimension**. The brief had demanded facts it never supplied, the
worker left the fields empty rather than invent them, and "no placeholders"
was enforced by a list of five words — none of which is in `[EMAIL]`. A
rubric that only measures what is easy to measure will pass a blank form.
The check has to be the same check the product enforces.

## The two modes

### `--mode fixture` (default, and what CI runs)

Scores each brief's reference deliverable against its brief. No API key,
no network, no running company.

This is a test of the **rubric**, not of the model. It asserts that
every reference deliverable passes its own brief — if one does not, the
rubric is unsatisfiable and the set is theatre.

```bash
python evals/run_eval.py --mode fixture
```

### `--mode live`

Runs each brief through the **real product path** — `POST
/api/v2/threads` → dispatch → the company → the deliverable — and scores
what actually came out. The orchestrator is never bypassed: no direct
model calls, no hand-made files.

It needs a running company and a MiniMax key, so it is never on the
push path. There is no hosted workflow to trigger: CI is a command, not
a service (see `scripts/ci_run.py`), and the live eval runs locally
against a running company:

```bash
python evals/run_eval.py --mode live --base-url http://localhost:8080
python evals/run_eval.py --mode live --brief acme-pricing-page
```

The default timeout is **3600 s**, because that is what a real job needs.
The nine jobs that shipped took 397–1732 s (measured from the company task
history), so an earlier 900 s default was reporting "the job did not ship"
for four of them — a timeout shorter than the thing it measures. Two
consequences:

* "we ran out of patience" and "the job died" are reported differently, so
  a slow job is never mistaken for a broken one;
* `--attach` scores a job that was **already dispatched**, instead of
  opening a second one:

```bash
python evals/run_eval.py --mode live --brief saltwater-press-kit \
  --attach 98a7c5a04a82 --timeout 3600
```

A job that outlives the runner can still be scored. `scripts/show_job_durations.py`
prints the measured span of every job, so the timeout starts from data.

#### The runner writes its report at the end, so there is a second scorer

`run_eval.py` writes `live-report-*.json` only after the **last** brief
finishes. A twenty-brief live run takes hours, and a runner that dies at
brief nineteen takes the report with it — along with the only record of
what the other nineteen produced.

`scripts/score_live_threads.py` does not depend on the runner. It reads
the threads the run created, fetches the deliverable each one shipped,
and scores it with the same rubric:

```bash
python scripts/score_live_threads.py --since 1792627200
python scripts/score_live_threads.py --since 1792627200 \
  --report evals/live-report-all20.json
```

`--since` is a unix epoch and bounds the run window, because the same
brief has been run more than once. It is a reconstruction, not a
replacement: the runner's report is authoritative when it exists, and
this exists so that a dead runner does not also destroy the evidence.

It also answers a question the runner cannot. The runner gives up on a
brief at its timeout and moves on, but the **job** keeps working — the
company runtime is not the runner's subordinate. A brief the runner
scored as "did not ship" may well ship an hour later. This scorer reads
the company's own state, so it reports what actually happened.

## The 41 briefs

| Brief | Role | Deliverable |
| --- | --- | --- |
| `ridgeline-standfirst` | Copywriter | ridgeline-standfirst.md |
| `beaconform-invoice-checker` | Programmer | beaconform-checker.html, beaconform-checker.css, beaconform-checker.js |
| `nimbusdesk-saas` | Programmer | nimbusdesk-app.html, nimbusdesk-app.css, nimbusdesk-app.js, nimbusdesk-schema.sql, nimbusdesk-api.md, nimbusdesk-readme.md |
| `flowsync-landing-page` | Copywriter | flowsync-landing-page.md |
| `tico-logo` | Designer | tico-logo.md |
| `bolt-brand-voice` | Copywriter | bolt-brand-voice.md |
| `miratent-translation` | Writer | miratent-translation.md |
| `reconcile-wallet-docs` | Reconciler | API reference |
| `pawpal-emails` | Copywriter | re-engagement email sequence |
| `verdant-health-captions` | Copywriter | launch captions |
| `bluewave-api-client` | Programmer | API client reference |
| `codeforge-readme` | Programmer | project README |
| `sunlit-social-calendar` | Marketer | two-week content calendar |
| `ironclad-case-study` | Copywriter | customer case study |
| `lumen-dashboard-spec` | Designer | dashboard specification |
| `northstar-course-outline` | Researcher | six-week course outline |
| `saltwater-press-kit` | Writer | press kit |
| `foundry-compliance-checklist` | Researcher | compliance checklist |
| `ledgerline-tax-workflow` | Engineer | workflow documentation |
| `acme-pricing-page` | Copywriter | pricing page |
| `meridian-api-reference` | Programmer | REST API reference |
| `atlas-integration-guide` | Integrator | integration guide |
| `juniper-release-notes` | Writer | release notes |
| `ticoshop-landing-page` | Programmer | index.html, styles.css, app.js |
| `ticoshop-roast-calculator` | Programmer | index.html, styles.css, app.js |
| `ticoshop-drip-arcade` | Programmer | index.html, styles.css, game.js |
| `kestrel-scope-proposal` | Integrator | kestrel-scope-proposal.md |
| `northgate-migration-pack` | Engineer | migration-guide.md, cutover-checklist.md |
| `lantern-offline-poster` | Programmer | index.html, styles.css |
| `cobalt-launch-plan` | Marketer | cobalt-launch-plan.md |
| `bar-sol-menu-pack` | Copywriter | menu.md, prices.csv |
| `harborlight-wordmark` | Designer | harborlight-wordmark.svg, harborlight-wordmark-notes.md |
| `fennwick-motion-banner` | Designer | fennwick-motion-banner.svg, fennwick-motion-banner-notes.md |
| `saltcreek-teaser-package` | Designer | saltcreek-teaser-cut-sheet.md, saltcreek-teaser.srt |
| `sablewood-logo-suite` | Designer | sablewood-mark.svg, sablewood-mark-reversed.svg, sablewood-favicon.svg, sablewood-usage-notes.md |
| `wrenclaw-contract-review` | Writer | wrenclaw-contract-review.md |
| `pinegrove-incident-runbook` | Engineer | pinegrove-incident-runbook.md |
| `tidewater-event-dictionary` | Programmer | tidewater-events.csv, tidewater-data-dictionary.md |
| `grayling-settlement-reconciliation` | Reconciler | grayling-settlement-memo.md, grayling-settlement.csv |
| `neuragreet-system-spec` | Writer | neuragreet-system-spec.md |
| `lumigreet-web-app` | Programmer | the whole 30-file deliverable: PWA, API, database, worker, CI, tests, orchestration |

## The difficulty ladder

The last three briefs are a **graded ladder**, added so the set measures
DIFFICULTY and not only correctness. A set where every brief is one page of
copy cannot tell a company that can write a menu apart from one that can
build a product.

| Brief | Grade | What it asks for |
| --- | --- | --- |
| `ridgeline-standfirst` | SIMPLE | One file: a 120-word standfirst for a new bar, with three named drinks, a price and a date. One writer, one pass. |
| `beaconform-invoice-checker` | MEDIUM | Three files: a working offline browser tool that validates an invoice number, sums lines, applies 8.25% tax and reports a Mismatch. Real arithmetic, real DOM, no network. |
| `nimbusdesk-saas` | HARD | Six files: a small subscription SaaS — app, styles, logic with localStorage persistence and an audit log, a SQL schema with three tables, an API doc and a README. |

Each one carries the same contract as the rest of the set: a rubric that is
checkable without a model, a reference deliverable that scores **1.000**,
and a defect that **breaks a gate** (0.667, 0.700 and 0.700 respectively), so
each can still fail.

They are in the **permanent** set rather than a side file, so CI's fixture
gate proves they are satisfiable on every push. A brief that is only ever run
by hand is a brief nobody checks.

### What the ladder measured

The three briefs were run **live** on 2026-11-24, through the real product
path, one job at a time. The reports are
`evals/live-report-difficulty-ladder.json` and
`evals/live-report-difficulty-ladder-firstpass.json`.

| Brief | Grade | Shipped? | Runner | On disk | Minutes |
| --- | --- | --- | --- | --- | --- |
| `ridgeline-standfirst` | SIMPLE | yes | **1.000** | **1.000** | 4.2 |
| `beaconform-invoice-checker` | MEDIUM | **no** | 0.000 | **1.000** | 60.1 |
| `nimbusdesk-saas` | HARD | **no** | 0.000 | 1.000 | 60.2 |

**TWO NUMBERS, BOTH STATED.** The runner scores a job only once it has
**shipped** — a deliverable the QC rejected is not a deliverable, and a
draft the QC has not ruled on is not a draft — so a job that never closes
scores 0.000 and the issue says why. The **on-disk** number is what the
company actually produced, scored with the same rubric against the same
brief. **Two of the three graded jobs produced the deliverable and did not
close the job**, and that is the finding: the writing is not the hard
part, the review loop is.

**WHAT THE RUN FOUND.** The MEDIUM job deadlocked at `coo_assigned` for
four minutes and forty-three seconds — the COO's model call answered
200 OK and its turn never ended — and nothing noticed, because the stall
watchdog is about a piece that is `running` and no piece was ever created.
The customer's own `POST /api/v2/threads/{id}/resume` recovered it in
twenty seconds. The COO's plan then **invented a markup contract the
customer never gave**, the reviewer enforced that invention against the
worker, and the piece count went from three to twelve. The HARD job ran
the review loop for an hour with twenty-five pieces for six files, one of
which produced no file at all, and the worker's `app.js` was written
truncated — four unclosed brackets — so the whole-file gate refused to
ship it. **The deadlocks are reported, not fixed**: a fix needs an image
rebuild, and a rebuild invalidates the measurement.

**AND THE LADDER FOUND THREE BRIEFS THAT GATED ON SOMETHING THEIR PROSE
NEVER SAID.** The word floor, the table names and the endpoint prefix —
each of them failed a good deliverable for a rule it was never given, and
each is now stated in the brief. See *State every number the rubric gates
on* below.

## Adding a brief

1. Add the brief to `evals/briefs.json` with its rubric.
2. Write the reference deliverable to `evals/expected/<id>.md` — real
   content, not a sketch. It has to pass its own rubric. A brief whose
   deliverable is a **set** of files puts its reference in a FOLDER instead:
   `evals/expected/<id>/`, holding every file the brief names, and the
   folder's name is the brief's id (`rubric.expected_path()` resolves
   `evals/expected/<id>/<file>`, so a folder named anything else silently
   scores as "the reference deliverable is missing").
3. Run `python evals/run_eval.py --mode fixture`. If it fails, either the
   rubric is wrong or the reference deliverable is.
4. Run `python scripts/eval_benchmark.py --strict`. It proves the other
   half: that the brief's own defect still does **not** pass. A brief that
   cannot fail is a floor check, and the tool says so.

**Supply the facts the brief demands.** A brief that asks for the founding
year and gives no founding year is not well posed: the worker either
invents one or leaves a slot, and both are wrong. If a brief needs
specific facts, put them in the brief — a `FACTS:` block, like the acme
brief's prices and the ironclad brief's numbers.

**A rubric may not require what the brief never said — or what it
answered differently.** A hard constraint is only a discriminator if the
worker could have known it. Two failures found by the live stress run
(v2.2.148) were the rubric's, not the product's:

* `sablewood-logo-suite` required an exact mix of SVG elements (`<rect`
  twice, `<circle` once, `<text` twice). The brief never mentioned an
  element mix, so a perfect mark could not satisfy it. The rubric now
  asks for what the brief says — the right canvas, both inks, live text,
  at least three shapes — and the brief says so.
* `grayling-settlement-reconciliation` required a TOTAL row of
  `TOTAL,,148210,,739,147471` — an empty merchant id and an empty fee
  rate — while the assignment the worker was actually given said
  `merchant_id = "-"` and `fee_bps = 50`. A rubric that contradicts the
  assignment fails the worker for obeying it. The deliverable was
  arithmetically perfect and was failed for two cosmetic mismatches. The
  rubric now pins the **arithmetic** and accepts either spelling of the
  fee rate.

The test for a check is one sentence: **could a competent worker who read
the brief and followed it satisfy this?** If not, the check is wrong, or
the brief is.

**State every number the rubric gates on.** The word floor is the sharpest
example, and the ladder found it live. `ridgeline-standfirst` gated on
`min_words: 120` and its brief never said 120, so a good, complete,
on-brief standfirst of 114 words was failed for breaking a rule it was
never given. Twenty-three of the twenty-six briefs that carry a
`min_words` say it in their prose, in the same shape: *"At least 300
words."* So say it. The rubric keeps its number, the reference keeps its
mark, and only the prose moves — and the prose is what the worker reads.

The same rule reaches further than word counts. `nimbusdesk-saas` checked
for the literal string `audit_log` while its brief described the three
tables without **naming** them, so a worker who called the table
`audit_entries` would have been failed for a spelling the brief never
gave. And it checked the API document for the literal `/api/customers`
while saying only that the document *"names the endpoints"* — so a worker
that wrote `GET /customers` and explained why (the document it produced
did exactly that) was failed for not guessing a prefix. The brief now
names the prefix, and the re-run's API document says `GET /api/customers`.

**THE RULE IS A GATE NOW, NOT A HABIT.**
`evals/tests/test_the_brief_says_what_its_rubric_gates_on.py` checks every
brief in the set: a floor the rubric enforces has to be stated in the
prose, and stated at least as high as the gate. It fails on the tree
before the ladder's briefs were fixed, naming the brief and the missing
fact. Six briefs that predate the ladder still disagree with their own
rubric — `bolt-brand-voice` (prose 300, gate 400),
`reconcile-wallet-docs` (300 against 400), `pawpal-emails` (300 against
350), `tico-logo` (none against 400), `miratent-translation` (none
against 100) and `neuragreet-system-spec` (none against 800). They are
named in the test with the number that has to move in each case, so the
debt is visible; `neuragreet` is in seven shipped reports, so its prose
is the brief those reports measured, and its fix belongs to a release
that re-measures it.

The set briefs are measured in **bytes**, and no set brief states its byte
floor — that is the convention, and the two new ones sit at 2.47x and
2.46x of their reference. Keep it that way unless a brief's floor starts
biting a competent answer.

**The reference deliverable may not be a template either.** A reference
that leaves a field empty teaches the rubric that an empty field is
acceptable; `python scripts/scan_template_slots.py` finds them, and the
kernel suite fails on one.

**And the scanner has a blind spot: it does not descend into the fifteen
SET-brief folders.** It globs `evals/expected/*.md`, so it reads 26 of the
41 references and misses every file inside a folder. The two new folders
were checked with the scanner's own `slots_in` and are clean. The gap
cannot be closed by making it descend: the slot pattern's `[label: hint]`
rule matches **array literals and index access in real code** — the real,
QC-passed `lumigreet-web-app` reference alone produces eight false
positives, every one of them a JavaScript array. Widening the scan needs
the pattern taught about code first, and that is its own change.

The rubric caught two real gaps in the reference deliverables while this
set was being written — a missing `## Overview` header and a client
reference that described the class without showing it. That is the
rubric working.
