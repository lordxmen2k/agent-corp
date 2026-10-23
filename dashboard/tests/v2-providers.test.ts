/**
 * The provider surface, as the panel shows it.
 *
 * The rules live in `src/v2/lib/providers.ts` and hold no React, so
 * they can be tested on their own -- the house style of this
 * dashboard's tests.
 *
 * What is being pinned down here is not the drawing but the FACTS:
 *
 *  * a provider with no key at all is the dangerous state, and it is
 *    flagged;
 *  * `any_provider_ready: false` is loud;
 *  * a failed read (404, 401, no answer at all) says what happened
 *    and invents no providers;
 *  * a payload with missing fields does not take the panel down.
 */
import { test } from "node:test";
import assert from "node:assert/strict";
import {
  providerRow,
  providersFailure,
  summarizeProviders,
} from "../src/v2/lib/providers.ts";

/** A payload with one healthy provider. */
function healthy() {
  return {
    providers: [
      {
        provider: "minimax",
        platform_key: true,
        companies: 1,
        models: [{ model_id: "MiniMax-M3", capability: "reasoning", enabled: true }],
        companies_with_key: ["cd08aa95e7e7"],
      },
    ],
    any_provider_ready: true,
  };
}

// ---- the provider surface -------------------------------------------------

test("a provider with the platform key is ready", () => {
  const view = summarizeProviders(healthy());
  assert.equal(view.rows.length, 1);
  const row = view.rows[0];
  assert.equal(row.provider, "minimax");
  assert.equal(row.platformKey, true);
  assert.equal(row.status, "ready");
  assert.equal(row.blocked, false);
  assert.equal(row.hasKey, true);
  assert.equal(row.keyLabel, "platform key present");
  assert.equal(row.companies, 1);
  assert.equal(row.companiesWithKey, 1);
  assert.equal(view.anyReady, true);
  assert.equal(view.alarm, null);
});

test("the models in use are shown with their capability", () => {
  const row = providerRow({
    provider: "openai",
    platform_key: true,
    models: [
      { model_id: "gpt-5", capability: "reasoning", enabled: true },
      { model_id: "gpt-5-mini", capability: "reasoning", enabled: false },
    ],
  });
  assert.equal(row.models.length, 2);
  assert.equal(row.models[0].model_id, "gpt-5");
  assert.equal(row.models[0].capability, "reasoning");
  assert.equal(row.models[0].enabled, true);
  assert.equal(row.models[1].enabled, false);
  assert.equal(row.enabledModels, 1);
});

test("a provider with no key at all is flagged: a job cannot start on it", () => {
  const row = providerRow({
    provider: "anthropic",
    platform_key: false,
    companies: 2,
    models: [{ model_id: "claude-opus-4", capability: "reasoning", enabled: true }],
    companies_with_key: [],
  });
  assert.equal(row.hasKey, false);
  assert.equal(row.blocked, true);
  assert.equal(row.status, "no-key");
  assert.equal(row.statusLabel, "no key");
  assert.equal(row.keyLabel, "no platform key");
  assert.match(row.note, /cannot start/);
});

test("a provider with only company keys is usable, and says the platform key is missing", () => {
  const row = providerRow({
    provider: "google",
    platform_key: false,
    companies: 3,
    models: [],
    companies_with_key: ["c1", "c2"],
  });
  assert.equal(row.hasKey, true);
  assert.equal(row.blocked, false);
  assert.equal(row.status, "company-only");
  assert.equal(row.companiesWithKey, 2);
  assert.match(row.note, /No platform key/);
});

test("a missing platform_key is NOT a key", () => {
  const row = providerRow({ provider: "minimax" });
  assert.equal(row.platformKey, false);
  assert.equal(row.hasKey, false);
  assert.equal(row.blocked, true);
});

// ---- the loud warning -----------------------------------------------------

test("any_provider_ready false is loud: no provider can run a job", () => {
  const view = summarizeProviders({
    providers: [
      {
        provider: "minimax",
        platform_key: false,
        companies: 1,
        models: [],
        companies_with_key: [],
      },
    ],
    any_provider_ready: false,
  });
  assert.equal(view.anyReady, false);
  assert.ok(view.alarm, "there must be a banner when no provider can run a job");
  assert.match(view.alarm!.title, /No provider can run a job/i);
  assert.match(view.alarm!.message, /missing a key/);
  // The provider that is blocked is still listed, and still flagged.
  assert.equal(view.rows.length, 1);
  assert.equal(view.rows[0].blocked, true);
});

test("any_provider_ready true and a provider with a key is quiet", () => {
  const view = summarizeProviders(healthy());
  assert.equal(view.alarm, null);
  assert.equal(view.disagreement, false);
});

test("the control plane's flag and its own list are compared, and a disagreement is said out loud", () => {
  const view = summarizeProviders({
    providers: [
      { provider: "minimax", platform_key: false, companies: 0, models: [], companies_with_key: [] },
    ],
    any_provider_ready: true,
  });
  assert.equal(view.disagreement, true);
});

test("no providers at all is not the same as every provider being ready", () => {
  const view = summarizeProviders({ providers: [], any_provider_ready: false });
  assert.equal(view.total, 0);
  assert.equal(view.anyReady, false);
  assert.ok(view.alarm);
  assert.match(view.alarm!.message, /no providers/i);
});

test("the banner never contradicts the list it sits above", () => {
  // The control plane says nothing is ready, but one provider holds a
  // key. The banner must not say "every provider is missing a key".
  const view = summarizeProviders({
    providers: [
      {
        provider: "minimax",
        platform_key: true,
        companies: 1,
        models: [],
        companies_with_key: [],
      },
    ],
    any_provider_ready: false,
  });
  assert.ok(view.alarm);
  assert.doesNotMatch(view.alarm!.message, /Every provider is missing a key/);
  assert.match(view.alarm!.message, /hold a key/);
  assert.equal(view.disagreement, true);
});

// ---- the failed read ------------------------------------------------------

test("a 404 says the endpoint is not published, and invents no providers", () => {
  const failure = providersFailure(404, "Not Found");
  assert.match(failure.title, /does not publish/i);
  assert.match(failure.message, /404/);
  assert.match(failure.message, /unknown/i);
  // The panel shows no provider rows at all when the read failed.
  const view = summarizeProviders(undefined);
  assert.equal(view.rows.length, 0);
  assert.equal(view.total, 0);
});

test("a 401 says the API needs a key", () => {
  const failure = providersFailure(401, "this API needs an API key. Set one and retry.");
  assert.match(failure.title, /API key/i);
  assert.match(failure.message, /API key/i);
});

test("a network failure says the control plane did not answer", () => {
  const failure = providersFailure(null, "Failed to fetch");
  assert.match(failure.title, /did not answer/i);
  assert.match(failure.message, /unknown/i);
});

test("any other status is reported with the server's own words", () => {
  const failure = providersFailure(500, "the database is on fire");
  assert.match(failure.title, /500/);
  assert.match(failure.message, /the database is on fire/);
});

// ---- the shape of the payload --------------------------------------------

test("a payload with missing optional fields does not take the panel down", () => {
  const view = summarizeProviders({
    providers: [
      { provider: "minimax" },
      {},
      { provider: "openai", platform_key: true, models: "not a list", companies: "two" },
    ],
  });
  assert.equal(view.rows.length, 3);
  assert.equal(view.rows[0].companies, 0);
  assert.equal(view.rows[0].companiesWithKey, 0);
  assert.deepEqual(view.rows[0].models, []);
  assert.equal(view.rows[1].provider, "unknown provider");
  assert.equal(view.rows[1].blocked, true);
  assert.equal(view.rows[2].models.length, 0);
  assert.equal(view.rows[2].companies, 0);
  assert.equal(view.rows[2].blocked, false);
});

test("a malformed payload does not take the panel down either", () => {
  for (const bad of [null, undefined, "nonsense", 42, [], { providers: "nope" }]) {
    const view = summarizeProviders(bad);
    assert.equal(view.rows.length, 0);
    assert.equal(view.total, 0);
  }
});

test("a model without an id is dropped rather than drawn blank", () => {
  const row = providerRow({
    provider: "minimax",
    platform_key: true,
    models: [{ capability: "reasoning" }, { model_id: "  " }, { model_id: "MiniMax-M3" }],
  });
  assert.equal(row.models.length, 1);
  assert.equal(row.models[0].model_id, "MiniMax-M3");
});
