/**
 * THE TEST SUITE'S FAN-OUT IS BOUNDED.
 *
 * Every test file in this suite builds a component with esbuild, and
 * esbuild's JS API talks to ONE shared service process. `node --test`
 * runs the test FILES in parallel -- one child process per file, up to
 * the machine's CPU count -- so on a 28-core box this suite started 28
 * children, each asking the same service to build, and on a loaded host
 * the service died:
 *
 *     FATAL ERROR: Zone Allocation failed - process out of memory
 *
 * and the run reported 36 failures out of 103 tests, every one of them
 * "The service was stopped" or "The service is no longer running".
 *
 * THE CODE WAS FINE. The same tree passes 200 of 200 with the fan-out
 * bounded. A test suite that passes on an idle machine and fails on a
 * busy one is not a test suite -- it is a coin -- so the script bounds
 * the fan-out, and this test keeps the bound there.
 */
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const HERE = dirname(fileURLToPath(import.meta.url));
const DASHBOARD = resolve(HERE, "..");

test("the test script bounds the fan-out", () => {
  const pkg = JSON.parse(
    readFileSync(join(DASHBOARD, "package.json"), "utf8")) as any;
  const script = String(pkg?.scripts?.test || "");
  assert.match(
    script,
    /--test-concurrency=\d+/,
    "the dashboard test script must bound its concurrency: every file "
    + "builds with esbuild, and an unbounded fan-out kills the shared "
    + "esbuild service on a loaded host");
  const n = Number(/--test-concurrency=(\d+)/.exec(script)?.[1] || "0");
  assert.ok(
    n >= 1 && n <= 8,
    `the fan-out must be bounded AND small enough to be safe: ${n}`);
});

test("the suite still runs every test file", () => {
  const pkg = JSON.parse(
    readFileSync(join(DASHBOARD, "package.json"), "utf8")) as any;
  const script = String(pkg?.scripts?.test || "");
  assert.match(
    script,
    /tests\/\*\*\/\*\.test\.ts/,
    "the suite must still ask for EVERY test file: a bound on the fan-out "
    + "is not a bound on the coverage");
});
