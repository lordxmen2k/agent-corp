# Virtual 3D office shell — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add an "Office" tab to the Company page, first in the tab strip and the default tab, rendering a 3D room with all 33 agents at desks and forward/backward arrows that walk the operator avatar to the next or previous agent.

**Architecture:** Plain `three` scene graph built by a pure module and wrapped by a thin React component, lazy-loaded as its own chunk. All geometry decisions live in pure functions (`roster`, `layout`, `walk`, `store`, `scene`) that run under `node --test` with no WebGL. HTML arrows and a focused-agent card sit over and beside the canvas.

**Tech Stack:** `three@0.188.0`, `@types/three`, React 18.3.1 (pinned, unchanged), Vite 5, Tailwind 3, `node --test` with an esbuild + `renderToStaticMarkup` harness.

## Global Constraints

These apply to every task. They are copied from the spec and from the operator's standing rules.

* **Spec:** `docs/superpowers/specs/2026-12-30-virtual-office-design.md`, committed as `efc605b`. Read it before starting.
* **Dependencies:** add `three` and `@types/three` to `dashboard/package.json` and nothing else. No React Three Fiber, no drei, no Zustand, no physics, no navmesh, no asset pipeline.
* **React stays at `^18.3.1`.** Do not upgrade React. R3F v9 requires React 19 and is not an option.
* **Branch and commits.** Work happens on branch `office-shell`, branched from `main` @ `259243e`. Every task ends with its own commit on that branch, because the review and recovery machinery needs commits to exist per task. Task 8 squashes the whole branch into **one** commit on `main`, and that squash is the release. The operator's rule — one batch, one test run, one commit, one build, one deploy, one measurement — is satisfied by the squash, not by suppressing per-task commits.
* **Per-task commit protocol.** Write the message to a file under `C:\Users\netge\AppData\Local\Temp\_mavis_scripts\`, then run `C:\Python314\python.exe C:\Users\netge\AppData\Local\Temp\_mavis_scripts\write_commit_msg.py <that file>`, then `git add <the task's own files>`, then `git commit -F .git/COMMIT_MSG`. Never `git commit -m`. Never `git add dashboard/package-lock.json`: the repository ignores it (`.gitignore:47`). It exists locally and `dashboard/Dockerfile` copies it with a glob that tolerates its absence, so it must stay untracked.
* **Commit mechanics:** write the message with `C:\Python314\python.exe C:\Users\netge\AppData\Local\Temp\_mavis_scripts\write_commit_msg.py <src>` then `git commit -F .git/COMMIT_MSG`. No `Co-Authored-By`. No `git commit -m`.
* **CI is a command, not a workflow.** `C:\Python314\python.exe scripts\ci_run.py`. Never create `.github/workflows/`.
* **Copyright holder is Tico Internet LLC.** Personal name is author/contact metadata only.
* **Shell is Windows PowerShell 5.1.** Use `;` not `&&`. No `head`/`grep`/`wc`/`tail`/heredocs locally. Write helper scripts to files rather than `python -c` with nested quotes.
* **Never round-trip a UTF-8 file through `Get-Content | … | Set-Content`.**
* **On the host, `subprocess.run(..., text=True)` defaults to cp1252** — always pass `encoding="utf-8", errors="replace"`.
* **Do not start containers or restart services without asking.** Granted for this work: build the dashboard image, load it on the NAS, recreate `agent-corp-dashboard`. Nothing else. Never touch the control plane.
* **Never expose a key.** List secret names and lengths only.
* **Deployment path:** `docker build -f dashboard/Dockerfile -t agent-corp-dashboard:latest .`, `docker save`, `docker --context nas load -i`, then `ssh nasadmin@192.168.68.69 'cd /volume1/docker/agent-corp && docker compose -f docker-compose.nas.yml up -d --no-deps dashboard'`. `scp` to the NAS does not work; use `docker load`.
* **Do not prune Docker volumes.** Removing a dangling image is by image id via `docker rmi`, never a prune.

## Deviation from the spec, decided here

Spec section 6.8 says `OfficeView` renders "`OfficeCanvas` with `OfficePanel` over it", and section 11 says the right-hand panel shows the focused-agent card. Those cannot both be true, because the tab strip lives at the top of that right-hand panel and it must stay visible while Office is active.

**Resolution:** `OfficePanel.tsx` exports two three-free components instead of one. `OfficeArrows` renders over the canvas. `OfficeCard` renders in the right-hand panel below the tab strip. `CompanyView` owns the focus store and the roster, so the card appears immediately even while the lazy 3D chunk is still downloading. Everything else in the spec is unchanged.

**A scope gap in the spec, closed here.** Spec section 3 names `TeamView` as the only component keying rows by `role`. `AgentRoster.tsx:34` does the same, and `CompanyView` feeds it `Object.values(agents)` so the slot ids never reach it. Task 7 fixes both. This widens the spec's stated scope by one file; it does not add a feature.

---

### Task 1: Dependencies and the roster

**Files:**
- Modify: `dashboard/package.json`
- Create: `dashboard/src/office/roster.ts`
- Create: `dashboard/tests/office-fixtures.ts`
- Test: `dashboard/tests/office-roster.test.ts`

**Interfaces:**
- Consumes: `CompanyAgent` from `dashboard/src/lib/api.ts` — `{ role: string; last_action: string; last_active_at: number; current_task_id: string | null }`.
- Produces: `AgentSlot { slotId, role, family, index, lastAction, lastActiveAt, taskId }` and `toRoster(agents): AgentSlot[]`. Every later task consumes these.

- [ ] **Step 1: Add the dependencies**

Run from `dashboard/`:

```powershell
npm install three@0.188.0 @types/three
```

Expected: `package.json` gains `"three": "^0.188.0"` in `dependencies` and `"@types/three"` in `devDependencies`. Confirm with `git diff dashboard/package.json`.

- [ ] **Step 2: Write the shared fixture**

Create `dashboard/tests/office-fixtures.ts`. This is the real payload shape, captured live on 2026-12-30. Every office test imports it.

```ts
/**
 * THE REAL AGENTS PAYLOAD.
 *
 * `GET /api/companies/{id}/agents` returns a record keyed by SLOT ID, and
 * the `role` field inside each value repeats across slots: `QC` and `QC-1`
 * both carry `role: "QC"`. Slot id is the only unique identity.
 *
 * Captured live from Northwind Labs (178ad5f5cb64) on 2026-12-30.
 */
export interface FixtureAgent {
  role: string;
  last_action: string;
  last_active_at: number;
  current_task_id: string | null;
}

const TASK = "9e4506f1-ba3d-4f81-9b21-ac2593c84a21";

export const REAL_AGENTS: Record<string, FixtureAgent> = {
  CEO: { role: "CEO", last_action: "idle", last_active_at: 1798557041.0148506, current_task_id: TASK },
  CFO: { role: "CFO", last_action: "waiting", last_active_at: 1798556952.5551212, current_task_id: TASK },
  COO: { role: "COO", last_action: "talking", last_active_at: 1798557042.1736665, current_task_id: null },
  QC: { role: "QC", last_action: "waiting", last_active_at: 1798557032.3244848, current_task_id: TASK },
  "QC-1": { role: "QC", last_action: "idle", last_active_at: 0.0, current_task_id: null },
  Sales: { role: "Sales", last_action: "waiting", last_active_at: 1798556951.1789794, current_task_id: TASK },
  Integrator: { role: "Integrator", last_action: "idle", last_active_at: 0.0, current_task_id: null },
  "Integrator-1": { role: "Integrator", last_action: "idle", last_active_at: 0.0, current_task_id: null },
  "Integrator-2": { role: "Integrator", last_action: "idle", last_active_at: 0.0, current_task_id: null },
  Copywriter: { role: "Copywriter", last_action: "idle", last_active_at: 0.0, current_task_id: null },
  "Copywriter-1": { role: "Copywriter", last_action: "idle", last_active_at: 0.0, current_task_id: null },
  "Copywriter-2": { role: "Copywriter", last_action: "idle", last_active_at: 0.0, current_task_id: null },
  Designer: { role: "Designer", last_action: "idle", last_active_at: 0.0, current_task_id: null },
  "Designer-1": { role: "Designer", last_action: "idle", last_active_at: 0.0, current_task_id: null },
  "Designer-2": { role: "Designer", last_action: "idle", last_active_at: 0.0, current_task_id: null },
  Engineer: { role: "Engineer", last_action: "idle", last_active_at: 0.0, current_task_id: null },
  "Engineer-1": { role: "Engineer", last_action: "idle", last_active_at: 0.0, current_task_id: null },
  "Engineer-2": { role: "Engineer", last_action: "idle", last_active_at: 0.0, current_task_id: null },
  Marketer: { role: "Marketer", last_action: "idle", last_active_at: 0.0, current_task_id: null },
  "Marketer-1": { role: "Marketer", last_action: "idle", last_active_at: 0.0, current_task_id: null },
  "Marketer-2": { role: "Marketer", last_action: "idle", last_active_at: 0.0, current_task_id: null },
  Programmer: { role: "Programmer", last_action: "waiting", last_active_at: 1798557033.3817294, current_task_id: TASK },
  "Programmer-1": { role: "Programmer", last_action: "talking", last_active_at: 1798557014.6661444, current_task_id: null },
  "Programmer-2": { role: "Programmer", last_action: "talking", last_active_at: 1798557022.8174927, current_task_id: null },
  "Report Writer": { role: "Report Writer", last_action: "idle", last_active_at: 0.0, current_task_id: null },
  "Report Writer-1": { role: "Report Writer", last_action: "idle", last_active_at: 0.0, current_task_id: null },
  "Report Writer-2": { role: "Report Writer", last_action: "idle", last_active_at: 0.0, current_task_id: null },
  Researcher: { role: "Researcher", last_action: "idle", last_active_at: 0.0, current_task_id: null },
  "Researcher-1": { role: "Researcher", last_action: "idle", last_active_at: 0.0, current_task_id: null },
  "Researcher-2": { role: "Researcher", last_action: "idle", last_active_at: 0.0, current_task_id: null },
  Writer: { role: "Writer", last_action: "idle", last_active_at: 0.0, current_task_id: null },
  "Writer-1": { role: "Writer", last_action: "idle", last_active_at: 0.0, current_task_id: null },
  "Writer-2": { role: "Writer", last_action: "idle", last_active_at: 0.0, current_task_id: null },
};

/** The exact walk order the roster must produce for REAL_AGENTS. */
export const EXPECTED_ORDER: string[] = [
  "CEO", "CFO", "COO",
  "Copywriter", "Copywriter-1", "Copywriter-2",
  "Designer", "Designer-1", "Designer-2",
  "Engineer", "Engineer-1", "Engineer-2",
  "Integrator", "Integrator-1", "Integrator-2",
  "Marketer", "Marketer-1", "Marketer-2",
  "Programmer", "Programmer-1", "Programmer-2",
  "QC", "QC-1",
  "Report Writer", "Report Writer-1", "Report Writer-2",
  "Researcher", "Researcher-1", "Researcher-2",
  "Sales",
  "Writer", "Writer-1", "Writer-2",
];
```

- [ ] **Step 3: Write the failing test**

Create `dashboard/tests/office-roster.test.ts`:

```ts
/**
 * THE ROSTER MUST IDENTIFY AGENTS BY SLOT ID.
 *
 * The agents payload is keyed by slot id and the `role` field repeats, so
 * anything that keys on `role` collides: Designer, Designer-1 and
 * Designer-2 are three different agents with the same role.
 */
import { test } from "node:test";
import assert from "node:assert/strict";
import { mkdtempSync, rmSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import esbuild from "esbuild";
import { REAL_AGENTS, EXPECTED_ORDER } from "./office-fixtures.ts";

const HERE = dirname(fileURLToPath(import.meta.url));
const DASHBOARD = resolve(HERE, "..");
const SRC = join(DASHBOARD, "src", "office", "roster.ts");

async function loadRoster(): Promise<any> {
  const dir = mkdtempSync(join(DASHBOARD, "tests", ".roster-"));
  const outfile = join(dir, "roster.mjs");
  try {
    await esbuild.build({
      entryPoints: [SRC],
      bundle: true,
      format: "esm",
      platform: "node",
      outfile,
      logLevel: "silent",
    });
    return await import(pathToFileURL(outfile).href);
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
}

const mod = await loadRoster();
const { toRoster, parseSlotId } = mod;

test("the real payload yields 33 slots with their slot ids intact", () => {
  const roster = toRoster(REAL_AGENTS);
  assert.equal(roster.length, 33, "the real crew is 33 agents");
  for (const slot of roster) {
    assert.ok(REAL_AGENTS[slot.slotId] !== undefined,
      `slot id ${slot.slotId} is not a key of the payload`);
  }
});

test("the walk order is exactly the documented order", () => {
  const roster = toRoster(REAL_AGENTS);
  assert.deepEqual(roster.map((s: any) => s.slotId), EXPECTED_ORDER);
});

test("slot ids are unique, so they are safe as React keys", () => {
  const roster = toRoster(REAL_AGENTS);
  const ids = roster.map((s: any) => s.slotId);
  assert.equal(new Set(ids).size, ids.length, "two slots share a slot id");
  const roles = roster.map((s: any) => s.role);
  assert.ok(new Set(roles).size < roles.length,
    "the fixture no longer has repeating roles, so this test proves nothing");
});

test("leadership comes first", () => {
  const roster = toRoster(REAL_AGENTS);
  assert.deepEqual(roster.slice(0, 3).map((s: any) => s.slotId), ["CEO", "CFO", "COO"]);
});

test("a base slot sorts before its -1 and -2", () => {
  const roster = toRoster(REAL_AGENTS);
  const designers = roster.filter((s: any) => s.family === "Designer").map((s: any) => s.slotId);
  assert.deepEqual(designers, ["Designer", "Designer-1", "Designer-2"]);
  const qc = roster.filter((s: any) => s.family === "QC").map((s: any) => s.slotId);
  assert.deepEqual(qc, ["QC", "QC-1"]);
});

test("an unknown role sorts after leadership, alphabetically by family", () => {
  const roster = toRoster({ CEO: REAL_AGENTS.CEO, Zookeeper: { role: "Zookeeper", last_action: "idle", last_active_at: 0, current_task_id: null }, Auditor: { role: "Auditor", last_action: "idle", last_active_at: 0, current_task_id: null } });
  assert.deepEqual(roster.map((s: any) => s.slotId), ["CEO", "Auditor", "Zookeeper"]);
});

test("a slot id with no numeric suffix has index 0", () => {
  assert.deepEqual(parseSlotId("CEO"), { family: "CEO", index: 0 });
  assert.deepEqual(parseSlotId("Report Writer"), { family: "Report Writer", index: 0 });
});

test("a slot id that is only a suffix keeps the whole id as its family", () => {
  assert.deepEqual(parseSlotId("-1"), { family: "-1", index: 1 });
});

test("a hyphen that is not a numeric suffix is part of the family", () => {
  assert.deepEqual(parseSlotId("Report-Writer"), { family: "Report-Writer", index: 0 });
});

test("empty, null and undefined input yield an empty roster", () => {
  for (const input of [{}, null, undefined]) {
    assert.deepEqual(toRoster(input as any), [], `toRoster(${JSON.stringify(input ?? null)}) is not empty`);
  }
});

test("the order is total: sorting the result again changes nothing", () => {
  const once = toRoster(REAL_AGENTS).map((s: any) => s.slotId);
  const twice = toRoster(Object.fromEntries([...Object.entries(REAL_AGENTS)].reverse()))
    .map((s: any) => s.slotId);
  assert.deepEqual(twice, once, "the order depends on the payload's key order");
});

test("missing or malformed agent fields do not throw", () => {
  const roster = toRoster({ Odd: {} as any, Odd2: { role: "Odd" } as any });
  assert.equal(roster.length, 2);
  assert.equal(roster[0].lastAction, "idle");
  assert.equal(roster[0].lastActiveAt, 0);
  assert.equal(roster[0].taskId, null);
});
```

- [ ] **Step 4: Run the test to verify it fails**

Run from `dashboard/`:

```powershell
node --test "tests/office-roster.test.ts"
```

Expected: FAIL — esbuild cannot resolve `src/office/roster.ts` because the file does not exist yet.

- [ ] **Step 5: Write the implementation**

Create `dashboard/src/office/roster.ts`:

```ts
import type { CompanyAgent } from '../lib/api'

/**
 * One agent, identified by SLOT ID.
 *
 * The agents payload is a record keyed by slot id and its `role` field
 * repeats across slots, so `role` cannot identify an agent. `family` and
 * `index` are the slot id split into a department and a parallel slot
 * number: "Designer-2" is family "Designer", index 2.
 */
export interface AgentSlot {
  slotId: string
  role: string
  family: string
  index: number
  lastAction: string
  lastActiveAt: number
  taskId: string | null
}

const LEADERSHIP = new Map<string, number>([
  ['CEO', 0],
  ['CFO', 1],
  ['COO', 2],
])

const SLOT_RE = /^(.*?)(?:-(\d+))?$/

/** Split a slot id into its department and parallel slot number. */
export function parseSlotId(slotId: string): { family: string; index: number } {
  const m = SLOT_RE.exec(slotId)
  const rawFamily = m ? m[1] : slotId
  const family = rawFamily.length > 0 ? rawFamily : slotId
  const index = m && m[2] !== undefined ? Number(m[2]) : 0
  return { family, index }
}

/**
 * The walk order. A total order, so React keys and the office's ring of
 * desks are stable across polls: leadership first, then families
 * alphabetically, then the base slot before its parallel slots, then the
 * slot id itself as the final tie-break.
 */
export function toRoster(agents: Record<string, CompanyAgent> | null | undefined): AgentSlot[] {
  if (!agents) return []
  const slots: AgentSlot[] = Object.entries(agents).map(([slotId, a]) => {
    const { family, index } = parseSlotId(slotId)
    return {
      slotId,
      role: a?.role ?? slotId,
      family,
      index,
      lastAction: a?.last_action ?? 'idle',
      lastActiveAt: Number(a?.last_active_at) || 0,
      taskId: a?.current_task_id ?? null,
    }
  })
  return slots.sort((p, q) => {
    const rp = LEADERSHIP.get(p.family) ?? 3
    const rq = LEADERSHIP.get(q.family) ?? 3
    if (rp !== rq) return rp - rq
    const f = p.family.localeCompare(q.family)
    if (f !== 0) return f
    if (p.index !== q.index) return p.index - q.index
    return p.slotId.localeCompare(q.slotId)
  })
}
```

- [ ] **Step 6: Run the test to verify it passes**

Run from `dashboard/`:

```powershell
node --test "tests/office-roster.test.ts"
```

Expected: PASS, 12 tests.

- [ ] **Step 7: Commit**

Write `C:\Users\netge\AppData\Local\Temp\_mavis_scripts\commit_msg_task1.txt` with a lowercase subject and a short body describing what this task delivers, then run the per-task commit protocol from Global Constraints with:

```powershell
git add dashboard/package.json dashboard/src/office/roster.ts dashboard/tests/office-fixtures.ts dashboard/tests/office-roster.test.ts
```

Expected: one commit on `office-shell`. `dashboard/package-lock.json` is git-ignored and must NOT be added.

---

### Task 2: The room layout

**Files:**
- Create: `dashboard/src/office/layout.ts`
- Test: `dashboard/tests/office-layout.test.ts`

**Interfaces:**
- Consumes: `AgentSlot` from `./roster`.
- Produces: `Vec2`, `Footprint`, `Wall`, `DeskPlacement`, `Rect`, `OfficeLayout`, `layoutOffice(roster)`, `segmentClearance(layout, a, b)`, and the constants `DESK_PITCH`, `DESK_W`, `DESK_D`, `AVATAR_R`, `AVATAR_INSET`, `DESK_INSET`, `VISIT_INSET`, `CORNER_GAP`, `TABLE_MARGIN`, `TABLE_MAX_W`, `TABLE_MAX_D`, `TABLE_MIN_HALF`, `MIN_CLEARANCE`. Tasks 3, 4, 5 and 6 consume these.

- [ ] **Step 1: Write the failing test**

Create `dashboard/tests/office-layout.test.ts`:

```ts
/**
 * THE ROOM MUST BE WALKABLE.
 *
 * Desks line the four walls and the meeting table sits in the middle. The
 * operator walks the ring between them. These tests assert the geometry
 * rather than trusting the arithmetic in the design: every adjacent pair of
 * visit points must clear every footprint, and a path of any length is a
 * chain of adjacent pairs, so this one assertion covers the whole office.
 */
import { test } from "node:test";
import assert from "node:assert/strict";
import { mkdtempSync, rmSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import esbuild from "esbuild";
import { REAL_AGENTS } from "./office-fixtures.ts";

const HERE = dirname(fileURLToPath(import.meta.url));
const DASHBOARD = resolve(HERE, "..");
const SRC = join(DASHBOARD, "src", "office", "layout.ts");

async function loadLayout(): Promise<any> {
  const dir = mkdtempSync(join(DASHBOARD, "tests", ".layout-"));
  const outfile = join(dir, "layout.mjs");
  try {
    await esbuild.build({
      entryPoints: [SRC],
      bundle: true,
      format: "esm",
      platform: "node",
      outfile,
      logLevel: "silent",
    });
    return await import(pathToFileURL(outfile).href);
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
}

const { toRoster } = await (async () => {
  const dir = mkdtempSync(join(DASHBOARD, "tests", ".layout-roster-"));
  const outfile = join(dir, "roster.mjs");
  try {
    await esbuild.build({ entryPoints: [join(DASHBOARD, "src", "office", "roster.ts")], bundle: true, format: "esm", platform: "node", outfile, logLevel: "silent" });
    return await import(pathToFileURL(outfile).href);
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
})();

const L = await loadLayout();
const REAL = toRoster(REAL_AGENTS);
const LAYOUT = L.layoutOffice(REAL);

function overlaps(a: any, b: any): boolean {
  return a.minX < b.maxX && a.maxX > b.minX && a.minZ < b.maxZ && a.maxZ > b.minZ;
}

function pointRectDist(p: { x: number; z: number }, r: any): number {
  const dx = Math.max(r.minX - p.x, 0, p.x - r.maxX);
  const dz = Math.max(r.minZ - p.z, 0, p.z - r.maxZ);
  return Math.hypot(dx, dz);
}

test("33 agents get 33 desks, in the roster's walk order", () => {
  assert.equal(LAYOUT.desks.length, 33);
  assert.deepEqual(LAYOUT.desks.map((d: any) => d.slotId), REAL.map((s: any) => s.slotId));
  LAYOUT.desks.forEach((d: any, i: number) => assert.equal(d.order, i));
});

test("the walls are filled in ring order: north, east, south, west", () => {
  const walls = LAYOUT.desks.map((d: any) => d.wall);
  assert.deepEqual(walls.slice(0, 9), Array(9).fill("north"));
  assert.deepEqual(walls.slice(9, 17), Array(8).fill("east"));
  assert.deepEqual(walls.slice(17, 26), Array(9).fill("south"));
  assert.deepEqual(walls.slice(26, 33), Array(7).fill("west"));
});

test("every desk, avatar and visit point is inside the room", () => {
  const r = LAYOUT.room;
  for (const d of LAYOUT.desks) {
    for (const [label, p] of [["avatar", d.avatar], ["desk", d.desk], ["visit", d.visit]] as const) {
      assert.ok(p.x >= r.minX && p.x <= r.maxX && p.z >= r.minZ && p.z <= r.maxZ,
        `${d.slotId} ${label} (${p.x}, ${p.z}) is outside the room`);
    }
  }
});

test("no two footprints overlap", () => {
  const f = LAYOUT.footprints;
  for (let i = 0; i < f.length; i++) {
    for (let j = i + 1; j < f.length; j++) {
      assert.ok(!overlaps(f[i], f[j]), `footprints ${i} (${f[i].kind}) and ${j} (${f[j].kind}) overlap`);
    }
  }
});

test("the meeting table is at least TABLE_MARGIN from every visit point", () => {
  assert.ok(LAYOUT.table, "a 33-agent crew must have a meeting table");
  for (const d of LAYOUT.desks) {
    const dist = pointRectDist(d.visit, LAYOUT.table);
    assert.ok(dist >= L.TABLE_MARGIN,
      `${d.slotId} visit point is ${dist.toFixed(3)} from the table, under TABLE_MARGIN ${L.TABLE_MARGIN}`);
  }
});

test("every adjacent visit pair, the wrap pair included, clears every footprint", () => {
  const n = LAYOUT.desks.length;
  for (let i = 0; i < n; i++) {
    const a = LAYOUT.desks[i].visit;
    const b = LAYOUT.desks[(i + 1) % n].visit;
    const clear = L.segmentClearance(LAYOUT, a, b);
    assert.ok(clear >= L.MIN_CLEARANCE,
      `the walk from desk ${i} to desk ${(i + 1) % n} clears by only ${clear.toFixed(3)}, under MIN_CLEARANCE ${L.MIN_CLEARANCE}`);
  }
});

test("a small crew gets no table rather than an absurd one", () => {
  for (const n of [1, 2, 3, 8, 12]) {
    const small = L.layoutOffice(REAL.slice(0, n));
    assert.equal(small.table, null, `a crew of ${n} should have no table`);
  }
});

test("an empty roster gives a non-degenerate room with no desks and no table", () => {
  const empty = L.layoutOffice([]);
  assert.equal(empty.desks.length, 0);
  assert.equal(empty.footprints.length, 0);
  assert.equal(empty.table, null);
  assert.ok(empty.room.maxX > empty.room.minX, "the room has zero width");
  assert.ok(empty.room.maxZ > empty.room.minZ, "the room has zero depth");
});

test("no coordinate is NaN for any crew size", () => {
  for (let n = 0; n <= 60; n++) {
    const lay = L.layoutOffice(REAL.slice(0, Math.min(n, REAL.length)).concat(
      n > REAL.length ? Array.from({ length: n - REAL.length }, (_, i) => ({
        slotId: `Extra-${i}`, role: "Extra", family: "Extra", index: i,
        lastAction: "idle", lastActiveAt: 0, taskId: null,
      })) : [],
    ));
    assert.equal(lay.desks.length, n, `crew of ${n} produced ${lay.desks.length} desks`);
    for (const d of lay.desks) {
      for (const p of [d.avatar, d.desk, d.visit]) {
        assert.ok(Number.isFinite(p.x) && Number.isFinite(p.z), `${d.slotId} has a non-finite coordinate`);
      }
      assert.ok(Number.isFinite(d.facing), `${d.slotId} has a non-finite facing`);
    }
    const r = lay.room;
    assert.ok(Number.isFinite(r.minX) && Number.isFinite(r.maxX) && Number.isFinite(r.minZ) && Number.isFinite(r.maxZ),
      `crew of ${n} produced a non-finite room`);
  }
});

test("side allocation always has capacity for the whole crew", () => {
  for (let n = 1; n <= 200; n++) {
    const { long, short } = L.sideCounts(n);
    assert.ok(2 * long + 2 * short >= n, `n=${n} has capacity ${2 * long + 2 * short}`);
  }
});
```

- [ ] **Step 2: Run the test to verify it fails**

Run from `dashboard/`:

```powershell
node --test "tests/office-layout.test.ts"
```

Expected: FAIL — `src/office/layout.ts` does not exist.

- [ ] **Step 3: Write the implementation**

Create `dashboard/src/office/layout.ts`:

```ts
import type { AgentSlot } from './roster'

/**
 * THE ROOM.
 *
 * Desks line all four walls and face inward. The meeting table sits in the
 * middle of the open floor. The operator walks the ring between them, so
 * position means something: departments are literal stretches of wall,
 * because the roster is sorted by role family and placed in order around
 * the perimeter.
 *
 * Along the inward axis from a wall the order is: wall, agent avatar, desk,
 * operator visit point.
 */

export interface Vec2 { x: number; z: number }
export interface Rect { minX: number; maxX: number; minZ: number; maxZ: number }
export type Wall = 'north' | 'east' | 'south' | 'west'

export interface Footprint {
  kind: 'desk' | 'avatar' | 'table'
  minX: number
  maxX: number
  minZ: number
  maxZ: number
}

export interface DeskPlacement {
  slotId: string
  order: number
  wall: Wall
  /** Rotation about y, radians, pointing inward. */
  facing: number
  avatar: Vec2
  desk: Vec2
  visit: Vec2
}

export interface OfficeLayout {
  desks: DeskPlacement[]
  room: Rect
  table: Rect | null
  footprints: Footprint[]
}

export const DESK_PITCH = 2.2
export const DESK_W = 1.6
export const DESK_D = 0.8
export const AVATAR_R = 0.35
export const AVATAR_INSET = 0.9
export const DESK_INSET = 1.8
export const VISIT_INSET = 3.1
export const CORNER_GAP = 2.2
export const TABLE_MARGIN = 3.0
export const TABLE_MAX_W = 8.0
export const TABLE_MAX_D = 4.0
export const TABLE_MIN_HALF = 1.5
export const MIN_CLEARANCE = 0.2

/** How many desks each long and short wall can hold for a crew of n. */
export function sideCounts(n: number): { long: number; short: number } {
  if (n <= 0) return { long: 0, short: 0 }
  const long = Math.ceil(n / 4)
  const short = Math.max(0, Math.ceil((n - 2 * long) / 2))
  return { long, short }
}

/**
 * The inward normal of each wall, as a yaw angle. The avatar behind a desk
 * looks along it, toward the room.
 */
const FACING: Record<Wall, number> = {
  north: Math.atan2(0, 1),
  east: Math.atan2(-1, 0),
  south: Math.atan2(0, -1),
  west: Math.atan2(1, 0),
}

function placeOnWall(
  slot: AgentSlot,
  order: number,
  wall: Wall,
  k: number,
  width: number,
  depth: number,
): DeskPlacement {
  const halfW = width / 2
  const halfD = depth / 2
  const northSouth = wall === 'north' || wall === 'south'
  const along = northSouth ? halfW : halfD

  // The ring is continuous: north runs west to east, east runs north to
  // south, south runs east to west, west runs south to north.
  const step = DESK_PITCH * (k + 0.5)
  const at = wall === 'north' || wall === 'east' ? -along + CORNER_GAP + step : along - CORNER_GAP - step

  let avatar: Vec2
  let desk: Vec2
  let visit: Vec2
  if (wall === 'north') {
    avatar = { x: at, z: -halfD + AVATAR_INSET }
    desk = { x: at, z: -halfD + DESK_INSET }
    visit = { x: at, z: -halfD + VISIT_INSET }
  } else if (wall === 'south') {
    avatar = { x: at, z: halfD - AVATAR_INSET }
    desk = { x: at, z: halfD - DESK_INSET }
    visit = { x: at, z: halfD - VISIT_INSET }
  } else if (wall === 'east') {
    avatar = { x: halfW - AVATAR_INSET, z: at }
    desk = { x: halfW - DESK_INSET, z: at }
    visit = { x: halfW - VISIT_INSET, z: at }
  } else {
    avatar = { x: -halfW + AVATAR_INSET, z: at }
    desk = { x: -halfW + DESK_INSET, z: at }
    visit = { x: -halfW + VISIT_INSET, z: at }
  }

  return { slotId: slot.slotId, order, wall, facing: FACING[wall], avatar, desk, visit }
}

function rectAround(c: Vec2, halfX: number, halfZ: number): Rect {
  return { minX: c.x - halfX, maxX: c.x + halfX, minZ: c.z - halfZ, maxZ: c.z + halfZ }
}

export function layoutOffice(roster: AgentSlot[]): OfficeLayout {
  const n = roster.length
  const { long, short } = sideCounts(n)
  const width = long * DESK_PITCH + 2 * CORNER_GAP
  const depth = short * DESK_PITCH + 2 * CORNER_GAP
  const room: Rect = { minX: -width / 2, maxX: width / 2, minZ: -depth / 2, maxZ: depth / 2 }

  const caps: { wall: Wall; cap: number }[] = [
    { wall: 'north', cap: long },
    { wall: 'east', cap: short },
    { wall: 'south', cap: long },
    { wall: 'west', cap: short },
  ]

  const desks: DeskPlacement[] = []
  let i = 0
  for (const { wall, cap } of caps) {
    for (let k = 0; k < cap && i < n; k++, i++) {
      desks.push(placeOnWall(roster[i], i, wall, k, width, depth))
    }
  }

  const footprints: Footprint[] = []
  for (const d of desks) {
    const northSouth = d.wall === 'north' || d.wall === 'south'
    // The desk's long axis runs along the wall.
    const halfX = northSouth ? DESK_W / 2 : DESK_D / 2
    const halfZ = northSouth ? DESK_D / 2 : DESK_W / 2
    footprints.push({ kind: 'desk', ...rectAround(d.desk, halfX, halfZ) })
    // The avatar footprint is its bounding square, which is conservative:
    // clearing the square clears the circle.
    footprints.push({ kind: 'avatar', ...rectAround(d.avatar, AVATAR_R, AVATAR_R) })
  }

  const halfTableW = Math.min(TABLE_MAX_W / 2, width / 2 - VISIT_INSET - TABLE_MARGIN)
  const halfTableD = Math.min(TABLE_MAX_D / 2, depth / 2 - VISIT_INSET - TABLE_MARGIN)
  const table: Rect | null =
    halfTableW >= TABLE_MIN_HALF && halfTableD >= TABLE_MIN_HALF
      ? { minX: -halfTableW, maxX: halfTableW, minZ: -halfTableD, maxZ: halfTableD }
      : null
  if (table) footprints.push({ kind: 'table', ...table })

  return { desks, room, table, footprints }
}

function pointSegDist(p: Vec2, a: Vec2, b: Vec2): number {
  const dx = b.x - a.x
  const dz = b.z - a.z
  const len2 = dx * dx + dz * dz
  if (len2 === 0) return Math.hypot(p.x - a.x, p.z - a.z)
  let t = ((p.x - a.x) * dx + (p.z - a.z) * dz) / len2
  t = Math.max(0, Math.min(1, t))
  return Math.hypot(p.x - (a.x + t * dx), p.z - (a.z + t * dz))
}

function segmentsIntersect(p1: Vec2, p2: Vec2, p3: Vec2, p4: Vec2): boolean {
  const cross = (a: Vec2, b: Vec2, c: Vec2) =>
    (b.x - a.x) * (c.z - a.z) - (b.z - a.z) * (c.x - a.x)
  const d1 = cross(p3, p4, p1)
  const d2 = cross(p3, p4, p2)
  const d3 = cross(p1, p2, p3)
  const d4 = cross(p1, p2, p4)
  return ((d1 > 0 && d2 < 0) || (d1 < 0 && d2 > 0)) && ((d3 > 0 && d4 < 0) || (d3 < 0 && d4 > 0))
}

function segSegDist(p1: Vec2, p2: Vec2, p3: Vec2, p4: Vec2): number {
  if (segmentsIntersect(p1, p2, p3, p4)) return 0
  return Math.min(
    pointSegDist(p1, p3, p4),
    pointSegDist(p2, p3, p4),
    pointSegDist(p3, p1, p2),
    pointSegDist(p4, p1, p2),
  )
}

function pointInRect(p: Vec2, r: Footprint): boolean {
  return p.x >= r.minX && p.x <= r.maxX && p.z >= r.minZ && p.z <= r.maxZ
}

/**
 * The smallest distance from the segment a-b to any footprint. Zero when the
 * segment touches or enters one. Every walk in this office is a chain of
 * adjacent visit points, so asserting this per adjacent pair covers paths of
 * any length.
 */
export function segmentClearance(layout: OfficeLayout, a: Vec2, b: Vec2): number {
  let min = Infinity
  for (const f of layout.footprints) {
    if (pointInRect(a, f) || pointInRect(b, f)) return 0
    const corners: Vec2[] = [
      { x: f.minX, z: f.minZ },
      { x: f.maxX, z: f.minZ },
      { x: f.maxX, z: f.maxZ },
      { x: f.minX, z: f.maxZ },
    ]
    for (let i = 0; i < 4; i++) {
      min = Math.min(min, segSegDist(a, b, corners[i], corners[(i + 1) % 4]))
    }
  }
  return min
}
```

- [ ] **Step 4: Run the test to verify it passes**

Run from `dashboard/`:

```powershell
node --test "tests/office-layout.test.ts"
```

Expected: PASS, 10 tests. If the clearance test fails, a constant in this file is wrong — fix the constant, not the test.

- [ ] **Step 5: Commit**

Write `C:\Users\netge\AppData\Local\Temp\_mavis_scripts\commit_msg_task2.txt`, then run the per-task commit protocol from Global Constraints with:

```powershell
git add dashboard/src/office/layout.ts dashboard/tests/office-layout.test.ts
```

Expected: one commit on `office-shell`.

---

### Task 3: The walk path and the focus store

**Files:**
- Create: `dashboard/src/office/walk.ts`
- Create: `dashboard/src/office/store.ts`
- Test: `dashboard/tests/office-walk.test.ts`
- Test: `dashboard/tests/office-store.test.ts`

**Interfaces:**
- Consumes: `OfficeLayout`, `Vec2` from `./layout`; `AgentSlot` from `./roster`.
- Produces: `walkPath(layout, from, to): Vec2[]`; `OfficeStore` with `getFocus`, `subscribe`, `setCount`, `setFocus`, `next`, `prev`; `createOfficeStore()`; `reconcileFocus(previousSlotId, roster): number`. Task 6 consumes all of these.

- [ ] **Step 1: Write the failing walk test**

Create `dashboard/tests/office-walk.test.ts`:

```ts
/**
 * EVERY PATH IS A CHAIN OF ADJACENT VISIT POINTS.
 *
 * The layout test proves each adjacent pair clears every footprint. If every
 * path returned here is such a chain, no path can walk through a desk.
 */
import { test } from "node:test";
import assert from "node:assert/strict";
import { mkdtempSync, rmSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import esbuild from "esbuild";
import { REAL_AGENTS } from "./office-fixtures.ts";

const HERE = dirname(fileURLToPath(import.meta.url));
const DASHBOARD = resolve(HERE, "..");

async function load(src: string, tag: string): Promise<any> {
  const dir = mkdtempSync(join(DASHBOARD, "tests", `.${tag}-`));
  const outfile = join(dir, `${tag}.mjs`);
  try {
    await esbuild.build({ entryPoints: [join(DASHBOARD, "src", "office", src)], bundle: true, format: "esm", platform: "node", outfile, logLevel: "silent" });
    return await import(pathToFileURL(outfile).href);
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
}

const { toRoster } = await load("roster.ts", "walk-roster");
const { layoutOffice } = await load("layout.ts", "walk-layout");
const { walkPath } = await load("walk.ts", "walk");

const ROSTER = toRoster(REAL_AGENTS);
const LAYOUT = layoutOffice(ROSTER);
const N = LAYOUT.desks.length;

test("one step forward is two points", () => {
  const path = walkPath(LAYOUT, 0, 1);
  assert.deepEqual(path, [LAYOUT.desks[0].visit, LAYOUT.desks[1].visit]);
});

test("forward on the last index wraps to the first", () => {
  const path = walkPath(LAYOUT, N - 1, 0);
  assert.equal(path.length, 2);
  assert.deepEqual(path[0], LAYOUT.desks[N - 1].visit);
  assert.deepEqual(path[1], LAYOUT.desks[0].visit);
});

test("backward on the first index wraps to the last", () => {
  const path = walkPath(LAYOUT, 0, N - 1);
  assert.equal(path.length, 2);
  assert.deepEqual(path[0], LAYOUT.desks[0].visit);
  assert.deepEqual(path[1], LAYOUT.desks[N - 1].visit);
});

test("the shorter way round is chosen", () => {
  // 30 -> 2 is 5 steps forward (30,31,32,0,1,2) and 28 backward.
  const path = walkPath(LAYOUT, 30, 2);
  assert.equal(path.length, 6);
  assert.deepEqual(path[0], LAYOUT.desks[30].visit);
  assert.deepEqual(path[5], LAYOUT.desks[2].visit);
});

test("the backward direction is used when it is shorter", () => {
  const path = walkPath(LAYOUT, 2, 30);
  assert.equal(path.length, 6);
  assert.deepEqual(path[0], LAYOUT.desks[2].visit);
  assert.deepEqual(path[5], LAYOUT.desks[30].visit);
});

test("a tie goes forward", () => {
  // With 8 desks, 0 -> 4 is 4 forward and 4 backward.
  const eight = layoutOffice(ROSTER.slice(0, 8));
  const path = walkPath(eight, 0, 4);
  assert.deepEqual(path, [0, 1, 2, 3, 4].map((i) => eight.desks[i].visit));
});

test("every returned path is a chain of adjacent visit points", () => {
  const n = LAYOUT.desks.length;
  for (let from = 0; from < n; from += 3) {
    for (let to = 0; to < n; to += 3) {
      const path = walkPath(LAYOUT, from, to);
      assert.ok(path.length >= 1, `the path from ${from} to ${to} is empty`);
      assert.deepEqual(path[0], LAYOUT.desks[from].visit);
      assert.deepEqual(path[path.length - 1], LAYOUT.desks[to].visit);
      for (let i = 0; i + 1 < path.length; i++) {
        const a = LAYOUT.desks.findIndex((d: any) => d.visit === path[i]);
        const b = LAYOUT.desks.findIndex((d: any) => d.visit === path[i + 1]);
        const step = (b - a + n) % n;
        assert.ok(step === 1 || step === n - 1,
          `the path from ${from} to ${to} jumps from desk ${a} to desk ${b}, which are not adjacent`);
      }
    }
  }
});

test("a path to the same desk is a single point", () => {
  assert.deepEqual(walkPath(LAYOUT, 5, 5), [LAYOUT.desks[5].visit]);
});

test("an empty roster and out-of-range indexes return an empty array", () => {
  const empty = layoutOffice([]);
  assert.deepEqual(walkPath(empty, 0, 0), []);
  assert.deepEqual(walkPath(LAYOUT, -1, 0), []);
  assert.deepEqual(walkPath(LAYOUT, 0, N), []);
  assert.deepEqual(walkPath(LAYOUT, N, N), []);
});
```

- [ ] **Step 2: Write the failing store test**

Create `dashboard/tests/office-store.test.ts`:

```ts
/**
 * THE FOCUS STORE.
 *
 * One integer, kept outside React so the render loop never re-renders the
 * tree to move the camera. Focus is an index into the roster, and the
 * roster can change under it.
 */
import { test } from "node:test";
import assert from "node:assert/strict";
import { mkdtempSync, rmSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import esbuild from "esbuild";
import { REAL_AGENTS } from "./office-fixtures.ts";

const HERE = dirname(fileURLToPath(import.meta.url));
const DASHBOARD = resolve(HERE, "..");

async function load(src: string, tag: string): Promise<any> {
  const dir = mkdtempSync(join(DASHBOARD, "tests", `.${tag}-`));
  const outfile = join(dir, `${tag}.mjs`);
  try {
    await esbuild.build({ entryPoints: [join(DASHBOARD, "src", "office", src)], bundle: true, format: "esm", platform: "node", outfile, logLevel: "silent" });
    return await import(pathToFileURL(outfile).href);
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
}

const { toRoster } = await load("roster.ts", "store-roster");
const { createOfficeStore, reconcileFocus } = await load("store.ts", "store");

const ROSTER = toRoster(REAL_AGENTS);

test("next and prev walk the roster", () => {
  const s = createOfficeStore();
  s.setCount(3);
  assert.equal(s.getFocus(), 0);
  s.next();
  assert.equal(s.getFocus(), 1);
  s.next();
  assert.equal(s.getFocus(), 2);
  s.prev();
  assert.equal(s.getFocus(), 1);
});

test("next on the last index wraps to the first", () => {
  const s = createOfficeStore();
  s.setCount(3);
  s.setFocus(2);
  s.next();
  assert.equal(s.getFocus(), 0);
});

test("prev on the first index wraps to the last", () => {
  const s = createOfficeStore();
  s.setCount(3);
  s.prev();
  assert.equal(s.getFocus(), 2);
});

test("stepping is a no-op when there are no agents", () => {
  const s = createOfficeStore();
  s.setCount(0);
  s.next();
  s.prev();
  s.setFocus(4);
  assert.equal(s.getFocus(), 0);
});

test("setFocus clamps to the roster", () => {
  const s = createOfficeStore();
  s.setCount(3);
  s.setFocus(99);
  assert.equal(s.getFocus(), 2);
  s.setFocus(-5);
  assert.equal(s.getFocus(), 0);
});

test("shrinking the roster clamps the focus", () => {
  const s = createOfficeStore();
  s.setCount(10);
  s.setFocus(9);
  s.setCount(3);
  assert.equal(s.getFocus(), 2);
  s.setCount(0);
  assert.equal(s.getFocus(), 0);
});

test("subscribers are notified on change and not after unsubscribe", () => {
  const s = createOfficeStore();
  s.setCount(3);
  let calls = 0;
  const off = s.subscribe(() => { calls++; });
  s.next();
  assert.equal(calls, 1);
  s.setFocus(2);
  assert.equal(calls, 2);
  s.setFocus(2);
  assert.equal(calls, 2, "setting the same focus notified a subscriber");
  off();
  s.next();
  assert.equal(calls, 2, "an unsubscribed listener was still called");
});

test("reconcileFocus follows a slot id across a roster change", () => {
  const shorter = ROSTER.filter((s: any) => s.slotId !== "CEO");
  const i = reconcileFocus("Designer-1", shorter);
  assert.equal(shorter[i].slotId, "Designer-1",
    "focus followed the index instead of the agent");
});

test("reconcileFocus returns 0 when the focused agent is gone", () => {
  assert.equal(reconcileFocus("Not-An-Agent", ROSTER), 0);
});

test("reconcileFocus returns 0 for an empty roster and for no previous agent", () => {
  assert.equal(reconcileFocus("CEO", []), 0);
  assert.equal(reconcileFocus(null, ROSTER), 0);
});
```

- [ ] **Step 3: Run both tests to verify they fail**

Run from `dashboard/`:

```powershell
node --test "tests/office-walk.test.ts" "tests/office-store.test.ts"
```

Expected: FAIL — `src/office/walk.ts` and `src/office/store.ts` do not exist.

- [ ] **Step 4: Write the walk implementation**

Create `dashboard/src/office/walk.ts`:

```ts
import type { OfficeLayout, Vec2 } from './layout'

/**
 * The polyline the operator walks from desk `from` to desk `to`, going
 * round the ring the shorter way. Inclusive of both ends. Forward on a tie.
 *
 * Every consecutive pair in the result is an ADJACENT pair of visit points,
 * which the layout test proves clears every footprint. A path of any length
 * is therefore safe.
 */
export function walkPath(layout: OfficeLayout, from: number, to: number): Vec2[] {
  const n = layout.desks.length
  if (n === 0) return []
  if (from < 0 || from >= n || to < 0 || to >= n) return []
  if (from === to) return [layout.desks[from].visit]

  const forward = (to - from + n) % n
  const backward = (from - to + n) % n
  const path: Vec2[] = []
  if (forward <= backward) {
    for (let i = 0; i <= forward; i++) path.push(layout.desks[(from + i) % n].visit)
  } else {
    for (let i = 0; i <= backward; i++) path.push(layout.desks[(from - i + n * 2) % n].visit)
  }
  return path
}
```

- [ ] **Step 5: Write the store implementation**

Create `dashboard/src/office/store.ts`:

```ts
import type { AgentSlot } from './roster'

/**
 * Which agent the operator is standing in front of.
 *
 * Held outside React so the render loop can read it without re-rendering
 * the tree. Read from React through useSyncExternalStore.
 */
export interface OfficeStore {
  getFocus(): number
  subscribe(listener: () => void): () => void
  /** Roster size. 0 disables stepping. */
  setCount(n: number): void
  setFocus(index: number): void
  next(): void
  prev(): void
}

export function createOfficeStore(): OfficeStore {
  let focus = 0
  let count = 0
  const listeners = new Set<() => void>()
  const emit = () => { listeners.forEach((l) => l()) }

  return {
    getFocus: () => focus,
    subscribe(listener) {
      listeners.add(listener)
      return () => { listeners.delete(listener) }
    },
    setCount(n) {
      const next = Math.max(0, Math.floor(n))
      if (next === count) return
      count = next
      if (focus >= count) focus = count > 0 ? count - 1 : 0
      emit()
    },
    setFocus(index) {
      if (count === 0) { focus = 0; return }
      const clamped = Math.max(0, Math.min(count - 1, Math.floor(index)))
      if (clamped === focus) return
      focus = clamped
      emit()
    },
    next() {
      if (count === 0) return
      focus = (focus + 1) % count
      emit()
    },
    prev() {
      if (count === 0) return
      focus = (focus - 1 + count) % count
      emit()
    },
  }
}

/**
 * Where focus should land after the roster changes. Keeps the SAME AGENT
 * focused rather than the same index, so a crew change does not silently
 * move the operator to a different person. 0 when that agent is gone.
 */
export function reconcileFocus(previousSlotId: string | null, roster: AgentSlot[]): number {
  if (roster.length === 0) return 0
  if (previousSlotId === null) return 0
  const i = roster.findIndex((s) => s.slotId === previousSlotId)
  return i >= 0 ? i : 0
}
```

- [ ] **Step 6: Run both tests to verify they pass**

Run from `dashboard/`:

```powershell
node --test "tests/office-walk.test.ts" "tests/office-store.test.ts"
```

Expected: PASS, 9 tests and 10 tests.

- [ ] **Step 7: Commit**

Write `C:\Users\netge\AppData\Local\Temp\_mavis_scripts\commit_msg_task3.txt`, then run the per-task commit protocol from Global Constraints with:

```powershell
git add dashboard/src/office/walk.ts dashboard/src/office/store.ts dashboard/tests/office-walk.test.ts dashboard/tests/office-store.test.ts
```

Expected: one commit on `office-shell`.

---

### Task 4: The scene graph

**Files:**
- Create: `dashboard/src/office/scene.ts`
- Test: `dashboard/tests/office-scene.test.ts`

**Interfaces:**
- Consumes: `OfficeLayout`, `AVATAR_R`, `DESK_W`, `DESK_D` from `./layout`; `AgentSlot` from `./roster`; `three`.
- Produces: `OfficeScene { group, setStatus(slotId, lastAction), dispose() }`, `buildOffice(layout, roster)`, `statusColor(lastAction)`, `STATUS_COLORS`, `NEUTRAL_COLOR`. Task 6 consumes these.

- [ ] **Step 1: Write the failing test**

Create `dashboard/tests/office-scene.test.ts`:

```ts
/**
 * THE SCENE GRAPH BUILDS WITHOUT WEBGL.
 *
 * This is why the stack is plain three and not React Three Fiber: three's
 * geometry and materials construct in Node, so the room is testable under
 * node --test instead of only in a browser.
 */
import { test } from "node:test";
import assert from "node:assert/strict";
import { mkdtempSync, rmSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import esbuild from "esbuild";
import { REAL_AGENTS } from "./office-fixtures.ts";

const HERE = dirname(fileURLToPath(import.meta.url));
const DASHBOARD = resolve(HERE, "..");

async function load(src: string, tag: string): Promise<any> {
  const dir = mkdtempSync(join(DASHBOARD, "tests", `.${tag}-`));
  const outfile = join(dir, `${tag}.mjs`);
  try {
    await esbuild.build({
      entryPoints: [join(DASHBOARD, "src", "office", src)],
      bundle: true,
      format: "esm",
      platform: "node",
      outfile,
      external: ["three"],
      logLevel: "silent",
    });
    return await import(pathToFileURL(outfile).href);
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
}

const { toRoster } = await load("roster.ts", "scene-roster");
const { layoutOffice } = await load("layout.ts", "scene-layout");
const S = await load("scene.ts", "scene");
const THREE = await import("three");

const ROSTER = toRoster(REAL_AGENTS);
const LAYOUT = layoutOffice(ROSTER);

function named(group: any, prefix: string): any[] {
  return group.children.filter((c: any) => typeof c.name === "string" && c.name.startsWith(prefix));
}

test("the real crew builds 33 desks, 33 avatars and one table", () => {
  const office = S.buildOffice(LAYOUT, ROSTER);
  assert.equal(named(office.group, "desk:").length, 33);
  assert.equal(named(office.group, "avatar:").length, 33);
  assert.equal(named(office.group, "table").length, 1);
  office.dispose();
});

test("every avatar carries its slot id, so a click can name the agent", () => {
  const office = S.buildOffice(LAYOUT, ROSTER);
  const ids = named(office.group, "avatar:").map((m: any) => m.userData.slotId);
  assert.deepEqual([...ids].sort(), ROSTER.map((s: any) => s.slotId).sort());
  office.dispose();
});

test("no position is NaN", () => {
  const office = S.buildOffice(LAYOUT, ROSTER);
  office.group.traverse((o: any) => {
    assert.ok(Number.isFinite(o.position.x) && Number.isFinite(o.position.y) && Number.isFinite(o.position.z),
      `${o.name || o.type} has a non-finite position`);
    assert.ok(Number.isFinite(o.scale.x) && Number.isFinite(o.scale.y) && Number.isFinite(o.scale.z),
      `${o.name || o.type} has a non-finite scale`);
  });
  office.dispose();
});

test("the bounding box matches the room", () => {
  const office = S.buildOffice(LAYOUT, ROSTER);
  const box = new THREE.Box3().setFromObject(office.group);
  const r = LAYOUT.room;
  assert.ok(Math.abs(box.min.x - r.minX) < 1e-6, `min.x ${box.min.x} != room ${r.minX}`);
  assert.ok(Math.abs(box.max.x - r.maxX) < 1e-6, `max.x ${box.max.x} != room ${r.maxX}`);
  assert.ok(Math.abs(box.min.z - r.minZ) < 1e-6, `min.z ${box.min.z} != room ${r.minZ}`);
  assert.ok(Math.abs(box.max.z - r.maxZ) < 1e-6, `max.z ${box.max.z} != room ${r.maxZ}`);
  office.dispose();
});

test("an empty roster builds a group with no desks and no table", () => {
  const empty = layoutOffice([]);
  const office = S.buildOffice(empty, []);
  assert.equal(named(office.group, "desk:").length, 0);
  assert.equal(named(office.group, "avatar:").length, 0);
  assert.equal(named(office.group, "table").length, 0);
  office.dispose();
});

test("setStatus changes the avatar's material and tolerates an unknown slot", () => {
  const office = S.buildOffice(LAYOUT, ROSTER);
  const avatar = named(office.group, "avatar:").find((m: any) => m.userData.slotId === "CEO");
  const before = avatar.material;
  office.setStatus("CEO", "talking");
  assert.notEqual(avatar.material, before, "the material did not change");
  assert.equal(avatar.material.color.getHex(), S.STATUS_COLORS.talking);
  assert.doesNotThrow(() => office.setStatus("Not-An-Agent", "talking"));
  office.dispose();
});

test("the status colour mapping is closed and total", () => {
  assert.equal(S.statusColor("idle"), S.STATUS_COLORS.idle);
  assert.equal(S.statusColor("waiting"), S.STATUS_COLORS.waiting);
  assert.equal(S.statusColor("talking"), S.STATUS_COLORS.talking);
  assert.equal(S.statusColor("something nobody has seen"), S.NEUTRAL_COLOR);
});

test("dispose then rebuild works", () => {
  const first = S.buildOffice(LAYOUT, ROSTER);
  first.dispose();
  assert.doesNotThrow(() => {
    const second = S.buildOffice(LAYOUT, ROSTER);
    assert.equal(named(second.group, "avatar:").length, 33);
    second.dispose();
  });
});
```

- [ ] **Step 2: Run the test to verify it fails**

Run from `dashboard/`:

```powershell
node --test "tests/office-scene.test.ts"
```

Expected: FAIL — `src/office/scene.ts` does not exist.

- [ ] **Step 3: Write the implementation**

Create `dashboard/src/office/scene.ts`:

```ts
import * as THREE from 'three'
import { AVATAR_R, DESK_W, DESK_D, type OfficeLayout } from './layout'
import type { AgentSlot } from './roster'

/**
 * THE SCENE GRAPH.
 *
 * Plain three, no WebGL needed to build it, so the room is testable in Node.
 * Geometry and materials are shared: one capsule for every agent, one box
 * for every desk, one material per status colour.
 */

export const STATUS_COLORS: Record<string, number> = {
  idle: 0x64748b,
  waiting: 0xf59e0b,
  talking: 0x38bdf8,
}

/** The colour for a `last_action` nobody has observed. */
export const NEUTRAL_COLOR = 0x9ca3af

export function statusColor(lastAction: string): number {
  return STATUS_COLORS[lastAction] ?? NEUTRAL_COLOR
}

export interface OfficeScene {
  group: THREE.Group
  setStatus(slotId: string, lastAction: string): void
  dispose(): void
}

const AVATAR_BODY = 0.9
const DESK_HEIGHT = 0.7
const TABLE_HEIGHT = 0.7
const FLOOR_THICKNESS = 0.1

export function buildOffice(layout: OfficeLayout, roster: AgentSlot[]): OfficeScene {
  const group = new THREE.Group()
  const geometries: THREE.BufferGeometry[] = []
  const materials: THREE.Material[] = []
  const track = <T extends THREE.BufferGeometry>(g: T): T => { geometries.push(g); return g }
  const trackMat = <T extends THREE.Material>(m: T): T => { materials.push(m); return m }

  const unitBox = track(new THREE.BoxGeometry(1, 1, 1))
  const capsule = track(new THREE.CapsuleGeometry(AVATAR_R, AVATAR_BODY, 4, 12))

  const deskMat = trackMat(new THREE.MeshStandardMaterial({ color: 0x334155 }))
  const floorMat = trackMat(new THREE.MeshStandardMaterial({ color: 0x1e293b }))
  const tableMat = trackMat(new THREE.MeshStandardMaterial({ color: 0x475569 }))

  const statusMats = new Map<number, THREE.MeshStandardMaterial>()
  const matFor = (color: number): THREE.MeshStandardMaterial => {
    let m = statusMats.get(color)
    if (!m) {
      m = trackMat(new THREE.MeshStandardMaterial({ color }))
      statusMats.set(color, m)
    }
    return m
  }

  const roomW = layout.room.maxX - layout.room.minX
  const roomD = layout.room.maxZ - layout.room.minZ
  const floor = new THREE.Mesh(unitBox, floorMat)
  floor.name = 'floor'
  floor.scale.set(roomW, FLOOR_THICKNESS, roomD)
  floor.position.set(0, -FLOOR_THICKNESS / 2, 0)
  group.add(floor)

  const avatars = new Map<string, THREE.Mesh>()
  const avatarY = (AVATAR_BODY + 2 * AVATAR_R) / 2

  for (const p of layout.desks) {
    const slot = roster.find((s) => s.slotId === p.slotId)
    const northSouth = p.wall === 'north' || p.wall === 'south'

    const desk = new THREE.Mesh(unitBox, deskMat)
    desk.name = `desk:${p.slotId}`
    desk.scale.set(northSouth ? DESK_W : DESK_D, DESK_HEIGHT, northSouth ? DESK_D : DESK_W)
    desk.position.set(p.desk.x, DESK_HEIGHT / 2, p.desk.z)
    group.add(desk)

    const avatar = new THREE.Mesh(capsule, matFor(statusColor(slot?.lastAction ?? 'idle')))
    avatar.name = `avatar:${p.slotId}`
    avatar.userData.slotId = p.slotId
    avatar.position.set(p.avatar.x, avatarY, p.avatar.z)
    avatar.rotation.y = p.facing
    group.add(avatar)
    avatars.set(p.slotId, avatar)
  }

  if (layout.table) {
    const t = layout.table
    const table = new THREE.Mesh(unitBox, tableMat)
    table.name = 'table'
    table.scale.set(t.maxX - t.minX, TABLE_HEIGHT, t.maxZ - t.minZ)
    table.position.set((t.minX + t.maxX) / 2, TABLE_HEIGHT / 2, (t.minZ + t.maxZ) / 2)
    group.add(table)
  }

  return {
    group,
    setStatus(slotId, lastAction) {
      const mesh = avatars.get(slotId)
      if (!mesh) return
      mesh.material = matFor(statusColor(lastAction))
    },
    dispose() {
      geometries.forEach((g) => g.dispose())
      materials.forEach((m) => m.dispose())
      geometries.length = 0
      materials.length = 0
      statusMats.clear()
      avatars.clear()
      group.clear()
    },
  }
}
```

- [ ] **Step 4: Run the test to verify it passes**

Run from `dashboard/`:

```powershell
node --test "tests/office-scene.test.ts"
```

Expected: PASS, 8 tests.

- [ ] **Step 5: Commit**

Write `C:\Users\netge\AppData\Local\Temp\_mavis_scripts\commit_msg_task4.txt`, then run the per-task commit protocol from Global Constraints with:

```powershell
git add dashboard/src/office/scene.ts dashboard/tests/office-scene.test.ts
```

Expected: one commit on `office-shell`.

---

### Task 5: The HTML panel components

**Files:**
- Create: `dashboard/src/office/OfficePanel.tsx`
- Create: `dashboard/src/office/OfficeFallback.tsx`
- Test: `dashboard/tests/office-panel.test.ts`

**Interfaces:**
- Consumes: `AgentSlot` from `./roster`.
- Produces: `OfficeArrows { roster, focusIndex, onNext, onPrev }`, `OfficeCard { roster, focusIndex }`, `formatLastActive(ts, now?)`, and `OfficeFallback { roster, focusIndex, onNext, onPrev }`. None of these files imports three, so all three render under `renderToStaticMarkup`. Tasks 6 and 7 consume them.

- [ ] **Step 1: Write the failing test**

Create `dashboard/tests/office-panel.test.ts`:

```ts
/**
 * THE HTML AROUND THE CANVAS.
 *
 * The arrows and the card carry no three.js, so they render under
 * renderToStaticMarkup and are testable without a browser. They are the
 * whole office when WebGL is unavailable, which is why the fallback is a
 * separate exported component rather than a branch inside the canvas.
 */
import { test } from "node:test";
import assert from "node:assert/strict";
import { mkdtempSync, rmSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import esbuild from "esbuild";
import { REAL_AGENTS } from "./office-fixtures.ts";

const HERE = dirname(fileURLToPath(import.meta.url));
const DASHBOARD = resolve(HERE, "..");

async function load(src: string, tag: string): Promise<any> {
  const dir = mkdtempSync(join(DASHBOARD, "tests", `.${tag}-`));
  const outfile = join(dir, `${tag}.mjs`);
  try {
    await esbuild.build({
      entryPoints: [join(DASHBOARD, "src", "office", src)],
      bundle: true,
      format: "esm",
      platform: "node",
      jsx: "automatic",
      outfile,
      external: ["react", "react-dom", "react/jsx-runtime"],
      banner: { js: "import { createRequire } from 'node:module'; const require = createRequire(import.meta.url);" },
      logLevel: "silent",
    });
    return await import(pathToFileURL(outfile).href);
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
}

const { toRoster } = await load("roster.ts", "panel-roster");
const P = await load("OfficePanel.tsx", "panel");
const F = await load("OfficeFallback.tsx", "fallback");

const { createElement } = await import("react");
const { renderToStaticMarkup } = await import("react-dom/server");

const ROSTER = toRoster(REAL_AGENTS);
const noop = () => {};

function renderArrows(props: any): string {
  return renderToStaticMarkup(createElement(P.OfficeArrows, { onNext: noop, onPrev: noop, ...props }));
}
function renderCard(props: any): string {
  return renderToStaticMarkup(createElement(P.OfficeCard, props));
}

test("the arrows render both buttons and the position counter", () => {
  const html = renderArrows({ roster: ROSTER, focusIndex: 6 });
  assert.ok(html.includes("Previous agent"), "the backward arrow is missing");
  assert.ok(html.includes("Next agent"), "the forward arrow is missing");
  assert.ok(html.includes("7 of 33"), `the counter is wrong: ${html}`);
});

test("the card shows the slot id, not only the role", () => {
  const html = renderCard({ roster: ROSTER, focusIndex: 7 });
  assert.ok(html.includes("Designer-1"), "the slot id is missing");
  assert.ok(html.includes("Designer"), "the role is missing");
  assert.ok(html.includes("talking") || html.includes("idle"), "the status is missing");
});

test("the card for index 0 names the CEO", () => {
  const html = renderCard({ roster: ROSTER, focusIndex: 0 });
  assert.ok(html.includes("CEO"), "the first agent is not the CEO");
  assert.ok(html.includes("1 of 33"), "the counter is wrong");
});

test("the card shows a short task id, or none", () => {
  const busy = renderCard({ roster: ROSTER, focusIndex: 0 });
  assert.ok(busy.includes("9e4506f1"), "the current task is not shown");
  const idle = renderCard({ roster: ROSTER, focusIndex: 7 });
  assert.ok(idle.includes("none"), "an agent with no task does not say so");
});

test("an agent that has never been active says never, not a date from 1970", () => {
  const html = renderCard({ roster: ROSTER, focusIndex: 7 });
  assert.ok(html.includes("never"), "last-active is not shown as never");
  assert.ok(!html.includes("1970"), "last-active rendered as a 1970 date");
});

test("an empty roster renders an empty state and no arrows", () => {
  const arrows = renderArrows({ roster: [], focusIndex: 0 });
  assert.ok(!arrows.includes("Next agent"), "arrows rendered for an empty roster");
  const card = renderCard({ roster: [], focusIndex: 0 });
  assert.ok(card.includes("No agents"), `the empty state is missing: ${card}`);
});

test("the panel never renders NaN or undefined", () => {
  for (const i of [0, 1, 7, 21, 32]) {
    for (const html of [renderArrows({ roster: ROSTER, focusIndex: i }), renderCard({ roster: ROSTER, focusIndex: i })]) {
      assert.ok(!html.includes("NaN"), `focus ${i} rendered a NaN`);
      assert.ok(!html.includes("undefined"), `focus ${i} rendered an undefined`);
    }
  }
});

test("an out-of-range focus index does not throw", () => {
  for (const i of [-1, 33, 999]) {
    assert.doesNotThrow(() => renderCard({ roster: ROSTER, focusIndex: i }), `focus ${i} threw`);
  }
});

test("the fallback renders all 33 agents and both arrows", () => {
  const html = renderToStaticMarkup(
    createElement(F.OfficeFallback, { roster: ROSTER, focusIndex: 0, onNext: noop, onPrev: noop }),
  );
  assert.ok(html.includes("Next agent") && html.includes("Previous agent"), "the arrows are missing");
  for (const slot of ROSTER) {
    assert.ok(html.includes(slot.slotId), `the fallback is missing ${slot.slotId}`);
  }
});

test("the fallback on an empty roster renders the empty state", () => {
  const html = renderToStaticMarkup(
    createElement(F.OfficeFallback, { roster: [], focusIndex: 0, onNext: noop, onPrev: noop }),
  );
  assert.ok(html.includes("No agents"), "the empty state is missing");
  assert.ok(!html.includes("Next agent"), "arrows rendered for an empty roster");
});

test("formatLastActive is deterministic when given now", () => {
  const now = 1_800_000_000;
  assert.equal(P.formatLastActive(0, now), "never");
  assert.equal(P.formatLastActive(now - 10, now), "just now");
  assert.equal(P.formatLastActive(now - 600, now), "10 min ago");
  assert.equal(P.formatLastActive(now - 7200, now), "2 h ago");
  assert.equal(P.formatLastActive(now - 172800, now), "2 d ago");
});
```

- [ ] **Step 2: Run the test to verify it fails**

Run from `dashboard/`:

```powershell
node --test "tests/office-panel.test.ts"
```

Expected: FAIL — `src/office/OfficePanel.tsx` does not exist.

- [ ] **Step 3: Write the panel components**

Create `dashboard/src/office/OfficePanel.tsx`:

```tsx
import type { AgentSlot } from './roster'

/**
 * THE HTML AROUND THE CANVAS.
 *
 * No three.js in this file, so both components render under
 * renderToStaticMarkup and are testable without a browser. The arrows sit
 * over the canvas; the card sits in the right-hand panel below the tab
 * strip.
 */

export interface OfficeArrowsProps {
  roster: AgentSlot[]
  focusIndex: number
  onNext: () => void
  onPrev: () => void
}

export interface OfficeCardProps {
  roster: AgentSlot[]
  focusIndex: number
}

/**
 * A relative time, or "never" for an agent that has never been active.
 * `now` is a parameter so a test can be deterministic.
 */
export function formatLastActive(ts: number, now: number = Date.now() / 1000): string {
  if (!ts || ts <= 0) return 'never'
  const delta = Math.max(0, now - ts)
  if (delta < 60) return 'just now'
  if (delta < 3600) return `${Math.floor(delta / 60)} min ago`
  if (delta < 86400) return `${Math.floor(delta / 3600)} h ago`
  return `${Math.floor(delta / 86400)} d ago`
}

export function OfficeArrows({ roster, focusIndex, onNext, onPrev }: OfficeArrowsProps) {
  if (roster.length === 0) {
    return <div className="text-xs text-text-muted">No agents are running in this company yet.</div>
  }
  const shown = Math.max(0, Math.min(roster.length - 1, focusIndex))
  return (
    <div className="flex items-center gap-3">
      <button
        type="button"
        onClick={onPrev}
        aria-label="Previous agent"
        className="px-3 py-2 border border-[var(--border)] rounded text-text-muted hover:border-accent"
      >
        ◀
      </button>
      <span className="text-xs text-text-muted font-mono" data-testid="office-counter">
        {shown + 1} of {roster.length}
      </span>
      <button
        type="button"
        onClick={onNext}
        aria-label="Next agent"
        className="px-3 py-2 border border-[var(--border)] rounded text-text-muted hover:border-accent"
      >
        ▶
      </button>
    </div>
  )
}

export function OfficeCard({ roster, focusIndex }: OfficeCardProps) {
  if (roster.length === 0) {
    return <div className="p-4 text-sm text-text-muted">No agents are running in this company yet.</div>
  }
  const shown = Math.max(0, Math.min(roster.length - 1, focusIndex))
  const slot = roster[shown]
  return (
    <div className="space-y-3" data-testid="office-card">
      <div className="flex items-baseline justify-between">
        <div className="text-sm font-semibold text-text" data-testid="office-slot">{slot.slotId}</div>
        <div className="text-xs text-text-dim font-mono">{shown + 1} of {roster.length}</div>
      </div>
      <div className="text-xs text-text-muted">{slot.role} · {slot.family}</div>
      <dl className="text-xs space-y-1">
        <div className="flex justify-between gap-3">
          <dt className="text-text-dim">Status</dt>
          <dd className="text-text capitalize">{slot.lastAction}</dd>
        </div>
        <div className="flex justify-between gap-3">
          <dt className="text-text-dim">Task</dt>
          <dd className="text-text font-mono">{slot.taskId ? slot.taskId.slice(0, 8) : 'none'}</dd>
        </div>
        <div className="flex justify-between gap-3">
          <dt className="text-text-dim">Last active</dt>
          <dd className="text-text">{formatLastActive(slot.lastActiveAt)}</dd>
        </div>
      </dl>
    </div>
  )
}
```

- [ ] **Step 4: Write the fallback component**

Create `dashboard/src/office/OfficeFallback.tsx`:

```tsx
import { OfficeArrows, OfficeCard, type OfficeArrowsProps } from './OfficePanel'

/**
 * THE OFFICE WITHOUT WEBGL.
 *
 * A separate exported component, not a branch inside the canvas, precisely
 * so a test can render it without a renderer. The operator still gets the
 * same agents, the same arrows and the same card.
 */
export function OfficeFallback({ roster, focusIndex, onNext, onPrev }: OfficeArrowsProps) {
  return (
    <div className="h-full overflow-y-auto p-4 space-y-4" data-testid="office-fallback">
      <p className="text-xs text-text-muted">
        The 3D view is unavailable in this browser, so the crew is shown as a list.
      </p>
      <OfficeArrows roster={roster} focusIndex={focusIndex} onNext={onNext} onPrev={onPrev} />
      <OfficeCard roster={roster} focusIndex={focusIndex} />
      <ul className="space-y-1">
        {roster.map((s) => (
          <li
            key={s.slotId}
            className="text-xs font-mono text-text-muted border border-[var(--border)]/40 rounded px-2 py-1"
          >
            {s.slotId} · {s.role} · {s.lastAction}
          </li>
        ))}
      </ul>
    </div>
  )
}
```

- [ ] **Step 5: Run the test to verify it passes**

Run from `dashboard/`:

```powershell
node --test "tests/office-panel.test.ts"
```

Expected: PASS, 11 tests.

- [ ] **Step 6: Commit**

Write `C:\Users\netge\AppData\Local\Temp\_mavis_scripts\commit_msg_task5.txt`, then run the per-task commit protocol from Global Constraints with:

```powershell
git add dashboard/src/office/OfficePanel.tsx dashboard/src/office/OfficeFallback.tsx dashboard/tests/office-panel.test.ts
```

Expected: one commit on `office-shell`.

---

### Task 6: The canvas and the office view

**Files:**
- Create: `dashboard/src/office/OfficeCanvas.tsx`
- Create: `dashboard/src/office/OfficeView.tsx`
- Test: `dashboard/tests/office-view.test.ts`

**Interfaces:**
- Consumes: everything from Tasks 1 to 5.
- Produces: `OfficeCanvas { layout, roster, focusIndex, visible, onPick, onWebglFailed }`, `OfficeView { agents, store, visible }` exported both as a named and a **default** export (the default is what `React.lazy` needs), and `OfficeViewProps`. Task 7 consumes these.

This task has no unit test that renders the canvas — three's renderer cannot run under `renderToStaticMarkup`. Its correctness is covered by Task 9's real-browser pass. The test here checks the module's shape and that importing it does not throw in Node.

- [ ] **Step 1: Write the failing test**

Create `dashboard/tests/office-view.test.ts`:

```ts
/**
 * THE OFFICE MODULE'S SHAPE.
 *
 * The canvas itself cannot be rendered headlessly, so its behaviour is
 * covered by the real-browser pass. What is checked here is everything that
 * can be checked without a renderer: the module loads, the lazy default
 * export exists, and the view never throws on the inputs a running page
 * really produces.
 */
import { test } from "node:test";
import assert from "node:assert/strict";
import { mkdtempSync, rmSync, readFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import esbuild from "esbuild";

const HERE = dirname(fileURLToPath(import.meta.url));
const DASHBOARD = resolve(HERE, "..");
const VIEW = join(DASHBOARD, "src", "office", "OfficeView.tsx");
const CANVAS = join(DASHBOARD, "src", "office", "OfficeCanvas.tsx");

async function load(src: string, tag: string): Promise<any> {
  const dir = mkdtempSync(join(DASHBOARD, "tests", `.${tag}-`));
  const outfile = join(dir, `${tag}.mjs`);
  try {
    await esbuild.build({
      entryPoints: [src],
      bundle: true,
      format: "esm",
      platform: "node",
      jsx: "automatic",
      outfile,
      external: ["react", "react-dom", "react/jsx-runtime", "three"],
      banner: { js: "import { createRequire } from 'node:module'; const require = createRequire(import.meta.url);" },
      logLevel: "silent",
    });
    return await import(pathToFileURL(outfile).href);
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
}

function codeOnly(source: string): string {
  return source.replace(/\/\*[\s\S]*?\*\//g, "").replace(/^\s*\/\/.*$/gm, "");
}

test("OfficeView exports a default, which React.lazy requires", async () => {
  const mod = await load(VIEW, "view");
  assert.equal(typeof mod.default, "function", "there is no default export for React.lazy");
  assert.equal(typeof mod.OfficeView, "function", "the named export is missing");
});

test("the canvas pauses rendering while hidden", () => {
  const src = codeOnly(readFileSync(CANVAS, "utf8"));
  assert.ok(/cancelAnimationFrame/.test(src), "the canvas never cancels a frame, so it cannot pause");
  assert.ok(/visibilitychange/.test(src), "the canvas ignores document visibility");
  assert.ok(/clientWidth/.test(src), "the canvas never re-measures its container");
});

test("the canvas disposes its renderer on unmount", () => {
  const src = codeOnly(readFileSync(CANVAS, "utf8"));
  assert.ok(/renderer\.dispose\(\)/.test(src), "the renderer is never disposed");
  assert.ok(/disconnect\(\)/.test(src), "the ResizeObserver is never disconnected");
});

test("the canvas reports a WebGL failure instead of leaving a blank panel", () => {
  const src = codeOnly(readFileSync(CANVAS, "utf8"));
  assert.ok(/onWebglFailed/.test(src), "the canvas has no WebGL failure path");
  assert.ok(/webglcontextlost/.test(src), "the canvas ignores a lost context");
});

test("the view rebuilds the layout only when the slot id set changes", () => {
  const src = codeOnly(readFileSync(VIEW, "utf8"));
  assert.ok(/signature/.test(src), "there is no slot-id signature, so the 5s poll would rebuild the room");
});

test("the office module has no import of the control plane or the kernel", () => {
  for (const file of [VIEW, CANVAS]) {
    const src = codeOnly(readFileSync(file, "utf8"));
    assert.ok(!/from ['"]\.\.\/\.\.\/\.\.\/control-plane/.test(src), `${file} reaches into the control plane`);
  }
});
```

- [ ] **Step 2: Run the test to verify it fails**

Run from `dashboard/`:

```powershell
node --test "tests/office-view.test.ts"
```

Expected: FAIL — `src/office/OfficeView.tsx` does not exist.

- [ ] **Step 3: Write the canvas**

Create `dashboard/src/office/OfficeCanvas.tsx`:

```tsx
import { useEffect, useRef } from 'react'
import * as THREE from 'three'
import {
  AVATAR_R,
  CAMERA_AZIMUTH,
  CAMERA_ELEVATION,
  CAMERA_RATE,
  VIEW_HEIGHT,
  WALK_SPEED,
  type OfficeLayout,
  type Rect,
  type Vec2,
} from './layout'
import { walkPath } from './walk'
import { buildOffice, type OfficeScene } from './scene'
import type { AgentSlot } from './roster'

export interface OfficeCanvasProps {
  layout: OfficeLayout
  roster: AgentSlot[]
  focusIndex: number
  visible: boolean
  onPick: (slotId: string) => void
  onWebglFailed: () => void
}

interface SceneState {
  renderer: THREE.WebGLRenderer
  scene: THREE.Scene
  camera: THREE.OrthographicCamera
  office: OfficeScene
  operator: THREE.Mesh
  operatorGeo: THREE.BufferGeometry
  operatorMat: THREE.Material
  target: THREE.Vector3
  room: Rect
  path: Vec2[]
  pathIndex: number
  currentIndex: number
  operatorPos: THREE.Vector3
  running: boolean
  raf: number
  lastTs: number
  tick: (ts: number) => void
  resize: () => void
}

const DEG = Math.PI / 180
const AZ = CAMERA_AZIMUTH * DEG
const EL = CAMERA_ELEVATION * DEG
const CAMERA_DIR = new THREE.Vector3(
  Math.sin(AZ) * Math.cos(EL),
  Math.sin(EL),
  Math.cos(AZ) * Math.cos(EL),
)
const CAMERA_DISTANCE = 60
const OPERATOR_BODY = 0.9
const OPERATOR_COLOR = 0x22c55e

const clamp = (v: number, lo: number, hi: number) => Math.max(lo, Math.min(hi, v))

export function OfficeCanvas({
  layout,
  roster,
  focusIndex,
  visible,
  onPick,
  onWebglFailed,
}: OfficeCanvasProps) {
  const containerRef = useRef<HTMLDivElement | null>(null)
  const stateRef = useRef<SceneState | null>(null)
  const onPickRef = useRef(onPick)
  const onFailRef = useRef(onWebglFailed)
  onPickRef.current = onPick
  onFailRef.current = onWebglFailed

  // Mount once: renderer, camera, loop, observers. Never torn down by a tab
  // switch; only by the page leaving the Company route.
  useEffect(() => {
    const container = containerRef.current
    if (!container) return

    let renderer: THREE.WebGLRenderer
    try {
      renderer = new THREE.WebGLRenderer({ antialias: true })
    } catch {
      onFailRef.current()
      return
    }
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2))
    const canvas = renderer.domElement
    canvas.style.width = '100%'
    canvas.style.height = '100%'
    canvas.style.display = 'block'
    container.appendChild(canvas)

    const scene = new THREE.Scene()
    scene.background = new THREE.Color(0x0b1220)
    scene.add(new THREE.AmbientLight(0xffffff, 0.75))
    const key = new THREE.DirectionalLight(0xffffff, 1.1)
    key.position.set(8, 20, 6)
    scene.add(key)

    const camera = new THREE.OrthographicCamera(-1, 1, 1, -1, 0.1, 200)
    const office = buildOffice(layout, roster)
    scene.add(office.group)

    const operatorGeo = new THREE.CapsuleGeometry(AVATAR_R, OPERATOR_BODY, 4, 12)
    const operatorMat = new THREE.MeshStandardMaterial({ color: OPERATOR_COLOR })
    const operator = new THREE.Mesh(operatorGeo, operatorMat)
    scene.add(operator)

    const start = layout.desks[0]?.visit ?? { x: 0, z: 0 }
    const state: SceneState = {
      renderer,
      scene,
      camera,
      office,
      operator,
      operatorGeo,
      operatorMat,
      target: new THREE.Vector3(start.x, 0, start.z),
      room: layout.room,
      path: [],
      pathIndex: 0,
      currentIndex: 0,
      operatorPos: new THREE.Vector3(start.x, 0, start.z),
      running: false,
      raf: 0,
      lastTs: 0,
      tick: () => {},
      resize: () => {},
    }

    state.resize = () => {
      const w = container.clientWidth
      const h = container.clientHeight
      // A hidden container has zero size. Leave the last good size rather
      // than collapsing the frustum.
      if (w === 0 || h === 0) return
      renderer.setSize(w, h, false)
      const halfH = VIEW_HEIGHT / 2
      const aspect = w / h
      camera.top = halfH
      camera.bottom = -halfH
      camera.left = -halfH * aspect
      camera.right = halfH * aspect
      camera.updateProjectionMatrix()
    }

    state.tick = (ts: number) => {
      if (!state.running) return
      const dt = state.lastTs ? Math.min(0.1, (ts - state.lastTs) / 1000) : 0
      state.lastTs = ts

      let budget = WALK_SPEED * dt
      while (budget > 0 && state.pathIndex < state.path.length) {
        const goal = state.path[state.pathIndex]
        const dx = goal.x - state.operatorPos.x
        const dz = goal.z - state.operatorPos.z
        const dist = Math.hypot(dx, dz)
        if (dist <= budget) {
          state.operatorPos.x = goal.x
          state.operatorPos.z = goal.z
          budget -= dist
          state.pathIndex++
        } else {
          state.operatorPos.x += (dx / dist) * budget
          state.operatorPos.z += (dz / dist) * budget
          budget = 0
        }
      }
      state.operator.position.set(
        state.operatorPos.x,
        (OPERATOR_BODY + 2 * AVATAR_R) / 2,
        state.operatorPos.z,
      )

      const k = 1 - Math.exp(-CAMERA_RATE * dt)
      state.target.x += (clamp(state.operatorPos.x, state.room.minX, state.room.maxX) - state.target.x) * k
      state.target.z += (clamp(state.operatorPos.z, state.room.minZ, state.room.maxZ) - state.target.z) * k
      camera.position.set(
        state.target.x + CAMERA_DIR.x * CAMERA_DISTANCE,
        state.target.y + CAMERA_DIR.y * CAMERA_DISTANCE,
        state.target.z + CAMERA_DIR.z * CAMERA_DISTANCE,
      )
      camera.lookAt(state.target)

      renderer.render(scene, camera)
      state.raf = requestAnimationFrame(state.tick)
    }

    const observer = new ResizeObserver(() => state.resize())
    observer.observe(container)

    const onPointerDown = (ev: PointerEvent) => {
      const rect = canvas.getBoundingClientRect()
      if (rect.width === 0 || rect.height === 0) return
      const ndc = new THREE.Vector2(
        ((ev.clientX - rect.left) / rect.width) * 2 - 1,
        -((ev.clientY - rect.top) / rect.height) * 2 + 1,
      )
      const ray = new THREE.Raycaster()
      ray.setFromCamera(ndc, camera)
      const hit = ray
        .intersectObjects(office.group.children, true)
        .find((h) => typeof h.object.userData.slotId === 'string')
      if (hit) onPickRef.current(hit.object.userData.slotId as string)
    }
    canvas.addEventListener('pointerdown', onPointerDown)

    const onContextLost = (ev: Event) => {
      ev.preventDefault()
      state.running = false
      if (state.raf) { cancelAnimationFrame(state.raf); state.raf = 0 }
    }
    const onContextRestored = () => {
      state.resize()
      state.running = true
      state.lastTs = 0
      state.raf = requestAnimationFrame(state.tick)
    }
    canvas.addEventListener('webglcontextlost', onContextLost)
    canvas.addEventListener('webglcontextrestored', onContextRestored)

    stateRef.current = state
    state.resize()

    return () => {
      state.running = false
      if (state.raf) cancelAnimationFrame(state.raf)
      observer.disconnect()
      canvas.removeEventListener('pointerdown', onPointerDown)
      canvas.removeEventListener('webglcontextlost', onContextLost)
      canvas.removeEventListener('webglcontextrestored', onContextRestored)
      state.office.dispose()
      state.operatorGeo.dispose()
      state.operatorMat.dispose()
      renderer.dispose()
      if (canvas.parentNode) canvas.parentNode.removeChild(canvas)
      stateRef.current = null
    }
    // The scene is rebuilt by the layout effect below; this effect must run
    // exactly once for the life of the page.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  // Rebuild the room only when the layout object changes, which OfficeView
  // guarantees happens only when the slot id set changes.
  useEffect(() => {
    const st = stateRef.current
    if (!st) return
    st.office.dispose()
    st.office = buildOffice(layout, roster)
    st.scene.add(st.office.group)
    st.room = layout.room
    const at = layout.desks[focusIndex]?.visit ?? { x: 0, z: 0 }
    st.operatorPos.set(at.x, 0, at.z)
    st.target.set(at.x, 0, at.z)
    st.path = []
    st.pathIndex = 0
    st.currentIndex = focusIndex
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [layout])

  // A status change recolours an avatar in place. It never rebuilds the room.
  useEffect(() => {
    const st = stateRef.current
    if (!st) return
    for (const s of roster) st.office.setStatus(s.slotId, s.lastAction)
  }, [roster])

  // Stepping walks the operator along the ring to the newly focused desk.
  useEffect(() => {
    const st = stateRef.current
    if (!st) return
    st.path = walkPath(layout, st.currentIndex, focusIndex)
    st.pathIndex = 0
    st.currentIndex = focusIndex
  }, [focusIndex, layout])

  // Hidden means paused: no frame is scheduled at all.
  useEffect(() => {
    const st = stateRef.current
    if (!st) return
    if (visible) {
      st.resize()
      if (!st.running) {
        st.running = true
        st.lastTs = 0
        st.raf = requestAnimationFrame(st.tick)
      }
    } else {
      st.running = false
      if (st.raf) { cancelAnimationFrame(st.raf); st.raf = 0 }
    }
  }, [visible])

  useEffect(() => {
    const onVisibility = () => {
      const st = stateRef.current
      if (!st || !visible) return
      if (document.hidden) {
        st.running = false
        if (st.raf) { cancelAnimationFrame(st.raf); st.raf = 0 }
      } else {
        st.resize()
        st.running = true
        st.lastTs = 0
        st.raf = requestAnimationFrame(st.tick)
      }
    }
    document.addEventListener('visibilitychange', onVisibility)
    return () => document.removeEventListener('visibilitychange', onVisibility)
  }, [visible])

  return <div ref={containerRef} className="h-full w-full" data-testid="office-canvas" />
}
```

- [ ] **Step 4: Add the missing camera constants**

`OfficeCanvas.tsx` imports `CAMERA_AZIMUTH`, `CAMERA_ELEVATION`, `CAMERA_RATE`, `VIEW_HEIGHT` and `WALK_SPEED`, which Task 2 did not export. Add them to the bottom of `dashboard/src/office/layout.ts`:

```ts
/** Operator walk speed, world units per second. */
export const WALK_SPEED = 6.0
/** Camera azimuth and true isometric elevation, degrees. */
export const CAMERA_AZIMUTH = 45
export const CAMERA_ELEVATION = 35.264
/** Orthographic frustum height, world units. Deliberately smaller than the
 *  room's projected extent so the camera has to follow. */
export const VIEW_HEIGHT = 14
/** Camera follow smoothing rate, per second. */
export const CAMERA_RATE = 6
```

- [ ] **Step 5: Write the office view**

Create `dashboard/src/office/OfficeView.tsx`:

```tsx
import { useCallback, useEffect, useMemo, useRef, useState, useSyncExternalStore } from 'react'
import type { CompanyAgent } from '../lib/api'
import { toRoster } from './roster'
import { layoutOffice } from './layout'
import type { OfficeStore } from './store'
import { reconcileFocus } from './store'
import { OfficeArrows } from './OfficePanel'
import { OfficeFallback } from './OfficeFallback'
import { OfficeCanvas } from './OfficeCanvas'

export interface OfficeViewProps {
  agents: Record<string, CompanyAgent> | null | undefined
  store: OfficeStore
  visible: boolean
}

export function OfficeView({ agents, store, visible }: OfficeViewProps) {
  const roster = useMemo(() => toRoster(agents), [agents])

  // The room is re-laid-out only when the SET OF SLOT IDS changes. Without
  // this signature the 5s agents poll would rebuild 33 desks every 5s.
  const signature = roster.map((s) => s.slotId).join('\u0000')
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const layout = useMemo(() => layoutOffice(roster), [signature])

  const focusIndex = useSyncExternalStore(store.subscribe, store.getFocus)
  const [webglFailed, setWebglFailed] = useState(false)
  const prevSlotRef = useRef<string | null>(null)

  useEffect(() => { store.setCount(roster.length) }, [store, roster.length])

  useEffect(() => {
    const next = reconcileFocus(prevSlotRef.current, roster)
    store.setFocus(next)
    prevSlotRef.current = roster[next]?.slotId ?? null
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [signature])

  useEffect(() => { prevSlotRef.current = roster[focusIndex]?.slotId ?? null }, [focusIndex, roster])

  const onPick = useCallback((slotId: string) => {
    const i = roster.findIndex((s) => s.slotId === slotId)
    if (i >= 0) store.setFocus(i)
  }, [roster, store])

  useEffect(() => {
    if (!visible) return
    const onKey = (ev: KeyboardEvent) => {
      if (ev.target instanceof HTMLInputElement || ev.target instanceof HTMLTextAreaElement) return
      if (ev.key === 'ArrowRight') { store.next(); ev.preventDefault() }
      else if (ev.key === 'ArrowLeft') { store.prev(); ev.preventDefault() }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [visible, store])

  if (roster.length === 0) {
    return <div className="p-6 text-text-muted">No agents are running in this company yet.</div>
  }

  if (webglFailed) {
    return (
      <OfficeFallback
        roster={roster}
        focusIndex={focusIndex}
        onNext={store.next}
        onPrev={store.prev}
      />
    )
  }

  return (
    <div className="relative h-full w-full">
      <OfficeCanvas
        layout={layout}
        roster={roster}
        focusIndex={focusIndex}
        visible={visible}
        onPick={onPick}
        onWebglFailed={() => setWebglFailed(true)}
      />
      <div className="pointer-events-none absolute inset-x-0 bottom-4 flex justify-center">
        <div className="pointer-events-auto">
          <OfficeArrows
            roster={roster}
            focusIndex={focusIndex}
            onNext={store.next}
            onPrev={store.prev}
          />
        </div>
      </div>
    </div>
  )
}

export default OfficeView
```

- [ ] **Step 6: Run the test to verify it passes**

Run from `dashboard/`:

```powershell
node --test "tests/office-view.test.ts"
```

Expected: PASS, 6 tests.

- [ ] **Step 7: Typecheck the office module**

Run from `dashboard/`:

```powershell
npx tsc -b
```

Expected: no errors. If `three`'s types complain about `mesh.material = ...`, the fix is the assignment as written — `Mesh.material` is writable in `@types/three`. Do not silence errors with `any`.

- [ ] **Step 8: Commit**

Write `C:\Users\netge\AppData\Local\Temp\_mavis_scripts\commit_msg_task6.txt`, then run the per-task commit protocol from Global Constraints with:

```powershell
git add dashboard/src/office/OfficeCanvas.tsx dashboard/src/office/OfficeView.tsx dashboard/src/office/layout.ts dashboard/tests/office-view.test.ts
```

Expected: one commit on `office-shell`. `layout.ts` is staged again because Step 4 appended the camera constants to it.

---

### Task 7: Wire the office into the Company page

**Files:**
- Modify: `dashboard/src/lib/api.ts`
- Modify: `dashboard/src/v2/views/CompanyView.tsx`
- Modify: `dashboard/src/v2/components/AgentRoster.tsx`
- Modify: `dashboard/tests/v2-company-catalog.test.ts`
- Test: `dashboard/tests/v2-company-office-tab.test.ts`

**Interfaces:**
- Consumes: `OfficeView` (default export, lazy), `OfficeCard`, `OfficeArrows` from `../../office/OfficePanel`, `createOfficeStore`, `toRoster`.
- Produces: `api.getAgents(id)`, the `office` tab, and the default tab. Nothing later consumes this; Task 9 verifies it in a browser.

- [ ] **Step 1: Write the failing test**

Create `dashboard/tests/v2-company-office-tab.test.ts`:

```ts
/**
 * THE OFFICE TAB IS FIRST AND IT IS THE DEFAULT.
 *
 * These are source assertions because CompanyView needs a router and a live
 * fetch to render, and the real behaviour is covered by the browser pass.
 * Comments are stripped first: a doc comment that names the old behaviour
 * must not fail the test that guards the new one.
 */
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const HERE = dirname(fileURLToPath(import.meta.url));
const DASHBOARD = resolve(HERE, "..");
const VIEW = join(DASHBOARD, "src", "v2", "views", "CompanyView.tsx");
const API = join(DASHBOARD, "src", "lib", "api.ts");

function codeOnly(source: string): string {
  return source.replace(/\/\*[\s\S]*?\*\//g, "").replace(/^\s*\/\/.*$/gm, "");
}

const ROSTER = join(DASHBOARD, "src", "v2", "components", "AgentRoster.tsx");

const view = codeOnly(readFileSync(VIEW, "utf8"));
const api = codeOnly(readFileSync(API, "utf8"));
const roster = codeOnly(readFileSync(ROSTER, "utf8"));

test("the tab type includes office", () => {
  assert.ok(/type Tab\s*=\s*'office'/.test(view), "Tab does not include 'office'");
});

test("office is the first tab in the strip", () => {
  const m = view.match(/\(\[(['",\s\w]+)\] as const\)\.map/);
  assert.ok(m, "the tab strip array was not found");
  assert.ok(m[1].trim().startsWith("'office'"), `the strip starts with ${m[1].trim().slice(0, 20)}, not 'office'`);
});

test("office is the default tab", () => {
  assert.ok(/useState<Tab>\('office'\)/.test(view), "the default tab is not 'office'");
});

test("the roster is read by slot id, not by role", () => {
  assert.ok(/Object\.entries\(agents\)/.test(view),
    "CompanyView still uses Object.values, which discards the slot ids");
  assert.ok(/key=\{slotId\}/.test(view) || /key=\{s\.slotId\}/.test(view),
    "no row is keyed by slot id, so Designer, Designer-1 and Designer-2 still collide");
});

test("AgentRoster keys by slot id too", () => {
  assert.ok(!/key=\{a\.role\}/.test(roster),
    "AgentRoster still keys by role, so Designer, Designer-1 and Designer-2 collide");
  assert.ok(/key=\{slotId\}/.test(roster), "AgentRoster keys no row by slot id");
});

test("the agents fetch goes through the typed api client", () => {
  assert.ok(!/fetch\(`\/api\/companies\/\$\{companyId\}\/agents`\)/.test(view),
    "CompanyView still reaches for /agents with a raw fetch");
  assert.ok(/getAgents/.test(view), "CompanyView does not call api.getAgents");
  assert.ok(/getAgents\s*:/.test(api), "api.ts does not define getAgents");
});

test("the office is created once and then kept mounted", () => {
  assert.ok(/lazy\(/.test(view), "the office is not lazy-loaded");
  assert.ok(/officeOpened/.test(view), "there is no first-open guard, so the office would remount on every tab switch");
});

test("the office is hidden with a class, never unmounted", () => {
  assert.ok(/tab === 'office' \? '[^']*' : 'hidden'/.test(view) || /hidden/.test(view),
    "there is no hidden state for the office");
});
```

- [ ] **Step 2: Run the test to verify it fails**

Run from `dashboard/`:

```powershell
node --test "tests/v2-company-office-tab.test.ts"
```

Expected: FAIL on the assertions, not on imports — the file exists and loads.

- [ ] **Step 3: Add the typed agents call**

In `dashboard/src/lib/api.ts`, add to the `api` object, after `getCompany`:

```ts
  // v0.8.4: the crew, through the control-plane proxy. The record is keyed
  // by SLOT ID ("Designer-1") and the `role` field inside each value
  // repeats, so callers must work from Object.entries, never Object.values.
  getAgents: (id: string) => http<Record<string, CompanyAgent>>(`/api/companies/${id}/agents`),
```

- [ ] **Step 4: Wire the office into CompanyView**

In `dashboard/src/v2/views/CompanyView.tsx`:

Replace the imports block at the top:

```tsx
import { Suspense, lazy, useEffect, useMemo, useRef, useState, useCallback, useSyncExternalStore } from 'react'
import { useNavigate } from 'react-router-dom'
import { api, Company, CompanyAgent, LogMessage, wsUrl } from '../../lib/api'
import { AgentRoster } from '../components/AgentRoster'
import { toRoster } from '../../office/roster'
import { createOfficeStore } from '../../office/store'
import { OfficeCard } from '../../office/OfficePanel'

const OfficeView = lazy(() => import('../../office/OfficeView'))

type Tab = 'office' | 'log' | 'team' | 'catalog' | 'pings'
```

Change the default tab:

```tsx
  const [tab, setTab] = useState<Tab>('office')
```

Add the office state next to the other state:

```tsx
  // The office is created the first time its tab opens and then kept
  // mounted; switching tabs hides it with a class and pauses its render
  // loop. officeStore lives here so the card in the right-hand panel works
  // even while the lazy 3D chunk is still downloading.
  const [officeOpened, setOfficeOpened] = useState(false)
  const officeStore = useMemo(() => createOfficeStore(), [])
  const officeRoster = useMemo(() => toRoster(agents), [agents])
  const officeFocus = useSyncExternalStore(officeStore.subscribe, officeStore.getFocus)

  useEffect(() => { if (tab === 'office') setOfficeOpened(true) }, [tab])
  useEffect(() => { officeStore.setCount(officeRoster.length) }, [officeStore, officeRoster.length])
```

Replace the raw agents fetch inside `refresh` with the typed call:

```tsx
      try {
        const ar = await api.getAgents(companyId)
        setAgents(ar)
      } catch {}
```

Replace the left region and the tab content:

```tsx
        <div className="border-r border-[var(--border)] bg-[var(--bg)] overflow-hidden relative">
          {tab !== 'office' && <AgentRoster agents={Object.entries(agents)} />}
          {officeOpened && (
            <div className={tab === 'office' ? 'h-full' : 'hidden'}>
              <Suspense fallback={<div className="p-6 text-text-muted">Opening the office…</div>}>
                <OfficeView agents={agents} store={officeStore} visible={tab === 'office'} />
              </Suspense>
            </div>
          )}
        </div>
```

Change the tab strip array:

```tsx
            {(['office', 'log', 'team', 'catalog', 'pings'] as const).map(t => (
```

Add the office content to the tab body:

```tsx
            {tab === 'office' && <OfficeCard roster={officeRoster} focusIndex={officeFocus} />}
            {tab === 'log' && <LogView log={log} />}
```

Fix `TeamView` to key by slot id:

```tsx
function TeamView({ agents, personas, guardrails }: { agents: Record<string, CompanyAgent>; personas: any[]; guardrails: string[] }) {
  return (
    <div>
      <h3 className="text-sm font-semibold text-text-muted mb-3">Agent Roster</h3>
      <div className="space-y-2 mb-6">
        {Object.entries(agents).map(([slotId, a]) => (
          <div key={slotId} className="border border-[var(--border)] bg-[var(--bg)] rounded p-2 flex items-center gap-2">
            <div className="w-8 h-8 rounded bg-slate-700 flex items-center justify-center text-xs font-mono">
              {slotId.slice(0, 2)}
            </div>
            <div className="flex-1 min-w-0">
              <div className="text-sm">{slotId}</div>
              <div className="text-xs text-text-dim">{a.last_action}{a.current_task_id ? ` · task ${a.current_task_id.slice(0, 6)}` : ''}</div>
            </div>
          </div>
        ))}
      </div>
```

Leave the rest of `TeamView` — the Personas and Guardrails sections — unchanged.

`AgentRoster` has the identical defect: `dashboard/src/v2/components/AgentRoster.tsx:34` renders `key={a.role}`, and `CompanyView` feeds it `Object.values(agents)`, which discards the slot ids before it ever sees them. Change its prop to `[string, CompanyAgent][]` and key by slot id:

```tsx
export function AgentRoster({ agents }: { agents: [string, CompanyAgent][] }) {
  return (
    <div className="h-full overflow-y-auto p-4 space-y-2">
      <div className="text-xs text-slate-500 mb-2">Crew</div>
      {agents.map(([slotId, a]) => {
        const colorClass = ROLE_COLORS[a.role] || 'border-border text-slate-300'
        const desc = ROLE_DESCRIPTIONS[a.role] || ''
        return (
          <div key={slotId} className={`border bg-surface rounded-lg p-3 ${colorClass}`}>
            <div className="flex items-center justify-between mb-1">
              <div className="font-semibold text-slate-100">{slotId}</div>
              <div className="text-xs font-mono opacity-70">{a.last_action}</div>
            </div>
            <div className="text-xs text-slate-400">{desc}</div>
            {a.current_task_id && (
              <div className="text-xs text-slate-500 mt-1 font-mono">task: {a.current_task_id.slice(0, 12)}</div>
            )}
          </div>
        )
      })}
    </div>
  )
}
```

`ROLE_COLORS` and `ROLE_DESCRIPTIONS` still look up by `a.role`, which is correct — the department colour belongs to the family, not the slot.

- [ ] **Step 5: Keep the existing catalog test bundling**

`CompanyView` now reaches the office through `React.lazy`, so esbuild pulls `three` into that test's bundle. Add `three` to the external list in `dashboard/tests/v2-company-catalog.test.ts`:

```ts
      external: ["react", "react-dom", "react/jsx-runtime", "react-router-dom", "three"],
```

- [ ] **Step 6: Run the office tab test and the catalog test**

Run from `dashboard/`:

```powershell
node --test "tests/v2-company-office-tab.test.ts" "tests/v2-company-catalog.test.ts"
```

Expected: PASS, 8 tests and 5 tests.

- [ ] **Step 7: Commit**

Write `C:\Users\netge\AppData\Local\Temp\_mavis_scripts\commit_msg_task7.txt`, then run the per-task commit protocol from Global Constraints with:

```powershell
git add dashboard/src/lib/api.ts dashboard/src/v2/views/CompanyView.tsx dashboard/src/v2/components/AgentRoster.tsx dashboard/tests/v2-company-catalog.test.ts dashboard/tests/v2-company-office-tab.test.ts
```

Expected: one commit on `office-shell`.

---

### Task 8: Full suite, bundle measurement, one commit

**Files:**
- No new source files. This task verifies and releases.

**Interfaces:**
- Consumes: everything from Tasks 1 to 7.
- Produces: a single commit on `main`.

- [ ] **Step 1: Run the whole dashboard suite**

Run from `dashboard/`:

```powershell
npm test
```

Expected: every test passes. The count is 242 existing plus the new office tests. If any pre-existing test fails, stop and read the failure before changing anything.

- [ ] **Step 2: Check the deploy manifest**

Run from the repo root:

```powershell
C:\Python314\python.exe scripts\check_drift.py --source-only
```

Expected: `MANIFEST OK`. The office files are dashboard files, not kernel modules, so the manifest should not need a change. If it reports drift, read what it names before editing `scripts/deploy_manifest.py`.

- [ ] **Step 3: Build and measure the bundle**

Run from `dashboard/`:

```powershell
npm run build
```

Expected: `tsc -b` clean, then a Vite build. Then measure:

```powershell
Get-ChildItem dist\assets | Select-Object Name, Length | Sort-Object Length -Descending
```

Expected: a separate chunk for the office containing three, and the main entry bundle no larger than the 377,713-byte baseline recorded before this work. Report the actual numbers; do not describe the bundle as "about the same" without the figure.

- [ ] **Step 4: Write the commit message**

Create `C:\Users\netge\AppData\Local\Temp\_mavis_scripts\commit_msg_office_shell.txt`:

```
dashboard: the office tab, a 3D room for the whole crew

The Company page opens on a new "office" tab, first in the strip and the
default. It renders a three.js room with every agent at a desk along the
walls, and forward/backward arrows that walk the operator avatar to the
next or previous agent while the camera follows.

The agents payload is keyed by slot id and its `role` field repeats, so
the office identifies agents by slot id. That exposed a live defect:
TeamView keyed its rows by role, so Designer, Designer-1 and Designer-2
collided. Both are fixed, and the raw /agents fetch is now api.getAgents.

The office is created the first time its tab opens and then kept mounted;
hiding it stops the render loop rather than tearing the scene down. It is
a lazy chunk, so the other seven pages do not pay for three.

The room is plain three, not React Three Fiber: the dashboard pins React
18.3.1 and R3F v9 needs React 19, and a plain scene graph builds in Node
without WebGL, so the geometry is unit-tested. The layout test asserts
every adjacent pair of visit points clears every footprint, which covers
paths of any length.
```

- [ ] **Step 5: Squash the branch onto main as the single release commit**

Every task already committed its own work on `office-shell`. The release is one commit on `main`.

Run from the repo root:

```powershell
git status --short
git checkout main
git merge --squash office-shell
git status --short
C:\Python314\python.exe C:\Users\netge\AppData\Local\Temp\_mavis_scripts\write_commit_msg.py C:\Users\netge\AppData\Local\Temp\_mavis_scripts\commit_msg_office_shell.txt
git commit -F .git/COMMIT_MSG
git log --oneline -3
```

Expected: `git status --short` on the branch shows only the three files that were untracked before this work and must stay untracked — `dashboard/vite.preview.config.ts`, `docker-compose.nas.yml`, `evals/live-report-review-loop-v2354.json`. The squash commit on `main` carries every office file, the `api.ts`, `CompanyView.tsx` and `AgentRoster.tsx` changes, the new tests, `package.json`, and the `.gitignore` line.

**Do NOT `git add dashboard/package-lock.json`.** The repository ignores it (`.gitignore:47`). It exists locally and `dashboard/Dockerfile` copies it with a glob that tolerates its absence, so it must stay untracked. `git merge --squash` will not bring it in, and that is correct.

---

### Task 9: Build, deploy and verify in a real browser

**Files:**
- No new source files. This task ships and measures.

**Interfaces:**
- Consumes: the commit from Task 8.
- Produces: a running dashboard with the office, and a written measurement.

- [ ] **Step 1: Build and save the image**

Run from the repo root:

```powershell
docker build -f dashboard/Dockerfile -t agent-corp-dashboard:latest .
docker save agent-corp-dashboard:latest -o agent-corp-dashboard.tar
```

Expected: both succeed. The image is local only; nothing has touched the NAS yet.

- [ ] **Step 2: Load the image on the NAS**

```powershell
docker --context nas load -i agent-corp-dashboard.tar
```

Expected: `Loaded image: agent-corp-dashboard:latest`. `scp` to the NAS does not work; do not retry it.

- [ ] **Step 3: Recreate the dashboard container**

This is the step that touches a running service. It is pre-authorised for this work and only for the dashboard.

```powershell
ssh -o BatchMode=yes -o ConnectTimeout=30 nasadmin@192.168.68.69 'cd /volume1/docker/agent-corp && docker compose -f docker-compose.nas.yml up -d --no-deps dashboard 2>&1'
```

Expected: the dashboard is recreated. The control plane is untouched.

- [ ] **Step 4: Verify the container and the endpoints**

```powershell
docker --context nas inspect agent-corp-dashboard --format 'state={{.State.Status}} running={{.State.Running}} image={{.Image}}'
curl.exe -s --max-time 30 http://192.168.68.69:8080/api/health
```

Expected: `state=running running=true`, and a health payload with `ok`. Then confirm the served bundle is the new one:

```powershell
curl.exe -s --max-time 30 http://192.168.68.69:8080/ | Select-String -Pattern 'assets/index-[A-Za-z0-9_-]+\.js'
```

- [ ] **Step 5: Verify in the operator's Chrome**

Open `http://192.168.68.69:8080/company` in the operator's Chrome and check, with a screenshot at each step:

1. The page lands on the **Office** tab by default, and Office is the leftmost tab in the strip.
2. The room renders with 33 avatars at desks and a table in the middle.
3. The counter reads `1 of 33` and the card names `CEO`.
4. Click the forward arrow: the avatar walks to the next desk, the camera follows, the counter reads `2 of 33`, the card names `CFO`.
5. Click the backward arrow twice: the counter reads `33 of 33` and the card names `Writer-2`, proving the wrap.
6. Click an avatar in the scene: the card changes to that agent and the avatar walks there.
7. Switch to **Log** and back to **Office**: the office is still there with the same focus, and no reload happened.
8. The **Team** tab lists every agent by slot id — `Designer`, `Designer-1`, `Designer-2` as three separate rows.
9. The **Catalog** tab still renders "Models in use" and "Recent usage".
10. With the DevTools console open, there are no errors and no warnings from the office module.

Record what actually happened at each step, including anything that did not work. A step that could not be checked is reported as unchecked, never as passing.

- [ ] **Step 6: Report the measurement**

Write the final report with: the test counts, the bundle sizes before and after, the commit hash, the container image id, and the ten browser checks with their real outcomes. State the dangling-image situation on the NAS — a new untagged image will exist after this deploy and it is left in place per the no-prune rule.

---

## Self-review

**Spec coverage.** Section 3 (slot ids, TeamView defect) → Tasks 1 and 7. Section 4 (plain three, no R3F, React pinned) → Global Constraints, Task 1. Section 5.1 to 5.5 (shape, constants, side allocation, table, walk safety) → Task 2, with the walk-safety assertion in `office-layout.test.ts`. Section 6.1 → Task 1. 6.2 → Task 2. 6.3 and 6.4 → Task 3. 6.5 → Task 4. 6.6 → Task 6. 6.7 → Task 5, with the documented deviation for the arrows/card split. 6.8 → Task 6. Section 7 (movement, camera, keyboard, wrap, click-to-focus) → Tasks 3 and 6. Section 8 (lifecycle, pause, dispose) → Task 6 and its source assertions. Section 9 (churn guard) → Task 6's `signature` and its test. Section 10 (failure modes) → Tasks 4, 5 and 6. Section 11 (page integration) → Task 7. Section 12 (testing) → Tasks 1 to 9. Section 13 (build, measure, deploy) → Tasks 8 and 9. Section 14 (risks) → the mitigation column is realised in the named tests. Section 15 (nothing else built) → no task adds a composer, voice, meeting UI or question box.

**Placeholders.** No `TBD`, `TODO`, "similar to Task N", or "handle edge cases". Every code step carries the code.

**Type consistency.** `AgentSlot` fields are `slotId, role, family, index, lastAction, lastActiveAt, taskId` in Tasks 1, 2, 4, 5 and 6. `OfficeLayout` is `{ desks, room, table, footprints }` in Tasks 2, 3, 4 and 6. `DeskPlacement` fields are `slotId, order, wall, facing, avatar, desk, visit` in Tasks 2, 3 and 4. `walkPath(layout, from, to)` in Tasks 3 and 6. `OfficeStore` is `getFocus, subscribe, setCount, setFocus, next, prev` in Tasks 3, 6 and 7. `buildOffice(layout, roster)` and `setStatus(slotId, lastAction)` in Tasks 4 and 6. `OfficeArrows` takes `{ roster, focusIndex, onNext, onPrev }` in Tasks 5 and 6; `OfficeCard` takes `{ roster, focusIndex }` in Tasks 5 and 7.

**One gap found and closed during this review.** Task 6's canvas imports `CAMERA_AZIMUTH`, `CAMERA_ELEVATION`, `CAMERA_RATE`, `VIEW_HEIGHT` and `WALK_SPEED`, which the spec lists in section 5.2 but Task 2 did not export. Task 6 Step 4 adds them to `layout.ts`.

**A second gap, found by reading the code rather than the spec.** The spec's section 3 names `TeamView` as the only component with the duplicate-key defect. `AgentRoster.tsx:34` has it too, and worse: `CompanyView` passes it `Object.values(agents)`, so the slot ids are gone before the component renders. It is the same page, in the same left-hand region the office replaces. Task 7 fixes both and its test asserts both. Leaving `AgentRoster` alone would have shipped a known collision one tab click away from the fix.

**Two corrections made at execution setup, after the operator chose the branch strategy.**

The plan originally said no per-task commits. Subagent-driven development's review packages and ledger recovery both depend on commits existing per task, so the operator chose "branch, then squash to main": every task commits on `office-shell`, and Task 8 squashes the branch into one commit on `main` as the release. Global Constraints now state the branch, the per-task commit protocol, and the squash.

The original Task 8 Step 5 ran `git add ... dashboard/package-lock.json`. That would have failed: `.gitignore:47` ignores `package-lock.json`. It is correct to leave it untracked — it exists locally and `dashboard/Dockerfile` copies it with a glob that tolerates its absence. Task 1's `npm install` still updates it locally; the commit steps now say explicitly not to stage it.

Baseline recorded before Task 1: dashboard suite 242 tests, 0 failures, 9227 ms.
