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
