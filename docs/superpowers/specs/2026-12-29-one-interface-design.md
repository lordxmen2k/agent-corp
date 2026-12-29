# One interface for the dashboard — design

Date: 2026-12-29
Author: Gerald Enrique Nelson Mc Kenzie (lordxmen2k@gmail.com)
Copyright: Tico Internet LLC
Status: approved by the operator on 2026-12-29 ("keep going until done, use your best judgement")

## 1. The problem, in the operator's words

> "I want to turn the dashboard interface into a SPA because right now its too
> convoluted, so please make the interface easy to use and navigate we have the
> multiple corporations all disjointed, and reset the data we have too many old
> jobs that are not usable keep last 3 only"

The dashboard is already a Vite + React + react-router-dom 6 single-page
application. What makes it convoluted is not the rendering model; it is that
the bundle ships **two applications inside one router**:

* `dashboard/src/App.tsx` renders a top header chrome and owns three v1 routes
  (`/`, `/onboarding`, `/c/:id`), then delegates `/v2/*` to a second app.
* `dashboard/src/v2/App.tsx` renders a sidebar chrome and owns the v2 routes.

So the v2 sidebar application renders **inside** the v1 header, and the two
surfaces disagree about what the product is. The v1 surface is company-first
(a grid of company cards, a company detail page with jobs, log, team, catalog,
pings, credits, an office view). The v2 surface is bot-first (threads, bots,
routines, plugins, operator, settings). Neither surface can reach the other's
features: the v2 nav has no company entry at all, and company identity in v2 is
inferred per thread from an `assigned_bots` entry of the form `legacy:<id>`.

Three further defects follow from that shape:

1. **Five duplicate route-alias pairs** (`index`+`home`, `team`+`bots`,
   `work`+`threads`, `schedules`+`routines`, `connections`+`plugins`), so the
   same view has two URLs and the nav can only ever point at one of them.
2. **The company features are stranded.** Create-company, credits and recharge,
   the `never_decline` policy switch, the crew roster, the live log, the usage
   meter and the pings exist only under the v1 routes, which the v2 nav never
   links to.
3. **A latent dead link.** `CompanyDetail.tsx:194` navigates to
   `/companies/{id}`, which no route matches.

## 2. What was decided before this design

* **One company.** The operator chose to collapse to a single corporation;
  Northwind Labs (`178ad5f5cb64`) survives. The other ten rows were deleted
  through the product's own API on 2026-12-29, after a verified backup
  (`/volume1/docker/agent-corp/data/backup-2026-12-29`, 5.1 GB).
* **"Keep last 3" is a view filter, not a deletion.** There is no hard delete
  anywhere in the product: `DELETE /api/v2/threads/{id}`
  (`control-plane/app/v2_api.py:870-882`) only sets `state = "abandoned"`, and
  the legacy job path has only `retire`. The operator chose to hide the old
  work in the interface and keep the data.
* **The API key stays as it is.** The operator declined to rotate the key that
  appears in clear text in the dashboard's rendered nginx config.

## 3. The shape of the answer

One application, one chrome, one route per view, and the company features
folded into it.

### 3.1 One application

`dashboard/src/main.tsx` mounts a single app. The v1 header chrome is deleted;
the v2 sidebar layout becomes the only chrome. `dashboard/src/App.tsx` and
`dashboard/src/v2/App.tsx` collapse into one router.

### 3.2 Canonical routes

| Route | View | Was |
|---|---|---|
| `/` | Work — the job queue | `/v2/work`, `/v2/threads`, and `/` was the company grid |
| `/new` | New job — the submit form | `/v2`, `/v2/home` |
| `/team` | Team — bots | `/v2/team`, `/v2/bots` |
| `/schedules` | Schedules — routines | `/v2/schedules`, `/v2/routines` |
| `/connections` | Connections — plugins | `/v2/connections`, `/v2/plugins` |
| `/company` | Company — the one company | `/c/:id` |
| `/operator` | Operator | `/v2/operator` |
| `/settings` | Settings | `/v2/settings` |
| `/onboarding` | Create a company (secondary) | `/onboarding` |

The landing page is the work queue, because that is what an operator opens the
product to see. Submitting a job is one click away in the nav.

### 3.3 Old paths keep working

Every path that existed before redirects to its canonical route, so bookmarks,
docs and links do not rot:

* `/v2/*` → the same path without the prefix.
* `/home` → `/`, `/threads` → `/work`, `/bots` → `/team`,
  `/routines` → `/schedules`, `/plugins` → `/connections`.
* `/c/:id` and `/companies/:id` → `/company` (the second one also fixes the
  dead link at `CompanyDetail.tsx:194`).

### 3.4 The Company page

The company features move into the single interface as one page. It shows the
company the product is running — and, when more than one exists, a selector
above it, so nothing is lost if a second company is ever created.

Sections: identity and standing policy (name, tagline, status, personas,
guardrails, the `never_decline` switch), credits (meter and recharge), crew
(the company's agent roster), activity (the live log), models and usage, and
pings.

### 3.5 The work queue shows the newest three

The Work view keeps the order it has today — newest by creation first, pin as a
tie-break (`orderThreads`, which the existing tests protect and which this
design does not touch) — and shows the **newest three** by default with a
control that reveals the rest. The filter is applied after ordering, so the
order rule and its tests are untouched.

### 3.6 Threads whose company is gone

Deleting the companies left threads carrying `legacy:<id>` markers for ids that
no longer exist. Deliverable preview and download, `AuthenticatedImage` and
`ChangesPanel` all fetch `/api/companies/<id>/deliverables/raw`, which now 404s
for those threads. The thread detail says so in words instead of offering a
link that fails: the company is named as removed and the deliverable actions
are disabled with the reason.

## 4. What is dropped, and why

* **The company grid** (`CompaniesList`). With one company a grid of one card
  is navigation for its own sake; the Company page replaces it, and a selector
  appears there only when there is more than one company.
* **The 2D office view** (`OfficeScene`, Phaser). It is a decorative view of a
  company that no longer has a second member to compare against, and it is the
  only reason the bundle carries Phaser.
* **Per-company job submit, deadline and retire** (the v1 Jobs tab). Threads
  are the product's unit of work; the two mechanisms were two ways to say the
  same thing, and the operator's own list of "old jobs" was about threads.

Nothing is deleted from the backend, so every one of these can return.

## 5. Testing

The dashboard suite is Node's built-in runner and is part of CI
(`scripts/ci_run.py`, step "Dashboard test suite"). It is green at 212 tests
before this work.

* Two existing tests assert on source structure and must move with the code:
  `dashboard/tests/v2-never-decline-switch.test.ts` reads
  `src/views/CompanyDetail.tsx` and `tests/ui_smoke.py` lists the v1 controls
  in `UI_CONTROLS`.
* New tests, each failing on the old tree on an assertion rather than an
  import: the canonical route table and its redirects, the newest-three
  default with its reveal control, and the company page carrying the policy
  switch, credits, crew and log.
* `npm run build` (`tsc -b && vite build`) must stay clean, because CI runs
  the test suite but not the type-check.

## 6. Risks

* **The v2 views are large.** `ThreadsView.tsx` and `HomeView.tsx` are the
  biggest files in the bundle; the changes here are confined to route
  registration, the list's visible slice, and the company-missing state.
* **The Python half of CI cannot run on this machine** — `pytest`, SQLAlchemy
  and PyYAML are absent from the interpreter CI uses, so the kernel,
  control-plane, company and ops suites report `No module named ...` before
  and after this change alike. This design touches no Python that CI runs
  except `tests/ui_smoke.py`, which CI does not execute.
* **Deployment is a separate step.** The NAS stack is live; shipping this means
  rebuilding the dashboard image and restarting that container.
