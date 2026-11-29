/**
 * The connections surface, as the panel shows it.
 *
 * The rules live in `src/v2/lib/connections.ts` and hold no React, so
 * they can be tested on their own -- the house style of this
 * dashboard's tests.
 *
 * What is being pinned down here is not the drawing but the FACTS:
 *
 *  * a connection that is enabled but holds no key is the dangerous
 *    state, and it is flagged;
 *  * a connection the operator switched off is NOT an error;
 *  * a connection with a key but no base url is a third thing again,
 *    and is not confused with either of the other two;
 *  * when no enabled connection holds a key, the alarm says so in
 *    words;
 *  * a failed read (404, 401, no answer at all) says what happened and
 *    invents no connections;
 *  * a payload with missing fields does not take the panel down.
 */
import { test } from "node:test";
import assert from "node:assert/strict";
import { mkdtempSync, rmSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import esbuild from "esbuild";
import React from "react";
import ReactDOMServer from "react-dom/server";
import {
  connectionFailure,
  connectionRow,
  connectionStatusLabel,
  connectionTestVerdict,
  summarizeConnections,
  validateConnection,
} from "../src/v2/lib/connections.ts";
// v2.2.355: the rule for the body of a connection change is read through
// the NAMESPACE on purpose. A named import of a rule that a tree does
// not have would fail the BUILD -- and a build failure is not an
// assertion, so the test could not say what is missing.
import * as connectionsRules from "../src/v2/lib/connections.ts";
import { api } from "../src/v2/lib/api.ts";

const HERE = dirname(fileURLToPath(import.meta.url));
const DASHBOARD = resolve(HERE, "..");
const { renderToStaticMarkup } = ReactDOMServer;

/** A connection, as the control plane publishes it. */
function conn(over: Record<string, unknown> = {}) {
  return {
    provider: "minimax",
    label: "MiniMax",
    kind: "minimax",
    base_url: "https://api.minimax.chat/v1",
    enabled: true,
    key_present: true,
    key_source: "stored",
    key_hint: "abcd...wxyz",
    env_key: "MINIMAX_API_KEY",
    env_base_url: "MINIMAX_BASE_URL",
    probe_model: "MiniMax-M3",
    builtin: true,
    updated_at: 1700000000,
    ...over,
  };
}

// ---- the four statuses ----------------------------------------------------

test("a connection with a key in force and a base url is ready", () => {
  const view = summarizeConnections({ connections: [conn()], apply: "next company start" });
  assert.equal(view.rows.length, 1);
  const row = view.rows[0];
  assert.equal(row.provider, "minimax");
  assert.equal(row.status, "ready");
  assert.equal(row.statusLabel, "ready");
  assert.equal(row.key_present, true);
  assert.equal(view.anyKeyInForce, true);
  assert.equal(view.runnable, 1);
  assert.equal(view.alarm, null);
});

test("an enabled connection with no key in force is the dangerous state", () => {
  const view = summarizeConnections({
    connections: [conn({ key_present: false, key_source: "none", key_hint: "" })],
  });
  const row = view.rows[0];
  assert.equal(row.status, "no-key");
  assert.equal(row.statusLabel, "no key");
  assert.match(row.note, /cannot start/);
  assert.ok(view.alarm, "nothing can run, so the banner must be there");
  assert.match(view.alarm!.title, /No connection can run a job/i);
});

test("a connection the operator switched off is disabled, not broken", () => {
  const view = summarizeConnections({ connections: [conn({ enabled: false })] });
  const row = view.rows[0];
  assert.equal(row.status, "disabled");
  assert.equal(row.statusLabel, "disabled");
  assert.match(row.note, /Switched off/);
  // It is not an error, but nothing can run either, and the banner
  // says so in those words.
  assert.ok(view.alarm);
  assert.match(view.alarm!.message, /switched off/i);
});

test("an enabled, keyed connection with no base url is incomplete", () => {
  const view = summarizeConnections({ connections: [conn({ base_url: "" })] });
  const row = view.rows[0];
  assert.equal(row.status, "incomplete");
  assert.equal(row.statusLabel, "no base url");
  assert.match(row.note, /nowhere to send/);
});

test("the server's order is kept, so the built-ins come first", () => {
  const view = summarizeConnections({
    connections: [conn(), conn({ provider: "acme", label: "Acme", builtin: false })],
  });
  assert.equal(view.rows[0].provider, "minimax");
  assert.equal(view.rows[1].provider, "acme");
  assert.equal(view.rows[0].builtin, true);
  assert.equal(view.rows[1].builtin, false);
});

// ---- the loud warning -----------------------------------------------------

test("the alarm fires when no enabled connection has a key in force", () => {
  const view = summarizeConnections({
    connections: [
      conn({ key_present: false, key_source: "none" }),
      conn({ provider: "custom", key_present: false, key_source: "none" }),
    ],
  });
  assert.equal(view.anyKeyInForce, false);
  assert.ok(view.alarm, "there must be a banner when nothing can run");
  assert.match(view.alarm!.message, /No enabled connection has a key/);
});

test("the alarm does not fire when an enabled connection holds a key", () => {
  const view = summarizeConnections({ connections: [conn()] });
  assert.equal(view.anyKeyInForce, true);
  assert.equal(view.alarm, null);
});

test("a disabled connection with a key does not hold the alarm off", () => {
  // The operator switched it off, so it is not a way to run a job.
  const view = summarizeConnections({
    connections: [conn({ enabled: false }), conn({ provider: "custom", key_present: false, key_source: "none" })],
  });
  assert.equal(view.anyKeyInForce, false);
  assert.ok(view.alarm);
});

test("no connections at all is not the same as every connection being ready", () => {
  const view = summarizeConnections({ connections: [] });
  assert.equal(view.total, 0);
  assert.equal(view.rows.length, 0);
  assert.ok(view.alarm);
  assert.match(view.alarm!.message, /published no connections/i);
});

test("the banner never contradicts the list it sits above", () => {
  // One connection holds a key, but it is switched off. The banner
  // must not say "every connection is missing a key", and it must not
  // count the switched-off one as a way to run a job.
  const view = summarizeConnections({
    connections: [conn({ enabled: false }), conn({ provider: "custom", key_present: false, key_source: "none" })],
  });
  assert.ok(view.alarm);
  assert.doesNotMatch(view.alarm!.message, /every connection is missing a key/i);
  assert.match(view.alarm!.message, /No enabled connection has a key/i);
});

// ---- the labels -----------------------------------------------------------

test("every status has its own label", () => {
  assert.equal(connectionStatusLabel("ready"), "ready");
  assert.equal(connectionStatusLabel("no-key"), "no key");
  assert.equal(connectionStatusLabel("disabled"), "disabled");
  assert.equal(connectionStatusLabel("incomplete"), "no base url");
});

test("a row can be asked for its own label", () => {
  const row = connectionRow(conn({ key_present: false, key_source: "none" }));
  assert.equal(row.status, "no-key");
  assert.equal(connectionStatusLabel(row), "no key");
});

// ---- when a change takes effect -------------------------------------------

test("the view carries the control plane's own words about when a change applies", () => {
  const view = summarizeConnections({ connections: [conn()], apply: "next company start" });
  assert.equal(view.apply, "next company start");
  assert.match(view.applyNote, /next company start/);
  // A running company keeps the connection it started with.
  assert.match(view.applyNote, /already running/i);
});

test("a control plane that says nothing about it still gets an honest note", () => {
  const view = summarizeConnections({ connections: [conn()] });
  assert.equal(view.apply, "next company start");
  assert.match(view.applyNote, /kernel reads its provider credentials/i);
});

// ---- the failed read ------------------------------------------------------

test("a 404, a 401 and a network failure each get their own message", () => {
  const notFound = connectionFailure(404, "Not Found");
  const unauthorized = connectionFailure(401, "this API needs an API key.");
  const offline = connectionFailure(null, "Failed to fetch");

  assert.match(notFound.title, /does not publish/i);
  assert.match(notFound.message, /404/);
  assert.match(unauthorized.title, /API key/i);
  assert.match(offline.title, /did not answer/i);

  // Three different facts, three different messages.
  assert.notEqual(notFound.message, unauthorized.message);
  assert.notEqual(notFound.message, offline.message);
  assert.notEqual(unauthorized.message, offline.message);
});

test("a failed read is never drawn as an empty list", () => {
  const offline = connectionFailure(null, "Failed to fetch");
  assert.match(offline.message, /unknown/i);
  assert.doesNotMatch(offline.message, /published no connections/i);
  assert.match(connectionFailure(404, "Not Found").message, /not a list of zero connections/i);
});

test("any other status is reported with the server's own words", () => {
  const failure = connectionFailure(500, "the control plane is on fire");
  assert.match(failure.title, /500/);
  assert.match(failure.message, /the control plane is on fire/);
});

// ---- the client-side rules ------------------------------------------------

test("a bad provider name is refused", () => {
  const v = validateConnection({
    provider: "Acme Corp",
    kind: "openai_compatible",
    base_url: "https://api.acme.test/v1",
  });
  assert.equal(v.ok, false);
  assert.match(v.errors.join(" "), /name must start/i);
});

test("an enabled connection with no base url is refused", () => {
  const v = validateConnection({ provider: "acme", kind: "openai_compatible" });
  assert.equal(v.ok, false);
  assert.match(v.errors.join(" "), /base url/);
});

test("an empty key is refused", () => {
  const v = validateConnection({
    provider: "acme",
    kind: "openai_compatible",
    base_url: "https://api.acme.test/v1",
    key: "   ",
  });
  assert.equal(v.ok, false);
  assert.match(v.errors.join(" "), /key cannot be empty/i);
});

test("a good connection passes", () => {
  const v = validateConnection({
    provider: "acme",
    kind: "openai_compatible",
    base_url: "https://api.acme.test/v1",
    key: "sk-test",
  });
  assert.equal(v.ok, true);
  assert.deepEqual(v.errors, []);
});

test("a connection that is switched off needs no base url", () => {
  const v = validateConnection({ provider: "acme", kind: "openai_compatible", enabled: false });
  assert.equal(v.ok, true);
});

test("the MiniMax connection may use the base url from the environment", () => {
  const v = validateConnection({ provider: "minimax", kind: "minimax" });
  assert.equal(v.ok, true);
});

// ---- the shape of the payload ---------------------------------------------

test("a payload with missing optional fields does not take the panel down", () => {
  const view = summarizeConnections({
    connections: [{ provider: "acme" }, {}, { provider: "x", key_source: "stored" }],
  });
  assert.equal(view.rows.length, 3);
  assert.equal(view.rows[0].status, "no-key");
  assert.equal(view.rows[1].provider, "unknown connection");
  assert.equal(view.rows[2].key_present, true);
  assert.equal(view.rows[2].status, "incomplete");
});

test("a malformed payload does not take the panel down either", () => {
  for (const bad of [null, undefined, "nonsense", 42, [], { connections: "nope" }]) {
    const view = summarizeConnections(bad);
    assert.equal(view.rows.length, 0);
    assert.equal(view.total, 0);
  }
});

test("a key the control plane did not place says so, rather than guessing", () => {
  const row = connectionRow(conn({ key_source: "somewhere-else", key_present: true }));
  assert.equal(row.key_source, "unknown");
  assert.match(row.keyLabel, /source unknown/i);
});

// ---- the client -----------------------------------------------------------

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

test("the connections surface is the control plane's", async () => {
  await withFetch(
    (url) => {
      assert.equal(url, "/api/v2/connections");
      return {
        status: 200,
        body: JSON.stringify({ connections: [conn()], apply: "next company start" }),
      };
    },
    async () => {
      const r = await api.connections();
      assert.equal(r.connections.length, 1);
      assert.equal(r.connections[0].provider, "minimax");
      assert.equal(r.connections[0].key_source, "stored");
      assert.equal(r.apply, "next company start");
    },
  );
});

test("a key is written with PUT, and the server sends back a hint and not the key", async () => {
  await withFetch(
    (url, init) => {
      assert.equal(url, "/api/v2/connections/minimax/key");
      assert.equal(init?.method, "PUT");
      assert.deepEqual(JSON.parse(String(init?.body || "{}")), { key: "sk-test" });
      return {
        status: 200,
        body: JSON.stringify(conn({ key_hint: "sk-t...test" })),
      };
    },
    async () => {
      const c = await api.setConnectionKey("minimax", "sk-test");
      assert.equal(c.key_hint, "sk-t...test");
    },
  );
});

test("a test asks the provider, and its answer is what comes back", async () => {
  await withFetch(
    (url, init) => {
      assert.equal(url, "/api/v2/connections/custom/test");
      assert.equal(init?.method, "POST");
      return {
        status: 200,
        body: JSON.stringify({ ok: false, status: 401, detail: "invalid api key", latency_ms: 42 }),
      };
    },
    async () => {
      const r = await api.testConnection("custom");
      assert.equal(r.ok, false);
      assert.equal(r.status, 401);
      assert.equal(r.detail, "invalid api key");
      assert.equal(r.latency_ms, 42);
    },
  );
});

test("removing a connection is a DELETE on that provider", async () => {
  await withFetch(
    (url, init) => {
      assert.equal(url, "/api/v2/connections/acme");
      assert.equal(init?.method, "DELETE");
      return { status: 200, body: JSON.stringify({ deleted: "acme" }) };
    },
    async () => {
      const r = await api.deleteConnection("acme");
      assert.equal(r.deleted, "acme");
    },
  );
});

// ---- the patch the operator sends -----------------------------------------

test("the patch carries the model the connection serves", () => {
  // v2.2.355: the local wire is the chain's fallback, and the kernel asks
  // it for the model the operator NAMED. So the model is one of the
  // editable fields -- an operator whose local server has moved on must be
  // able to say what it serves, from this panel.
  const rule = (connectionsRules as Record<string, unknown>).connectionPatch;
  assert.equal(typeof rule, "function",
    "the panel has no rule for the body of a connection change");
  const patch = (rule as (draft: Record<string, unknown>) => Record<string, unknown>)({
    label: "Local LM Studio",
    base_url: "http://host.docker.internal:61888/v1",
    enabled: true,
    probe_model: "Ornith-1.5-9B-Q6_K.gguf",
  });
  assert.equal(patch.probe_model, "Ornith-1.5-9B-Q6_K.gguf");
  assert.equal(patch.base_url, "http://host.docker.internal:61888/v1");
  assert.equal(patch.enabled, true);
  assert.equal(patch.label, "Local LM Studio");
});

test("a connection with no model named says so, rather than inventing one", () => {
  // The kernel never guesses the model an operator's own server has
  // loaded: a link to a model nobody named is a link nobody asked for.
  const rule = (connectionsRules as Record<string, unknown>).connectionPatch;
  assert.equal(typeof rule, "function",
    "the panel has no rule for the body of a connection change");
  const patch = (rule as (draft: Record<string, unknown>) => Record<string, unknown>)({
    label: "MiniMax",
    base_url: "",
    enabled: true,
  });
  assert.equal(patch.probe_model, "");
});

test("a connection that is switched off is still saved as switched off", () => {
  const rule = (connectionsRules as Record<string, unknown>).connectionPatch;
  assert.equal(typeof rule, "function",
    "the panel has no rule for the body of a connection change");
  const patch = (rule as (draft: Record<string, unknown>) => Record<string, unknown>)({
    label: "Local",
    base_url: "http://local.test/v1",
    enabled: false,
    probe_model: "Ornith-1.5-9B-Q6_K.gguf",
  });
  assert.equal(patch.enabled, false);
});

// ---- the panel ------------------------------------------------------------

/**
 * Load the connections panel.
 *
 * The TSX is bundled with esbuild into a file next to the tests, so
 * that "react" still resolves from dashboard/node_modules. This is the
 * house pattern for testing a panel (see v2-score-panel-notes.test.ts).
 */
async function loadPanel(): Promise<any> {
  const dir = mkdtempSync(join(DASHBOARD, "tests", ".panel-"));
  const outfile = join(dir, "panel.mjs");
  try {
    await esbuild.build({
      entryPoints: [join(DASHBOARD, "src", "v2", "components", "ConnectionsPanel.tsx")],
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

test("the panel mounts and says what it is reading", async () => {
  const panel = await loadPanel();
  const markup = renderToStaticMarkup(React.createElement(panel.ConnectionsPanel));
  assert.match(markup, /Connections/);
  // Before the first answer there is a reading line, not an empty list.
  assert.match(markup, /Reading the connections surface/);
});

test("a test that was accepted and answered NOTHING is not a success", () => {
  // v2.2.157: a provider can take the request and return nothing. The
  // transport worked and the provider did not answer -- two facts, and
  // the panel must not draw the second one as the first.
  const refused = connectionTestVerdict({ ok: false });
  assert.equal(refused.tone, "refused");
  assert.match(refused.title, /refused/);

  const acceptedAndEmpty = connectionTestVerdict({ ok: true, answered: false });
  assert.equal(acceptedAndEmpty.tone, "empty");
  assert.match(acceptedAndEmpty.title, /NOTHING/);

  const answered = connectionTestVerdict({ ok: true, answered: true });
  assert.equal(answered.tone, "ok");
  assert.match(answered.title, /answered/);

  const pending = connectionTestVerdict({ pending: true });
  assert.equal(pending.tone, "pending");

  // An older control plane that does not send `answered` must not be
  // drawn as the empty case.
  const older = connectionTestVerdict({ ok: true });
  assert.equal(older.tone, "ok");
});
