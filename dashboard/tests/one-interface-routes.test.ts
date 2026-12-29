/**
 * ONE ROUTE PER VIEW.
 *
 * The bundle shipped two applications in one router: a v1 header that
 * owned /, /onboarding and /c/:id, and a v2 sidebar app behind /v2/* with
 * five route-alias pairs, so the same view had two URLs.
 */
import { test } from "node:test";
import assert from "node:assert/strict";

async function loadRoutes(): Promise<any> {
  const mod = await import("../src/routes.ts").catch(() => null);
  assert.ok(mod, "the dashboard has no single route table: src/routes.ts is missing");
  return mod;
}

test("every view has exactly one canonical path", async () => {
  const { ROUTE_PATHS } = await loadRoutes();
  const paths = Object.values(ROUTE_PATHS) as string[];
  assert.equal(new Set(paths).size, paths.length,
    "two views share a path, so one of them can never be reached");
  for (const p of ["/work", "/new", "/team", "/schedules", "/connections",
                   "/company", "/operator", "/settings", "/onboarding"]) {
    assert.ok(paths.includes(p), `the interface has no route for ${p}`);
  }
});

test("the five alias pairs point at one path each", async () => {
  const { LEGACY_PATHS } = await loadRoutes();
  assert.deepEqual(
    {
      "/home": LEGACY_PATHS["/home"],
      "/threads": LEGACY_PATHS["/threads"],
      "/bots": LEGACY_PATHS["/bots"],
      "/routines": LEGACY_PATHS["/routines"],
      "/plugins": LEGACY_PATHS["/plugins"],
    },
    { "/home": "/new", "/threads": "/work", "/bots": "/team",
      "/routines": "/schedules", "/plugins": "/connections" },
    "an old alias must land on the one canonical path for that view");
});

test("the old /v2 prefix lands on the canonical path", async () => {
  const { legacyPathToCanonical } = await loadRoutes();
  assert.equal(legacyPathToCanonical("/v2"), "/");
  assert.equal(legacyPathToCanonical("/v2/home"), "/new");
  assert.equal(legacyPathToCanonical("/v2/threads"), "/work");
  assert.equal(legacyPathToCanonical("/v2/bots"), "/team");
  assert.equal(legacyPathToCanonical("/v2/routines"), "/schedules");
  assert.equal(legacyPathToCanonical("/v2/plugins"), "/connections");
  assert.equal(legacyPathToCanonical("/v2/work"), "/work");
  assert.equal(legacyPathToCanonical("/v2/settings"), "/settings");
});

test("a company link lands on the company page", async () => {
  const { legacyPathToCanonical } = await loadRoutes();
  assert.equal(legacyPathToCanonical("/c/178ad5f5cb64"), "/company");
  assert.equal(legacyPathToCanonical("/companies/178ad5f5cb64"), "/company",
    "CompanyDetail navigated to /companies/{id}, which no route matched");
});

test("a path that is not legacy is left alone", async () => {
  const { legacyPathToCanonical } = await loadRoutes();
  assert.equal(legacyPathToCanonical("/work"), null);
  assert.equal(legacyPathToCanonical("/company"), null);
});
