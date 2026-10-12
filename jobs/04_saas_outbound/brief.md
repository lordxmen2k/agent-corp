# SaaS startup — outbound lead generation and email drafting

For a B2B SaaS startup, take 24 prospect records and produce personalized cold emails for the top 5 highest-fit leads. For each of the 24, score fit 1-10 based on: company size (right ICP), recent trigger (timing), likely_pain (relevance to our product), title (decision-maker).
For the top 5, write a 3-sentence email that:
  1. References the recent_trigger specifically
  2. Names the likely_pain and ties it to our product
  3. Has a low-friction CTA (one specific meeting slot, not 'let me know if interested')
Output: ranked.md with the full ranking + the 5 emails.

**Input data:** `data/input.csv` (24 rows, 11 columns).
**Deliverable:** `triage.md` (or job-specific name) in the company volume.
