# Ledgerline — quarterly tax filing workflow

## Overview

Ledgerline automates quarterly tax filings for small businesses. Once a
quarter closes, the system collects the period's transactions, computes
the liability, produces the return in the correct jurisdiction's format,
and submits it — or hands it to a human when something needs judgement.

The workflow runs unattended for the straightforward case. Its purpose is
to make the exceptional case visible: a filing that needs a person is
raised to a person, quickly, with everything they need to decide.

## Triggers

The workflow starts when **one** of the following happens:

- the quarter's end date passes, at 02:00 local time on the following
  day, for every business whose filing schedule is marked as automatic;
- a business's accountant marks the quarter as "ready to file" in the
  dashboard, which starts the same workflow immediately for that
  business;
- a filing deadline is amended by the tax authority and a business's
  schedule is rescheduled to match.

A trigger never runs the workflow twice for the same business and
quarter. The pair is the idempotency key, and the system refuses a
second run for a pair that is already complete.

## Steps

1. **Close the period** — the accounting system. The workflow marks the
   quarter as closed in the accounting system, which freezes the
   transactions that belong to it. A quarter that is already closed is
   detected here and the workflow continues rather than failing.
2. **Collect transactions** — the accounting system. Every transaction
   dated inside the closed period is pulled with its account, tax code
   and currency. Transactions without a tax code are held aside, not
   dropped, and are picked up by step 6.
3. **Compute the liability** — the tax engine. Liability is computed
   per jurisdiction from the collected transactions, applying the rates
   and thresholds that were in force **on the transaction date**, not the
   rates in force today. A rate change mid-quarter is therefore handled
   correctly without intervention.
4. **Validate the return** — the tax engine. The computed return is
   checked against the jurisdiction's schema: required fields present,
   totals internally consistent, every figure within the plausible range
   for the business's size. The return is not yet submitted.
5. **Render the return** — the filing system. The validated return is
   rendered into the jurisdiction's required file format, with the
   submission metadata attached. Rendering is deterministic: the same
   return always produces byte-identical output, which is what makes
   the audit trail meaningful.
6. **Reconcile held transactions** — the dashboard. Any transaction
   held aside in step 2 is listed for a human with its tax code
   missing. This is the first point at which the workflow may need
   attention, and it is a separate step so that the hold is visible even
   when the rest of the filing succeeds.
7. **Submit** — the filing system. The rendered return is submitted to
   the tax authority's intake endpoint, and the submission reference is
   recorded. Submission is the only step that leaves the system.
8. **Confirm and close** — the filing system and the accounting system.
   The submission reference is written back to the quarter, and the
   workflow marks the quarter as filed. The workflow is now complete and
   will not run again for that business and quarter.

## Failure Handling

**The accounting system is unreachable when the period is closed.** The
workflow retries with exponential backoff for up to thirty minutes. If
the system is still unreachable, the run is marked as *deferred* rather
than *failed*, and it is retried at the next scheduled attempt. Nothing
is filed, and no partial state is written.

**A transaction has no tax code.** The transaction is held aside and
listed for a human in step 6. The filing itself continues with the
transactions that do have a tax code, and the return is submitted with
the remainder left out. The return records that it excludes held
transactions, so a reviewer can see the gap rather than infer it. The
filing is not delayed by one missing code, because a late filing is a
worse outcome than a filing with a visible, reconcilable gap.

**A validation check fails.** The workflow stops before step 5 and
raises the failure to the dashboard with the specific check that failed
and the figures involved. No return is rendered and nothing is
submitted. A validation failure is always a human decision — the
workflow does not adjust a figure to make it fit.

**The filing authority rejects the submission.** The submission
reference is not recorded and the quarter stays open. The rejection
reason is captured in full and raised to the dashboard. The workflow
does not resubmit automatically: a rejected return is a correctness
question, and resubmitting the same figures would just be rejected
again.

**The run is interrupted part-way through.** Every step is idempotent
and records its own completion, so an interrupted run resumes at the
first step that has not completed. A run that had already submitted is
not resubmitted, because step 7 checks for an existing submission
reference before it sends anything.

## Audit Trail

For every run, the system records:

- the **trigger** — what started the run, and when;
- the **input set** — the transaction identifiers, their tax codes, and
  the transaction dates the liability was computed from;
- the **rate set** — the jurisdiction, the rates applied, and the date
  each rate took effect, so a later rate change cannot make a past
  filing look wrong;
- the **figures** — the computed liability, the per-jurisdiction
  breakdown, and the value of every transaction held aside;
- the **rendered artefact** — the exact file that was submitted, stored
  byte-for-byte with its hash, so the record of what was filed is the
  file itself and not a description of it;
- the **submission** — the timestamp, the reference returned by the tax
  authority, and the response, whether it was accepted or rejected;
- the **decisions** — every point at which a human was involved, who
  was involved, what they changed, and when.

The audit trail is append-only. A run cannot be edited after the fact,
and correcting a mistake is done by filing an amended return, which
creates a new entry that references the original.
