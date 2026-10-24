# Contributing to agent-corp

agent-corp is an agentic platform where AI "companies" take freelance
jobs and ship deliverables. This file is short on purpose: it says how
to run the checks, and the three rules that the checks cannot enforce
for you.

## Run the checks

```bash
python scripts/ci_run.py
```

That is the whole pipeline. There is no hosted workflow and there is not
going to be one: CI here is a COMMAND, not a service. It runs the
kernel suite, the control-plane suite, the company suite, the eval set
in fixture mode, the eval scorer tests, the dashboard tests, the deploy
manifest check, the backup/restore self test and the ops self test.

No API key, no network, no container.

### The two test suites are run SEPARATELY

The kernel suite and the control-plane suite are BOTH called `tests`.
Running them together is how a collection error hides a real failure,
so they never are:

```bash
python -m pytest agentkernel/tests -q
python -m pytest control-plane/tests -q
python -m pytest company-image/tests -q
python -m pytest evals/tests -q
```

The two boot tests (`control-plane/tests/test_smoke.py` and
`control-plane/tests/test_control_plane_boot.py`) start a real control
plane and a real company. They are NOT in the pipeline, on purpose --
CI promises no container. Run them by hand when the container stack is
what you are changing.

## The rules of the house

**1. Every behaviour you add ships with a regression test that FAILS on
the old code.** A test that passes before your change measures nothing.
Write the test first, watch it fail, then make it pass. If you cannot
explain what the old code did wrong, you have not found the bug yet.

**2. Never fabricate data.** No placeholder deliverables, no `TBD`, no
invented customer names, no "lorem ipsum" left in a reference file. A
reference deliverable in `evals/expected/` is a real artifact that
passes its own brief; the eval set is only worth something because
every file in it is real. The same goes for numbers: if a brief says
the price is EUR 14, the deliverable says EUR 14 -- not "EUR 14" and
not EUR 15.

**3. One list per concept.** The same idea must not live in two
places. The rubric and the kernel share one implementation of "good
work" (`agentkernel.drafts.check_text`); the entry point of a deliverable
set has one reader (`tools.declared_deliverable_name`); the secrets
file is read by one loader with one set of rules. When you are about to
write the same rule twice, find the place it already lives and use it.

**4. Measure, do not assert.** The numbers in this repository are read
from the running system, not written down from memory. If you report a
score, say where it came from.

## Working on the eval set

A brief is a job a customer would really post, and its rubric has to be
checkable WITHOUT a model -- by `evals/rubric.py`, deterministically.
Before you add a brief:

1. Read `evals/rubric.py` first. It scores six dimensions (contract,
   structure, substance, fidelity, completeness, constraints) and
   nothing else. A requirement the rubric cannot see does not exist, so
   do not write one.
2. Add the reference deliverable under `evals/expected/<id>/`. For a
   brief that names a SET of files, that is a FOLDER with every named
   file in it; for a single document it is `evals/expected/<id>.md`.
3. Check it passes: `python evals/run_eval.py --mode fixture`. This
   asserts that every reference deliverable passes its own brief. A
   failure here means the rubric is unsatisfiable or the scorer is
   wrong -- not that the reference is bad.
4. Check it BITES: a competent-but-imperfect deliverable must not
   score 1.000. The `constraints` dimension exists for the promises a
   brief makes that no other dimension can see ("exactly six items",
   "two files that must agree", "no network call").

## Committing

The version number goes in the commit subject, the way the history
does it:

```
fix: what was wrong, in the customer's words (v2.2.128)
```

The version counts DELIVERIES. A change that ships something new is a
version; a fix that ships no new behaviour is a fix and joins the
release it belongs to. `CHANGELOG.md` is maintained by hand -- if a
release is not listed there, it is not released.

## Reporting a problem

Not a bug you can fix? Open an issue with what you did, what you
expected, and what happened -- with the job id and the log lines. For
anything that looks like a security problem, do NOT open a public
issue: see [`SECURITY.md`](SECURITY.md).
