/**
 * THE LIST SHOWS THE NEWEST THREE.
 *
 * The operator asked to keep the last three jobs and not be buried in
 * old ones. Nothing is deleted: the list shows the newest three and
 * says how many more there are.
 */
import { test } from "node:test";
import assert from "node:assert/strict";
import { mkdtempSync, readFileSync, rmSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import esbuild from "esbuild";

const HERE = dirname(fileURLToPath(import.meta.url));
const DASHBOARD = resolve(HERE, "..");

async function loadView(): Promise<any> {
  const dir = mkdtempSync(join(DASHBOARD, "tests", ".newest-three-"));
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

const job = (id: string): any => ({ id, state: "open", assigned_bots: [], created_at: 0, updated_at: 0 });

test("the view exposes the slice it renders", async () => {
  const mod = await loadView();
  assert.equal(typeof mod.visibleThreads, "function",
    "the view must expose the slice of the list it renders");
  assert.equal(mod.NEWEST_SHOWN, 3, "the list keeps the newest three");
});

test("only the newest three are shown by default", async () => {
  const mod = await loadView();
  const list = [job("a"), job("b"), job("c"), job("d"), job("e")];
  assert.deepEqual(
    mod.visibleThreads(list, false).map((t: any) => t.id),
    ["a", "b", "c"],
    "the list must show the first three of the order it was given",
  );
});

test("showing everything returns the whole list", async () => {
  const mod = await loadView();
  const list = [job("a"), job("b"), job("c"), job("d"), job("e")];
  assert.deepEqual(
    mod.visibleThreads(list, true).map((t: any) => t.id),
    ["a", "b", "c", "d", "e"],
  );
});

test("a short list is not padded or trimmed", async () => {
  const mod = await loadView();
  const list = [job("a"), job("b")];
  assert.equal(mod.visibleThreads(list, false).length, 2);
});

test("the view renders the slice it exposes", () => {
  const src = readFileSync(
    join(DASHBOARD, "src", "v2", "views", "ThreadsView.tsx"),
    "utf8",
  );
  assert.ok(src.includes("visibleThreads(sortedThreads"),
    "the list must render the slice, not the whole ordered list");
  assert.ok(src.includes("shownThreads.map"),
    "the list must render the slice, not the whole ordered list");
  assert.ok(src.includes("Show all"),
    "the operator needs a control that shows the rest");
});
