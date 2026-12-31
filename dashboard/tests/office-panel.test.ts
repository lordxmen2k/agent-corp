/**
 * THE HTML AROUND THE CANVAS.
 *
 * The arrows and the card carry no three.js, so they render under
 * renderToStaticMarkup and are testable without a browser. They are the
 * whole office when WebGL is unavailable, which is why the fallback is a
 * separate exported component rather than a branch inside the canvas.
 *
 * The card describes the AGENT THE OPERATOR HAS SELECTED, and it says
 * what the record says: the Bot's own name, tagline, persona, sector and
 * status, when it last did something, and the models it will try. It
 * invents nothing -- a Bot has no task, so no task is shown.
 */
import { test } from "node:test";
import assert from "node:assert/strict";
import { mkdtempSync, rmSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import esbuild from "esbuild";
import { REAL_ACTIVITY, REAL_BOTS, type BotActivityRow } from "./office-bots-fixtures.ts";

const HERE = dirname(fileURLToPath(import.meta.url));
const DASHBOARD = resolve(HERE, "..");

async function load(src: string, tag: string): Promise<any> {
  const dir = mkdtempSync(join(DASHBOARD, "tests", `.${tag}-`));
  const outfile = join(dir, `${tag}.mjs`);
  try {
    await esbuild.build({
      entryPoints: [join(DASHBOARD, "src", "office", src)],
      bundle: true,
      format: "esm",
      platform: "node",
      jsx: "automatic",
      outfile,
      external: ["react", "react-dom", "react/jsx-runtime"],
      banner: { js: "import { createRequire } from 'node:module'; const require = createRequire(import.meta.url);" },
      logLevel: "silent",
    });
    return await import(pathToFileURL(outfile).href);
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
}

const K = await load("crew.ts", "panel-crew");
const P = await load("OfficePanel.tsx", "panel");
const F = await load("OfficeFallback.tsx", "fallback");

const { createElement } = await import("react");
const { renderToStaticMarkup } = await import("react-dom/server");

const CREW = K.crewFrom(REAL_BOTS, REAL_ACTIVITY);
const noop = () => {};

function renderArrows(props: any): string {
  return renderToStaticMarkup(createElement(P.OfficeArrows, { onNext: noop, onPrev: noop, ...props }));
}
function renderCard(props: any): string {
  return renderToStaticMarkup(createElement(P.OfficeCard, props));
}
function memberNamed(name: string): any {
  const member = CREW.find((m: any) => m.name === name);
  assert.ok(member, `the fixture has no ${name}`);
  return member;
}
function indexOfName(name: string): number {
  const i = CREW.findIndex((m: any) => m.name === name);
  assert.ok(i >= 0, `the fixture has no ${name}`);
  return i;
}

test("the arrows render both buttons and the position counter", () => {
  const html = renderArrows({ crew: CREW, focusIndex: 6 });
  assert.ok(html.includes("Previous agent"), "the backward arrow is missing");
  assert.ok(html.includes("Next agent"), "the forward arrow is missing");
  assert.ok(html.includes(`7 of ${CREW.length}`), `the counter is wrong: ${html}`);
});

test("the card names the agent the operator walked up to", () => {
  const i = indexOfName("Writer");
  const html = renderCard({ crew: CREW, focusIndex: i });
  assert.ok(html.includes("Writer"), "the agent's name is missing");
  assert.ok(html.includes(`${i + 1} of ${CREW.length}`), "the counter is wrong");
  assert.ok(html.includes("Long-form text, brand voice, copy."), "the tagline is missing");
  assert.ok(html.includes("Editorial — drafts, edits, ships"), "the persona is missing");
  assert.ok(html.includes("writing"), "the sector is missing");
});

test("the card shows the status the server reports, and says when the agent is working", () => {
  const idle = renderCard({ crew: CREW, focusIndex: indexOfName("Writer") });
  assert.ok(idle.includes("starting"), "the Bot's own status word is missing");
  assert.ok(!idle.includes("working"), "an agent with no event is shown as working");

  const row: BotActivityRow = {
    ...REAL_ACTIVITY.find((r) => r.name === "Writer")!,
    active: true,
    last_event: "talking",
    last_event_at: 1_798_557_041.0148506,
  };
  const busyCrew = K.crewFrom(REAL_BOTS, [...REAL_ACTIVITY.filter((r) => r.name !== "Writer"), row]);
  const busy = renderCard({ crew: busyCrew, focusIndex: indexOfName("Writer") });
  assert.ok(busy.includes("working"), "an agent with a live event is not shown as working");
});

test("the card shows the models in the order the agent will try them", () => {
  const html = renderCard({ crew: CREW, focusIndex: indexOfName("Designer") });
  assert.ok(
    html.includes("DeepSeek-Flash → MiniMax-M3 → MiniMax-M3-priority → MiniMax-M2.7 → image-01"),
    `the chain is missing or out of order: ${html}`,
  );
});

test("an agent with no models says none rather than rendering an empty row", () => {
  const bare = [{ ...memberNamed("Writer"), models: [] }];
  const html = renderCard({ crew: bare, focusIndex: 0 });
  assert.ok(html.includes("none"), "an agent with no models does not say so");
});

test("an agent with no persona, tagline or sector has no empty rows for them", () => {
  // The live "Local Model Studio" has no persona at all.
  const local = memberNamed("Local Model Studio (local 27B)");
  assert.equal(local.persona, "", "the fixture's local Bot is expected to have no persona");
  const html = renderCard({ crew: [{ ...local, tagline: "", sector: "" }], focusIndex: 0 });
  assert.ok(!html.includes("Persona"), "an empty persona row was rendered");
  assert.ok(!html.includes("Sector"), "an empty sector row was rendered");
});

test("the card never invents a task for an agent", () => {
  for (let i = 0; i < CREW.length; i += 1) {
    const html = renderCard({ crew: CREW, focusIndex: i });
    assert.ok(!/task/i.test(html), `focus ${i} rendered a task the server never sent: ${html}`);
  }
});

test("an agent that has never been active says never, not a date from 1970", () => {
  const html = renderCard({ crew: CREW, focusIndex: indexOfName("Writer") });
  assert.ok(html.includes("never"), "last-active is not shown as never");
  assert.ok(!html.includes("1970"), "last-active rendered as a 1970 date");
});

test("an empty crew renders an empty state and no arrows", () => {
  const arrows = renderArrows({ crew: [], focusIndex: 0 });
  assert.ok(!arrows.includes("Next agent"), "arrows rendered for an empty crew");
  assert.ok(!arrows.includes("Previous agent"), "the backward arrow rendered for an empty crew");
  assert.ok(!arrows.includes("office-counter"), "the counter rendered for an empty crew");
  assert.ok(!/\d+ of \d+/.test(arrows), `the position counter rendered for an empty crew: ${arrows}`);
  const card = renderCard({ crew: [], focusIndex: 0 });
  assert.ok(card.includes("No agents"), `the empty state is missing: ${card}`);
});

test("the panel never renders NaN or undefined", () => {
  for (let i = 0; i < CREW.length; i += 1) {
    for (const html of [renderArrows({ crew: CREW, focusIndex: i }), renderCard({ crew: CREW, focusIndex: i })]) {
      assert.ok(!html.includes("NaN"), `focus ${i} rendered a NaN`);
      assert.ok(!html.includes("undefined"), `focus ${i} rendered an undefined`);
    }
  }
});

test("an out-of-range, fractional or non-finite focus index clamps and does not throw", () => {
  const indexes = [-1, CREW.length, 999, 1.5, Number.NaN, Number.POSITIVE_INFINITY, Number.NEGATIVE_INFINITY];
  for (const i of indexes) {
    for (const [name, render] of Object.entries({
      card: () => renderCard({ crew: CREW, focusIndex: i }),
      arrows: () => renderArrows({ crew: CREW, focusIndex: i }),
    })) {
      let html = "";
      assert.doesNotThrow(() => { html = render(); }, `${name} threw for focus ${i}`);
      assert.ok(!html.includes("NaN"), `${name} rendered a NaN for focus ${i}`);
      assert.ok(!html.includes("undefined"), `${name} rendered an undefined for focus ${i}`);
    }
  }
  assert.ok(renderCard({ crew: CREW, focusIndex: 999 }).includes(`${CREW.length} of ${CREW.length}`),
    "a far out-of-range focus did not land on the last agent");
});

test("the fallback renders every agent and both arrows", () => {
  const html = renderToStaticMarkup(
    createElement(F.OfficeFallback, { crew: CREW, focusIndex: 0, onNext: noop, onPrev: noop }),
  );
  assert.ok(html.includes("Next agent") && html.includes("Previous agent"), "the arrows are missing");
  const rows = (html.match(/<li\b/g) ?? []).length;
  assert.equal(rows, CREW.length, `the fallback rendered ${rows} rows, expected ${CREW.length}`);
  for (const member of CREW) {
    assert.ok(html.includes(member.name), `the fallback is missing ${member.name}`);
    assert.ok(
      html.includes(`>${member.name} · ${member.lastAction}<`),
      `the fallback is missing or malformed the row for ${member.name}`,
    );
  }
});

test("the fallback on an empty crew renders the empty state once", () => {
  const html = renderToStaticMarkup(
    createElement(F.OfficeFallback, { crew: [], focusIndex: 0, onNext: noop, onPrev: noop }),
  );
  assert.ok(html.includes("No agents"), "the empty state is missing");
  const emptyStateCount = html.split("No agents are available to talk to yet.").length - 1;
  assert.equal(emptyStateCount, 1, `the empty state rendered ${emptyStateCount} times, expected exactly once`);
  assert.ok(!html.includes("Next agent"), "arrows rendered for an empty crew");
  assert.ok(!html.includes("Previous agent"), "the backward arrow rendered for an empty crew");
  assert.ok(!html.includes("office-counter"), "the counter rendered for an empty crew");
});

test("the panel and the fallback pull no three.js into the main bundle", () => {
  for (const [name, mod] of Object.entries({ panel: P, fallback: F })) {
    for (const value of Object.values(mod)) {
      if (typeof value !== "function") continue;
      assert.doesNotMatch(String(value), /from ['"]three['"]/, `${name} pulls the 3D scene into the main bundle`);
    }
  }
});

test("formatLastActive is deterministic when given now", () => {
  const now = 1_800_000_000;
  assert.equal(P.formatLastActive(0, now), "never");
  assert.equal(P.formatLastActive(now - 10, now), "just now");
  assert.equal(P.formatLastActive(now - 600, now), "10 min ago");
  assert.equal(P.formatLastActive(now - 7200, now), "2 h ago");
  assert.equal(P.formatLastActive(now - 172800, now), "2 d ago");
  assert.equal(P.formatLastActive(Number.NaN, now), "never");
  assert.equal(P.formatLastActive(Number.POSITIVE_INFINITY, now), "never");
  assert.equal(P.formatLastActive(-Infinity, now), "never");
});
