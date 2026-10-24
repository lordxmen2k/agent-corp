/**
 * THE TEXT ARRIVES AS IT IS WRITTEN.
 *
 * The live work panel showed the crew and the conversation, but the
 * answer itself appeared only when the whole response landed: the
 * dashboard could not watch an agent write.
 *
 * The rule these tests protect: the text the kernel streamed reaches
 * the panel, for the agent that is writing it, and it is shown as it
 * stands -- not invented, not summarised.
 *
 * The panel is a React component, so it is rendered to static markup
 * with react-dom/server -- no browser, no DOM. The component is bundled
 * with esbuild (vite's own bundler, already installed) so the TSX can
 * be loaded from Node.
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

/**
 * Load the stream panel.
 *
 * The TSX is bundled with esbuild into a file next to the tests, so
 * that "react" still resolves from dashboard/node_modules.
 */
async function loadPanel(): Promise<any> {
  const dir = mkdtempSync(join(DASHBOARD, "tests", ".stream-"));
  const outfile = join(dir, "panel.mjs");
  try {
    await esbuild.build({
      entryPoints: [join(DASHBOARD, "src", "v2", "components", "StreamPanel.tsx")],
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

// ---- the text that was written --------------------------------------------

test("the text of the stream is the text that was written", async () => {
  const { streamText } = await loadPanel();
  assert.equal(
    streamText({ role: "Copywriter", text: "the half of an answer", model: "MiniMax-M3", at: 1, partial: true }),
    "the half of an answer",
  );
});

test("no stream is no text", async () => {
  const { streamText } = await loadPanel();
  assert.equal(streamText(null), "");
  assert.equal(streamText(undefined), "");
});

test("an answer that is still being written says so", async () => {
  const { isWriting } = await loadPanel();
  assert.equal(isWriting({ role: "Copywriter", text: "half", model: "m", at: 1, partial: true }), true);
  assert.equal(isWriting({ role: "Copywriter", text: "half", model: "m", at: 1, partial: false }), false);
  assert.equal(isWriting(null), false);
});

// ---- the panel -------------------------------------------------------------

test("the panel shows the text as it stands", async () => {
  const { StreamPanel } = await loadPanel();
  const markup = renderToStaticMarkup(
    React.createElement(StreamPanel, {
      stream: {
        role: "Copywriter",
        text: "the half of an answer",
        model: "MiniMax-M3",
        at: 1,
        partial: true,
      },
    }),
  );
  assert.match(markup, /the half of an answer/);
  assert.match(markup, /Copywriter/);
  assert.match(markup, /MiniMax-M3/);
  assert.match(markup, /writing/);
});

test("with nothing written, the panel shows nothing", async () => {
  const { StreamPanel } = await loadPanel();
  assert.equal(renderToStaticMarkup(React.createElement(StreamPanel, { stream: null })), "");
  assert.equal(
    renderToStaticMarkup(
      React.createElement(StreamPanel, {
        stream: { role: "Copywriter", text: "   ", model: "m", at: 1, partial: true },
      }),
    ),
    "",
  );
});

// ---- the trace route -------------------------------------------------------

test("the api client asks for the job's trace", async () => {
  const { api } = await import("../src/v2/lib/api.ts");
  const original = globalThis.fetch;
  const seen: string[] = [];
  globalThis.fetch = (async (input: RequestInfo | URL) => {
    seen.push(String(input));
    return new Response(JSON.stringify({ thread_id: "t1", spans: [] }), {
      status: 200,
      headers: { "Content-Type": "application/json" },
    });
  }) as typeof fetch;
  try {
    const trace = await api.threadTrace("t1");
    assert.deepEqual(trace.spans, []);
  } finally {
    globalThis.fetch = original;
  }
  assert.ok(
    seen.some((url) => url.includes("/api/v2/threads/t1/trace")),
    `the client did not ask for the trace: ${seen.join(", ")}`,
  );
});
