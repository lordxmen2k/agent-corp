# Lumen Analytics — Final Deliverable

**Job:** Suggest 3 chart types for a quarterly revenue dashboard
**Delivered:** True

**File:** `workspace/jobs/088be414-703c-40cc-adf6-d7350d963b2e/chart-type-recommendations.md`

```
# Quarterly Revenue Dashboard: 3 Chart Recommendations

These three charts are the minimum set a skeptical SMB owner needs to read a quarter's revenue performance. They are ordered by importance to a quarterly review: trend first, mix second, performance vs. plan third. Every spec below is implementable by a dashboard builder with no follow-up questions.

## 1. Column Chart — Quarterly Revenue (This Year vs. Last Year)

**Chart type:** Vertical column (bar) chart with two grouped series per quarter.

**What it shows and the question it answers:**
Total revenue for each of the last four quarters, side by side with the same quarter one year earlier. It answers the single question an SMB owner asks first: *"Is revenue going up, and is this quarter better than the same quarter last year?"*

**When to use:** Quarterly business reviews, board updates, and any time the reader needs to see the trajectory of revenue across time and compare year-over-year performance at a glance.

**When NOT to use:** Do not use if the dataset contains more than eight quarters (the chart gets crowded and bars shrink). Do not use if the goal is to break revenue down by segment — use Chart 2 for that.

**Dimensions and format:** 800 × 500 px (4:2.5 aspect ratio). Responsive: scales to 100% of the dashboard panel width on screens ≥ 640 px, with height auto-derived to preserve the 4:2.5 ratio. Minimum width 320 px. PNG export at 2× for printed reports. SVG export for web embedding.

**Layout and composition:** Landscape orientation. X-axis: 4 quarter categories (Q1–Q4). Y-axis: Revenue in USD, starting at $0. Two series grouped side by side per quarter: "This Year" on the left of each pair, "Last Year" on the right. 8 bars total. No trend line, no smoothing, no annotations other than data labels.

**Color palette (hex):**
- This Year series: `#1F4E79` (deep blue, AA contrast on white)
- Last Year series: `#9CA3AF` (neutral gray, AA contrast on white)
- Axis text: `#374151`
- Gridlines: `#E5E7EB`
- Background: `#FFFFFF`

**Typography:**
- Chart title: Inter, 18 px, 600 weight
- Axis titles: Inter, 12 px, 500 weight
- Tick labels: Inter, 11 px, 400 weight
- Legend: Inter, 12 px, 500 weight
- Data labels above each bar: Inter, 11 px, 500 weight, color `#1F2937`
- Source line: Inter, 10 px, 400 weight, color `#6B7280`

**Exact on-asset text:**
- Chart title: `Quarterly Revenue: This Year vs. Last Year`
- Y-axis title: `Revenue (USD)`
- X-axis title: `Quarter`
- X-axis tick labels: `Q1`, `Q2`, `Q3`, `Q4`
- Y-axis tick labels: `$0`, `$200K`, `$400K`, `$600K`, `$800K`, `$1M` (rescale to actual data)
- Legend entries: `This Year`, `Last Year`
- Data labels: dollar-formatted value above each bar (e.g., `$612K`, `$548K`)
- Source line (bottom-left): `Source: Lumen Analytics, internal financials`

**One-sentence justification:** A skeptical SMB owner wants the trend first, and a side-by-side year-over-year column chart is the fastest, most defensible way to see whether the business is actually growing.

---

## 2. Horizontal Bar Chart — Revenue by Product or Service Line

**Chart type:** Horizontal bar chart, one bar per product or service line, sorted descending by revenue.

**What it shows and the question it answers:**
Total revenue for the current quarter broken down by product or service line, ranked from largest to smallest. It answers: *"Which products or services are actually making us money this quarter, and which are dragging?"*

**When to use:** Use when the SMB owner needs to decide where to focus sales effort, inventory, or marketing spend for the next quarter, or when validating a suspicion that one product is doing all the work.

**When NOT to use:** Do not use if there are more than 8 product lines (group the long tail into "Other" so the chart stays readable). Do not use if the reader needs revenue mix over multiple quarters — use a stacked column for that case.

**Dimensions and format:** 800 × 500 px. Same responsive behavior as Chart 1. On screens narrower than 480 px, swap to a vertical column orientation so product names remain legible.

**Layout and composition:** Landscape orientation. Y-axis: product or service line names (4–7 entries, sorted descending by revenue). X-axis: Revenue in USD, starting at $0. One bar per product, no grouping, no stacking. The single highest-revenue bar uses the primary color; all remaining bars use a single neutral color so the leader stands out without distorting the data.

**Color palette (hex):**
- Top bar (leader): `#1F4E79` (deep blue)
- All other bars: `#6B7280` (neutral gray)
- Axis text: `#374151`
- Gridlines (vertical, light): `#E5E7EB`
- Background: `#FFFFFF`

**Typography:**
- Chart title: Inter, 18 px, 600 weight
- Axis titles: Inter, 12 px, 500 weight
- Tick labels: Inter, 11 px, 400 weight
- Data labels at the end of each bar: Inter, 11 px, 500 weight, color `#1F2937`
- Source line: Inter, 10 px, 400 weight, color `#6B7280`

**Exact on-asset text:**
- Chart title: `Revenue by Product Line — Q[X] [Year]` (e.g., `Revenue by Product Line — Q4 2024`)
- Y-axis tick labels: actual product names, e.g., `Core Subscription`, `Add-on Services`, `Hardware`, `Training`, `Other`
- X-axis title: `Revenue (USD)`
- X-axis tick labels: `$0`, `$100K`, `$200K`, `$300K`, `$400K` (rescale to data)
- Data labels: dollar-formatted value at the end of each bar (e.g., `$284K`, `$192K`)
- Source line: `Source: Lumen Analytics, Q[X] [Year] close`

**One-sentence justification:** A skeptical SMB owner who suspects one product is carrying the business can confirm it in five seconds when the bars are sorted and the leader is visually emphasized.

---

## 3. Combo Chart (Bar + Line) — Actual vs. Target Revenue

**Chart type:** Vertical column chart for actual revenue with an overlaid line (with markers) showing the target/plan value, per quarter.

**What it shows and the question it answers:**
Actual revenue for each of the last four quarters plotted against the target the owner set for that quarter. It answers: *"Did we hit our number this quarter, and how far off were we?"*

**When to use:** Use in any monthly or quarterly review where the owner is holding themselves or the team accountable to a written plan with specific revenue targets.

**When NOT to use:** Do not use when there is no defined quarterly target — the line has nothing to anchor to and the chart loses its purpose. Do not use for daily or weekly data; quarters are the right cadence for an SMB owner.

**Dimensions and format:** 800 × 500 px. Same responsive behavior as Chart 1. Line markers are 6 px filled circles, visible at 1× and 2× export.

**Layout and composition:** Landscape orientation. X-axis: 4 quarters (Q1–Q4). Y-axis: Revenue in USD, starting at $0. One bar per quarter showing actual revenue. One line with 4 markers showing the target. When actual is at or above target, the bar uses the success color; when actual is below target, the bar uses the warning color. The target line is drawn on top of the bars in a contrasting color.

**Color palette (hex):**
- Bar — actual at or above target: `#15803D` (green, AA contrast on white)
- Bar — actual below target: `#B91C1C` (red, AA contrast on white)
- Target line and markers: `#1F4E79` (deep blue), 2 px stroke, 6 px marker
- Axis text: `#374151`
- Gridlines: `#E5E7EB`
- Background: `#FFFFFF`

**Typography:**
- Chart title: Inter, 18 px, 600 weight
- Axis titles: Inter, 12 px, 500 weight
- Tick labels: Inter, 11 px, 400 weight
- Legend: Inter, 12 px, 500 weight
- Data labels: Inter, 11 px, 500 weight
- Source line: Inter, 10 px, 400 weight, color `#6B7280`

**Exact on-asset text:**
- Chart title: `Revenue: Actual vs. Target — [Year]`
- Y-axis title: `Revenue (USD)`
- X-axis title: `Quarter`
- X-axis tick labels: `Q1`, `Q2`, `Q3`, `Q4`
- Y-axis tick labels: scaled to data, e.g., `$0`, `$200K`, `$400K`, `$600K`, `$800K`
- Legend entries: `Actual`, `Target`
- Data labels: dollar value above each bar and beside each target marker (e.g., `$612K` actual, `$600K` target)
- Source line: `Source: Lumen Analytics; targets set in [Year] annual plan`

**One-sentence justification:** A skeptical SMB owner does not need a narrative — they need to see, in one glance, whether this quarter's number clears the bar they set for themselves.

---

## How to read this dashboard

Read Chart 1 first to see whether revenue is actually growing year over year. Use Chart 2 to find out which product lines are driving that result, and which are not. Finish with Chart 3 to check whether the actuals cleared the targets you set in your annual plan; if any quarter's bar sits below the line, the gap between them is the exact number you and your team need to discuss.

```
