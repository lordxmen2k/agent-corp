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
