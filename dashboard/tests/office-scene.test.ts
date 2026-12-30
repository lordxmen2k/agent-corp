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

test("the status colour mapping is total for Object.prototype keys", () => {
  assert.equal(typeof S.statusColor("constructor"), "number", "statusColor('constructor') returned a non-number");
  assert.equal(S.statusColor("constructor"), S.NEUTRAL_COLOR, "constructor is not a status and must map to neutral");
  assert.equal(S.statusColor("toString"), S.NEUTRAL_COLOR, "toString is not a status and must map to neutral");
  assert.equal(S.statusColor("hasOwnProperty"), S.NEUTRAL_COLOR, "hasOwnProperty is not a status and must map to neutral");
  assert.equal(S.statusColor("__proto__"), S.NEUTRAL_COLOR, "__proto__ is not a status and must map to neutral");
  for (const name of Object.keys(S.STATUS_COLORS)) {
    assert.equal(S.statusColor(name), S.STATUS_COLORS[name], `real status ${name} did not map to its colour`);
  }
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
