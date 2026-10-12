# Local HVAC company — lead triage and routing

Triage 60 inbound leads for a local plumbing/HVAC company in South Florida. For each lead, decide:
  1. URGENCY (emergency / standard / quote) — emergency = water leak, no hot water, burst pipe, or any safety risk; standard = routine repair the customer is happy to schedule this week; quote = install/quote request with no rush language.
  2. ACTION (call back within 1 hour / schedule this week / send quote with availability) based on urgency + status + job value.
  3. ESCALATION if data is missing (no phone number, no email).
Output: a triage.md with a table of every lead (id, urgency, action, escalation flag, 1-line rationale).

**Input data:** `data/input.csv` (60 rows, 11 columns).
**Deliverable:** `triage.md` (or job-specific name) in the company volume.
