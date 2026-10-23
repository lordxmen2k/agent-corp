/**
 * THE PANEL SHOWS WHAT WAS NOT MEASURED.
 *
 * A criterion the brief said nothing about is a perfect 1.0 for no
 * reason. A product job's brief is prose, so its rubric brief
 * declares very little, and the panel used to show six perfect bars
 * with no way to tell a perfect measurement from five empty ones.
 *
 * The rule these tests protect: a criterion with a note shows the
 * note, under its bar, in the muted style the panel already uses for
 * secondary text -- and a criterion with no note looks exactly as it
 * always did.
 *
 * The panel is a React component, so it is rendered to static markup
 * with react-dom/server -- no browser, no DOM. The component is
 * bundled with esbuild (vite's own bundler, already installed) so the
 * TSX can be loaded from Node.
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

/** The wording the rubric uses for a criterion the brief said nothing
 * about. */
const NOTHING = "the brief asked for nothing";

/**
 * Load the score panel.
 *
 * The TSX is bundled with esbuild into a file next to the tests, so
 * that "react" still resolves from dashboard/node_modules.
 */
async function loadPanel(): Promise<any> {
  const dir = mkdtempSync(join(DASHBOARD, "tests", ".panel-"));
  const outfile = join(dir, "panel.mjs");
  try {
    await esbuild.build({
      entryPoints: [join(DASHBOARD, "src", "v2", "components", "ScorePanel.tsx")],
      bundle: true,
      format: "esm",
      platform: "node",
      jsx: "automatic",
      outfile,
      external: ["react", "react-dom", "react/jsx-runtime"],
      logLevel: "silent",
    });
    return await import(pathToFileURL(outfile).href);
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
}

/** The criteria of a job whose brief stated nothing but the file name. */
function emptyCriteria() {
  return [
    { name: "contract", score: 1, max: 1, note: "" },
    { name: "structure", score: 1, max: 1, note: NOTHING },
    { name: "substance", score: 1, max: 1, note: NOTHING },
    { name: "fidelity", score: 1, max: 1, note: NOTHING },
    { name: "completeness", score: 1, max: 1, note: NOTHING },
    { name: "constraints", score: 1, max: 1, note: NOTHING },
  ];
}

test("a criterion with a note shows the note under it", async () => {
  const panel = await loadPanel();
  const markup = renderToStaticMarkup(
    React.createElement(panel.ScoreCriteria, { criteria: emptyCriteria() }),
  );
  assert.ok(markup.includes(NOTHING), "the note must be on the page");
  // Five of the six criteria have one, and all five say the same thing.
  assert.equal(markup.split(NOTHING).length - 1, 5);
  // The criterion that WAS measured is still there, with its number.
  assert.ok(markup.includes("contract"));
  assert.ok(markup.includes("1.00 / 1.00"));
});

test("the note is in the muted style the panel uses for secondary text", async () => {
  const panel = await loadPanel();
  const markup = renderToStaticMarkup(
    React.createElement(panel.ScoreCriteria, { criteria: emptyCriteria() }),
  );
  // The note is secondary text: small, dim, and allowed to wrap.
  assert.ok(
    markup.includes("text-[11px] text-text-dim"),
    "the note must be drawn in the muted secondary style",
  );
});

test("a criterion with no note looks exactly as it always did", async () => {
  const panel = await loadPanel();
  const markup = renderToStaticMarkup(
    React.createElement(panel.ScoreCriteria, {
      criteria: [{ name: "contract", score: 1, max: 1, note: "" }],
    }),
  );
  assert.ok(markup.includes("contract"), "the criterion is still there");
  assert.ok(markup.includes("1.00 / 1.00"), "its number is still there");
  // No empty note: nothing is drawn for a criterion with nothing to say.
  assert.ok(!markup.includes("<div class=\"text-[11px] text-text-dim mt-0.5"),
            "an empty note must not be drawn");
});

test("a brief that said everything has no notes at all", async () => {
  const panel = await loadPanel();
  const markup = renderToStaticMarkup(
    React.createElement(panel.ScoreCriteria, {
      criteria: [
        { name: "contract", score: 1, max: 1, note: "" },
        { name: "structure", score: 1, max: 1, note: "" },
        { name: "substance", score: 1, max: 1, note: "" },
        { name: "fidelity", score: 1, max: 1, note: "" },
        { name: "completeness", score: 1, max: 1, note: "" },
        { name: "constraints", score: 1, max: 1, note: "" },
      ],
    }),
  );
  assert.ok(!markup.includes(NOTHING), "nothing to say, nothing said");
  // And the criteria are all still there.
  for (const name of ["contract", "structure", "substance", "fidelity",
                      "completeness", "constraints"]) {
    assert.ok(markup.includes(name), `${name} must be there`);
  }
});

test("a criterion with no note key at all is drawn the same way", async () => {
  // The server may add the note and may not: an older response has no
  // "note" key, and it must draw exactly like a response with an empty
  // one.
  const panel = await loadPanel();
  const markup = renderToStaticMarkup(
    React.createElement(panel.ScoreCriteria, {
      criteria: [{ name: "contract", score: 0.5, max: 1 }],
    }),
  );
  assert.ok(markup.includes("contract"));
  assert.ok(markup.includes("0.50 / 1.00"));
  assert.ok(!markup.includes(NOTHING));
});
