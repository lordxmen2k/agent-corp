/**
 * THE NEVER-DECLINE SWITCH (v2.2.357).
 *
 * The company's standing policy -- never decline a job -- is a fact the
 * OPERATOR edits. It is not a line somebody hand-writes into a JSON file
 * on a volume, and it is not a prompt the operator has to go and find.
 *
 * So the dashboard has a switch, and the switch has to actually reach
 * the control plane:
 *
 *  * the client sends PATCH /api/companies/{id} with the policy;
 *  * the company page renders the switch, bound to the company's own
 *    `never_decline`, and calls the client when it is flipped.
 *
 * These fail on the old tree: the client had no patchCompany, and the
 * company page had no switch.
 */
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const HERE = dirname(fileURLToPath(import.meta.url));
const DASHBOARD = resolve(HERE, "..");

test("the client sends the policy to the company", async () => {
  const { api } = await import("../src/lib/api.ts");
  assert.equal(
    typeof (api as any).patchCompany,
    "function",
    "the dashboard's client has no way to change a company's policy",
  );

  const calls: { url: string; init: any }[] = [];
  const realFetch = globalThis.fetch;
  globalThis.fetch = (async (url: any, init: any) => {
    calls.push({ url: String(url), init });
    return {
      ok: true,
      status: 200,
      statusText: "OK",
      json: async () => ({ id: "c1", never_decline: true }),
    } as any;
  }) as any;
  try {
    await (api as any).patchCompany("c1", { never_decline: true });
  } finally {
    globalThis.fetch = realFetch;
  }

  assert.equal(calls.length, 1, "the switch must reach the control plane");
  assert.equal(calls[0].url, "/api/companies/c1");
  assert.equal(calls[0].init.method, "PATCH");
  assert.deepEqual(JSON.parse(calls[0].init.body), { never_decline: true });
});

test("the company page carries the switch", () => {
  const src = readFileSync(
    resolve(DASHBOARD, "src", "v2", "views", "CompanyView.tsx"),
    "utf8",
  );
  assert.ok(
    src.includes("never_decline"),
    "the company page shows no standing policy",
  );
  assert.ok(
    src.includes("api.patchCompany"),
    "the company page's switch does not reach the control plane",
  );
  assert.ok(
    src.includes("Never decline a job"),
    "the switch has no label an operator can read",
  );
});
