# SaaS company — customer support tier 1 and ticket triage

Triage 40 customer support tickets for a SaaS product. For each ticket:
  1. Classify the TYPE: bug, billing, how_to, feature_request, churn_risk, account, performance, integration, other.
  2. Suggest a first response (template + 1-2 personalized sentences).
  3. Flag any ticket as ESCALATE if it's a churn_risk, a performance issue, or has priority='high' or 'urgent'.
  4. For bug tickets, write a 1-paragraph bug report with repro steps, expected vs actual, environment.
Output: triaged.md — table of all 40 tickets, then a 'Top 5 to escalate' section, then a 'Bug reports' section.

**Input data:** `data/input.csv` (40 rows, 9 columns).
**Deliverable:** `triage.md` (or job-specific name) in the company volume.
