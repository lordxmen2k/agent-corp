/**
 * THE PAGE WIRES THE OFFICE TO THE BOTS, AND PUTS THE CONTROLS ON THE
 * AGENT THAT IS SELECTED.
 *
 * CompanyView needs a router, a live fetch and a WebSocket to render, so
 * the real behaviour is covered by the browser pass; what is pinned here
 * is the wiring itself -- the six things that have to be true for the
 * office to show the eleven named agents and for the text box and the
 * microphone to belong to the one the operator walked up to.
 *
 * Comments are stripped first: a doc comment that names the old
 * behaviour must not fail the test that guards the new one.
 */
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const HERE = dirname(fileURLToPath(import.meta.url));
const DASHBOARD = resolve(HERE, "..");
const VIEW = join(DASHBOARD, "src", "v2", "views", "CompanyView.tsx");
const API = join(DASHBOARD, "src", "v2", "lib", "api.ts");

function codeOnly(source: string): string {
  return source.replace(/\/\*[\s\S]*?\*\//g, "").replace(/^\s*\/\/.*$/gm, "");
}

const view = codeOnly(readFileSync(VIEW, "utf8"));
const api = codeOnly(readFileSync(API, "utf8"));

test("the office is fed the Bots, not the company seats", () => {
  assert.ok(/<OfficeView\s+crew=\{/.test(view), "the office is not given a crew");
  assert.ok(!/<OfficeView[^>]*agents=/.test(view), "the office is still drawn from the seat payload");
  assert.ok(!/toRoster/.test(view), "the page still builds the seat roster the office used to draw");
});

test("the crew comes from both v2 endpoints, keyed by this module and not by the page", () => {
  assert.ok(/v2api\.listBots\(\)/.test(view), "the page never asks for the Bots");
  assert.ok(/v2api\.activeBots\(\)/.test(view), "the page never asks which Bots are working");
  assert.ok(/crewFrom\(/.test(view), "the page does not build the crew from the two payloads");
});

test("the crew is polled, so an agent that is switched on walks in", () => {
  assert.ok(/setInterval\(\s*loadCrew\s*,\s*5000\s*\)/.test(view), "the crew is fetched once and never refreshed");
});

test("the card describes the same crew the room draws", () => {
  assert.ok(/<OfficeCard\s+crew=\{officeCrew\}\s+focusIndex=\{officeFocus\}\s*\/>/.test(view),
    "the card in the right-hand panel is not fed the room's crew and focus");
});

test("the office store counts the crew, so the arrows cannot walk off the end", () => {
  assert.ok(/officeStore\.setCount\(officeCrew\.length\)/.test(view),
    "the store's count does not follow the crew");
});

test("the text box and the microphone belong to the agent that is selected", () => {
  assert.ok(/focusedMember\(/.test(view), "the page never works out which agent is selected");
  assert.ok(/<AgentChat[\s\S]{0,240}?botId=\{[A-Za-z]+\.botId\}/.test(view),
    "the chat panel is not given the selected agent's Bot id");
  assert.ok(/<AgentChat[\s\S]{0,240}?name=\{[A-Za-z]+\.name\}/.test(view),
    "the chat panel is not given the selected agent's name");
});

test("an office with nobody in it shows no chat box", () => {
  assert.ok(/\{[A-Za-z]+\s*&&\s*<AgentChat/.test(view),
    "the chat panel renders even when no agent is selected");
});

test("the seats are still on the Team tab, where they belong", () => {
  assert.ok(/Object\.entries\(agents\)/.test(view),
    "the seat roster was removed from the page entirely");
  assert.ok(/tab === 'team'/.test(view), "the Team tab no longer exists");
});

test("the client it calls can talk and can listen", () => {
  assert.ok(/botChat\s*:/.test(api), "the api client has no botChat");
  assert.ok(/transcribeVoice\s*:/.test(api), "the api client has no transcribeVoice");
  assert.ok(/\/api\/v2\/bots\/\$\{botId\}\/chat/.test(api), "botChat does not post to the Bot's chat route");
  assert.ok(/\/api\/v2\/asr/.test(api), "transcribeVoice does not post to the ASR route");
});
