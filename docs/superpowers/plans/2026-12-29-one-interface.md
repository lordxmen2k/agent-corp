# One interface for the dashboard — implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Collapse the dashboard's two applications into one application with one chrome, one route per view, a Company page, and a work queue that shows the newest three jobs.

**Architecture:** A new `dashboard/src/routes.ts` holds the route table as data and a pure `legacyPathToCanonical()` function; `dashboard/src/App.tsx` becomes the single application and renders its `<Route>` elements from those constants, with a wildcard route that redirects every path that used to exist. The v1 views are deleted and their surviving capabilities are ported into `dashboard/src/v2/views/CompanyView.tsx`. `ThreadsView` gains a visible-slice helper and a company-missing state.

**Tech Stack:** Vite 5, React 18, react-router-dom 6, TypeScript 5, Node's built-in test runner with esbuild bundling (already installed) for view-level tests.

## Global Constraints

- Design of record: `docs/superpowers/specs/2026-12-29-one-interface-design.md`. Every requirement here traces to it.
- **Line endings:** every file under `dashboard/` is CRLF with zero lone LF. Two existing files carry a UTF-8 BOM (`src/v2/App.tsx`, `src/v2/views/BotsView.tsx`). New files are CRLF, **no BOM**. `docs/**` is CRLF, no BOM.
- **CI is a command:** `C:\Python314\python.exe scripts\ci_run.py`. Never create `.github/workflows/`.
- The dashboard suite is `npm test` in `dashboard/` (Node's runner, `tests/**/*.test.ts`). It is green at **212 tests** before this work and must stay green.
- CI does **not** run `tsc`. `npm run build` (`tsc -b && vite build`) must be run by hand and must be clean.
- The Python half of CI cannot run on this machine (`pytest`, SQLAlchemy and PyYAML are absent from `C:\Python314`). Do not install packages to fix that; it is out of scope.
- A new test must fail on the old tree **on an assertion, not an import** — load the module dynamically inside the test and assert on the result.
- Do not touch `evals/expected/**` (unrelated fixtures) or the untracked `docker-compose.nas.yml`.
- Commit messages go through `C:\Users\netge\AppData\Local\Temp\_mavis_scripts\write_commit_msg.py <src>` then `git commit -F .git/COMMIT_MSG`. Never `git commit -m`. No `Co-Authored-By`.
- Copyright holder is **Tico Internet LLC**; the personal name is author metadata only.

## File structure

| File | Responsibility |
|---|---|
| `dashboard/src/routes.ts` (new) | The route table as data, and the pure legacy-path mapper. Imports nothing. |
| `dashboard/src/App.tsx` (rewritten) | The single application: one `AvatarProvider`, one `Layout`, the canonical routes, the legacy redirect. |
| `dashboard/src/v2/App.tsx` (deleted) | Its routes move into `src/App.tsx`. |
| `dashboard/src/v2/components/Layout.tsx` (modified) | The only chrome; its `NAV` points at canonical paths. |
| `dashboard/src/v2/views/CompanyView.tsx` (new) | The one company page: identity and policy, credits, crew, activity, models and usage, pings. |
| `dashboard/src/v2/views/OnboardingView.tsx` (moved) | The create-a-company wizard, kept but out of the primary nav. |
| `dashboard/src/v2/components/AgentRoster.tsx` (moved) | The crew list the Company page renders. |
| `dashboard/src/views/**`, `dashboard/src/components/OfficeScene.tsx` (deleted) | The v1 surface. |
| `dashboard/src/v2/views/ThreadsView.tsx` (modified) | The visible slice, the reveal control, the company-missing state. |
| `dashboard/src/v2/views/HomeView.tsx`, `BotsView.tsx` (modified) | Their links point at canonical paths. |
| `dashboard/tests/*.test.ts` (new + modified) | The route table, the newest-three rule, the removed-company state, the no-legacy-links guard. |

---

### Task 1: One route table and one application

**Files:**
- Create: `dashboard/src/routes.ts`
- Create: `dashboard/tests/one-interface-routes.test.ts`
- Modify: `dashboard/src/App.tsx` (whole file)
- Modify: `dashboard/src/v2/components/Layout.tsx:4-12,18-21`
- Delete: `dashboard/src/v2/App.tsx`

**Interfaces:**
- Produces: `ROUTE_PATHS` (an object of canonical paths), `LEGACY_PATHS` (a `Record<string, string>`), and `legacyPathToCanonical(pathname: string): string | null` — consumed by `src/App.tsx` and by the test.
- Consumes: nothing.

- [ ] **Step 1: Write the failing test**

```ts
/**
 * ONE ROUTE PER VIEW.
 *
 * The bundle shipped two applications in one router: a v1 header that
 * owned /, /onboarding and /c/:id, and a v2 sidebar app behind /v2/* with
 * five route-alias pairs, so the same view had two URLs.
 */
import { test } from "node:test";
import assert from "node:assert/strict";

async function loadRoutes(): Promise<any> {
  const mod = await import("../src/routes.ts").catch(() => null);
  assert.ok(mod, "the dashboard has no single route table: src/routes.ts is missing");
  return mod;
}

test("every view has exactly one canonical path", async () => {
  const { ROUTE_PATHS } = await loadRoutes();
  const paths = Object.values(ROUTE_PATHS) as string[];
  assert.equal(new Set(paths).size, paths.length,
    "two views share a path, so one of them can never be reached");
  for (const p of ["/work", "/new", "/team", "/schedules", "/connections",
                   "/company", "/operator", "/settings", "/onboarding"]) {
    assert.ok(paths.includes(p), `the interface has no route for ${p}`);
  }
});

test("the five alias pairs point at one path each", async () => {
  const { LEGACY_PATHS } = await loadRoutes();
  assert.deepEqual(
    {
      "/home": LEGACY_PATHS["/home"],
      "/threads": LEGACY_PATHS["/threads"],
      "/bots": LEGACY_PATHS["/bots"],
      "/routines": LEGACY_PATHS["/routines"],
      "/plugins": LEGACY_PATHS["/plugins"],
    },
    { "/home": "/new", "/threads": "/work", "/bots": "/team",
      "/routines": "/schedules", "/plugins": "/connections" },
    "an old alias must land on the one canonical path for that view");
});

test("the old /v2 prefix lands on the canonical path", async () => {
  const { legacyPathToCanonical } = await loadRoutes();
  assert.equal(legacyPathToCanonical("/v2"), "/");
  assert.equal(legacyPathToCanonical("/v2/home"), "/new");
  assert.equal(legacyPathToCanonical("/v2/threads"), "/work");
  assert.equal(legacyPathToCanonical("/v2/bots"), "/team");
  assert.equal(legacyPathToCanonical("/v2/routines"), "/schedules");
  assert.equal(legacyPathToCanonical("/v2/plugins"), "/connections");
  assert.equal(legacyPathToCanonical("/v2/work"), "/work");
  assert.equal(legacyPathToCanonical("/v2/settings"), "/settings");
});

test("a company link lands on the company page", async () => {
  const { legacyPathToCanonical } = await loadRoutes();
  assert.equal(legacyPathToCanonical("/c/178ad5f5cb64"), "/company");
  assert.equal(legacyPathToCanonical("/companies/178ad5f5cb64"), "/company",
    "CompanyDetail navigated to /companies/{id}, which no route matched");
});

test("a path that is not legacy is left alone", async () => {
  const { legacyPathToCanonical } = await loadRoutes();
  assert.equal(legacyPathToCanonical("/work"), null);
  assert.equal(legacyPathToCanonical("/company"), null);
});
```

- [ ] **Step 2: Run the test to verify it fails**

Run: `cd dashboard; npm test --silent 2>&1 | Select-String "one-interface"`
Expected: the five tests FAIL with `the dashboard has no single route table: src/routes.ts is missing`.

- [ ] **Step 3: Write `dashboard/src/routes.ts`**

```ts
/**
 * THE ROUTES, AS DATA.
 *
 * One application, one path per view. Everything that used to exist
 * still resolves: the old /v2 prefix, the five alias pairs, and the two
 * company paths (one of which no route ever matched).
 */

export const ROUTE_PATHS = {
  work: "/work",
  new: "/new",
  team: "/team",
  schedules: "/schedules",
  connections: "/connections",
  company: "/company",
  operator: "/operator",
  settings: "/settings",
  onboarding: "/onboarding",
} as const;

/** The landing page: the work queue. */
export const HOME_PATH = "/";

export const LEGACY_PATHS: Record<string, string> = {
  "/v2": HOME_PATH,
  "/v2/home": ROUTE_PATHS.new,
  "/v2/threads": ROUTE_PATHS.work,
  "/v2/bots": ROUTE_PATHS.team,
  "/v2/routines": ROUTE_PATHS.schedules,
  "/v2/plugins": ROUTE_PATHS.connections,
  "/home": ROUTE_PATHS.new,
  "/threads": ROUTE_PATHS.work,
  "/bots": ROUTE_PATHS.team,
  "/routines": ROUTE_PATHS.schedules,
  "/plugins": ROUTE_PATHS.connections,
};

/**
 * Where a path that used to exist now lives, or null when the path is
 * not a legacy one. A trailing slash is ignored.
 */
export function legacyPathToCanonical(pathname: string): string | null {
  const clean = pathname.replace(/\/+$/, "") || "/";
  const direct = LEGACY_PATHS[clean];
  if (direct) return direct;
  if (clean.startsWith("/v2/")) {
    const rest = clean.slice(3);
    return LEGACY_PATHS[rest] ?? rest;
  }
  if (clean.startsWith("/c/") || clean.startsWith("/companies/")) {
    return ROUTE_PATHS.company;
  }
  return null;
}
```

- [ ] **Step 4: Run the test to verify it passes**

Run: `cd dashboard; npm test --silent 2>&1 | Select-String "one-interface"`
Expected: PASS.

- [ ] **Step 5: Rewrite `dashboard/src/App.tsx` as the single application**

```tsx
import { Routes, Route, Navigate, useLocation } from 'react-router-dom'
import { AvatarProvider } from './v2/lib/avatars'
import { Layout } from './v2/components/Layout'
import { ThreadsView } from './v2/views/ThreadsView'
import { HomeView } from './v2/views/HomeView'
import { BotsView } from './v2/views/BotsView'
import { RoutinesView } from './v2/views/RoutinesView'
import { PluginsView } from './v2/views/PluginsView'
import { OperatorView } from './v2/views/OperatorView'
import { SettingsView } from './v2/views/SettingsView'
import { CompanyView } from './v2/views/CompanyView'
import { OnboardingView } from './v2/views/OnboardingView'
import { ROUTE_PATHS, HOME_PATH, legacyPathToCanonical } from './routes'
import './v2/theme.css'

/** Every path that used to exist resolves; the query string is kept. */
function LegacyRedirect() {
  const loc = useLocation()
  const to = legacyPathToCanonical(loc.pathname)
  if (!to) return <Navigate to={HOME_PATH} replace />
  return <Navigate to={{ pathname: to, search: loc.search }} replace />
}

export default function App() {
  return (
    <AvatarProvider>
      <Routes>
        <Route element={<Layout />}>
          <Route index element={<ThreadsView />} />
          <Route path={ROUTE_PATHS.work} element={<ThreadsView />} />
          <Route path={ROUTE_PATHS.new} element={<HomeView />} />
          <Route path={ROUTE_PATHS.team} element={<BotsView />} />
          <Route path={ROUTE_PATHS.schedules} element={<RoutinesView />} />
          <Route path={ROUTE_PATHS.connections} element={<PluginsView />} />
          <Route path={ROUTE_PATHS.company} element={<CompanyView />} />
          <Route path={ROUTE_PATHS.operator} element={<OperatorView />} />
          <Route path={ROUTE_PATHS.settings} element={<SettingsView />} />
          <Route path={ROUTE_PATHS.onboarding} element={<OnboardingView />} />
        </Route>
        <Route path="*" element={<LegacyRedirect />} />
      </Routes>
    </AvatarProvider>
  )
}
```

`CompanyView` and `OnboardingView` do not exist until Task 2. Create two one-line placeholder modules so this task builds, and replace them in Task 2:

```tsx
// dashboard/src/v2/views/CompanyView.tsx  (placeholder, replaced in Task 2)
export function CompanyView() {
  return <div className="p-6 text-text-muted text-sm">Company</div>
}
```

```tsx
// dashboard/src/v2/views/OnboardingView.tsx  (placeholder, replaced in Task 2)
export function OnboardingView() {
  return <div className="p-6 text-text-muted text-sm">New company</div>
}
```

- [ ] **Step 6: Point the nav at the canonical paths**

In `dashboard/src/v2/components/Layout.tsx` replace the `NAV` constant (lines 4-12) with:

```tsx
const NAV = [
  { to: "/", label: "Work", icon: "✦" },
  { to: "/new", label: "New job", icon: "◇" },
  { to: "/team", label: "Team", icon: "◆" },
  { to: "/schedules", label: "Schedules", icon: "↻" },
  { to: "/connections", label: "Connections", icon: "◈" },
  { to: "/company", label: "Company", icon: "▣" },
  { to: "/operator", label: "Operator", icon: "◎" },
  { to: "/settings", label: "Settings", icon: "○" },
];
```

and give the `NavLink` an `end` prop so the `/` entry is not active on every path:

```tsx
<NavLink
  key={n.to}
  to={n.to}
  end={n.to === "/"}
  className={({ isActive }) => ...
```

Replace the sidebar subtitle `v2 — Bot-first` (line 20) with `One interface`.

- [ ] **Step 7: Delete the second application**

Delete `dashboard/src/v2/App.tsx`. Nothing else imports it (`src/App.tsx` was its only importer).

- [ ] **Step 8: Run the tests and the build**

Run: `cd dashboard; npm test --silent`
Expected: every test passes (212 plus the five new ones).

Run: `cd dashboard; npm run build`
Expected: `tsc -b` and `vite build` both succeed.

- [ ] **Step 9: Commit**

```bash
git add dashboard/src/routes.ts dashboard/src/App.tsx dashboard/src/v2/components/Layout.tsx dashboard/src/v2/views/CompanyView.tsx dashboard/src/v2/views/OnboardingView.tsx dashboard/tests/one-interface-routes.test.ts
git rm dashboard/src/v2/App.tsx
git commit -F .git/COMMIT_MSG
```

---

### Task 2: The Company page

**Files:**
- Create: `dashboard/src/v2/views/CompanyView.tsx` (replaces the Task 1 placeholder)
- Create: `dashboard/src/v2/views/OnboardingView.tsx` (replaces the placeholder; moved from `src/views/Onboarding.tsx`)
- Create: `dashboard/src/v2/components/AgentRoster.tsx` (moved from `src/components/AgentRoster.tsx`)
- Modify: `dashboard/tests/v2-never-decline-switch.test.ts:58-62`
- Create: `dashboard/tests/company-page.test.ts`
- Delete: `dashboard/src/views/CompanyDetail.tsx`, `dashboard/src/views/CompaniesList.tsx`, `dashboard/src/components/OfficeScene.tsx`, `dashboard/src/views/Onboarding.tsx`, `dashboard/src/components/AgentRoster.tsx`

**Interfaces:**
- Consumes: `api` from `dashboard/src/lib/api.ts` — `listCompanies()`, `getCompany(id)`, `patchCompany(id, patch)`, `recharge(id, amount)`, `getLog(id, limit)`, `getMeter(id)`, `wsUrl(id)`; `AgentRoster({ agents }: { agents: CompanyAgent[] })`.
- Produces: `export function CompanyView()` and `export function OnboardingView()`, both mounted by `src/App.tsx`.

- [ ] **Step 1: Write the failing test**

```ts
/**
 * THE COMPANY PAGE IS IN THE ONE INTERFACE.
 *
 * The company features lived under /c/:id, which the sidebar never
 * linked to. They are now one page in the single application, and the
 * two things the operator no longer needs -- the 2D office and the
 * per-company job form -- are gone.
 */
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const HERE = dirname(fileURLToPath(import.meta.url));
const DASHBOARD = resolve(HERE, "..");
const src = (p: string) => readFileSync(resolve(DASHBOARD, "src", ...p.split("/")), "utf8");

test("the company page carries the standing policy switch", () => {
  const page = src("v2/views/CompanyView.tsx");
  assert.ok(page.includes("never_decline"), "the company page shows no standing policy");
  assert.ok(page.includes("api.patchCompany"),
    "the company page's switch does not reach the control plane");
  assert.ok(page.includes("Never decline a job"),
    "the switch has no label an operator can read");
});

test("the company page keeps credits, crew, activity, usage and pings", () => {
  const page = src("v2/views/CompanyView.tsx");
  for (const [what, needle] of [
    ["credits", "api.recharge"],
    ["the meter", "api.getMeter"],
    ["the crew", "AgentRoster"],
    ["the log", "api.getLog"],
    ["the live stream", "wsUrl"],
    ["pings", "/pings"],
  ] as const) {
    assert.ok(page.includes(needle), `the company page dropped ${what}`);
  }
});

test("the company page dropped the office view and the job form", () => {
  const page = src("v2/views/CompanyView.tsx");
  assert.ok(!page.includes("OfficeScene"), "the 2D office view is still wired in");
  assert.ok(!page.includes("api.submitJob"), "the per-company job form is still wired in");
  assert.ok(!page.includes("api.retireJob"), "the per-company retire is still wired in");
});

test("the old company page is gone", () => {
  assert.throws(() => src("views/CompanyDetail.tsx"),
    "the v1 company page is still in the bundle");
});
```

- [ ] **Step 2: Run the test to verify it fails**

Run: `cd dashboard; npm test --silent 2>&1 | Select-String "company-page"`
Expected: FAIL — `v2/views/CompanyView.tsx` does not exist (the placeholder has none of the calls).

- [ ] **Step 3: Move the two components**

Copy `dashboard/src/components/AgentRoster.tsx` to `dashboard/src/v2/components/AgentRoster.tsx` unchanged (it exports `AgentRoster({ agents }: { agents: CompanyAgent[] })` and imports its types from `../lib/api`, which from `v2/components/` is `../../lib/api` — fix that one import path).

Copy `dashboard/src/views/Onboarding.tsx` to `dashboard/src/v2/views/OnboardingView.tsx`, rename the exported component to `OnboardingView`, and fix its imports of `../lib/api` to `../../lib/api`. Its `useNavigate` target after creating a company must become `/company`:

```ts
navigate("/company");
```

- [ ] **Step 4: Write `dashboard/src/v2/views/CompanyView.tsx`**

Port from `dashboard/src/views/CompanyDetail.tsx` using these ranges:

| What | Source range in `CompanyDetail.tsx` | Action |
|---|---|---|
| State, `refresh`, polling, WebSocket | 10-101 | Port; drop `officeView`, `showJobInput`, `jobTitle`, `jobSpec`, `submittingJob`, `jobDeadlinePreset`, `tasks`, `deliverablesByTask` |
| `recharge` | 146-157 | Port |
| `setNeverDecline` | 164-174 | Port verbatim — the test asserts on `api.patchCompany` |
| `recreate` | 176-198 | Port; change `window.location.href = \`/companies/${r.new_id}\`` to `navigate("/company")` and add `useNavigate` |
| Loading guard | 200-202 | Port |
| Header: identity, credits, policy switch, recreate | 206-254 | Port; drop the office checkbox (244-252) |
| Status banners | 256-273 | Port; the links point at `/company` |
| Crew | 278-287 | Port the `AgentRoster` branch only; import it from `../components/AgentRoster` (the copy moved into `v2/components/`) |
| Tabs | 291-327 | Port `log`, `team`, `catalog`, `pings`; drop `jobs` |
| `LogView` / `TeamView` / `CatalogView` / `PingsView` | 525-561 / 563-597 / 599-631 / 633-651 | Port verbatim into the new file |
| `JobsView`, `DeliverablesView`, submit modal | 331-523, 653-684 | Do not port |

The company id comes from the list, not from a route param, because the path is `/company` with no id:

```tsx
const [companies, setCompanies] = useState<Company[]>([]);
const [companyId, setCompanyId] = useState<string>("");

const loadCompanies = useCallback(async () => {
  try {
    const { companies } = await api.listCompanies();
    setCompanies(companies);
    setCompanyId((cur) => cur || (companies.find((c) => c.status === "running") || companies[0])?.id || "");
  } catch {
    /* the page stays on its loading state and the 5s poll retries */
  }
}, []);
```

Render a selector **only when more than one company exists**, above the header:

```tsx
{companies.length > 1 && (
  <div className="px-6 pt-4">
    <label className="text-xs text-slate-400 mr-2" htmlFor="select-company">Company</label>
    <select
      id="select-company"
      value={companyId}
      onChange={(e) => setCompanyId(e.target.value)}
      className="bg-bg border border-border rounded px-2 py-1 text-sm"
    >
      {companies.map((c) => (
        <option key={c.id} value={c.id}>{c.name}</option>
      ))}
    </select>
  </div>
)}
```

Everything else keeps the v1 structure, with the v2 theme classes (`bg-bg`, `text-text`, `border-[var(--border)]`) replacing the v1 slate classes so the page matches the sidebar application.

- [ ] **Step 5: Delete the v1 surface**

Delete `dashboard/src/views/CompanyDetail.tsx`, `dashboard/src/views/CompaniesList.tsx`, `dashboard/src/views/Onboarding.tsx`, `dashboard/src/components/OfficeScene.tsx` and the old `dashboard/src/components/AgentRoster.tsx`. Then remove the now-empty `dashboard/src/views/` and `dashboard/src/components/` directories if nothing is left in them.

- [ ] **Step 6: Move the never-decline test to the new page**

In `dashboard/tests/v2-never-decline-switch.test.ts` change lines 58-62:

```ts
test("the company page carries the switch", () => {
  const src = readFileSync(
    resolve(DASHBOARD, "src", "v2", "views", "CompanyView.tsx"),
    "utf8",
  );
```

Leave its three assertions unchanged.

- [ ] **Step 7: Run the tests and the build**

Run: `cd dashboard; npm test --silent`
Expected: all green, including `company-page` and the moved `v2-never-decline-switch`.

Run: `cd dashboard; npm run build`
Expected: clean.

- [ ] **Step 8: Commit**

```bash
git add dashboard/src/v2/views/CompanyView.tsx dashboard/src/v2/views/OnboardingView.tsx dashboard/src/v2/components/AgentRoster.tsx dashboard/tests/company-page.test.ts dashboard/tests/v2-never-decline-switch.test.ts
git rm dashboard/src/views/CompanyDetail.tsx dashboard/src/views/CompaniesList.tsx dashboard/src/views/Onboarding.tsx dashboard/src/components/OfficeScene.tsx dashboard/src/components/AgentRoster.tsx
git commit -F .git/COMMIT_MSG
```

---

### Task 3: The work queue shows the newest three

**Files:**
- Modify: `dashboard/src/v2/views/ThreadsView.tsx` (add the helper near `orderThreads`; state at 326-346; render at 616-627 and 665-678; the two links at 573 and 621)
- Create: `dashboard/tests/newest-three.test.ts`

**Interfaces:**
- Produces: `export const NEWEST_SHOWN = 3` and `export function visibleThreads(ordered: Thread[], showAll: boolean): Thread[]`.
- Consumes: `orderThreads` (unchanged — the ordering tests must keep passing).

- [ ] **Step 1: Write the failing test**

```ts
/**
 * THE LIST SHOWS THE NEWEST THREE.
 *
 * The operator asked to keep the last three jobs and not be buried in
 * old ones. Nothing is deleted: the list shows the newest three and
 * says how many more there are.
 */
import { test } from "node:test";
import assert from "node:assert/strict";
import { mkdtempSync, rmSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import esbuild from "esbuild";

const HERE = dirname(fileURLToPath(import.meta.url));
const DASHBOARD = resolve(HERE, "..");

async function loadView(): Promise<any> {
  const dir = mkdtempSync(join(DASHBOARD, "tests", ".newest-three-"));
  const outfile = join(dir, "view.mjs");
  try {
    await esbuild.build({
      entryPoints: [join(DASHBOARD, "src", "v2", "views", "ThreadsView.tsx")],
      bundle: true,
      format: "esm",
      platform: "node",
      jsx: "automatic",
      outfile,
      external: ["react", "react-dom", "react/jsx-runtime"],
      banner: {
        js: "import { createRequire } from 'node:module'; const require = createRequire(import.meta.url);",
      },
      logLevel: "silent",
    });
    return await import(pathToFileURL(outfile).href);
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
}

const job = (id: string): any => ({ id, state: "open", assigned_bots: [], created_at: 0, updated_at: 0 });

test("the view exposes the slice it renders", async () => {
  const mod = await loadView();
  assert.equal(typeof mod.visibleThreads, "function",
    "the view must expose the slice of the list it renders");
  assert.equal(mod.NEWEST_SHOWN, 3, "the list keeps the newest three");
});

test("only the newest three are shown by default", async () => {
  const mod = await loadView();
  const list = [job("a"), job("b"), job("c"), job("d"), job("e")];
  assert.deepEqual(
    mod.visibleThreads(list, false).map((t: any) => t.id),
    ["a", "b", "c"],
    "the list must show the first three of the order it was given",
  );
});

test("showing everything returns the whole list", async () => {
  const mod = await loadView();
  const list = [job("a"), job("b"), job("c"), job("d"), job("e")];
  assert.deepEqual(
    mod.visibleThreads(list, true).map((t: any) => t.id),
    ["a", "b", "c", "d", "e"],
  );
});

test("a short list is not padded or trimmed", async () => {
  const mod = await loadView();
  const list = [job("a"), job("b")];
  assert.equal(mod.visibleThreads(list, false).length, 2);
});
```

- [ ] **Step 2: Run the test to verify it fails**

Run: `cd dashboard; npm test --silent 2>&1 | Select-String "newest-three"`
Expected: FAIL with `the view must expose the slice of the list it renders`.

- [ ] **Step 3: Add the helper to `ThreadsView.tsx`**

Next to `export function orderThreads(...)` add:

```ts
/** How many jobs the list shows before the operator asks for the rest. */
export const NEWEST_SHOWN = 3;

/**
 * The slice of an ALREADY ORDERED list the view renders. The order is
 * untouched -- the newest-first rule and its tests do not change.
 */
export function visibleThreads(ordered: Thread[], showAll: boolean): Thread[] {
  return showAll ? ordered : ordered.slice(0, NEWEST_SHOWN);
}
```

- [ ] **Step 4: Use it in the view**

Add the state beside the other list state (after line 346):

```ts
const [showAll, setShowAll] = useState(false);
```

After `sortedThreads` (line 530) add:

```ts
const shownThreads = visibleThreads(sortedThreads, showAll);
```

Change the empty check at 617 to `shownThreads.length === 0` and the map at 627 to `shownThreads.map((t) => {`.

Add the reveal control inside the search/order row (after the order button, before the closing `</div>` at 615):

```tsx
{sortedThreads.length > NEWEST_SHOWN && (
  <button
    onClick={() => setShowAll((v) => !v)}
    aria-label="Show every job, or only the newest three"
    className="px-2 py-1.5 rounded-md text-xs whitespace-nowrap bg-[var(--bg)] border border-[var(--border)] text-text-muted hover:text-text transition-colors"
  >
    {showAll ? "Show newest 3" : `Show all ${sortedThreads.length}`}
  </button>
)}
```

Leave the count footer (665-678) reading `sortedThreads.length` — it reports what the list holds, not what is on screen.

- [ ] **Step 5: Point the two links at the canonical path**

Line 573: `<Link to="/v2/home" ...>` → `<Link to="/new" ...>`
Line 621: `<Link to="/v2/home" ...>` → `<Link to="/new" ...>` and its text `Submit a brief on Home →` → `Submit a brief →`.

- [ ] **Step 6: Run the tests and the build**

Run: `cd dashboard; npm test --silent`
Expected: green, including both ordering test files (unchanged) and the four new ones.

Run: `cd dashboard; npm run build`
Expected: clean.

- [ ] **Step 7: Commit**

```bash
git add dashboard/src/v2/views/ThreadsView.tsx dashboard/tests/newest-three.test.ts
git commit -F .git/COMMIT_MSG
```

---

### Task 4: A thread whose company was removed says so

**Files:**
- Modify: `dashboard/src/v2/views/ThreadsView.tsx` (`ThreadDetail` props at 914-921; the company line at 1039-1047; the deliverables block at 1181-1244; `ChangesPanel` at 1266-1270; `ThreadsView` state at 327-346 and `refresh` at 405-421)
- Create: `dashboard/tests/company-removed-thread.test.ts`

**Interfaces:**
- Produces: `ThreadDetail` gains an **optional** prop `companyMissing?: boolean` (optional so the existing `v2-select-company` test, which renders `ThreadDetail` without it, keeps passing).
- Consumes: `api.listCompanies()` from `dashboard/src/v2/lib/api.ts`.

- [ ] **Step 1: Write the failing test**

```ts
/**
 * A JOB WHOSE COMPANY IS GONE.
 *
 * Ten companies were deleted. Their threads still carry the marker, and
 * every deliverable link for them 404s. The page says so instead of
 * offering a button that fails.
 */
import { test } from "node:test";
import assert from "node:assert/strict";
import { mkdtempSync, rmSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import esbuild from "esbuild";
import React from "react";
import ReactDOMServer from "react-dom/server";

const { renderToStaticMarkup } = ReactDOMServer;
const HERE = dirname(fileURLToPath(import.meta.url));
const DASHBOARD = resolve(HERE, "..");

async function loadView(): Promise<any> {
  const dir = mkdtempSync(join(DASHBOARD, "tests", ".gone-"));
  const outfile = join(dir, "view.mjs");
  try {
    await esbuild.build({
      entryPoints: [join(DASHBOARD, "src", "v2", "views", "ThreadsView.tsx")],
      bundle: true,
      format: "esm",
      platform: "node",
      jsx: "automatic",
      outfile,
      external: ["react", "react-dom", "react/jsx-runtime"],
      banner: {
        js: "import { createRequire } from 'node:module'; const require = createRequire(import.meta.url);",
      },
      logLevel: "silent",
    });
    return await import(pathToFileURL(outfile).href);
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
}

function render(view: any, extra: any): string {
  const realError = console.error;
  console.error = () => {};
  try {
    return renderToStaticMarkup(
      React.createElement(view.ThreadDetail, {
        thread: {
          id: "t1", title: "A job", brief: "do the thing", state: "done",
          assigned_bots: ["legacy:gone-company"], created_at: 0, updated_at: 0,
        },
        bots: [],
        live: {
          state: "done",
          legacy_company_id: "gone-company",
          legacy_company_name: "Software Developer Corp",
          legacy_job_id: "k1",
          deliverables: [{ path: "jobs/k1/index.html", name: "index.html", bytes: 10 }],
        },
        showAdvanced: false,
        setShowAdvanced: () => {},
        refresh: async () => {},
        ...extra,
      } as any),
    );
  } finally {
    console.error = realError;
  }
}

test("a job whose company was removed says so", async () => {
  const view = await loadView();
  const text = render(view, { companyMissing: true });
  assert.match(text, /removed/i,
    "the page must say the company is gone, not offer a download that 404s");
});

test("a removed company offers no deliverable actions", async () => {
  const view = await loadView();
  const markup = render(view, { companyMissing: true });
  assert.ok(!markup.includes("Download"),
    "the download button must not be offered for a company that is gone");
});

test("a job whose company still exists is unchanged", async () => {
  const view = await loadView();
  const markup = render(view, {});
  assert.ok(markup.includes("Software Developer Corp"),
    "the company is still named on the job");
  assert.ok(markup.includes("Download"),
    "the download is still offered when the company exists");
});
```

- [ ] **Step 2: Run the test to verify it fails**

Run: `cd dashboard; npm test --silent 2>&1 | Select-String "company-removed"`
Expected: FAIL — the first two tests fail on their assertions (the page says nothing about removal and still offers Download).

- [ ] **Step 3: Add the prop and the state**

In `ThreadDetail`'s props (914-921) add `companyMissing?: boolean` to the type and to the destructuring:

```ts
export function ThreadDetail({ thread, bots, live, showAdvanced, setShowAdvanced, refresh, companyMissing }: {
  thread: Thread;
  bots: Bot[];
  live: any | null;
  showAdvanced: boolean;
  setShowAdvanced: (b: boolean) => void;
  refresh: () => Promise<void>;
  companyMissing?: boolean;
}) {
```

After `companyName` (line 982) add:

```ts
// The company that ran this job may have been deleted. Its files are
// gone with it, so every deliverable link would 404.
const companyGone = !!companyMissing && !!companyId;
```

- [ ] **Step 4: Say it, and take the actions away**

Replace the company line (1039-1047) with:

```tsx
{(companyName || companyGone) && (
  <p className="text-xs text-text-muted mt-1.5">
    Company:{" "}
    <span className="text-text">{companyName || companyId}</span>
    {companyGone && (
      <span className="text-text-dim">
        {" "}— this company was removed, so its files can no longer be downloaded
      </span>
    )}
  </p>
)}
```

Wrap the deliverables block (1181-1244) and the `ChangesPanel` (1266-1270) in `{!companyGone && ( ... )}`.

- [ ] **Step 5: Feed the prop from the list**

In `ThreadsView`, add state beside the others (after line 346):

```ts
const [companyIds, setCompanyIds] = useState<string[]>([]);
```

In `refresh` (405-421) add a third promise and set it:

```ts
const [t, b, c] = await Promise.all([
  api.listThreads({ limit: 0, offset: 0, order: orderRef.current, q: queryRef.current }),
  api.listBots(),
  api.listCompanies().catch(() => ({ companies: [] as any[] })),
]);
setThreads(t.threads);
setTotal(t.total);
setBots(b.bots);
setCompanyIds((c.companies || []).map((x: any) => x.id));
```

Pass it where `ThreadDetail` is rendered:

```tsx
<ThreadDetail
  thread={renderedThread}
  bots={bots}
  live={liveMap[renderedThread.id]}
  showAdvanced={showAdvanced}
  setShowAdvanced={setShowAdvanced}
  refresh={refresh}
  companyMissing={
    !!renderedThread &&
    !!(liveMap[renderedThread.id]?.legacy_company_id ||
       renderedThread.assigned_bots.find((b) => b.startsWith("legacy:"))) &&
    !companyIds.includes(
      (liveMap[renderedThread.id]?.legacy_company_id ||
        (renderedThread.assigned_bots.find((b) => b.startsWith("legacy:")) || "").replace(/^legacy:/, "")),
    )
  }
/>
```

- [ ] **Step 6: Run the tests and the build**

Run: `cd dashboard; npm test --silent`
Expected: green — the three new tests, plus `v2-select-company` (which renders `ThreadDetail` without the new prop).

Run: `cd dashboard; npm run build`
Expected: clean.

- [ ] **Step 7: Commit**

```bash
git add dashboard/src/v2/views/ThreadsView.tsx dashboard/tests/company-removed-thread.test.ts
git commit -F .git/COMMIT_MSG
```

---

### Task 5: No view links to a legacy path

**Files:**
- Modify: `dashboard/src/v2/views/HomeView.tsx:245,323,374,624,634,663,672`
- Modify: `dashboard/src/v2/views/BotsView.tsx:769`
- Create: `dashboard/tests/no-legacy-links.test.ts`

**Interfaces:**
- Consumes: nothing. Produces: a guard test that keeps the single interface single.

- [ ] **Step 1: Write the failing test**

```ts
/**
 * NOTHING LINKS TO A PATH THAT ONLY REDIRECTS.
 *
 * The redirects exist for bookmarks and old links. A view that still
 * points at one makes the operator travel through a redirect on every
 * click.
 */
import { test } from "node:test";
import assert from "node:assert/strict";
import { readdirSync, readFileSync, statSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const HERE = dirname(fileURLToPath(import.meta.url));
const SRC = resolve(HERE, "..", "src");

function tsxFiles(dir: string): string[] {
  const out: string[] = [];
  for (const name of readdirSync(dir)) {
    const path = join(dir, name);
    if (statSync(path).isDirectory()) out.push(...tsxFiles(path));
    else if (name.endsWith(".tsx")) out.push(path);
  }
  return out;
}

const FORBIDDEN = [
  'to="/v2',
  "to={`/v2",
  'href="/v2',
  "href={`/v2",
  'nav("/v2',
  "nav(`/v2",
  'navigate("/v2',
  "navigate(`/v2",
];

test("no view links to a legacy path", () => {
  const offenders: string[] = [];
  for (const file of tsxFiles(SRC)) {
    const text = readFileSync(file, "utf8");
    for (const needle of FORBIDDEN) {
      if (text.includes(needle)) offenders.push(`${file}: ${needle}`);
    }
  }
  assert.deepEqual(offenders, [],
    "these views still point at a path that only redirects");
});
```

- [ ] **Step 2: Run the test to verify it fails**

Run: `cd dashboard; npm test --silent 2>&1 | Select-String "no-legacy-links"`
Expected: FAIL listing `HomeView.tsx` and `BotsView.tsx`.

- [ ] **Step 3: Point the links at the canonical paths**

In `HomeView.tsx` replace every `/v2/work` with `/work`:

```
245: nav("/v2/work?thread=" + r.thread_id);      -> nav("/work?thread=" + r.thread_id);
323: nav("/v2/work?thread=" + r.id);             -> nav("/work?thread=" + r.id);
374: to={`/v2/work?thread=${a.thread_id}`}       -> to={`/work?thread=${a.thread_id}`}
624: <Link to="/v2/work" ...>                    -> <Link to="/work" ...>
634: to={`/v2/work?thread=${t.id}`}              -> to={`/work?thread=${t.id}`}
663: <Link to="/v2/work" ...>                    -> <Link to="/work" ...>
672: to={`/v2/work?thread=${t.id}`}              -> to={`/work?thread=${t.id}`}
```

In `BotsView.tsx:769` the link is a raw anchor, which costs a full page load:

```
href={`/v2/work?thread=${t.id}`}   ->   href={`/work?thread=${t.id}`}
```

- [ ] **Step 4: Run the tests and the build**

Run: `cd dashboard; npm test --silent`
Expected: green.

Run: `cd dashboard; npm run build`
Expected: clean.

- [ ] **Step 5: Commit**

```bash
git add dashboard/src/v2/views/HomeView.tsx dashboard/src/v2/views/BotsView.tsx dashboard/tests/no-legacy-links.test.ts
git commit -F .git/COMMIT_MSG
```

---

### Task 6: The smoke harness, the docs, and Phaser

**Files:**
- Modify: `tests/ui_smoke.py:130-175` (the `UI_CONTROLS` table) and its module docstring at 7-38
- Modify: `README.md:330-335` and `README.md:943`
- Modify: `dashboard/package.json` (remove the `phaser` dependency)

**Interfaces:**
- Consumes: the file layout produced by Tasks 1-5.

- [ ] **Step 1: Update the smoke harness**

`tests/ui_smoke.py` walks `dashboard/src/**/*.tsx` and looks for named controls. Its table still names files that no longer exist. Replace the `UI_CONTROLS` list with entries for the files that remain, keeping the same `(filename, control, action, required)` shape:

```python
UI_CONTROLS = [
    # App.tsx -- the single application
    ("App.tsx", "the wildcard route that redirects a legacy path", "Navigate replace", True),
    ("App.tsx", "ROUTE_PATHS.work", "the work route", True),
    # Layout.tsx -- the only chrome
    ("Layout.tsx", 'NavLink to "/" with end', "the Work entry", True),
    ("Layout.tsx", 'label "Company"', "the company entry", True),
    # ThreadsView.tsx -- the queue
    ("ThreadsView.tsx", "visibleThreads", "the newest-three slice", True),
    ("ThreadsView.tsx", "NEWEST_SHOWN", "how many the list keeps", True),
    ("ThreadsView.tsx", "Show all", "the reveal control", True),
    ("ThreadsView.tsx", "this company was removed", "the removed-company note", False),
    # CompanyView.tsx -- the one company page
    ("CompanyView.tsx", "Never decline a job", "api.patchCompany", True),
    ("CompanyView.tsx", "'+ Credits' button", "POST /api/companies/{id}/recharge", True),
    ("CompanyView.tsx", "AgentRoster", "the crew", True),
    ("CompanyView.tsx", "LogView", "the activity log", True),
    ("CompanyView.tsx", "CatalogView", "models and usage", True),
    ("CompanyView.tsx", "PingsView", "pings", False),
    # AgentRoster.tsx
    ("AgentRoster.tsx", "Per-agent card with role + last_action", "rendered from agents prop", True),
]
```

and update the docstring's test matrix (lines 7-38) to describe the single application instead of `App.tsx` / `CompaniesList` / `Onboarding` / `CompanyDetail`.

- [ ] **Step 2: Check the harness still parses**

Run: `C:\Python314\python.exe -m py_compile tests\ui_smoke.py`
Expected: no output, exit 0. (`tests/ui_smoke.py` is not run by CI; it needs a live control plane and a browser.)

- [ ] **Step 3: Update the README**

`README.md:330-335` lists the v2 pages and `README.md:943` lists the top-level v1 routes. Replace both with the canonical table:

```markdown
| Route | What it is |
|---|---|
| `/` and `/work` | The job queue — the newest three, with a control that shows the rest |
| `/new` | Submit a job |
| `/team` | Bots |
| `/schedules` | Routines |
| `/connections` | Plugins |
| `/company` | The company: policy, credits, crew, activity, usage, pings |
| `/operator` | Operator |
| `/settings` | Settings |
| `/onboarding` | Create a company |

Every path that existed before (`/v2/*`, `/home`, `/threads`, `/bots`,
`/routines`, `/plugins`, `/c/:id`, `/companies/:id`) redirects to its
canonical route.
```

Leave the dated test reports under `docs/` alone — they record what was true when they were written.

- [ ] **Step 4: Drop Phaser**

`OfficeScene.tsx` was the only module that imported Phaser. Remove the dependency:

```bash
cd dashboard
npm uninstall phaser
```

- [ ] **Step 5: Run the tests and the build**

Run: `cd dashboard; npm test --silent`
Expected: green.

Run: `cd dashboard; npm run build`
Expected: clean, and the bundle no longer contains Phaser.

- [ ] **Step 6: Commit**

```bash
git add tests/ui_smoke.py README.md dashboard/package.json dashboard/package-lock.json
git commit -F .git/COMMIT_MSG
```

---

## Verification, once every task is done

- [ ] `cd dashboard; npm test --silent` — every test green.
- [ ] `cd dashboard; npm run build` — `tsc -b` and `vite build` clean.
- [ ] `C:\Python314\python.exe scripts\check_drift.py --source-only` — the deploy manifest still matches.
- [ ] `git status --short` — nothing unexpected; `docker-compose.nas.yml` and `evals/live-report-review-loop-v2354.json` stay untracked.

Deployment is **not** part of this plan. Shipping it means rebuilding the dashboard image and restarting the dashboard container on the NAS, which is a separate, operator-approved step.
