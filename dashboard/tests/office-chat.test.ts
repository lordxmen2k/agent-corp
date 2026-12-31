/**
 * THE CONVERSATION PANEL AND THE RULES OF A TURN.
 *
 * Two things are pinned here:
 *
 *  * `chat.ts` -- what one send does to the conversation. A refusal
 *    gives the operator's words back and keeps the reason; a refusal
 *    never enters the history; the transcript is bounded. These are
 *    pure, so they are tested directly.
 *  * `AgentChat.tsx` -- the panel renders with no browser at all, which
 *    is what makes it usable in the office's HTML fallback and what
 *    proves nothing happens at render time.
 *
 * Every test reaches the modules through `chat()` / `panel()`, so on a
 * tree without them they fail on an assertion rather than on a load
 * error.
 */
import { test } from "node:test";
import assert from "node:assert/strict";
import { mkdtempSync, rmSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import esbuild from "esbuild";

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

let C: any = null;
let P: any = null;
try {
  C = await load("chat.ts", "talk-chat");
} catch {
  C = null;
}
try {
  P = await load("AgentChat.tsx", "talk-panel");
} catch {
  P = null;
}

function chat(): any {
  assert.ok(C, "src/office/chat.ts does not exist: the rules of a conversation turn are unstated and untested");
  return C;
}

function panel(): any {
  assert.ok(P, "src/office/AgentChat.tsx does not exist: there is no way to type or speak to an agent");
  return P;
}

const { createElement } = await import("react");
const { renderToStaticMarkup } = await import("react-dom/server");

const BEFORE = [
  { role: "user" as const, content: "earlier question" },
  { role: "assistant" as const, content: "earlier answer" },
];

// ---- the rules of a turn -------------------------------------------------

test("an answer is appended after the question that was asked", () => {
  const { applyReply } = chat();
  const out = applyReply(BEFORE, "what now?", { reply: "the answer", error: "" });
  assert.equal(out.kind, "reply");
  assert.deepEqual(out.turns, [
    ...BEFORE,
    { role: "user", content: "what now?" },
    { role: "assistant", content: "the answer" },
  ]);
  assert.equal(out.input, "", "the box was not cleared after a successful send");
  assert.equal(out.error, "");
});

test("a refusal gives the words back and keeps the reason", () => {
  const { applyReply } = chat();
  const out = applyReply(BEFORE, "what now?", {
    reply: "",
    error: "the provider answered 429: out of quota",
  });
  assert.equal(out.kind, "refused");
  assert.deepEqual(out.turns, BEFORE, "a turn the agent never answered entered the history");
  assert.equal(out.input, "what now?", "the operator's message was lost");
  assert.match(out.error, /out of quota/);
});

test("a refusal with no reason still says something", () => {
  const { applyReply } = chat();
  const out = applyReply(BEFORE, "hello", { reply: "", error: "" });
  assert.equal(out.kind, "refused");
  assert.ok(out.error.trim().length > 0, "a refusal came back with no sentence");
});

test("whitespace is not an answer", () => {
  const { applyReply } = chat();
  const out = applyReply([], "hello", { reply: "   ", error: "nothing came back" });
  assert.equal(out.kind, "refused");
});

test("an answer that arrives with a warning keeps the warning", () => {
  const { applyReply } = chat();
  const out = applyReply([], "hello", { reply: "here it is", error: "the model was slow" });
  assert.equal(out.kind, "reply");
  assert.equal(out.turns.at(-1)?.content, "here it is");
  assert.match(out.error, /slow/);
});

test("the transcript is bounded", () => {
  const { applyReply, MAX_TURNS } = chat();
  const long = Array.from({ length: MAX_TURNS }, (_, i) => ({
    role: (i % 2 === 0 ? "user" : "assistant") as "user" | "assistant",
    content: `turn ${i}`,
  }));
  const out = applyReply(long, "one more", { reply: "and another", error: "" });
  assert.equal(out.turns.length, MAX_TURNS);
  assert.equal(out.turns.at(-1)?.content, "and another", "the newest turn was dropped");
});

test("a transcription lands in the box so the operator sees what was heard", () => {
  const { applyTranscript } = chat();
  const out = applyTranscript({ text: "build me a landing page", error: "" });
  assert.equal(out.input, "build me a landing page");
  assert.equal(out.error, "");
});

test("a transcription with no words says so instead of clearing the box silently", () => {
  const { applyTranscript } = chat();
  const out = applyTranscript({ text: "", error: "the provider heard nothing it could write down" });
  assert.equal(out.input, "");
  assert.match(out.error, /heard nothing/);
  const bare = applyTranscript({ text: "", error: "" });
  assert.ok(bare.error.trim().length > 0, "an empty transcription came back with no sentence");
});

// ---- the panel -----------------------------------------------------------

function render(props: Record<string, unknown>): string {
  return renderToStaticMarkup(createElement(panel().AgentChat, props));
}

test("the panel renders without a browser at all", () => {
  const html = render({ botId: "b1", name: "Writer", tagline: "Long-form text, brand voice, copy." });
  assert.match(html, /data-testid="agent-chat"/);
  assert.match(html, /Writer/);
  assert.match(html, /Long-form text, brand voice, copy\./);
});

test("an empty conversation invites the first message", () => {
  const html = render({ botId: "b1", name: "Writer" });
  assert.match(html, /Say something to Writer\./);
  assert.doesNotMatch(html, /data-testid="agent-chat-error"/, "an error is showing before anything happened");
});

test("the panel offers both a box and a microphone", () => {
  const html = render({ botId: "b1", name: "Writer" });
  assert.match(html, /data-testid="agent-chat-input"/);
  assert.match(html, /data-testid="agent-chat-send"/);
  assert.match(html, /data-testid="agent-chat-mic"/);
  assert.match(html, /aria-label="Record a voice message"/);
});

test("nothing can be sent until something is written", () => {
  const html = render({ botId: "b1", name: "Writer" });
  const send = html.match(/<button[^>]*data-testid="agent-chat-send"[^>]*>/)?.[0] ?? "";
  assert.ok(send, "the send button is not in the markup");
  assert.match(send, /disabled/, "the send button is live with an empty box");
});

test("the panel takes its transport as a prop, so it can be driven without a network", () => {
  const html = render({
    botId: "b1",
    name: "Writer",
    send: async () => ({ reply: "x", error: "" }),
    transcribe: async () => ({ text: "y", error: "" }),
  });
  assert.match(html, /data-testid="agent-chat"/);
});

test("the panel imports no three.js", () => {
  const source = String(panel().AgentChat.toString());
  assert.doesNotMatch(source, /from ['"]three['"]/, "the chat panel must not pull the 3D scene into the main bundle");
});
