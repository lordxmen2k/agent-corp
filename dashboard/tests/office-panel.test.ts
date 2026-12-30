/**
 * THE HTML AROUND THE CANVAS.
 *
 * The arrows and the card carry no three.js, so they render under
 * renderToStaticMarkup and are testable without a browser. They are the
 * whole office when WebGL is unavailable, which is why the fallback is a
 * separate exported component rather than a branch inside the canvas.
 */
import { test } from "node:test";
import assert from "node:assert/strict";
import { mkdtempSync, rmSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import esbuild from "esbuild";
import { REAL_AGENTS } from "./office-fixtures.ts";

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

const { toRoster } = await load("roster.ts", "panel-roster");
const P = await load("OfficePanel.tsx", "panel");
const F = await load("OfficeFallback.tsx", "fallback");

const { createElement } = await import("react");
const { renderToStaticMarkup } = await import("react-dom/server");

const ROSTER = toRoster(REAL_AGENTS);
const noop = () => {};

function renderArrows(props: any): string {
  return renderToStaticMarkup(createElement(P.OfficeArrows, { onNext: noop, onPrev: noop, ...props }));
}
function renderCard(props: any): string {
  return renderToStaticMarkup(createElement(P.OfficeCard, props));
}

test("the arrows render both buttons and the position counter", () => {
  const html = renderArrows({ roster: ROSTER, focusIndex: 6 });
  assert.ok(html.includes("Previous agent"), "the backward arrow is missing");
  assert.ok(html.includes("Next agent"), "the forward arrow is missing");
  assert.ok(html.includes("7 of 33"), `the counter is wrong: ${html}`);
});

test("the card shows the slot id, not only the role", () => {
  const html = renderCard({ roster: ROSTER, focusIndex: 7 });
  assert.ok(html.includes("Designer-1"), "the slot id is missing");
  assert.ok(html.includes("Designer"), "the role is missing");
  assert.ok(html.includes("Designer · Designer"), "the role/family line is missing");
  assert.ok(html.includes("talking") || html.includes("idle"), "the status is missing");
});

test("the card renders the role before the family when they differ", () => {
  const distinct = [
    {
      slotId: "Writer-1",
      role: "Lead Writer",
      family: "Writer",
      index: 1,
      lastAction: "idle",
      lastActiveAt: 0,
      taskId: null,
    },
  ];
  const html = renderCard({ roster: distinct, focusIndex: 0 });
  assert.ok(html.includes("Lead Writer · Writer"), "the role · family order is wrong");
  assert.ok(!html.includes("Writer · Lead Writer"), "the family · role order was rendered");
});

test("the card for index 0 names the CEO", () => {
  const html = renderCard({ roster: ROSTER, focusIndex: 0 });
  assert.ok(html.includes("CEO"), "the first agent is not the CEO");
  assert.ok(html.includes("1 of 33"), "the counter is wrong");
});

test("the card shows a short task id, or none", () => {
  const busy = renderCard({ roster: ROSTER, focusIndex: 0 });
  assert.ok(busy.includes("9e4506f1"), "the current task is not shown");
  const idle = renderCard({ roster: ROSTER, focusIndex: 7 });
  assert.ok(idle.includes("none"), "an agent with no task does not say so");
});

test("an agent that has never been active says never, not a date from 1970", () => {
  const html = renderCard({ roster: ROSTER, focusIndex: 7 });
  assert.ok(html.includes("never"), "last-active is not shown as never");
  assert.ok(!html.includes("1970"), "last-active rendered as a 1970 date");
});

test("an empty roster renders an empty state and no arrows", () => {
  const arrows = renderArrows({ roster: [], focusIndex: 0 });
  assert.ok(!arrows.includes("Next agent"), "arrows rendered for an empty roster");
  assert.ok(!arrows.includes("Previous agent"), "the backward arrow rendered for an empty roster");
  assert.ok(!arrows.includes("office-counter"), "the counter rendered for an empty roster");
  assert.ok(!/\d+ of \d+/.test(arrows), `the position counter rendered for an empty roster: ${arrows}`);
  const card = renderCard({ roster: [], focusIndex: 0 });
  assert.ok(card.includes("No agents"), `the empty state is missing: ${card}`);
});

test("the panel never renders NaN or undefined", () => {
  for (const i of [0, 1, 7, 21, 32]) {
    for (const html of [renderArrows({ roster: ROSTER, focusIndex: i }), renderCard({ roster: ROSTER, focusIndex: i })]) {
      assert.ok(!html.includes("NaN"), `focus ${i} rendered a NaN`);
      assert.ok(!html.includes("undefined"), `focus ${i} rendered an undefined`);
    }
  }
});

test("an out-of-range, fractional or non-finite focus index clamps and does not throw", () => {
  const indexes = [-1, 33, 999, 1.5, Number.NaN, Number.POSITIVE_INFINITY, Number.NEGATIVE_INFINITY];
  for (const i of indexes) {
    for (const [name, render] of Object.entries({
      card: () => renderCard({ roster: ROSTER, focusIndex: i }),
      arrows: () => renderArrows({ roster: ROSTER, focusIndex: i }),
    })) {
      let html = "";
      assert.doesNotThrow(() => { html = render(); }, `${name} threw for focus ${i}`);
      assert.ok(!html.includes("NaN"), `${name} rendered a NaN for focus ${i}`);
      assert.ok(!html.includes("undefined"), `${name} rendered an undefined for focus ${i}`);
    }
  }
});

test("the fallback renders all 33 agents and both arrows", () => {
  const html = renderToStaticMarkup(
    createElement(F.OfficeFallback, { roster: ROSTER, focusIndex: 0, onNext: noop, onPrev: noop }),
  );
  assert.ok(html.includes("Next agent") && html.includes("Previous agent"), "the arrows are missing");
  const rows = (html.match(/<li\b/g) ?? []).length;
  assert.equal(rows, ROSTER.length, `the fallback rendered ${rows} rows, expected ${ROSTER.length}`);
  for (const slot of ROSTER) {
    assert.ok(html.includes(slot.slotId), `the fallback is missing ${slot.slotId}`);
    assert.ok(
      html.includes(`>${slot.slotId} · ${slot.role} · ${slot.lastAction}<`),
      `the fallback is missing or malformed the row for ${slot.slotId}`,
    );
  }
});

test("the fallback on an empty roster renders the empty state", () => {
  const html = renderToStaticMarkup(
    createElement(F.OfficeFallback, { roster: [], focusIndex: 0, onNext: noop, onPrev: noop }),
  );
  assert.ok(html.includes("No agents"), "the empty state is missing");
  const emptyStateCount = html.split("No agents are running in this company yet.").length - 1;
  assert.equal(emptyStateCount, 1, `the empty state rendered ${emptyStateCount} times, expected exactly once`);
  assert.ok(!html.includes("Next agent"), "arrows rendered for an empty roster");
  assert.ok(!html.includes("Previous agent"), "the backward arrow rendered for an empty roster");
  assert.ok(!html.includes("office-counter"), "the counter rendered for an empty roster");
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
