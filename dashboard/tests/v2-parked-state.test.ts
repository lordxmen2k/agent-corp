/**
 * A JOB IS NEVER WAITING ON THE CUSTOMER TO DECIDE (v2.2.390).
 *
 * v2.2.145. When the model's provider account hits its periodic plan
 * limit (HTTP 402, "Token Plan usage limit has been reached"), the
 * kernel parks the job. Nobody has to decide anything: the kernel
 * resumes the job by itself when the provider's window resets, and
 * ends it if the deadline passes.
 *
 * v2.2.390. The "Approve & ship" button is GONE, and it is gone for
 * every state -- not only for a parked one.
 *
 * The customer ruled on this in v2.2.244:
 *
 *     "all jobs and decisions are to be fully automated and decisions
 *      made by the bots"
 *
 *     "ZERO HUMAN IN THE LOOP EVER"
 *
 *     "CEO is the ultimate boss ... even though he is the decider he
 *      does not get to stop the completion of the project"
 *
 * The kernel obeyed -- it stopped parking jobs for a person -- but the
 * dashboard kept offering a person a button to decide, and the API kept
 * answering it.
 *
 * Live proof, 2026-12-01, on the operator's own Northwind Labs rounds:
 * BOTH rounds ended in "awaiting_user_approval" and both sat there until
 * a person carried them on by hand. The button was the last mile of a
 * human in the loop.
 *
 * The rules live in the view, so the view is bundled with esbuild
 * (vite's own bundler, already installed) and loaded from Node.
 */
import { test } from "node:test";
import assert from "node:assert/strict";
import { mkdtempSync, readFileSync, rmSync } from "node:fs";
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
  const dir = mkdtempSync(join(DASHBOARD, "tests", ".parked-"));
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

/** A job in a given state, with nothing else to say about it. */
function job(state: string): any {
  return { id: "t1", state, assigned_bots: [], updated_at: 0 };
}

/**
 * The source with its comments removed.
 *
 * A comment may NAME the thing that is gone -- this file's own header
 * names the button -- so the code is what has to be clean.
 */
function codeOnly(source: string): string {
  return source
    .replace(/\/\*[\s\S]*?\*\//g, "")
    .replace(/^\s*\/\/.*$/gm, "");
}

/**
 * The BUNDLE of a source file: what the browser actually runs.
 *
 * esbuild drops comments, so the bundle holds code and nothing else.
 */
async function bundleText(entry: string): Promise<string> {
  const dir = mkdtempSync(join(DASHBOARD, "tests", ".bundle-"));
  const outfile = join(dir, "bundle.mjs");
  try {
    await esbuild.build({
      entryPoints: [entry],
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
    return readFileSync(outfile, "utf-8");
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
}

/** The API client, as the browser gets it. */
async function loadApi(): Promise<any> {
  const dir = mkdtempSync(join(DASHBOARD, "tests", ".api-"));
  const outfile = join(dir, "api.mjs");
  try {
    await esbuild.build({
      entryPoints: [join(DASHBOARD, "src", "v2", "lib", "api.ts")],
      bundle: true,
      format: "esm",
      platform: "node",
      outfile,
      logLevel: "silent",
    });
    return await import(pathToFileURL(outfile).href);
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
}

// ---- what the customer is told ---------------------------------------------

test("a parked job says it is parked", async () => {
  const { humanState } = await loadView();
  const shown = humanState(job("parked"), null);
  assert.equal(shown.label, "Parked");
  assert.equal(shown.tone, "text-amber");
  assert.equal(
    shown.sub,
    "Waiting on the provider's plan window — it resumes by itself.",
  );
});

test("a parked job does not tell the customer it has a question", async () => {
  const { humanState } = await loadView();
  const parked = humanState(job("parked"), null);
  const waiting = humanState(job("awaiting_user"), null);
  assert.notEqual(parked.label, waiting.label);
  assert.notEqual(parked.sub, waiting.sub);
  assert.equal(waiting.label, "Waiting on you");
  assert.equal(waiting.sub, "The Bot has a question.");
});

// ---- there is no Release button (v2.2.390) ---------------------------------

test("there is no Release button, in any state", async () => {
  const view = await loadView();
  assert.equal(
    view.needsRelease,
    undefined,
    "the dashboard still has a reader that decides whether to offer a " +
      "person a button to ship a job: a human is still in the loop",
  );
});

test("the view never offers to approve and ship", async () => {
  const bundle = await bundleText(
    join(DASHBOARD, "src", "v2", "views", "ThreadsView.tsx"),
  );
  assert.equal(
    bundle.includes("Approve & ship"),
    false,
    "the dashboard still offers a person a button to approve and ship a job",
  );
  assert.equal(
    bundle.includes("Approve this job and ship it"),
    false,
    "the dashboard still offers a person a button to approve and ship a job",
  );
  const source = codeOnly(
    readFileSync(join(DASHBOARD, "src", "v2", "views", "ThreadsView.tsx"), "utf-8"),
  );
  assert.equal(
    source.includes("Approve & ship"),
    false,
    "the dashboard still offers a person a button to approve and ship a job",
  );
});

test("the API client cannot release a job by hand", async () => {
  const mod = await loadApi();
  assert.equal(
    "releaseThread" in mod.api,
    false,
    "the dashboard can still release a job by hand: a person is still in " +
      "the loop, and the endpoint is exactly where a script would reach",
  );
  const source = codeOnly(
    readFileSync(join(DASHBOARD, "src", "v2", "lib", "api.ts"), "utf-8"),
  );
  assert.equal(
    source.includes("releaseThread"),
    false,
    "the dashboard can still release a job by hand: a person is still in " +
      "the loop, and the endpoint is exactly where a script would reach",
  );
});
