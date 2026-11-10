/**
 * THE DELIVERABLE CONTRACT: THE FILES THE WORK MUST PRODUCE.
 *
 * v2.2.178. The live proof that this matters is the Neuragreet job
 * (2026-10-27): the contract went out under the key "files", the
 * kernel's ONE contract reader copies a structured spec's keys
 * VERBATIM and then reads "required_files" -- so the job had NO
 * contract, the auto-deliver watchdog found one file in the job
 * folder (conversation.jsonl, the TRANSCRIPT) and shipped the job four
 * seconds after the plan was submitted. The customer received a zip of
 * the transcript.
 *
 * These tests protect the rules that make that impossible:
 *
 *   * the contract travels under the key the KERNEL reads;
 *   * the brief carries the same contract in the block the kernel's
 *     parser reads, so the crew knows what to write;
 *   * the customer's own words come FIRST, because the kernel reads
 *     the FIRST contract declaration it finds;
 *   * prose is not a file name, and one file is not a contract.
 */
import { test } from "node:test";
import assert from "node:assert/strict";
import { mkdtempSync, rmSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import esbuild from "esbuild";

const HERE = dirname(fileURLToPath(import.meta.url));
const DASHBOARD = resolve(HERE, "..");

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

test("the contract travels under the key the KERNEL reads", async () => {
  const view = await loadModule("views/ThreadsView.tsx", "contractview");
  const body = view.newThreadBody({
    title: "Neuragreet: build the working web app",
    brief: "Build the app.",
    assigned_bots: [],
    thinking_mode_override: "inherit_from_bot",
    quality_bar: "0.90",
    deliverable_files: "index.html, app.js, styles.css, manifest.webmanifest, sw.js, README.md",
  });
  assert.ok(body.deliverable_spec, "the job must carry a contract");
  assert.deepEqual(body.deliverable_spec.required_files, [
    "index.html",
    "app.js",
    "styles.css",
    "manifest.webmanifest",
    "sw.js",
    "README.md",
  ]);
  assert.equal(
    (body.deliverable_spec as any).files,
    undefined,
    "\"files\" is silently DROPPED by the kernel's reader: a contract sent " +
    "under that key is no contract at all, and the job can be shipped " +
    "with nothing in it but its transcript",
  );
  assert.equal(body.deliverable_spec.entry, "index.html");
  assert.equal(body.deliverable_filename, "index.html");
});

test("the brief carries the contract in the block the kernel's parser reads", async () => {
  const view = await loadModule("views/ThreadsView.tsx", "contractview2");
  const body = view.newThreadBody({
    title: "A job",
    brief: "Build the landing page.",
    assigned_bots: [],
    thinking_mode_override: "inherit_from_bot",
    quality_bar: "0.90",
    deliverable_files: "index.html, styles.css",
  });
  assert.ok(body.brief.includes("Deliverable contract:"),
    "the crew reads the contract in the brief, so the block has to be there");
  assert.ok(body.brief.includes("files: index.html, styles.css"),
    "and the file list has to be the kernel's own key");
  assert.ok(body.brief.startsWith("Build the landing page."),
    "the customer's own words come FIRST: the kernel reads the FIRST " +
    "contract declaration it finds");
});

test("one file is not a contract, because one file is a document", async () => {
  const view = await loadModule("views/ThreadsView.tsx", "contractview3");
  const body = view.newThreadBody({
    title: "A job",
    brief: "Write a report.",
    assigned_bots: [],
    thinking_mode_override: "inherit_from_bot",
    quality_bar: "0.90",
    deliverable_files: "report.md",
  });
  assert.equal(body.deliverable_spec, undefined,
    "a document keeps the old behaviour and the old shape");
  assert.ok(!body.brief.includes("Deliverable contract:"),
    "and a brief with no contract carries no empty block");
});

test("prose is not a file name", async () => {
  const c = await loadModule("lib/contract.ts", "contractlib");
  assert.equal(c.looksLikeFileName("index.html"), true);
  assert.equal(c.looksLikeFileName("README.md"), true);
  assert.equal(c.looksLikeFileName("with no build step"), false,
    "a sentence with spaces is not a file name");
  assert.equal(c.looksLikeFileName("index"), false,
    "a name with no extension is not a file name");
  const files = c.parseFileList(
    "index.html, app.js with no build step, styles.css, index.html",
  );
  assert.deepEqual(files, ["index.html", "app.js", "styles.css"],
    "the prose is dropped and the repeat is not repeated");
});

test("the Home page sends the contract too", async () => {
  const home = await loadModule("views/HomeView.tsx", "contracthome");
  const body = home.homeJobBody({
    title: "A job",
    brief: "Build the landing page.",
    assignedTo: "",
    thinking: "auto",
    qualityBar: "0.90",
    deliverableFiles: "index.html, styles.css, app.js",
  });
  assert.ok(body.deliverable_spec, "the friendly box declares contracts as well");
  assert.deepEqual(body.deliverable_spec.required_files, [
    "index.html",
    "styles.css",
    "app.js",
  ]);
  assert.ok(body.brief.includes("Deliverable contract:"));
});

test("the contract and the attached files are two different things", async () => {
  const c = await loadModule("lib/contract.ts", "contractlib2");
  const split = c.splitContract("Build the page.\n\nDeliverable contract:\n  files: index.html");
  assert.equal(split.brief, "Build the page.");
  assert.ok(split.contract.includes("files: index.html"));
});
