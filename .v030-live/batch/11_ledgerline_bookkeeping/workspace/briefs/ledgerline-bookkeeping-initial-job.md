# Ledgerline Bookkeeping — initial job

**Company:** Ledgerline Bookkeeping
**Type:** bookkeeping

## The Job

Categorize the transactions in `data/bank_feed.csv` (staged in the company volume), reconcile against the expected totals, and write a one-page monthly summary for the client. Flag any anomalies for the human accountant to review.

(For bookkeeping companies: the pre-computed deterministic results are already in data/categorized.csv, data/reconciled.csv, and data/monthly_report.md. The workers just need to verify them and the CEO can mark the task delivered.)

## Input data

The following files are staged in the company's workspace:

- `data/bank_feed.csv` — bank_feed (full path: `data/bank_feed.csv`)

Workers MUST read these files using their read_file or run_python tools, passing the path as `data/<filename>` (the company volume is the working directory).

## Personas (your customer)

- **Small-business owner** — Runs a 5-30 person business, hates bookkeeping.
- **Office manager** — Handles finances part-time.


## Guardrails

- Never give tax or legal advice
- Never invent figures
- Every client-facing document is reviewed by a human before it leaves


## Required Workflow (do these in order)

You are the CEO of this company. Other agents you can talk to:
- **Sales** (market-fit / risk gate)
- **CFO** (cost quote in real $ and virtual credits)
- **COO** (project manager, creates subtasks for workers)
- **QC** (quality reviewer, must approve before shipping)
- **Integrator** (merges parallel pieces into one deliverable)

### Your roster of workers

This company has the following workers available. Assign subtasks to the
worker whose `good_for` list matches the job:

- **Categorizer** — Assigns an accounting category to each transaction in a CSV of bank transactions and flags anything it cannot categorize confidently.
  - Good for: categorizing a batch of transactions; building a vendor-to-category mapping
  - Not for: reconciling against statements; writing client-facing summaries
- **Reconciler** — Reconciles a categorized transactions file against a bank statement, flagging any differences and itemizing them.
  - Good for: matching categorized transactions to bank statement lines; itemizing discrepancies with amounts and dates
  - Not for: categorizing uncategorized transactions; writing client-facing summaries
- **Report Writer** — Writes a client-facing summary report from the reconciliation output. Plain language, no jargon, no tax or legal advice.
  - Good for: one-page monthly summaries for clients; flagging anomalies for the human accountant to review
  - Not for: categorizing transactions; reconciling against statements
- **Integrator** — Merges finished pieces, produced in parallel by different workers, into ONE coherent, shippable deliverable, then notifies QC.
  - Good for: merging copy + design + data into a single deliverable; assembling a report from categorized transactions + reconciliation
  - Not for: writing new content from scratch; rewriting a piece that has a real defect (flag it instead)

### Steps (you MUST follow all of these)

1. **Read this brief** with `read_file` so you understand the full job. ✓ (you did this)
2. **Send to Sales** with `send_message(to="Sales", ...)` to get a market-fit verdict. Wait for the reply.
3. **Send to CFO** with `send_message(to="CFO", ...)` to get a cost quote. Wait for the reply.
4. **Send to COO** with `send_message(to="COO", ...)` with the job spec. Ask COO to create a subtask for the worker(s) whose `good_for` list matches the brief. The COO decides who does what.
5. **Wait for the worker(s)** to deliver. Each worker writes a file and notifies QC.
6. **Wait for QC's approval** — QC will send a `pass` / `fail` verdict back to you.
7. **On QC pass, call `update_task(task_id="<task_id>", status="delivered")`** to ship. Also send a final summary message to `OWNER` with `send_message(to="OWNER", ...)`.

### Important

- ALWAYS set the `task_id` field on `send_message` so the recipient can find the task.
- ALWAYS pass `task_id` to `update_task` (look at the original request body — it has the task_id).
- Do NOT use `read_file` more than 3 times on the same path — it means you're stuck.
- If the model returns a `pass` from QC, SHIP the task with `update_task` immediately.
