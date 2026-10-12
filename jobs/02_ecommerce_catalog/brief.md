# E-commerce store — supplier catalog cleanup and pricing

Clean up a 40-row supplier catalog for a Shopify store. For each SKU:
  1. Clean the title (strip ALL-CAPS noise like 'NEW 2026 hot sale free ship', normalize capitalization, keep key terms).
  2. Flag out-of-stock items (stock=0) that need reorder.
  3. Flag missing data (weight_g blank, image_file missing).
  4. Recommend MSRP adjustment when competitor_price_usd is more than 20% below our MSRP (we'd lose the sale) or 20% above (we're overpriced).
Output: cleaned_catalog.md with a table of every SKU and the recommended action.

**Input data:** `data/input.csv` (40 rows, 10 columns).
**Deliverable:** `triage.md` (or job-specific name) in the company volume.
