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
  assert.ok(!/Object\.values\(agents\)/.test(view),
    "CompanyView still uses Object.values, which discards the slot ids");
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
  assert.ok(!/fetch\s*\([^;]{0,200}\/agents/.test(view),
    "CompanyView still reaches for /agents with a raw fetch");
  assert.ok(!/\/agents/.test(view),
    "CompanyView still builds a raw /agents path instead of using api.getAgents");
  assert.ok(/getAgents/.test(view), "CompanyView does not call api.getAgents");
  assert.ok(/getAgents\s*:/.test(api), "api.ts does not define getAgents");
});

test("the office is created once and then kept mounted", () => {
  assert.ok(/lazy\(/.test(view), "the office is not lazy-loaded");
  assert.ok(/officeOpened/.test(view), "there is no first-open guard, so the office would remount on every tab switch");
  assert.ok(/officeOpened\s*&&[\s\S]{0,600}<OfficeView/.test(view),
    "officeOpened does not guard the office mount, so the office would remount on every tab switch");
});

test("the office is hidden with a class, never unmounted", () => {
  assert.ok(/className=\{tab === 'office' \? '[^']*' : 'hidden'\}/.test(view),
    "the office wrapper does not hide with 'hidden' through a className ternary");
  assert.ok(!/tab === 'office'\s*&&[\s\S]{0,200}<OfficeView/.test(view),
    "the office mounts under a tab-conditional expression, so switching tabs unmounts it");
});
