/**
 * THE BAR IS SET AT THE OUTSET, AND THE PANELS SAY THE TRUTH.
 *
 * v2.2.276 (the quality bar) and v2.2.275 (the conversation note).
 * Two customer-facing fixes, one file, because they are the same
 * complaint: the product was telling the customer something that
 * was not true.
 *
 * ONE -- THE QUALITY BAR. The customer asked for it in their own
 * words:
 *
 *   "the quality score of a job should default to 0.90 and be
 *    changeable by the user before the job is submitted. A (0.60 /
 *    1.00) for a finished job should only be acceptable if that is
 *    what is defined at the outset"
 *
 * So the bar is a PROMISE made at the outset. It is set when the job
 * is opened, it defaults to 0.90, it can be changed BEFORE the job is
 * submitted, and the finished job is judged against it: a job whose
 * bar is 0.90 reads "0.60 / 0.90", and one plain sentence says
 * whether the work met it. A job whose bar is 1.00 still reads
 * "0.60 / 1.00" -- because then that IS what was defined at the
 * outset.
 *
 * TWO -- THE CONVERSATION PANEL MUST NOT SAY "NOTHING HAS BEEN SAID"
 * WHEN IT IS NOT TRUE. For every finished job it read:
 *
 *   "Nothing has been said on this job yet."
 *
 * which was a lie. The conversation WAS there; the company's message
 * log is rotated and the old messages are gone. The server now says
 * what happened in its own words -- "This job's conversation is older
 * than the message log the product keeps. The work is still here." --
 * and that NOTE is what the panel shows.
 *
 * The rules these tests protect:
 *
 *   * the create form defaults the bar to 0.90 and sends it;
 *   * a finished job reads against the bar, and says whether it met
 *     it;
 *   * an UNSCORED job shows no score at all -- "not scored yet" and
 *     "scored zero" are different facts, and a zero would be a lie;
 *   * a conversation that cannot be read says so, and never says
 *     nothing was said.
 *
 * The components are React, so they are rendered to static markup
 * with react-dom/server -- no browser, no DOM. The TSX is bundled with
 * esbuild (vite's own bundler, already installed) so it can be loaded
 * from Node.
 */
import { test } from "node:test";
import assert from "node:assert/strict";
import { mkdtempSync, rmSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import esbuild from "esbuild";
import React from "react";
import ReactDOMServer from "react-dom/server";
import {
  DEFAULT_QUALITY_BAR,
  formatBar,
  meetsQualityBar,
  qualityBarOf,
  qualityBarValue,
} from "../src/v2/lib/score.ts";

const HERE = dirname(fileURLToPath(import.meta.url));
const DASHBOARD = resolve(HERE, "..");

const { renderToStaticMarkup } = ReactDOMServer;

/** The server's own words about a conversation that cannot be read. */
const NOTE =
  "This job's conversation is older than the message log the product keeps. The work is still here.";

/** The line the panel used to show, which was not true. */
const NOTHING_SAID = "Nothing has been said on this job yet.";

/** The line the log tab used to show. */
const NOTHING_LOGGED = "Nothing has been logged for this job yet.";

/**
 * Bundle one dashboard module and load it.
 *
 * The TSX/TS is bundled into a file next to the tests, so that
 * "react" still resolves from dashboard/node_modules. The banner gives
 * the bundle a real `require`, which react-router-dom's CommonJS
 * build needs when it is bundled into an ES module.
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
  return loadModule("views/ThreadsView.tsx", "qualitybar");
}

async function loadPanel(): Promise<any> {
  return loadModule("components/ScorePanel.tsx", "scoredjob");
}

async function loadWork(): Promise<any> {
  return loadModule("components/WorkPanel.tsx", "workpanel");
}

/**
 * The Home page, with the router it needs.
 *
 * The Home page uses `useNavigate`, so it only renders inside a
 * Router. The page and the router are bundled TOGETHER, so they share
 * one react-router-dom and one context -- two copies of the router
 * would be two contexts, and the page would still fail to render.
 */
async function loadHome(): Promise<any> {
  const dir = mkdtempSync(join(DASHBOARD, "tests", ".home-"));
  const outfile = join(dir, "home.mjs");
  try {
    await esbuild.build({
      stdin: {
        contents:
          'export { HomeView, homeJobBody } from "./src/v2/views/HomeView.tsx";\n' +
          'export { MemoryRouter } from "react-router-dom";',
        resolveDir: DASHBOARD,
        sourcefile: "harness.tsx",
        loader: "tsx",
      },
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
 * The text a customer READS, out of the markup.
 *
 * React escapes an apostrophe as `&#x27;`, so a note that says
 * "job's" is on the page as "job&#x27;s". The customer reads the
 * apostrophe, and the test has to compare what the customer reads.
 */
function textOf(markup: string): string {
  return markup
    .replace(/&#x27;/g, "'")
    .replace(/&quot;/g, '"')
    .replace(/&lt;/g, "<")
    .replace(/&gt;/g, ">")
    .replace(/&amp;/g, "&");
}

/**
 * The Home page, as a customer sees it.
 *
 * react-router's router uses `useLayoutEffect`, which the server
 * renderer warns about. That warning is noise from the renderer, not
 * from the page, so it is silenced for the render -- and only for the
 * render.
 */
function renderHome(home: any): string {
  const realError = console.error;
  console.error = () => {};
  try {
    return renderToStaticMarkup(
      React.createElement(
        home.MemoryRouter,
        null,
        React.createElement(home.HomeView),
      ),
    );
  } finally {
    console.error = realError;
  }
}

/** A job's score, as the control plane sends it. */
function score(over: Record<string, any> = {}): any {
  return {
    score: 0.6,
    max_score: 1,
    band: "weak",
    criteria: [{ name: "clarity", score: 0.5, max: 1 }],
    scored: true,
    quality_bar: 0.9,
    meets_bar: false,
    ...over,
  };
}

/** A job's activity, as the control plane sends it. */
function activity(over: Record<string, any> = {}): any {
  return {
    thread_id: "t1",
    title: "A job",
    legacy_company_id: "c1",
    legacy_task_id: "k1",
    task_state: "delivered",
    thread_state: "done",
    agents: [],
    messages: [],
    log: [],
    subtasks: [],
    scanned: 0,
    matched: 0,
    truncated: false,
    ...over,
  };
}

// ---- the CREATE form -------------------------------------------------------

test("the create form defaults the quality bar to 0.90", async () => {
  const view = await loadView();
  assert.equal(typeof view.NewThreadDialog, "function",
    "the create form must be reachable so it can be read");
  const markup = renderToStaticMarkup(
    React.createElement(view.NewThreadDialog, {
      bots: [],
      onClose: () => {},
      onCreated: () => {},
    }),
  );
  const input = markup.match(/<input[^>]*\btype="number"[^>]*>/)?.[0] || "";
  assert.ok(input, "the create form must have a number input for the bar");
  assert.match(input, /\bmin="0"/, "the bar is a score: 0 is the floor");
  assert.match(input, /\bmax="1"/, "the bar is a score: 1 is the ceiling");
  assert.match(input, /\bstep="0.05"/, "the bar moves in steps of 0.05");
  const value = input.match(/\bvalue="([^"]*)"/)?.[1];
  assert.equal(value, "0.90",
    "the bar must default to 0.90 before the job is submitted");
});

test("the create form says what the bar means, in the customer's words", async () => {
  const view = await loadView();
  const markup = renderToStaticMarkup(
    React.createElement(view.NewThreadDialog, {
      bots: [],
      onClose: () => {},
      onCreated: () => {},
    }),
  );
  assert.ok(markup.includes("Quality bar"), "the control must be named");
  assert.ok(markup.includes("the score the work has to reach"),
    "the control must say what it means to the customer");
});

test("the bar the form shows is the bar the job is created with", async () => {
  const view = await loadView();
  const markup = renderToStaticMarkup(
    React.createElement(view.NewThreadDialog, {
      bots: [],
      onClose: () => {},
      onCreated: () => {},
    }),
  );
  // The value the customer SEES in the form, read back out of the
  // markup -- not a number written here -- is what the body carries.
  const shown = markup.match(/<input[^>]*\btype="number"[^>]*\bvalue="([^"]*)"/)?.[1];
  assert.ok(shown, "the form must show the bar");
  const body = view.newThreadBody({
    title: "A job",
    brief: "Do the thing",
    assigned_bots: [],
    thinking_mode_override: "inherit_from_bot",
    quality_bar: shown,
  });
  assert.equal(body.quality_bar, 0.9,
    "the default the customer sees must be the default that is sent");
  assert.equal(body.title, "A job");
  assert.equal(body.brief, "Do the thing");
});

test("the customer can change the bar before the job is submitted", async () => {
  const view = await loadView();
  const body = view.newThreadBody({
    title: "A job",
    brief: "Do the thing",
    assigned_bots: [],
    thinking_mode_override: "inherit_from_bot",
    quality_bar: "0.75",
  });
  assert.equal(body.quality_bar, 0.75,
    "the bar the customer set is the bar the job carries");
});

test("a bar outside 0..1 is clamped, and a half-typed bar is the default", async () => {
  assert.equal(qualityBarValue("2"), 1);
  assert.equal(qualityBarValue("-1"), 0);
  // "0." is a customer who is still typing, not a customer who wants
  // to promise that any score at all passes.
  assert.equal(qualityBarValue("0."), 0.9);
  assert.equal(qualityBarValue(""), 0.9);
});

test("the client sends the bar with the new job", async () => {
  const mod = await loadModule("lib/api.ts", "apiclient");
  const seen: any[] = [];
  const realFetch = globalThis.fetch;
  (globalThis as any).fetch = async (u: any, init: any) => {
    seen.push({ url: String(u), init });
    return {
      ok: true,
      status: 200,
      statusText: "OK",
      json: async () => ({ id: "t1" }),
      text: async () => "",
    } as any;
  };
  try {
    await mod.api.openThread({
      title: "A job",
      brief: "Do the thing",
      assigned_bots: [],
      thinking_mode_override: "inherit_from_bot",
      quality_bar: 0.9,
    });
  } finally {
    (globalThis as any).fetch = realFetch;
  }
  assert.equal(seen.length, 1,
    `the client must make exactly one request; it made ${seen.length}`);
  assert.match(seen[0].url, /\/api\/v2\/threads$/);
  const body = JSON.parse(seen[0].init.body);
  assert.equal(body.quality_bar, 0.9,
    "the bar must be sent with the job, before the job is submitted");
});

// ---- the SCORE panel --------------------------------------------------------

test("a finished job reads against the bar the customer set", async () => {
  const panel = await loadPanel();
  const markup = renderToStaticMarkup(
    React.createElement(panel.ScoredJob, { score: score() }),
  );
  assert.ok(markup.includes("0.60 / 0.90"),
    "the score must read against the bar, not against an abstract 1.00");
  assert.ok(!markup.includes("0.60 / 1.00"),
    "the old reading against the rubric maximum must be gone");
  assert.ok(markup.includes("the bar you set"),
    "the bar must be labelled as the one the customer set");
});

test("the score panel says in one sentence whether the work met the bar", async () => {
  const panel = await loadPanel();
  const below = renderToStaticMarkup(
    React.createElement(panel.ScoredJob, { score: score() }),
  );
  assert.ok(below.includes("This work is below the bar you set."));
  const above = renderToStaticMarkup(
    React.createElement(panel.ScoredJob, {
      score: score({ score: 0.95, meets_bar: true }),
    }),
  );
  assert.ok(above.includes("This work meets the bar you set."));
});

test("without the server's answer, the score is compared with the bar", async () => {
  const panel = await loadPanel();
  const below = renderToStaticMarkup(
    React.createElement(panel.ScoredJob, {
      score: score({ meets_bar: undefined }),
    }),
  );
  assert.ok(below.includes("This work is below the bar you set."));
  const above = renderToStaticMarkup(
    React.createElement(panel.ScoredJob, {
      score: score({ score: 0.95, meets_bar: undefined }),
    }),
  );
  assert.ok(above.includes("This work meets the bar you set."));
});

test("a bar of 1.00 still reads 1.00, because that is what was defined", async () => {
  const panel = await loadPanel();
  const markup = renderToStaticMarkup(
    React.createElement(panel.ScoredJob, {
      score: score({ quality_bar: 1, meets_bar: false }),
    }),
  );
  assert.ok(markup.includes("0.60 / 1.00"),
    "the customer's own example: 0.60 / 1.00 is fine when 1.00 is the bar");
});

test("a job nobody has scored shows no score at all", async () => {
  const panel = await loadPanel();
  const markup = renderToStaticMarkup(
    React.createElement(panel.UnscoredJob, {
      score: score({ score: null, scored: false, meets_bar: null, criteria: [] }),
    }),
  );
  assert.ok(markup.includes("Not scored yet"));
  assert.ok(!markup.includes("0.00 / 0.90"),
    "an unscored job is NOT a job with a score of zero");
  assert.ok(!markup.includes("0.00"),
    "no zero is shown against the bar for a job nobody has scored");
  assert.ok(!markup.includes("meets the bar"),
    "an unscored job has not met the bar and has not missed it");
  assert.ok(!markup.includes("below the bar"),
    "an unscored job has not met the bar and has not missed it");
  // The bar is still true: it is a promise made at the outset.
  assert.ok(markup.includes("0.90"));
});

test("the criteria are still there, each against its own maximum", async () => {
  const panel = await loadPanel();
  const markup = renderToStaticMarkup(
    React.createElement(panel.ScoredJob, { score: score() }),
  );
  assert.ok(markup.includes("clarity"), "the breakdown must stay");
  assert.ok(markup.includes("0.50 / 1.00"),
    "a criterion is a measurement in its own right, not the job's bar");
});

// ---- the RULES in the library -----------------------------------------------

test("the bar is the one the customer set, or 0.90 when they set none", () => {
  assert.equal(DEFAULT_QUALITY_BAR, 0.9);
  assert.equal(qualityBarOf({ quality_bar: 0.75 } as any), 0.75);
  assert.equal(qualityBarOf({} as any), 0.9,
    "a response without a bar falls back to the product's default");
  assert.equal(qualityBarOf(null), 0.9);
  assert.equal(qualityBarOf({ quality_bar: 5 } as any), 1,
    "a bar outside the range is clamped into it");
  assert.equal(formatBar(0.9), "0.90");
});

test("the work meets the bar when the score is at or above it", () => {
  assert.equal(meetsQualityBar({ quality_bar: 0.9 } as any, 0.9), true);
  assert.equal(meetsQualityBar({ quality_bar: 0.9 } as any, 0.6), false);
  assert.equal(meetsQualityBar({ quality_bar: 0.9, meets_bar: true } as any, 0.1), true,
    "the server's own answer wins over the comparison");
  assert.equal(meetsQualityBar({ quality_bar: 0.9 } as any, null), null,
    "an unscored job has not met the bar and has not missed it");
});

// ---- the HOME page ----------------------------------------------------------

test("the Home page asks for the bar too, defaulting to 0.90", async () => {
  const home = await loadHome();
  assert.equal(typeof home.HomeView, "function",
    "the Home page must be reachable so it can be read");
  const markup = renderHome(home);
  const input = markup.match(/<input[^>]*\btype="number"[^>]*>/)?.[0] || "";
  assert.ok(input,
    "the Home page's submit box must ask for the quality bar");
  assert.match(input, /\bmin="0"/);
  assert.match(input, /\bmax="1"/);
  assert.match(input, /\bstep="0.05"/);
  const value = input.match(/\bvalue="([^"]*)"/)?.[1];
  assert.equal(value, "0.90",
    "the bar must default to 0.90 before the job is sent");
  assert.ok(markup.includes("the score the work has to reach"),
    "the control must say what it means to the customer");
});

test("the Home page sends the bar with the job", async () => {
  const home = await loadHome();
  assert.equal(typeof home.homeJobBody, "function",
    "the Home page must expose the body it sends");
  const body = home.homeJobBody({
    title: "A job",
    brief: "Do the thing",
    assignedTo: "",
    thinking: "auto",
    qualityBar: "0.90",
  });
  assert.equal(body.quality_bar, 0.9,
    "the bar the customer sees is the bar the job carries");
  assert.equal(body.title, "A job");
  assert.equal(body.brief, "Do the thing");
  // And the bar the customer CHANGED is the one that travels.
  const changed = home.homeJobBody({
    title: "A job",
    brief: "Do the thing",
    assignedTo: "",
    thinking: "auto",
    qualityBar: "0.75",
  });
  assert.equal(changed.quality_bar, 0.75);
});

// ---- the PIN: pinned first, and it can be taken off ------------------------

test("a pinned job is ahead of everything, and it can be unpinned", async () => {
  const view = await loadView();
  assert.equal(typeof view.PinButton, "function",
    "the pin control must be reachable so it can be read");

  // A PINNED job says so, and the control offers to take it off.
  const pinned = renderToStaticMarkup(
    React.createElement(view.PinButton, { pinned: true, onToggle: () => {} }),
  );
  assert.ok(pinned.includes("Unpin"),
    "a pinned job must offer to be unpinned");
  assert.ok(pinned.includes("★"), "a pinned job shows the filled star");
  assert.ok(pinned.includes('aria-label="Unpin job"'));

  // An UNPINNED job offers the other thing.
  const unpinned = renderToStaticMarkup(
    React.createElement(view.PinButton, { pinned: false, onToggle: () => {} }),
  );
  assert.ok(unpinned.includes("Pin job"),
    "an unpinned job must offer to be pinned");
  assert.ok(!unpinned.includes("Unpin"),
    "an unpinned job must not offer to be unpinned");
  assert.ok(unpinned.includes("☆"), "an unpinned job shows the empty star");
});

test("the client asks the server to UNPIN, not just to pin", async () => {
  const mod = await loadModule("lib/api.ts", "apiclient");
  const seen: any[] = [];
  const realFetch = globalThis.fetch;
  (globalThis as any).fetch = async (u: any, init: any) => {
    seen.push({ url: String(u), init });
    return {
      ok: true,
      status: 200,
      statusText: "OK",
      json: async () => ({ id: "t1", pinned: false }),
      text: async () => "",
    } as any;
  };
  try {
    await mod.api.patchThread("t1", { pinned: false } as any);
  } finally {
    (globalThis as any).fetch = realFetch;
  }
  assert.equal(seen.length, 1,
    `the client must make exactly one request; it made ${seen.length}`);
  assert.match(seen[0].url, /\/api\/v2\/threads\/t1$/);
  assert.equal(seen[0].init.method, "PATCH");
  assert.deepEqual(JSON.parse(seen[0].init.body), { pinned: false },
    "unpinning must reach the server as pinned: false");
});

// ---- the CONVERSATION panel -------------------------------------------------

test("an empty conversation with a note shows the note, not the false line", async () => {
  const work = await loadWork();
  const markup = renderToStaticMarkup(
    React.createElement(work.ActivityFeed, {
      data: activity({ note: NOTE, conversation_available: false }),
      tab: "conversation",
    }),
  );
  assert.ok(textOf(markup).includes(NOTE),
    "the server's words about the missing conversation must be on the page");
  assert.ok(!markup.includes(NOTHING_SAID),
    "the panel must not tell the customer the job was silent");
});

test("an empty log with a note shows the note too", async () => {
  const work = await loadWork();
  const markup = renderToStaticMarkup(
    React.createElement(work.ActivityFeed, {
      data: activity({ note: NOTE, conversation_available: false }),
      tab: "log",
    }),
  );
  assert.ok(textOf(markup).includes(NOTE));
  assert.ok(!markup.includes(NOTHING_LOGGED),
    "the log tab must not claim nothing was logged");
});

test("a job that really was silent still says so", async () => {
  const work = await loadWork();
  const markup = renderToStaticMarkup(
    React.createElement(work.ActivityFeed, {
      data: activity({ conversation_available: true }),
      tab: "conversation",
    }),
  );
  assert.ok(markup.includes(NOTHING_SAID),
    "with no note and no messages, the old line is TRUE and stays");
});

test("a note is shown above a feed that is only partly there", async () => {
  const work = await loadWork();
  const markup = renderToStaticMarkup(
    React.createElement(work.ActivityFeed, {
      data: activity({
        note: NOTE,
        conversation_available: false,
        messages: [
          { id: "m1", at: 1000, from: "CEO", to: "CFO", kind: "response", summary: "on it" },
        ],
      }),
      tab: "conversation",
    }),
  );
  assert.ok(textOf(markup).includes(NOTE),
    "the customer must be told the conversation is incomplete");
  assert.ok(markup.includes("on it"),
    "the messages that ARE there must still be shown");
});

test("a conversation that could not be read is never called silence", async () => {
  const work = await loadWork();
  const markup = renderToStaticMarkup(
    React.createElement(work.ActivityFeed, {
      data: activity({ conversation_available: false }),
      tab: "conversation",
    }),
  );
  assert.ok(!markup.includes(NOTHING_SAID),
    "the server says the conversation could not be read: that is not silence");
  assert.ok(markup.includes("could not be read"),
    "the panel must say what actually happened");
});
