/**
 * THE LIST ANSWERS THE QUESTION.
 *
 * v2.2.166. v2.2.164 made the job list PINNED FIRST, then NEWEST FIRST
 * BY CREATION, because the customer creates a job and looks for it at
 * the top of the list. That fixed the question the customer asked.
 *
 * The customer then asked for three more things, and all three are in
 * this release:
 *
 *   * ALL the jobs, listed by default -- the list was a page of twenty
 *     with the rest behind an archive button, and a job you created has
 *     to be FINDABLE, not one page away;
 *   * a toggle to sort to OLDEST -- "most recent" is one of the two
 *     ends of a list;
 *   * a SEARCH -- the customer remembers what they ASKED FOR, not what
 *     they titled the job.
 *
 * The rules live in the view and in the API client, so both are bundled
 * with esbuild (vite's own bundler, already installed) and loaded from
 * Node. The assertions live here, so that on a tree without them every
 * check fails with an ASSERTION rather than a TypeError.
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
 * Bundle one dashboard module and load it.
 *
 * The TSX/TS is bundled into a file next to the tests, so that "react"
 * still resolves from dashboard/node_modules. The banner gives the
 * bundle a real `require`, which react-router-dom's CommonJS build
 * needs when it is bundled into an ES module.
 */
async function loadModule(entry: string, tag: string): Promise<any> {
  const dir = mkdtempSync(join(DASHBOARD, "tests", `.${tag}-`));
  const outfile = join(dir, "module.mjs");
  try {
    await esbuild.build({
      entryPoints: [join(DASHBOARD, "src", "v2", ...entry.split("/"))],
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

async function loadView(): Promise<any> {
  return loadModule("views/ThreadsView.tsx", "answers");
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

/**
 * The URL the API client asks for.
 *
 * The fetch is stubbed, so the test sees the request the dashboard
 * would really make -- which is where "every job" and "the order" and
 * "the search" are actually decided.
 */
async function requestedUrl(opts: Record<string, any>): Promise<string> {
  const mod = await loadModule("lib/api.ts", "apiclient");
  const seen: string[] = [];
  const realFetch = globalThis.fetch;
  (globalThis as any).fetch = async (u: any) => {
    seen.push(String(u));
    return {
      ok: true,
      status: 200,
      statusText: "OK",
      json: async () => ({ threads: [], total: 0 }),
      text: async () => "",
    } as any;
  };
  try {
    await mod.api.listThreads(opts);
  } finally {
    (globalThis as any).fetch = realFetch;
  }
  assert.equal(seen.length, 1,
    `the client must make exactly one request; it made ${seen.length}`);
  return seen[0];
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

// ---- the ORDER toggle ------------------------------------------------------

test("the oldest order puts the oldest job first", async () => {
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

test("a pinned job does not outrank the date and time in the oldest order",
  async () => {
    const orderThreads = await loadOrder();
    const list = [
      job("newest", 3000, 3000),
      job("pinned", 2500, 2500, true),
      job("oldest", 1000, 1000),
    ];
    const ordered = orderThreads(list, "oldest").map((t: any) => t.id);
    assert.equal(ordered[0], "oldest",
      "the oldest order is the same rule read from the other end, and "
      + "the pin does not outrank the date and time there either");
    assert.equal(ordered[ordered.length - 1], "newest",
      "in the oldest order the NEWEST job is last");
    assert.equal(ordered[1], "pinned",
      "and the pinned job comes next, because it was created next");
  });

test("the newest order is still the default", async () => {
  const orderThreads = await loadOrder();
  const list = [job("oldest", 1000, 1000), job("newest", 3000, 3000)];
  assert.equal(orderThreads(list)[0].id, "newest",
    "without being asked, the newest job is first");
});

// ---- the WHOLE list --------------------------------------------------------

test("the client asks for EVERY job, not a page", async () => {
  const url = await requestedUrl({ limit: 0, offset: 0, order: "newest" });
  assert.match(url, /[?&]limit=0/,
    `the client must ask for every job (limit=0); it asked for ${url}`);
  assert.doesNotMatch(url, /[?&]limit=20/,
    `the client must not ask for a page of twenty; it asked for ${url}`);
});

test("the client sends the order it was given", async () => {
  const url = await requestedUrl({ limit: 0, order: "oldest" });
  assert.match(url, /[?&]order=oldest/,
    `the client must send the order to the API, because the PAGINATION is `
    + `built on it; it asked for ${url}`);
});

test("the client sends the search", async () => {
  const url = await requestedUrl({ limit: 0, order: "newest", q: "brew" });
  assert.match(url, /[?&]q=brew/,
    `the client must send the search; it asked for ${url}`);
});
