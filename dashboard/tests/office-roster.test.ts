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
