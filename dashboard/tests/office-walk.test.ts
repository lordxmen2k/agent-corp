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
