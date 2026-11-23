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
 * v2.2.332. THE PIN NO LONGER OUTRANKS RECENCY.
 *
 * v2.2.177 had made the order PINNED FIRST, then NEWEST FIRST BY
 * CREATION, because the customer asked for that then. The customer has
 * now changed it:
 *
 *   "when it comes to the threads sorting the most recent jobs should
 *    always show on top so the 1h and 2h in order of date and time"
 *
 *   "its easier to sort them by date and time descending that would
 *    work also"
 *
 * The "1h and 2h" jobs were not at the top -- five jobs created THIRTY
 * DAYS EARLIER were, because they are pinned. So the order is now BY
 * DATE AND TIME, DESCENDING, and the pin is a TIE-BREAK between two
 * jobs created in the same second.
 *
 * The tests below say it in the customer's words. The rules live in the
 * view, so the view is bundled with esbuild (vite's own bundler,
 * already installed) and loaded from Node.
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

test("a pinned job does not outrank a newer job", async () => {
  const orderThreads = await loadOrder();
  const list = [
    job("newest", 3000, 3000),
    job("pinned-old", 1000, 1000, true),
  ];
  const ordered = orderThreads(list).map((t: any) => t.id);
  assert.deepEqual(ordered, ["newest", "pinned-old"],
    "the pin does not outrank recency: the most recent job always shows "
    + "on top");
});

test("the order does not throw the pin away", async () => {
  const orderThreads = await loadOrder();
  const list = [
    job("pinned-old", 1000, 1000, true),
    job("newer", 2000, 2000),
    job("newest", 3000, 3000),
  ];
  const ordered = orderThreads(list).map((t: any) => t.id);
  assert.equal(ordered[0], "newest");
  assert.equal(ordered[ordered.length - 1], "pinned-old");
});

test("a job created this morning is above a job created four days ago",
  async () => {
    const orderThreads = await loadOrder();
    const list = [
      job("recent-unpinned", 9000, 9000),
      job("pinned-four-days-old", 1000, 1000, true),
    ];
    const ordered = orderThreads(list).map((t: any) => t.id);
    assert.deepEqual(
      ordered,
      ["recent-unpinned", "pinned-four-days-old"],
      "the most recent job always shows on top: the pin is a tie-break "
      + "between jobs created in the same second, not a rule that puts "
      + "a month-old job above an hour-old one");
  });

test("the jobs are newest-created first, pin or no pin", async () => {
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
    ["newest", "middle", "oldest", "pinned-old"],
    "the list is ordered by the date and time the job was created, and "
    + "the pin does not move a job up",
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
