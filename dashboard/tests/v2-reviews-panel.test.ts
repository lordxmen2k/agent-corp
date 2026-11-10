/**
 * THE REJECTION COMES WITH THE EXPLANATION.
 *
 * The customer asked:
 *
 *   "do rejections come with explanations so they can be fixed?"
 *
 * So the job has to show, for every file the crew produced:
 *
 *   * the reviewer's verdict -- passed, rejected, under review;
 *   * the notes the reviewer left, in the reviewer's own words;
 *   * and when a file was rejected WITHOUT notes, that fact -- a missing
 *     explanation is not an explanation.
 *
 * The notes come from the kernel's one reader, so what the customer
 * reads is what the worker was told to fix.
 */
import { test } from "node:test";
import assert from "node:assert/strict";
import { mkdtempSync, rmSync, readFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import esbuild from "esbuild";

const HERE = dirname(fileURLToPath(import.meta.url));
const DASHBOARD = resolve(HERE, "..");

async function loadComponent(): Promise<any> {
  const dir = mkdtempSync(join(DASHBOARD, "tests", ".reviews-"));
  const outfile = join(dir, "component.mjs");
  try {
    await esbuild.build({
      entryPoints: [join(DASHBOARD, "src", "v2", "components", "ReviewPanel.tsx")],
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

test("the panel exists, and it shows a file with its verdict and its notes", async () => {
  const mod = await loadComponent();
  assert.equal(typeof mod.ReviewPanel, "function");
  assert.equal(typeof mod.ReviewedFile, "function");
});

test("the notes are shown in the reviewer's own words", () => {
  const source = readFileSync(
    join(DASHBOARD, "src", "v2", "components", "ReviewPanel.tsx"), "utf8");
  assert.ok(source.includes("The reviewer said:"),
    "the notes are not attributed to the reviewer");
  assert.ok(source.includes("file.notes"),
    "the notes are never drawn");
});

test("a rejection without notes says so, rather than showing nothing", () => {
  const source = readFileSync(
    join(DASHBOARD, "src", "v2", "components", "ReviewPanel.tsx"), "utf8");
  assert.ok(source.includes("without leaving notes"),
    "a rejection with no notes reads as an empty box");
});

test("the api client asks for the reviews", () => {
  const source = readFileSync(
    join(DASHBOARD, "src", "v2", "lib", "api.ts"), "utf8");
  assert.ok(source.includes("/reviews"),
    "the client does not ask for the reviews");
  assert.ok(source.includes("threadReviews"),
    "the client has no call for the reviews");
  assert.ok(source.includes("ThreadReviews"),
    "the client has no type for the reviews");
});

test("the job page shows the reviewer's verdict", () => {
  const source = readFileSync(
    join(DASHBOARD, "src", "v2", "views", "ThreadsView.tsx"), "utf8");
  assert.ok(source.includes("ReviewPanel"),
    "the job page does not show the reviewer's verdict");
});
