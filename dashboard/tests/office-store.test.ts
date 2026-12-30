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

test("a non-finite or fractional setFocus leaves a finite integer focus and stepping still works", () => {
  const s = createOfficeStore();
  s.setCount(5);
  s.setFocus(3);
  s.setFocus(Number.NaN);
  assert.ok(Number.isInteger(s.getFocus()), `setFocus(NaN) left focus at ${s.getFocus()}`);
  assert.ok(s.getFocus() >= 0 && s.getFocus() < 5, `setFocus(NaN) left focus out of range: ${s.getFocus()}`);
  s.setFocus(1.5);
  assert.ok(Number.isInteger(s.getFocus()), `setFocus(1.5) left focus at ${s.getFocus()}`);
  assert.ok(s.getFocus() >= 0 && s.getFocus() < 5, `setFocus(1.5) left focus out of range: ${s.getFocus()}`);
  const base = s.getFocus();
  s.next();
  assert.equal(s.getFocus(), (base + 1) % 5, "next() did not step from the clamped focus");
  s.prev();
  assert.equal(s.getFocus(), base, "prev() did not step back to the clamped focus");
  s.setFocus(Number.POSITIVE_INFINITY);
  assert.ok(Number.isInteger(s.getFocus()), `setFocus(+Infinity) left focus at ${s.getFocus()}`);
  s.setFocus(Number.NEGATIVE_INFINITY);
  assert.ok(Number.isInteger(s.getFocus()), `setFocus(-Infinity) left focus at ${s.getFocus()}`);
});

test("a non-finite setCount does not poison the focus or stepping", () => {
  const s = createOfficeStore();
  s.setCount(5);
  s.setFocus(3);
  s.setCount(Number.NaN);
  assert.ok(Number.isInteger(s.getFocus()), `setCount(NaN) left focus at ${s.getFocus()}`);
  s.next();
  assert.ok(Number.isInteger(s.getFocus()), `next() after setCount(NaN) left focus at ${s.getFocus()}`);
  s.prev();
  assert.ok(Number.isInteger(s.getFocus()), `prev() after setCount(NaN) left focus at ${s.getFocus()}`);
  s.setCount(4);
  s.next();
  assert.ok(s.getFocus() >= 0 && s.getFocus() < 4, `stepping after a NaN count left focus at ${s.getFocus()}`);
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
