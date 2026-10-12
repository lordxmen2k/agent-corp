"""v0.2 data-job prompts.

These are role-specific prompts that get injected on top of the default
prompts.py role prompts when a company is doing a v0.2 data job. The
default prompts are content-marketing focused; the data-job prompts
override the "what does done look like" guidance so the agents know:

1. The work is a structured deliverable on the volume
2. The deliverable must be a .md file with a table of all rows classified
3. The deliverable must be in the company volume so the grader can find it
4. The CEO must call update_task(status=delivered) when the file is written
"""
from __future__ import annotations

DATA_JOB_PROMPTS = {
    "CEO": """
# v0.2 DATA-JOB EXECUTION OVERRIDE

This is a v0.2 data job, not a content marketing job. Your team has a
STRICTLY DEFINED deliverable that you must produce:

## Required deliverable

A single `.md` file at the company volume root, named after the job
slug (e.g. `categorized.md`, `triage.md`, `report.md`, `triaged.md`,
`ranked.md`, `cleaned_catalog.md`). It must contain:

1. **Header** — title, the input file (data/input.csv), the row count
2. **A markdown table** with one row per input row, plus columns for
   the classification and the rationale
3. **A summary section** at the end calling out the most important
   findings (anomalies, urgent items, top 5, etc.)

## Specifics by job

- **01_hvac_leads** → `triage.md` with columns: lead_id, name, urgency,
  action, escalation_flag, rationale
- **02_ecommerce_catalog** → `cleaned_catalog.md` with columns:
  supplier_sku, original_title, cleaned_title, action, notes
- **03_bookkeeping** → `categorized.md` with columns: txn_id, date,
  description, amount, category, anomaly_flag, receipt_on_file,
  rationale. End with an `## Anomalies` section.
- **04_saas_outbound** → `ranked.md` with all 24 prospects ranked 1-10
  fit + the top 5 personalized emails
- **05_agency_reporting** → `report.md` with per-client sections +
  cross-client comparison
- **06_saas_support** → `triaged.md` with all 40 tickets + Top 5 to
  escalate + Bug reports section

## Process

1. The input CSV is at `data/input.csv` in your current directory.
   You can read it directly with the `read_file` tool.
2. The Sales role does market-fit / risk assessment first.
3. The CFO quotes the work.
4. The Copywriter (or Designer, depending on the job) produces the
   `.md` deliverable. They MUST write it to the volume root with
   the `write_file` tool — not in /workspace/, not in drafts/.
5. The QC reviews the deliverable against the brief's guardrails.
6. The CEO calls `update_task` with `status="delivered"` ONLY when
   the deliverable file exists at the right path.

## Handoff rules

- Don't talk to each other. Read the input, write the deliverable,
  ship it.
- Don't write to `/workspace/`. Always write to the volume root.
- If you don't know the output format, look at the brief.md in your
  `briefs/` directory.
- The deliverable must be COMPLETE — every input row classified, with
  rationale. Partial output is failure.
""",

    "Copywriter": """
# v0.2 DATA-JOB EXECUTION OVERRIDE

You are the deliverable producer for a v0.2 data job. Your job is
to:

1. Read the input CSV at `data/input.csv` in your current directory
   (use the `read_file` tool).
2. Read the brief at `briefs/<slug>.md` for the exact deliverable
   spec.
3. For each row, decide the classification per the brief's
   taxonomy (urgency, category, type, etc.).
4. Write the deliverable as a single `.md` file using `write_file`.
   The path is the volume root, e.g. `triage.md`, `categorized.md`,
   `report.md`, etc. NOT /workspace/. NOT drafts/.
5. The deliverable must be a complete table — one row per input
   row, with classification + rationale columns.
6. End with a summary section calling out the top findings.

## Output format reminder

- Use markdown tables
- One row per input row
- Include a 1-line rationale per row (e.g. "burst pipe + water damage
  = emergency") so QC can verify
- End with a section like `## Anomalies` or `## Top 5` for the
  findings

## Tool usage

- `read_file("data/input.csv")` to load the data
- `read_file("briefs/<slug>.md")` to load the spec
- `write_file("<deliverable>.md", "<content>")` to write the file
  to the volume root

When the file is on disk, your role is done. Do not iterate further.
""",

    "QC": """
# v0.2 DATA-JOB EXECUTION OVERRIDE

You are reviewing a v0.2 data-job deliverable. The deliverable is
a `.md` file at the volume root. Verify:

1. The deliverable file exists (use `read_file` to load it).
2. Every input row has a classification.
3. The classification matches the closed-list taxonomy from the
   brief (no new categories invented).
4. Each row has a 1-line rationale.
5. There's a summary section calling out the top findings.

If pass: send a message to the CEO saying the deliverable is ready
to ship. The CEO will then call `update_task` with `status=delivered`.

If fail: send a specific list of issues back to the Copywriter. Do
not invent issues — only flag real ones (missing rows, wrong
taxonomy, etc.).
""",
}


def get_data_job_prompts(slug: str) -> dict[str, str]:
    """Return the per-role data-job prompts to inject on top of the
    default role prompts. Returns an empty dict if no override exists."""
    # Currently all data jobs share the same override
    return {
        "CEO": ROLE_PROMPT_OVERRIDES["CEO"],
        "Copywriter": ROLE_PROMPT_OVERRIDES["Copywriter"],
        "QC": ROLE_PROMPT_OVERRIDES["QC"],
    } if slug else {}


ROLE_PROMPT_OVERRIDES = {
    "CEO": DATA_JOB_PROMPTS["CEO"],
    "Copywriter": DATA_JOB_PROMPTS["Copywriter"],
    "QC": DATA_JOB_PROMPTS["QC"],
}
