/**
 * THE CATALOG TAB MUST NOT CRASH THE COMPANY PAGE.
 *
 * Clicking "Catalog" on the company page showed a blank page. The tab
 * rendered `CatalogView`, which read two fields off the meter that the
 * control plane does not send:
 *
 *     meter.meter.total_tokens.toLocaleString()   -> TypeError
 *     meter.meter.recent.slice(-10)               -> TypeError
 *
 * `GET /api/companies/{id}/meter` passes the company runtime's own meter
 * snapshot straight through, and that snapshot carries
 * `input_tokens`, `output_tokens`, `credits` and `lines`. There is no
 * `total_tokens` and no `recent`.
 *
 * The first read threw during render, React tore the tree down, and the
 * operator saw an empty page with no error. A view must never read a
 * field the server does not send, and must survive a meter that is
 * absent or null.
 */
import { test } from "node:test";
import assert from "node:assert/strict";
import { mkdtempSync, rmSync, readFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import esbuild from "esbuild";

const HERE = dirname(fileURLToPath(import.meta.url));
const DASHBOARD = resolve(HERE, "..");
const VIEW = join(DASHBOARD, "src", "v2", "views", "CompanyView.tsx");

/** The shape /api/companies/{id}/meter actually returns. */
const REAL_METER = {
  credit_account: { starting: 1000000, current: 997356.198068, spent: 2643.801932 },
  meter: {
    input_tokens: 501210289,
    output_tokens: 75886192,
    credits: 2643.8019320000057,
    lines: [
      { role: "CEO", model: "DeepSeek-Flash", input_tokens: 7362, output_tokens: 1035, cost_credits: 0.037611, at: 1798556944.7 },
      { role: "QC", model: "DeepSeek-Flash", input_tokens: 15881, output_tokens: 598, cost_credits: 0.056613, at: 1798557005.0 },
    ],
  },
  spend_gate: { company_id: "178ad5f5cb64", blocked: false, allowed: true },
};

const REAL_COMPANY = {
  id: "178ad5f5cb64",
  name: "Northwind Labs",
  status: "running",
  personas: [],
  guardrails: [],
  never_decline: true,
  models: [
    { provider: "minimax", model_id: "DeepSeek-Flash", capability: "reasoning", enabled: true, has_key: true },
  ],
};

async function loadView(): Promise<any> {
  const dir = mkdtempSync(join(DASHBOARD, "tests", ".catalog-"));
  const outfile = join(dir, "view.mjs");
  try {
    await esbuild.build({
      entryPoints: [VIEW],
      bundle: true,
      format: "esm",
      platform: "node",
      jsx: "automatic",
      outfile,
      external: ["react", "react-dom", "react/jsx-runtime", "react-router-dom", "three"],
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
 * The code, with comments removed. These assertions are about what the
 * view READS, and a comment that names a field the server does not send
 * is not a read -- stripping comments keeps a doc comment that explains
 * the old bug from failing the test that guards against it.
 */
function codeOnly(source: string): string {
  return source
    .replace(/\/\*[\s\S]*?\*\//g, "")
    .replace(/^\s*\/\/.*$/gm, "");
}

test("the catalog view reads no field the meter does not send", () => {
  const source = codeOnly(readFileSync(VIEW, "utf8"));
  assert.ok(!source.includes("total_tokens"),
    "the catalog view still reads meter.total_tokens, which the server never sends");
  assert.ok(!/meter\.recent|\.recent\.slice/.test(source),
    "the catalog view still reads meter.recent, which the server never sends");
});

test("the catalog view reads the fields the meter does send", () => {
  const source = codeOnly(readFileSync(VIEW, "utf8"));
  for (const field of ["input_tokens", "output_tokens", "lines"]) {
    assert.ok(source.includes(field),
      `the catalog view never reads meter.${field}, so usage is never shown`);
  }
});

test("the catalog view is exported so it can be rendered in a test", async () => {
  const mod = await loadView();
  assert.equal(typeof mod.CatalogView, "function",
    "CatalogView is not exported, so no test can render it");
});

test("rendering the catalog view with the real meter does not throw", async () => {
  const mod = await loadView();
  const { createElement } = await import("react");
  const { renderToStaticMarkup } = await import("react-dom/server");

  let html = "";
  assert.doesNotThrow(() => {
    html = renderToStaticMarkup(
      createElement(mod.CatalogView, { company: REAL_COMPANY, meter: REAL_METER }),
    );
  }, "the catalog tab crashed on a meter the server really sends");

  assert.ok(html.includes("Models in use"), "the models section is missing");
  assert.ok(html.includes("DeepSeek-Flash"), "the model in use is not shown");
  assert.ok(html.includes("Recent usage"), "the usage section is missing");
  assert.ok(!html.includes("NaN"), "the catalog view rendered a NaN");
  assert.ok(!html.includes("undefined"), "the catalog view rendered an undefined");
});

test("the catalog view survives a meter that is absent or null", async () => {
  const mod = await loadView();
  const { createElement } = await import("react");
  const { renderToStaticMarkup } = await import("react-dom/server");

  for (const meter of [null, undefined, {}, { meter: null }, { meter: {} }]) {
    assert.doesNotThrow(() => {
      renderToStaticMarkup(
        createElement(mod.CatalogView, { company: REAL_COMPANY, meter }),
      );
    }, `the catalog tab crashed on meter=${JSON.stringify(meter ?? null)}`);
  }
});
