/**
 * A CUSTOMER CAN CREATE A BOT, AND CAN EDIT THE WHOLE OF ONE.
 *
 * The customer asked: "why cant I edit bots and create new ones like I
 * was before". And, after the dashboard went blank:
 *
 *   "You cant just be removing or disabling things on a whim, the
 *    consistency needs to be maintained... both functionality or any
 *    other kind of functionality that was previously there was not
 *    present"
 *
 * What was true:
 *
 *   * the control plane has answered `POST /api/v2/bots` and
 *     `PATCH /api/v2/bots/{id}` since v2.0;
 *   * the dashboard's client has had `createBot` since then too -- but
 *     NO COMPONENT EVER CALLED IT, so a customer could not create a Bot
 *     at all;
 *   * the edit form offered ONE field (the system prompt) out of the
 *     nine the API accepts.
 *
 * So the capability was never removed; it was never REACHABLE. These
 * tests hold the restored surface to the control plane's own list: every
 * field the API accepts has to be in the form, and the create has to
 * exist.
 */
import { test } from "node:test";
import assert from "node:assert/strict";
import { mkdtempSync, rmSync, readFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import esbuild from "esbuild";

const HERE = dirname(fileURLToPath(import.meta.url));
const DASHBOARD = resolve(HERE, "..");

/** The fields `PATCH /api/v2/bots/{id}` accepts (control-plane/app/v2_api.py). */
const API_EDITABLE_FIELDS = [
  "name",
  "tagline",
  "sector",
  "kind",
  "system_prompt",
  "thinking_mode_override",
  "persona",
  "max_cost_usd_per_run",
  "model_chain",
  "capabilities",
  "guardrails",
];

/** The fields the form covers, and so the fields the customer can change. */
const FORM_FIELDS = [
  "name",
  "tagline",
  "sector",
  "kind",
  "persona",
  "capabilities",
  "guardrails",
  "system_prompt",
  "thinking_mode_override",
  "model_chain",
  "max_cost_usd_per_run",
];

async function loadView(): Promise<any> {
  const dir = mkdtempSync(join(DASHBOARD, "tests", ".bots-"));
  const outfile = join(dir, "view.mjs");
  try {
    await esbuild.build({
      entryPoints: [join(DASHBOARD, "src", "v2", "views", "BotsView.tsx")],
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

// ---- the rule -------------------------------------------------------------

test("the edit covers every field the customer can change", async () => {
  const mod = await loadView();
  assert.equal(typeof mod.draftToPatch, "function",
    "the view must expose the patch it sends");
  const fields = Array.isArray(mod.BOT_EDITABLE_FIELDS)
    ? mod.BOT_EDITABLE_FIELDS
    : [];
  for (const field of FORM_FIELDS) {
    assert.ok(fields.includes(field),
      `the edit does not cover ${field}, so the customer cannot change it`);
  }
});

test("the patch carries what the form collected", async () => {
  const mod = await loadView();
  const patch = mod.draftToPatch({
    name: "  The Specialist  ",
    tagline: "One line.",
    sector: "engineering",
    kind: "worker",
    persona: "Who I am.",
    capabilities: "reasoning\ntool",
    guardrails: "never fabricate a path",
    system_prompt: "You are the specialist.",
    thinking_mode_override: "always",
    model_chain: "MiniMax-M3.1-Flash\nminimax-M3 always",
    max_cost_usd_per_run: "2.50",
  });
  assert.equal(patch.name, "The Specialist", "the name is not trimmed");
  assert.equal(patch.sector, "engineering");
  assert.equal(patch.persona, "Who I am.");
  assert.deepEqual(patch.capabilities, ["reasoning", "tool"],
    "the capabilities are not a list");
  assert.deepEqual(patch.guardrails, ["never fabricate a path"],
    "the guardrails are not a list");
  assert.equal(patch.system_prompt, "You are the specialist.");
  assert.equal(patch.thinking_mode_override, "always");
  assert.deepEqual(patch.model_chain, [
    { model_id: "MiniMax-M3.1-Flash" },
    { model_id: "minimax-M3", prefer: "always" },
  ], "the model chain did not survive the form");
  assert.equal(patch.max_cost_usd_per_run, 2.5);
});

test("a bot reads back into the form", async () => {
  const mod = await loadView();
  const draft = mod.botToDraft({
    id: "b1",
    name: "The Writer",
    tagline: "Writes things.",
    sector: "content",
    kind: "worker",
    persona: "A careful writer.",
    capabilities: ["reasoning"],
    guardrails: ["never ship a rejected file"],
    system_prompt: "You write.",
    thinking_mode_override: "auto",
  });
  assert.equal(draft.name, "The Writer");
  assert.equal(draft.capabilities, "reasoning",
    "the list is not read back as one-per-line");
  assert.equal(draft.guardrails, "never ship a rejected file");
});

test("a bot whose guardrails arrive as a string does not take the page down", async () => {
  // The deployed product sends `guardrails` as a STRING on one of its
  // twelve Bots ("Never fabricate a claim."). The card called `.join()`
  // and `.map()` on it, and a string has neither: opening that Bot threw
  // and took the list with it.
  const mod = await loadView();
  const bot = {
    id: "b2",
    name: "Build Crew",
    guardrails: "Never fabricate a claim.",
    capabilities: [],
  };
  let draft: any = null;
  assert.doesNotThrow(
    () => { draft = mod.botToDraft(bot); },
    "reading a Bot whose guardrails are a string threw",
  );
  assert.equal(draft.guardrails, "Never fabricate a claim.",
    "the guardrail was not read back into the form");
});

test("there is one reader for guardrails, and it reads only what is a guardrail", async () => {
  const mod = await loadView();
  assert.equal(typeof mod.guardrailList, "function",
    "the view exposes no guardrail reader, so every call site reads the payload itself");
  assert.deepEqual(mod.guardrailList({ guardrails: ["a", "  b  ", ""] }), ["a", "b"]);
  assert.deepEqual(mod.guardrailList({ guardrails: "Never fabricate a claim." }),
    ["Never fabricate a claim."]);
  assert.deepEqual(mod.guardrailList({ guardrails: "one\ntwo" }), ["one", "two"]);
  assert.deepEqual(mod.guardrailList({ guardrails: null }), []);
  assert.deepEqual(mod.guardrailList({}), []);
  assert.deepEqual(mod.guardrailList({ guardrails: { a: 1 } }), [],
    "a mapping's keys were read as guardrails");
});

test("the card reads its guardrails through that one reader", () => {
  const source = readFileSync(
    join(DASHBOARD, "src", "v2", "views", "BotsView.tsx"), "utf8");
  assert.ok(!/const guardrails = bot\.guardrails \|\| \[\]/.test(source),
    "the card still reads the raw field and maps it");
  assert.ok(/guardrailList\(bot\)/.test(source),
    "the card does not read its guardrails through the one reader");
});

test("the view offers the create, and calls the API that creates", () => {
  const source = readFileSync(
    join(DASHBOARD, "src", "v2", "views", "BotsView.tsx"), "utf8");
  assert.ok(source.includes("New bot"),
    "there is no way to create a bot");
  assert.ok(source.includes("api.createBot"),
    "the create button does not call the API that creates a bot");
  assert.ok(source.includes("api.patchBot"),
    "the edit does not call the API that edits a bot");
});

test("every field the API accepts is either in the form or knowingly left", () => {
  const source = readFileSync(
    join(DASHBOARD, "src", "v2", "views", "BotsView.tsx"), "utf8");
  // The two the form does not cover are set elsewhere on purpose: the
  // model chain comes from the bot's own defaults, and the cost cap is
  // an operator setting. They must not be silently dropped, so the view
  // has to mention them.
  for (const field of ["model_chain", "max_cost_usd_per_run"]) {
    assert.ok(source.includes(field),
      `${field} is accepted by the API and is nowhere in the view`);
  }
  for (const field of API_EDITABLE_FIELDS) {
    if (field === "model_chain" || field === "max_cost_usd_per_run") continue;
    assert.ok(source.includes(field),
      `the API accepts ${field} and the view never mentions it`);
  }
});
