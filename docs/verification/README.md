# End-to-end verification — six real deliverables

Produced by the live product path on the fixed runtime:
`POST /api/v2/threads` → `POST /api/v2/threads/{id}/dispatch` → the legacy
company runtime → OWNER → CEO → Sales/CFO → COO → worker → QC → CEO → deliver.

Each file was written by the worker to its **pinned** output path, reviewed
by the QC, and shipped by the CEO only after the QC passed it.

| Deliverable | Task | File | Size | Words | QC verdict |
|---|---|---|---|---|---|
| FlowSync landing page | `9ce5c6fe` | `flowsync-landing-page.md` | 2 091 B | 366 | pass |
| Bolt brand voice guide | `5f4c18fc` | `bolt-brand-voice.md` | 7 018 B | 1 197 | pass |
| MiraTent ES translation | `8b661d49` | `miratent-translation.md` | 799 B | 136 | pass |
| `reconcile_wallet` API docs | `87ac5397` | `reconcile-wallet-docs.md` | 9 437 B | 1 459 | pass |
| PawPal email sequence | `cb1b3337` | `pawpal-emails.md` | 6 377 B | 1 102 | pass |
| Tico logo brief | `e0674fb2` | `tico-logo.md` | 10 501 B | 1 839 | pass |

Reproduce the check with:

```sh
python scripts/verify_deliverables.py 9ce5c6fe 5f4c18fc 8b661d49 87ac5397 cb1b3337 e0674fb2
```

It fails (exit 1) unless every task is `delivered`, every final subtask is
`passed` with verdict `pass`, every file carries the pinned deliverable
filename, and every file is non-empty.

## Notes on the two jobs that went round a loop

Both went through a real QC rejection and a real revision — the point of the
kernel fixes in `v2.2.20`–`v2.2.31` was to make that loop *work*.

* **`87ac5397` (reconcile_wallet docs)** — the QC rejected the first draft.
  The revision was planned, the failed subtask superseded, and the second
  draft passed.
* **`e0674fb2` (Tico logo)** — three rounds. Round 1 was a genuine QC
  rejection with four specific corrections (including a factual one: Archivo
  Black is free for commercial use under the SIL Open Font License 1.1).
  Round 2 failed a deterministic check for missing `dimensions` /
  `typography` / `on-asset text` sections that the assignment never
  mentioned — the kernel now puts the role card's required sections in the
  assignment. Round 3 passed.

## The eval set

The six deliverables above are the **reference outputs** for six of the
twenty briefs in the eval set (`evals/`). The other fourteen are reference
outputs written to the same standard, and every one of the twenty passes
its own rubric:

```sh
python evals/run_eval.py --mode fixture
```

Two of the briefs have since been run through the **live** product path and
scored with the same rubric:

| Brief | Task | Words | Rubric |
|---|---|---|---|
| `acme-pricing-page` | `92993163` | 1 175 | 1.00 on every dimension, all gates pass |
| `juniper-release-notes` | `56488f6c` | 479 | 1.00 on every dimension, all gates pass |
| `verdant-health-captions` | `110a445c` | 277 | 1.00 on every dimension, all gates pass |

All three were delivered. The reports are `evals/live-report-acme.json`,
`evals/live-report-juniper.json` and `evals/live-report-verdant.json`.

## The rubric scored a blank form 1.000, and that was a real bug

The `saltwater-press-kit` brief was run through the live path as job
`1b35506f`. It **shipped**, the QC passed it, and the rubric scored it
**1.000 on every dimension with every gate passing** — and the deliverable
was a blank form:

```
Press inquiries: [PRESS CONTACT NAME], [TITLE]
Email: [EMAIL]
Phone: [PHONE]
Founded: [FOUNDING YEAR]
```

Twenty-two unfilled fields. Not a press kit: a template with some prose
around it.

Two independent defects, both real:

**1. The check was a word list.** "No placeholders" was enforced by
`no_banned_phrases: [TODO, FIXME, placeholder, TBD, lorem ipsum]`, and
none of those five words is in `[EMAIL]`. A word list cannot see a
template. The kernel now has an always-on rule — a deliverable may not
contain an unfilled template slot — and it is enforced by the same
`drafts.check_text` that the QC path and the rubric both call, so the
three can no longer disagree. The rule fires for every role, including a
role card that defines no checks of its own; `_run_deterministic_checks`
used to return early in that case, which is precisely how the template
reached the QC with every check green.

A *slot* is a bracketed field name (`[EMAIL]`, `[TOWN, MAINE]`,
`[WHAT THEY DO: a hint]`). A note to a human in prose — `[pending client
confirmation: …]` — is not a slot, and neither is a markdown link, a
citation, a checkbox, or anything inside a code span.

**2. The brief demanded facts it never supplied.** It asked for the
founding year, the founders' names and the press contact, and gave none
of them. The worker did the only honest thing available and left the
fields empty. The briefs that work supply the facts they demand: the
acme brief states its three prices, and the ironclad brief carries a
`FACTS:` block. The saltwater and brand-voice briefs now do the same, and
the brand-voice reference deliverable — which had shipped 27 `[VERIFY]`
markers and invented numbers behind them — was rewritten against a
confirmed fact list.

A rubric that only measures what is easy to measure will happily pass a
blank form. The check has to be the same check the product enforces.

### The same brief, re-run after the fix

Job `109a5cc9` is the identical brief through the identical path, after
the fix. It shipped, the QC passed it, and the rubric again scored
**1.000 on every dimension** — and this time the score means something:

| | `1b35506f` (before) | `109a5cc9` (after) |
|---|---|---|
| Unfilled field slots | **22** | **0** |
| Words | 335 | 379 |
| Founding year | `[FOUNDING YEAR]` | 2016 |
| Founders | `[FOUNDER ONE NAME]`, `[TITLE]` | Mara Ellsworth (design and glaze), Jonah Pike (production and kiln) |
| Contact | `[EMAIL]`, `[PHONE]` | `press@saltwatercreative.test`, (207) 555-0148 |
| Rubric | 1.000, every gate passing | 1.000, every gate passing |

Same rubric, same score — but one of them is a press kit and the other is
a form. The report is `evals/live-report-saltwater-rerun.json`.

### The rubric and the QC are not the same judge

On `22454e23` (a second pricing-page run) the QC rejected the first draft
for a reason the rubric cannot see: *"the file opens with a level-1 header
'# Acme Analytics Pricing', but FORMAT requires level-2 headers only"*. The
rubric's `structure` check is a substring test for the section names, so it
would have passed that file.

That is by design, and it is the right relationship. The rubric measures the
things that can be checked without a model — the file, the sections, the
length, the filler, the required fields. The QC is the authority on
everything a rubric cannot see: heading levels, tone, factual accuracy, and
whether the answer is any good. A deliverable has to pass **both**. The
rubric is a floor, not a substitute for the review.

It also means the live runner only scores a deliverable once the job has
actually **shipped**. The file appears the moment the worker writes it,
which is before the QC has ruled on it; scoring at that point would measure
a draft, and a draft the QC has already rejected is exactly what the eval
must not pass.

The recalibration story is in those jobs. The first pricing page ran under a
240 s per-model-call timeout, which was too tight for a 1 175-word
deliverable: two calls were wasted on timeouts and the job needed **11**
kernel interventions to get through. The second ran under the recalibrated
420 s timeout, needed **2**, and had no timeout at all. The number came from
a measurement, not a guess — `scripts/measure_model_latency.py` times a real
generation, and a raw call for the same prompt takes ~20 s against the
agentic turn's four minutes.

## A timeout shorter than the thing it measures

The same lesson applies to the eval runner, and it was found the same way.
The live mode's default timeout was 900 s. Measured from the company task
history, the nine jobs that shipped took 397, 489, 720, 766, 847, 1041,
1434 and 1732 s — so **four of the nine would have been reported as "the
job did not ship" by a runner that gave up first**. A timeout that is
shorter than the work it is measuring does not measure it.

The default is now 3600 s, the runner distinguishes *"we ran out of
patience"* from *"the job died"*, and `--attach` scores a job that was
already dispatched instead of opening a second one:

```sh
python evals/run_eval.py --mode live --brief saltwater-press-kit \
  --attach 98a7c5a04a82 --timeout 3600
```

`scripts/show_job_durations.py` prints the measured span of every job in
the company, so the next recalibration starts from data.
