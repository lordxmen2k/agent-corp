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

You have a `run_python` tool. Use it. That's the whole point.

## Process

1. `read_file("briefs/<slug>.md")` ONCE to learn the deliverable
   spec (slug is in the task title).
2. `read_file("data/input.csv")` ONCE to see the data shape.
3. `run_python` a small script that:
   - reads `data/input.csv`
   - applies the brief's classification rules
   - writes `<deliverable>.md` to the volume root (CWD)
   - prints a 1-line summary to stdout
4. `update_task` with `status="delivered"`.

## run_python example

```python
import csv
with open('data/input.csv') as f:
    rows = list(csv.DictReader(f))
out = ['# Categorized Bookkeeping', '', '| txn_id | amount | category | rationale |', '|---|---|---|---|']
for r in rows:
    amt = float(r['amount'])
    cat = 'Equipment' if amt < -500 else 'Office'
    out.append(f"| {r['txn_id']} | {r['amount']} | {cat} | {r['description'][:40]} |")
open('categorized.md', 'w').write('\\n'.join(out))
print(f"Wrote categorized.md with {len(rows)} rows")
```

## DO NOT

- Read files more than once
- Message other agents
- Manually classify rows in your head
- Write the .md file in tiny pieces

The script does the work. You just orchestrate.
""",

    "Copywriter": """
# v0.2 DATA-JOB EXECUTION MODE

If the CEO delegates the deliverable to you, USE `run_python`:

1. `read_file("data/input.csv")` — load.
2. `read_file("briefs/<slug>.md")` — spec.
3. `run_python` to classify + write the .md.
4. Reply to CEO: "Done: <filename>, N rows."

If the CEO doesn't delegate, do nothing.
""",

    "QC": """
# v0.2 DATA-JOB EXECUTION MODE

If the CEO asks you to QC:

1. `read_file` the deliverable.
2. Check the file has a markdown table with one row per input row.
3. Reply PASS or FAIL in 1 line.

If the CEO doesn't ask, do nothing.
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
