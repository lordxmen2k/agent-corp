/**
 * A PARKED JOB IS NOT A JOB WAITING ON THE CUSTOMER.
 *
 * v2.2.145. When the model's provider account hits its periodic plan
 * limit (HTTP 402, "Token Plan usage limit has been reached"), the
 * kernel parks the job. Nobody has to decide anything: the kernel
 * resumes the job by itself when the provider's window resets, and
 * ends it if the deadline passes.
 *
 * The rule these tests protect: the dashboard says what is true. A
 * parked job is labelled "Parked" and says it is waiting on the
 * provider's plan window -- NOT "Waiting on you", and NOT a Release
 * button. A Release button on a parked job would ship a job with no
 * deliverable in it, because the provider is out of quota and there is
 * nothing to ship yet.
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

// ---- the Release button ------------------------------------------------------

test("a parked job never gets the Release button", async () => {
  const { needsRelease } = await loadView();
  assert.equal(needsRelease(job("parked"), null), false);
  // and the live poll says the same thing
  assert.equal(needsRelease(job("open"), { state: "parked" }), false);
});

test("a job waiting on the customer still gets the Release button", async () => {
  const { needsRelease } = await loadView();
  assert.equal(needsRelease(job("awaiting_user"), null), true);
  assert.equal(
    needsRelease(job("open"), { state: "awaiting_user_approval" }),
    true,
  );
});

test("a job nobody is waiting on gets no Release button", async () => {
  const { needsRelease } = await loadView();
  assert.equal(needsRelease(job("open"), null), false);
  assert.equal(needsRelease(job("done"), null), false);
});
