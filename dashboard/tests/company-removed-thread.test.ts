/**
 * A JOB WHOSE COMPANY IS GONE.
 *
 * Ten companies were deleted. Their threads still carry the marker, and
 * every deliverable link for them 404s. The page says so instead of
 * offering a button that fails.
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

async function loadView(): Promise<any> {
  const dir = mkdtempSync(join(DASHBOARD, "tests", ".gone-"));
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

function render(view: any, extra: any): string {
  const realError = console.error;
  console.error = () => {};
  try {
    return renderToStaticMarkup(
      React.createElement(view.ThreadDetail, {
        thread: {
          id: "t1", title: "A job", brief: "do the thing", state: "done",
          assigned_bots: ["legacy:gone-company"], created_at: 0, updated_at: 0,
        },
        bots: [],
        live: {
          state: "done",
          legacy_company_id: "gone-company",
          legacy_company_name: "Software Developer Corp",
          legacy_job_id: "k1",
          deliverables: [{ path: "jobs/k1/index.html", name: "index.html", bytes: 10 }],
        },
        showAdvanced: false,
        setShowAdvanced: () => {},
        refresh: async () => {},
        ...extra,
      } as any),
    );
  } finally {
    console.error = realError;
  }
}

test("a job whose company was removed says so", async () => {
  const view = await loadView();
  const text = render(view, { companyMissing: true });
  assert.match(text, /removed/i,
    "the page must say the company is gone, not offer a download that 404s");
});

test("a removed company offers no deliverable actions", async () => {
  const view = await loadView();
  const markup = render(view, { companyMissing: true });
  assert.ok(!markup.includes("Download"),
    "the download button must not be offered for a company that is gone");
});

test("a job whose company still exists is unchanged", async () => {
  const view = await loadView();
  const markup = render(view, {});
  assert.ok(markup.includes("Software Developer Corp"),
    "the company is still named on the job");
  assert.ok(markup.includes("Download"),
    "the download is still offered when the company exists");
});

test("a superseded company counts as gone", async () => {
  const view = await loadView();
  assert.deepEqual(
    view.liveCompanyIds([
      { id: "live-co", status: "running" },
      { id: "tombstone-co", status: "superseded" },
    ]),
    ["live-co"],
    "a superseded company is a tombstone: its row is still listed, but nothing serves its files",
  );
});

test("an unreadable company list makes no claim", async () => {
  const view = await loadView();
  assert.equal(view.liveCompanyIds(null), null,
    "a failed read must not look like an empty list");
  assert.equal(
    view.companyIsMissing({ assigned_bots: ["legacy:any-co"] }, null, null),
    false,
    "the page must not say a company was removed when it does not know which companies exist",
  );
});

test("the legacy: prefix is stripped before the id is matched", async () => {
  const view = await loadView();
  const thread = { assigned_bots: ["legacy:gone-company"] };
  assert.equal(view.companyIsMissing(thread, null, ["live-co"]), true,
    "a job whose company is not in the list is missing");
  assert.equal(view.companyIsMissing(thread, null, ["gone-company"]), false,
    "a job whose company is still in the list is not missing");
});

test("the live view's company id wins over the thread marker", async () => {
  const view = await loadView();
  const thread = { assigned_bots: ["legacy:stale-marker"] };
  assert.equal(
    view.companyIsMissing(thread, { legacy_company_id: "live-co" }, ["live-co"]),
    false,
    "the live view knows which company actually ran the job",
  );
});

test("a job with no legacy company is never missing", async () => {
  const view = await loadView();
  assert.equal(view.companyIsMissing({ assigned_bots: ["bot-1"] }, null, []), false,
    "a job that never ran on a company has no company to have lost");
});
