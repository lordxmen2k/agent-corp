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

test("small crews keep a minimum room depth, so visit points stay on their own wall", () => {
  assert.deepEqual(L.sideCounts(0), { long: 0, short: 0 });
  assert.deepEqual(L.sideCounts(1), { long: 1, short: 1 });
  assert.deepEqual(L.sideCounts(2), { long: 1, short: 1 });
  // The live 33-agent room must be unchanged by the minimum-depth rule.
  assert.deepEqual(L.sideCounts(33), { long: 9, short: 8 });
  assert.deepEqual(L.sideCounts(200), { long: 50, short: 50 });
});

test("small crews are walkable too: every adjacent visit pair clears every footprint", () => {
  for (let n = 1; n <= 12; n++) {
    const lay = L.layoutOffice(REAL.slice(0, n));
    for (let i = 0; i < n; i++) {
      const a = lay.desks[i].visit;
      const b = lay.desks[(i + 1) % n].visit;
      const clear = L.segmentClearance(lay, a, b);
      assert.ok(clear >= L.MIN_CLEARANCE,
        `crew of ${n}: the walk from desk ${i} to desk ${(i + 1) % n} clears by only ${clear.toFixed(3)}, under MIN_CLEARANCE ${L.MIN_CLEARANCE}`);
    }
  }
});

test("each wall's facing is the yaw of that wall's inward normal", () => {
  const INWARD: Record<string, { x: number; z: number }> = {
    north: { x: 0, z: 1 },
    east: { x: -1, z: 0 },
    south: { x: 0, z: -1 },
    west: { x: 1, z: 0 },
  };
  for (const d of LAYOUT.desks) {
    const n = INWARD[d.wall];
    assert.ok(n, `unknown wall ${d.wall}`);
    assert.equal(d.facing, Math.atan2(n.x, n.z), `${d.slotId} on ${d.wall} has the wrong facing`);
  }
});

function handBuilt(footprints: any[]): any {
  return {
    desks: [],
    room: { minX: -10, maxX: 10, minZ: -10, maxZ: 10 },
    table: null,
    footprints,
  };
}

const UNIT_RECT = { kind: "desk", minX: 0, maxX: 2, minZ: 0, maxZ: 2 };

test("segmentClearance: a proper crossing returns 0", () => {
  const clear = L.segmentClearance(handBuilt([UNIT_RECT]), { x: -1, z: 1 }, { x: 3, z: 1 });
  assert.equal(clear, 0);
});

test("segmentClearance: an endpoint inside a footprint returns 0", () => {
  const clear = L.segmentClearance(handBuilt([UNIT_RECT]), { x: 1, z: 1 }, { x: 5, z: 5 });
  assert.equal(clear, 0);
});

test("segmentClearance: an endpoint exactly on a footprint edge returns 0", () => {
  const clear = L.segmentClearance(handBuilt([UNIT_RECT]), { x: 0, z: 1 }, { x: -3, z: 1 });
  assert.equal(clear, 0);
});

test("segmentClearance: a segment parallel to an edge returns exactly the gap", () => {
  const clear = L.segmentClearance(handBuilt([UNIT_RECT]), { x: -1, z: -1.5 }, { x: 3, z: -1.5 });
  assert.equal(clear, 1.5);
});

test("segmentClearance: a segment grazing a corner returns 0", () => {
  const clear = L.segmentClearance(handBuilt([UNIT_RECT]), { x: -1, z: 1 }, { x: 1, z: -1 });
  assert.equal(clear, 0);
});

test("segmentClearance: a zero-length segment returns its distance to the footprint", () => {
  const clear = L.segmentClearance(handBuilt([UNIT_RECT]), { x: 4, z: 0 }, { x: 4, z: 0 });
  assert.equal(clear, 2);
});

test("segmentClearance: an empty footprint list means no obstruction (Infinity)", () => {
  const clear = L.segmentClearance(handBuilt([]), { x: 0, z: 0 }, { x: 1, z: 1 });
  assert.equal(clear, Infinity);
});
