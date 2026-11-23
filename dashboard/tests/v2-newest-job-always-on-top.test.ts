/**
 * THE NEWEST JOB IS ALWAYS ON TOP (v2.2.332).
 *
 * The customer looked at the DEPLOYED job list and said:
 *
 *   "when it comes to the threads sorting the most recent jobs should
 *    always show on top so the 1h and 2h in order of date and time"
 *
 *   "its easier to sort them by date and time descending that would
 *    work also"
 *
 * The "1h and 2h" jobs were NOT at the top. Five jobs created THIRTY
 * DAYS EARLIER were, because they are PINNED: v2.2.177 had made the pin
 * outrank recency, and the customer had asked for that then. They have
 * now asked for the opposite, and the later instruction is the one the
 * product follows.
 *
 * So the order is BY DATE AND TIME, DESCENDING. The newest job is first.
 * The pin does NOT outrank recency -- it is a tie-break between two
 * jobs created in the same second, so it still means something without
 * being able to put a month-old job above an hour-old one.
 *
 * AND THE NUMBER THE LIST SHOWS IS THE NUMBER THE LIST IS SORTED BY.
 * The row used to print the age of the job's LAST TOUCH while the list
 * was ordered by its CREATION, so the ages ran the WRONG WAY down the
 * list -- the pinned block read 31d, 31d, 31d, 31d, 27d while it was
 * ordered by creation. Now the row prints the creation age and its
 * tooltip carries the exact date and time.
 *
 * These tests fail on the old tree on the ASSERTION: the old order was
 * correct by its own rules, so the failure has to say which job came
 * first.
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
import React from "react";
import ReactDOMServer from "react-dom/server";

const { renderToStaticMarkup } = ReactDOMServer;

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
  const dir = mkdtempSync(join(DASHBOARD, "tests", ".newest-on-top-"));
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
async function loadOrder(): Promise<(list: any[], order?: string) => any[]> {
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

/** 2026-01-01T00:00:00Z, in seconds. */
const A_MOMENT = 1767225600;

// ---- the ORDER -------------------------------------------------------------

test("a job created an hour ago is above a job created thirty days ago",
  async () => {
    const orderThreads = await loadOrder();
    const list = [
      job("pinned-thirty-days-old", 1000, 1000, true),
      job("an-hour-old", 9000, 9000),
    ];
    const ordered = orderThreads(list).map((t: any) => t.id);
    assert.deepEqual(
      ordered,
      ["an-hour-old", "pinned-thirty-days-old"],
      "the newest job must be first: the pin does NOT outrank recency. "
      + "On the deployed list five jobs created thirty days earlier "
      + "sat at the top, and the jobs that were 1h and 2h old were "
      + "buried under them. Got %r", ordered);
  });

test("the recent jobs are in date and time order", async () => {
  const orderThreads = await loadOrder();
  const list = [
    job("pinned-thirty-days-old", 1000, 1000, true),
    job("two-hours-old", 2000, 2000),
    job("an-hour-old", 3000, 3000),
  ];
  const ordered = orderThreads(list).map((t: any) => t.id);
  assert.deepEqual(
    ordered,
    ["an-hour-old", "two-hours-old", "pinned-thirty-days-old"],
    "the 1h and the 2h jobs must be at the top, in that order, and the "
    + "month-old pinned job under them. Got %r", ordered);
  });

test("the pin does not outrank recency in the oldest order either",
  async () => {
    const orderThreads = await loadOrder();
    const list = [
      job("pinned-thirty-days-old", 1000, 1000, true),
      job("an-hour-old", 9000, 9000),
    ];
    const ordered = orderThreads(list, "oldest").map((t: any) => t.id);
    assert.deepEqual(
      ordered,
      ["pinned-thirty-days-old", "an-hour-old"],
      "the oldest order is the same rule read from the other end: the "
      + "oldest job first, and the pin does not outrank the date and "
      + "time there either. Got %r", ordered);
  });

test("the oldest order still puts the oldest job first", async () => {
  const orderThreads = await loadOrder();
  const list = [
    job("newest", 3000, 3000),
    job("oldest", 1000, 1000),
    job("middle", 2000, 2000),
  ];
  const ordered = orderThreads(list, "oldest").map((t: any) => t.id);
  assert.deepEqual(ordered, ["oldest", "middle", "newest"],
    "the oldest job by creation must be first in the oldest order");
});

// ---- the cases that must NOT change ---------------------------------------

test("the pin still breaks a tie between two jobs created together",
  async () => {
    const orderThreads = await loadOrder();
    const list = [
      job("still", 4000, 4000),
      job("pinned", 4000, 4000, true),
    ];
    const ordered = orderThreads(list).map((t: any) => t.id);
    assert.equal(ordered[0], "pinned",
      "the pin is a tie-break between two jobs created in the same "
      + "second: it must still decide that one");
  });

test("a job that was touched last is not moved up", async () => {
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
    "the list is ordered by the DATE AND TIME the job was CREATED");
});

test("the list is not sorted in place", async () => {
  const orderThreads = await loadOrder();
  const list = [job("a", 1000, 1000), job("b", 2000, 2000)];
  const before = list.map((t: any) => t.id);
  orderThreads(list);
  assert.deepEqual(list.map((t: any) => t.id), before,
    "the view must not reorder the array it was given");
});

// ---- the age the list SHOWS -----------------------------------------------

test("the age the list shows is the age the list is sorted by", async () => {
  const mod = await loadView();
  assert.equal(typeof mod.JobAge, "function",
    "the view must expose the age it shows");
  const now = Date.now() / 1000;
  const markup = renderToStaticMarkup(
    React.createElement(mod.JobAge, {
      thread: { created_at: now - 3600, updated_at: now - 5 },
    }));
  assert.match(markup, /1h ago/,
    "the row must show the age of the job's CREATION -- the field the "
    + "list is sorted by. It showed %r", markup);
  assert.doesNotMatch(markup, /5s ago/,
    "the row is still showing the age of the job's LAST TOUCH, which is "
    + "not the field the list is sorted by: the ages down the list run "
    + "the wrong way. It showed %r", markup);
});

test("the age carries the exact date and time", async () => {
  const mod = await loadView();
  assert.equal(typeof mod.jobMoment, "function",
    "the view must expose the moment it shows");
  assert.equal(mod.jobMoment(A_MOMENT), "2026-01-01 00:00 UTC",
    "the tooltip must carry the exact date and time: '1h ago' and '2h "
    + "ago' do not say WHICH hour");
  assert.equal(mod.jobMoment(A_MOMENT + 3600), "2026-01-01 01:00 UTC",
    "the tooltip must carry the exact date and time");
});
