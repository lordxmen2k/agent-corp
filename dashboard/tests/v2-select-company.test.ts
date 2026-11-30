/**
 * THE COMPANY THE CUSTOMER NAMED. (v2.2.371, and v2.2.372)
 *
 * The operator asked for it in their own words:
 *
 *   "we need a way for us to know what company is doing the job that is
 *    important. A selection dropbox will work"
 *
 * and then said where it goes: above "What would you like done", as
 * "Select Company".
 *
 * THE FACTS THIS FILE PROTECTS
 * ----------------------------
 *
 * 1. THE SELECTION EXISTS, where the operator said it goes, and it
 *    lists the companies BY NAME (an id is not a thing a person reads).
 * 2. THE SELECTION IS CARRIED. The body the Home page sends names the
 *    company, with the marker the dispatcher reads.
 * 3. THE JOB RECORD SAYS WHICH COMPANY IS DOING THE JOB.
 * 4. v2.2.372. THE SELECTION OFFERS ONLY THE COMPANIES THAT CAN TAKE
 *    THE WORK. The registry holds every company the company has ever
 *    run; offering a superseded one is offering a choice the product
 *    will refuse.
 *
 * Every check drives the real components, rendered to static markup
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

const HERE = dirname(fileURLToPath(import.meta.url));
const DASHBOARD = resolve(HERE, "..");

const { renderToStaticMarkup } = ReactDOMServer;

/** Bundle one dashboard module and load it. */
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

/**
 * The Home page, with the router it needs.
 *
 * The Home page uses `useNavigate`, so it only renders inside a Router.
 * The page and the router are bundled TOGETHER, so they share one
 * react-router-dom and one context.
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
 * The Home page, as a customer sees it.
 *
 * v2.2.372: the companies may be SEEDED, so the selector can be shown
 * the registry it has to choose from. Without a seed the page renders
 * the empty state, exactly as it does before its first refresh.
 */
function renderHome(home: any, companies?: any[]): string {
  const realError = console.error;
  console.error = () => {};
  try {
    return renderToStaticMarkup(
      React.createElement(
        home.MemoryRouter,
        null,
        React.createElement(home.HomeView, { companies } as any),
      ),
    );
  } finally {
    console.error = realError;
  }
}

/** The text a customer READS, out of the markup. */
function textOf(markup: string): string {
  return markup
    .replace(/&#x27;/g, "'")
    .replace(/&quot;/g, '"')
    .replace(/&lt;/g, "<")
    .replace(/&gt;/g, ">")
    .replace(/&amp;/g, "&");
}

// ---- THE SELECTION ---------------------------------------------------------

test("the Home page offers a Select Company, above what you would like done", async () => {
  const home = await loadHome();
  const markup = renderHome(home);
  const text = textOf(markup);
  assert.ok(
    text.includes("Select Company"),
    "the customer has to be able to say WHICH company does the job, and " +
    "the control has to be called something they can find");
  const select = markup.match(/<select[^>]*>/)?.[0] || "";
  assert.ok(select, "the company control is a real control: a <select>");
  assert.match(
    select,
    /id="select-company"/,
    "and it says which control it is, so the label can point at it");
  assert.ok(
    text.includes("Automatic"),
    "the default is the automatic route: the product picks, exactly as it " +
    "did before the customer had a choice");
  const labelAt = text.indexOf("Select Company");
  const headingAt = text.indexOf("What would you like done?");
  assert.ok(
    labelAt >= 0 && headingAt >= 0 && labelAt < headingAt,
    "the company goes ABOVE the brief, where the operator asked for it");
});

test("the selection travels with the job", async () => {
  const home = await loadHome();
  const body = home.homeJobBody({
    title: "A job",
    brief: "do the thing",
    assignedTo: "",
    thinking: "auto",
    qualityBar: 0.9,
    company: "co-named-0001",
  } as any);
  const bots: string[] = body.assigned_bots || [];
  assert.ok(
    bots.includes("legacy:co-named-0001"),
    "the company the customer picked has to reach the dispatcher: the " +
    "marker is how a thread names its company");
});

test("no selection means the product picks, exactly as before", async () => {
  const home = await loadHome();
  const body = home.homeJobBody({
    title: "A job",
    brief: "do the thing",
    assignedTo: "",
    thinking: "auto",
    qualityBar: 0.9,
  } as any);
  const bots: string[] = body.assigned_bots || [];
  assert.ok(
    !bots.some((b) => b.startsWith("legacy:")),
    "a customer who names no company gets the automatic route, not an " +
    "empty company that does not exist");
});

test("the selector offers only the companies that can take the work", async () => {
  const home = await loadHome();
  const markup = renderHome(home, [
    { id: "co-live", name: "Northwind Labs", tagline: "", status: "running" },
    { id: "co-starting", name: "Local Model Studio", tagline: "", status: "starting" },
    { id: "co-ghost", name: "Ghost Corp", tagline: "", status: "superseded" },
    { id: "co-dead", name: "Dead Corp", tagline: "", status: "stopped" },
  ]);
  const text = textOf(markup);
  assert.ok(
    text.includes("Northwind Labs"),
    "a company that is running is what the customer is being offered: the " +
    "selector has to show it, or the control is decoration again");
  assert.ok(
    text.includes("Local Model Studio"),
    "a company that is starting is on its way up and can still take the work");
  assert.ok(
    !text.includes("Ghost Corp"),
    "a superseded company cannot take the work, so offering it is offering " +
    "a choice the product will refuse");
  assert.ok(
    !text.includes("Dead Corp"),
    "and a stopped company cannot either");
  assert.ok(
    text.includes("Automatic"),
    "the automatic route is still the default: the product picks, exactly " +
    "as it did before the customer had a choice");
});

// ---- THE JOB RECORD -------------------------------------------------------

test("the job record says which company is doing the job", async () => {
  const view = await loadModule("views/ThreadsView.tsx", "threadcompany");
  const markup = renderToStaticMarkup(
    React.createElement(view.ThreadDetail, {
      thread: {
        id: "t1",
        title: "A job",
        brief: "do the thing",
        state: "open",
        assigned_bots: ["legacy:co-named-0001"],
        created_at: 0,
        updated_at: 0,
      },
      bots: [],
      live: {
        state: "in_progress",
        legacy_company_id: "co-named-0001",
        legacy_company_name: "Northwind Labs",
        legacy_job_id: "k1",
      },
      showAdvanced: false,
      setShowAdvanced: () => {},
      refresh: async () => {},
    } as any),
  );
  const text = textOf(markup);
  assert.ok(
    text.includes("Northwind Labs"),
    "the customer asked to know what company is doing the job, and the " +
    "job record has to say it -- by NAME");
  assert.ok(
    /Company:/.test(text),
    "and it says so in words, not as a bare id in a URL");
});
