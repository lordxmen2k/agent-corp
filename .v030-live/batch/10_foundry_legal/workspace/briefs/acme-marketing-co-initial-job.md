# Acme Marketing Co — initial job

**Company:** Acme Marketing Co
**Type:** marketing_agency

## The Job

Write 3 email subject lines for a SaaS free trial campaign

## Input data

The following files are staged in the company's workspace:

_no input data staged_

Workers MUST read these files using their read_file or run_python tools, passing the path as `data/<filename>` (the company volume is the working directory).

## Personas (your customer)

- **Skeptical SMB owner** — Watches every dollar.
- **First-time founder** — Excited but anxious about budget.


## Guardrails

- no competitor logos
- no AI watermarks
- factual claims sourced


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

- **Copywriter** — Writes finished marketing copy (email subjects, body copy, taglines, social posts). Delivers ready-to-ship text, not outlines or drafts.
  - Good for: writing email subject lines and body copy; writing ad copy, taglines, and headlines; writing landing page copy
  - Not for: visual design or layout; data analysis or number crunching
- **Designer** — Produces the visual asset deliverable. Until image generation is wired in, delivers a complete asset specification document (concept, dimensions, palette, typography, on-asset text) detailed enough that a production tool or human could build it.
  - Good for: social media tiles and banners; landing page mockups; email header design specs
  - Not for: written copy; data analysis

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
