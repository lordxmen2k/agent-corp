# The eval set

20 briefs, a deterministic rubric, a runner, and CI.

## Why

Quality was never given a definition. Every check so far was a human
reading a file and deciding, which does not scale, does not produce a
number, and does not survive a rewrite of the kernel. The eval set makes
"did the company do the job well?" a question with an answer.

## What is here

| Path | What it is |
| --- | --- |
| `evals/briefs.json` | The 20 briefs. Each carries the brief text, the requirements, and the rubric its deliverable is judged against. |
| `evals/expected/` | The reference deliverable for each brief. Six of them are the **real, QC-passed** deliverables from the end-to-end verification run; the other fourteen are reference outputs written to the same standard. |
| `evals/rubric.py` | The scorer. Five dimensions, every one objectively checkable. |
| `evals/run_eval.py` | The runner. Two modes: `fixture` and `live`. |
| `ci/ci.yml` | The CI workflow. It runs the kernel suite, the fixture eval and the deploy-manifest check on every push. It needs no secret. |
| `scripts/ci_run.py` | Runs exactly what CI runs, locally. A green local run means a green CI run. |

> **The CI workflow lives in `ci/`, not in `.github/workflows/`.** Pushing a
> file under `.github/workflows/` needs a git token with the `workflow`
> scope, and the token configured for this repo does not have it. To turn
> it on, copy `ci/ci.yml` to `.github/workflows/ci.yml` and push with a
> token that has the scope (a classic PAT with `workflow`, or a
> fine-grained token with "Workflows: write"). Until then, run
> `python scripts/ci_run.py`.

## The rubric

| Dimension | What it checks | Gate? |
| --- | --- | --- |
| `contract` | the file is the file the brief asked for | yes |
| `structure` | every required section is present | yes |
| `substance` | it clears the minimum word count | yes |
| `fidelity` | no placeholder or banned filler | yes |
| `completeness` | every required field is there | no (weighted) |

The first four are the kernel's own deterministic checks — the pinned
file, the role card's `required_sections`, `min_words` and
`no_banned_phrases`. The kernel does not score those, it **fails the
subtask** on them, so the rubric must not be more forgiving than the QC.
A file the kernel would reject cannot pass here.

`completeness` is the rubric's own dimension and stays weighted: it says
how much of what was asked for is actually there.

The content rules come from `agentkernel.drafts.check_text` — the same
function the QC path uses. The rubric and the kernel cannot disagree
about what "good" means, because there is only one implementation.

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
push path. It is available as a manually triggered GitHub workflow, or
locally:

```bash
python evals/run_eval.py --mode live --base-url http://localhost:8080
python evals/run_eval.py --mode live --brief acme-pricing-page
```

## The 20 briefs

| Brief | Role | Deliverable |
| --- | --- | --- |
| `flowsync-landing-page` | Copywriter | landing page |
| `tico-logo` | Designer | logo specification |
| `bolt-brand-voice` | Copywriter | brand voice guide |
| `miratent-translation` | Writer | Spanish translation |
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

## Adding a brief

1. Add the brief to `evals/briefs.json` with its rubric.
2. Write the reference deliverable to `evals/expected/<id>.md` — real
   content, not a sketch. It has to pass its own rubric.
3. Run `python evals/run_eval.py --mode fixture`. If it fails, either the
   rubric is wrong or the reference deliverable is.

The rubric caught two real gaps in the reference deliverables while this
set was being written — a missing `## Overview` header and a client
reference that described the class without showing it. That is the
rubric working.
