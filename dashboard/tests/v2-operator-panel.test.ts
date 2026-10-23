/**
 * THE BROWSER DOES NOT CARRY THE KEY; THE PANEL SHOWS IT.
 *
 * The dashboard's own server sends the control plane's API key with
 * every /api call (nginx reads it out of the ONE secrets file at
 * start). So the browser has nothing to paste and nothing to keep, and
 * the Operator panel does not ASK for a key -- it READS the key back
 * from the control plane and shows it, so the operator can still copy
 * it to call the API by hand.
 *
 * A 401 is still a 401: when the control plane genuinely refuses a
 * call, the dashboard says so.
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
import { api, ApiError } from "../src/v2/lib/api.ts";
import esbuild from "esbuild";
import React from "react";
import ReactDOMServer from "react-dom/server";

const HERE = dirname(fileURLToPath(import.meta.url));
const DASHBOARD = resolve(HERE, "..");

const { renderToStaticMarkup } = ReactDOMServer;

/** A key that looks like a real one and is NOT one. */
const KEY = "a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4e5f6";

type Fake = { status: number; body: string; statusText?: string };

/** Replace fetch for the duration of one call. */
async function withFetch(
  handler: (url: string, init: RequestInit | undefined) => Fake,
  run: () => Promise<void>,
): Promise<void> {
  const original = globalThis.fetch;
  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    const r = handler(String(input), init);
    return new Response(r.body, {
      status: r.status,
      statusText: r.statusText ?? "",
      headers: { "Content-Type": "application/json" },
    });
  }) as typeof fetch;
  try {
    await run();
  } finally {
    globalThis.fetch = original;
  }
}

/**
 * Load the Operator panel.
 *
 * The TSX is bundled with esbuild into a file next to the tests, so
 * that "react" still resolves from dashboard/node_modules.
 */
async function loadPanel(): Promise<any> {
  const dir = mkdtempSync(join(DASHBOARD, "tests", ".panel-"));
  const outfile = join(dir, "panel.mjs");
  try {
    await esbuild.build({
      entryPoints: [join(DASHBOARD, "src", "v2", "views", "OperatorView.tsx")],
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

// ---- the browser carries nothing ------------------------------------------

test("the API is called with NO key in the browser: the server supplies it", async () => {
  // No window at all: no sessionStorage, no key anywhere.
  delete (globalThis as unknown as { window?: unknown }).window;
  await withFetch(
    (url, init) => {
      assert.equal(url, "/api/v2/users/me");
      const headers = (init?.headers || {}) as Record<string, string>;
      assert.equal(
        headers["X-API-Key"],
        undefined,
        "the browser sends no key -- the dashboard's own server sends it",
      );
      return {
        status: 200,
        body: JSON.stringify({ id: "u1", display_name: "Operator" }),
      };
    },
    async () => {
      const me = await api.me();
      assert.equal(me.id, "u1");
      assert.equal(me.display_name, "Operator");
    },
  );
});

test("the panels read their data with no key in the browser", async () => {
  delete (globalThis as unknown as { window?: unknown }).window;
  await withFetch(
    (url) => {
      assert.equal(url, "/api/v2/bots");
      return { status: 200, body: JSON.stringify({ bots: [] }) };
    },
    async () => {
      const r = await api.listBots();
      assert.deepEqual(r.bots, []);
    },
  );
});

test("the operator panel can read the key back with no key in the browser", async () => {
  delete (globalThis as unknown as { window?: unknown }).window;
  await withFetch(
    (url) => {
      assert.equal(url, "/api/v2/auth/key");
      return {
        status: 200,
        body: JSON.stringify({ key: KEY, auth_required: true }),
      };
    },
    async () => {
      const s = await api.authKey();
      assert.equal(s.key, KEY);
      assert.equal(s.auth_required, true);
    },
  );
});

test("a refused call is still a refusal, and it says what is wrong", async () => {
  await withFetch(
    () => ({
      status: 401,
      statusText: "Unauthorized",
      body: JSON.stringify({ detail: "this API requires an API key." }),
    }),
    async () => {
      await assert.rejects(
        () => api.me(),
        (e: unknown) => {
          assert.ok(e instanceof ApiError);
          assert.equal((e as ApiError).status, 401);
          assert.match((e as ApiError).message, /API key/);
          return true;
        },
      );
    },
  );
});

// ---- the panel --------------------------------------------------------------

test("the operator panel shows the key it fetched", async () => {
  const panel = await loadPanel();
  const markup = renderToStaticMarkup(
    React.createElement(panel.OperatorView, {
      initialStatus: { key: KEY, auth_required: true },
    }),
  );
  assert.ok(markup.includes("API protection"), "the panel is there");
  assert.ok(markup.includes("Copy key"), "the operator can copy the key");
  assert.ok(markup.includes("Show"), "the operator can ask to see the key");
  // The key is masked until the operator asks for it: the tail is
  // there, the key itself is not.
  assert.ok(markup.includes(KEY.slice(-4)), "the tail of the key is shown");
  assert.ok(!markup.includes(KEY), "the key itself is not on the page yet");
});

test("the operator panel shows the key in full when it is revealed", async () => {
  const panel = await loadPanel();
  const markup = renderToStaticMarkup(
    React.createElement(panel.ApiProtectionCard, {
      status: { key: KEY, auth_required: true },
      loading: false,
      error: null,
      revealed: true,
      copied: false,
      copyError: null,
      onToggleReveal: () => {},
      onCopy: () => {},
    }),
  );
  assert.ok(markup.includes(KEY), "the key the control plane published is on the page");
});

test("the operator panel does not ask for a key", async () => {
  const panel = await loadPanel();
  const markup = renderToStaticMarkup(
    React.createElement(panel.OperatorView, {
      initialStatus: { key: KEY, auth_required: true },
    }),
  );
  // The old blocker is gone: nothing here asks the operator to paste a
  // key, because the dashboard's own server sends it.
  for (const gone of [
    "Set one and retry",
    "put the key in the panel below",
    "This dashboard's key",
  ]) {
    assert.ok(!markup.includes(gone), `"${gone}" must not be asked of the operator`);
  }
  // And the override for a remote control plane is still there.
  assert.ok(markup.includes("Use this key"));
});

test("an open API says so", async () => {
  const panel = await loadPanel();
  const markup = renderToStaticMarkup(
    React.createElement(panel.ApiProtectionCard, {
      status: { key: "", auth_required: false },
      loading: false,
      error: null,
      revealed: false,
      copied: false,
      copyError: null,
      onToggleReveal: () => {},
      onCopy: () => {},
    }),
  );
  assert.ok(markup.includes("not protected"));
  assert.ok(markup.includes("The API is not protected"));
});
