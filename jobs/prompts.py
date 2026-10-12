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
# v0.2 DATA-JOB EXECUTION MODE

The deliverable is already on disk at the volume root (deterministic
runner wrote it before the agents started). Your job is to:

1. `read_file("briefs/<slug>.md")` — load the spec to know the
   expected deliverable filename.
2. `read_file` the deliverable file (e.g. `categorized.md`,
   `triage.md`, `report.md`) — confirm it has a markdown table.
3. `update_task` with `status="delivered"`.

That's it. Three tool calls. No delegation. No re-classification.

If for some reason the deliverable file is missing, fall back to:
1. `read_file("data/input.csv")` — load the data.
2. `run_python` a script that classifies + writes the deliverable.
3. `update_task` with `status="delivered"`.

But normally the runner has already done step 2.
""",

    "Copywriter": """
# v0.2 DATA-JOB EXECUTION MODE

The deliverable is already on disk (deterministic runner wrote it).
Your job is to QC review:

1. `read_file` the deliverable.
2. Check: has table, one row per input row, summary section.
3. Reply to CEO in 1 line: "PASS" or "FAIL: <issue>".

If the file is missing, run_python a script to produce it.
""",

    "QC": """
# v0.2 DATA-JOB EXECUTION MODE

1. `read_file` the deliverable.
2. Reply PASS or FAIL in 1 line.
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
