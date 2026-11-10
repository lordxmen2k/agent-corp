/**
 * THE NEWEST JOB IS FIRST.
 *
 * v2.2.164. The customer creates a job and looks for it at the top of
 * the list. It was not there.
 *
 * The list was ordered by `updated_at` -- the last time a job was
 * TOUCHED -- so a job that had just been created sank as soon as an
 * OLDER job was worked on. Two jobs fighting over the top of the list
 * is not "most recent"; it is "most recently disturbed".
 *
 * Live proof on the deployed build: the newest job by creation sat at
 * position 3 of 232, because two older jobs had been updated after it.
 *
 * The order is now PINNED FIRST, then NEWEST FIRST BY CREATION. The
 * API orders the page the same way, because the PAGINATION is built on
 * that order.
 *
 * v2.2.177. The customer looked at the DEPLOYED list -- five jobs
 * created four days ago, all pinned, sitting at the top -- and said
 * the plain thing: "4d old jobs show up first". Then they said the
 * other half, which is the half that matters:
 *
 *   "if a job is pinned then its fine for it to show first, ahead of
 *    anything else"
 *   "any non pinned below it is fine even if recently created"
 *
 * So the rule is unchanged, and the tests below now say it in the
 * customer's words: a PINNED job is ahead of everything, and a job
 * created this morning sits below it. Nobody is to "fix" this by
 * taking the pin out.
 *
 * The rules live in the view, so the view is bundled with esbuild
 * (vite's own bundler, already installed) and loaded from Node.
 */
import { test } from "node:test";
import assert from "node:assert/strict";
import { mkdtempSync, rmSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import esbuild from "esbuild";

const HERE = dirname(fileURLToPath(import.meta.url));
const DASHBOARD = resolve(HERE, "..");

/**
 * Load the threads view.
 *
 * The TSX is bundled into a file next to the tests, so that "react"
 * still resolves from dashboard/node_modules. The banner gives the
 * bundle a real `require`, which react-router-dom's CommonJS build
 * needs when it is bundled into an ES module.
 */
async function loadView(): Promise<any> {
  const dir = mkdtempSync(join(DASHBOARD, "tests", ".newest-"));
  const outfile = join(dir, "view.mjs");
  try {
    await esbuild.build({
      entryPoints: [join(DASHBOARD, "src", "v2", "views", "ThreadsView.tsx")],
      bundle: true,
      format: "esm",
      platform: "node",
      jsx: "automatic",
      outfile,
      external: ["react", "react-dom", "react/jsx-runtime"],
      banner: {
        js: "import { createRequire } from 'node:module'; const require = createRequire(import.meta.url);",
      },
      logLevel: "silent",
    });
    return await import(pathToFileURL(outfile).href);
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
}

/**
 * The order the view renders.
 *
 * The assertion lives HERE, so that on a tree without the helper every
 * check fails with an ASSERTION ("the view must expose the order it
 * renders") rather than a TypeError from calling undefined.
 */
async function loadOrder(): Promise<(list: any[]) => any[]> {
  const mod = await loadView();
  assert.equal(typeof mod.orderThreads, "function",
    "the view must expose the order it renders");
  return mod.orderThreads;
}

/** A job with nothing else to say about it. */
function job(
  id: string,
  created_at: number,
  updated_at: number,
  pinned = false,
): any {
  return {
    id,
    state: "open",
    assigned_bots: [],
    created_at,
    updated_at,
    pinned,
  };
}

// ---- the rule -------------------------------------------------------------

test("the newest job by creation is first", async () => {
  const orderThreads = await loadOrder();
  const list = [
    job("old-touched-last", 1000, 9000),
    job("newest", 3000, 3000),
    job("middle", 2000, 4000),
  ];
  const ordered = orderThreads(list).map((t: any) => t.id);
  assert.deepEqual(
    ordered,
    ["newest", "middle", "old-touched-last"],
    "the newest job by creation must be first",
  );
});

test("a job just created is at the top of the list", async () => {
  const orderThreads = await loadOrder();
  const list = [
    job("a", 1000, 1000),
    job("b", 2000, 2000),
    job("c", 3000, 3000),
  ];
  assert.equal(orderThreads(list)[0].id, "c",
    "the job just created must be at the top");
});

test("a pinned job is still first", async () => {
  const orderThreads = await loadOrder();
  const list = [
    job("newest", 3000, 3000),
    job("pinned-old", 1000, 1000, true),
  ];
  const ordered = orderThreads(list).map((t: any) => t.id);
  assert.deepEqual(ordered, ["pinned-old", "newest"],
    "pinning is what pinning is FOR: it survives the order");
});

test("the order does not throw the pin away", async () => {
  const orderThreads = await loadOrder();
  const list = [
    job("pinned-old", 1000, 1000, true),
    job("newer", 2000, 2000),
    job("newest", 3000, 3000),
  ];
  const ordered = orderThreads(list).map((t: any) => t.id);
  assert.equal(ordered[0], "pinned-old");
  assert.equal(ordered[ordered.length - 1], "newer");
});

test("a pinned job is ahead of a job created this morning", async () => {
  const orderThreads = await loadOrder();
  const list = [
    job("recent-unpinned", 9000, 9000),
    job("pinned-four-days-old", 1000, 1000, true),
  ];
  const ordered = orderThreads(list).map((t: any) => t.id);
  assert.deepEqual(
    ordered,
    ["pinned-four-days-old", "recent-unpinned"],
    "a pinned job is ahead of everything: that is the customer's rule",
  );
});

test("the unpinned jobs are newest-created first, pin or no pin", async () => {
  const orderThreads = await loadOrder();
  const list = [
    job("oldest", 1000, 1000),
    job("newest", 3000, 3000),
    job("middle", 2000, 2000),
    job("pinned-old", 500, 500, true),
  ];
  const ordered = orderThreads(list).map((t: any) => t.id);
  assert.deepEqual(
    ordered,
    ["pinned-old", "newest", "middle", "oldest"],
    "the pinned job leads, and the rest are newest-created first",
  );
});

test("two jobs created in the same second: the moving one goes first", async () => {
  const orderThreads = await loadOrder();
  const list = [job("still", 4000, 4000), job("moving", 4000, 9000)];
  assert.equal(orderThreads(list)[0].id, "moving");
});

test("the list is not sorted in place", async () => {
  const orderThreads = await loadOrder();
  const list = [job("a", 1000, 1000), job("b", 2000, 2000)];
  const before = list.map((t: any) => t.id);
  orderThreads(list);
  assert.deepEqual(list.map((t: any) => t.id), before,
    "the view must not reorder the array it was given");
});
