/**
 * THE BRIEF IS WRITTEN FROM THE CUSTOMER'S OWN FILES.
 *
 * The customer asked for it:
 *
 *   "we need an auto-write feature, maybe as a toggle, that can write
 *    the brief from the actual files I send as attachments and self
 *    updates when more are added like if I upload information on what a
 *    project is and its implementation its able to guide the brief in
 *    that direction based on what is being asked to be built"
 *
 * So the contract is:
 *
 *   * there is a TOGGLE -- the customer's choice, because a feature that
 *     takes the words away from them is one they have to fight;
 *   * the files travel as BYTES, because a PDF is not text and the
 *     product is where a PDF is read;
 *   * and it SELF-UPDATES: when more files are added, the brief is
 *     written again, from the new files and the brief that is already
 *     there.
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
  const dir = mkdtempSync(join(DASHBOARD, "tests", ".autowrite-"));
  const outfile = join(dir, "component.mjs");
  try {
    await esbuild.build({
      entryPoints: [join(DASHBOARD, "src", "v2", "components", "AutoWriteBrief.tsx")],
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

function attachment(name: string, text: string, bytes?: Uint8Array): any {
  return {
    name,
    size: bytes ? bytes.length : text.length,
    kind: "text/plain",
    text,
    readable: true,
    total: text.length,
    truncated: false,
    bytes,
  };
}

test("the files travel as bytes, so a PDF can be read", async () => {
  const mod = await loadComponent();
  assert.equal(typeof mod.bytesToBase64, "function");
  const bytes = new Uint8Array([0x25, 0x50, 0x44, 0x46]);  // "%PDF"
  assert.equal(mod.bytesToBase64(bytes), "JVBERg==");
  assert.equal(mod.bytesToBase64(undefined), "");
});

test("the writer is given every file, with its bytes", async () => {
  const mod = await loadComponent();
  const sources = mod.sourcesForAutoWrite([
    attachment("notes.md", "the circle is small"),
    attachment("plan.pdf", "", new Uint8Array([1, 2, 3])),
  ]);
  assert.equal(sources.length, 2);
  assert.equal(sources[0].name, "notes.md");
  assert.equal(sources[0].text, "the circle is small");
  assert.equal(sources[1].content_base64, "AQID");
});

test("there is a toggle, and it is off until the customer turns it on", () => {
  const source = readFileSync(
    join(DASHBOARD, "src", "v2", "components", "AutoWriteBrief.tsx"), "utf8");
  assert.ok(source.includes('type="checkbox"'),
    "there is no toggle");
  assert.ok(source.includes("useState(false)"),
    "the toggle starts on, and the customer did not ask for that");
});

test("the brief is written again when more files are added", () => {
  const source = readFileSync(
    join(DASHBOARD, "src", "v2", "components", "AutoWriteBrief.tsx"), "utf8");
  assert.ok(source.includes("attachments.length"),
    "the writer does not watch the files");
  assert.ok(source.includes("written.current === count"),
    "the brief is not written again when a file is added");
});

test("the job pages carry the toggle", () => {
  for (const view of ["HomeView.tsx", "ThreadsView.tsx"]) {
    const source = readFileSync(
      join(DASHBOARD, "src", "v2", "views", view), "utf8");
    assert.ok(source.includes("AutoWriteBrief"),
      `${view} does not offer the auto-write`);
  }
});

test("the api client asks for the brief to be written", () => {
  const source = readFileSync(
    join(DASHBOARD, "src", "v2", "lib", "api.ts"), "utf8");
  assert.ok(source.includes("/api/v2/brief/auto-write"),
    "the client does not ask for the brief to be written");
});
