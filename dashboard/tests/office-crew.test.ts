/**
 * WHO STANDS IN THE OFFICE, AND WHERE THEIR WORDS LIVE.
 *
 * Two modules, both new, both small, and both load-bearing:
 *
 *  * `crew.ts` -- the v2 Bots become the office's agents. The room was
 *    built for the company SEATS (a record with four fields and no
 *    name), and a Bot has a name, a persona and a model chain; this is
 *    the one place that says how one becomes the other.
 *  * `chatStore.ts` -- one transcript per Bot, so walking to the next
 *    desk and back finds the conversation as it was left.
 *
 * Every test reaches the modules through `crew()` / `store()`, so on a
 * tree without them they fail on an assertion rather than on a load
 * error.
 *
 * The fixture is the payload the deployed server actually sends
 * (`office-bots-fixtures.ts`), including the two shapes its declared
 * types do not promise.
 */
import { test } from "node:test";
import assert from "node:assert/strict";
import { mkdtempSync, rmSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import esbuild from "esbuild";
import { REAL_ACTIVITY, REAL_BOTS, type BotActivityRow, type FixtureBot } from "./office-bots-fixtures.ts";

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

let K: any = null;
let S: any = null;
try {
  K = await load("crew.ts", "crew-mod");
} catch {
  K = null;
}
try {
  S = await load("chatStore.ts", "chat-store");
} catch {
  S = null;
}

function crew(): any {
  assert.ok(K, "src/office/crew.ts does not exist: nothing says which agents stand in the office");
  return K;
}

function store(): any {
  assert.ok(S, "src/office/chatStore.ts does not exist: a conversation would follow the operator round the room");
  return S;
}

/** The activity rows, keyed by Bot id -- what the page builds from `/bots/active`. */
function activityById(rows: BotActivityRow[] = REAL_ACTIVITY): Record<string, BotActivityRow> {
  const out: Record<string, BotActivityRow> = {};
  for (const row of rows) out[row.id] = row;
  return out;
}

const ENABLED = REAL_BOTS.filter((b) => b.enabled);

// ---- the crew -----------------------------------------------------------

test("the office shows every enabled Bot and leaves out the switched-off one", () => {
  const members = crew().toCrew(REAL_BOTS, activityById());
  assert.equal(members.length, ENABLED.length, `the crew has ${members.length} members, the payload has ${ENABLED.length} enabled Bots`);
  const ids = members.map((m: any) => m.botId).sort();
  assert.deepEqual(ids, ENABLED.map((b) => b.id).sort(), "the crew is not the set of enabled Bots");
  assert.ok(
    !ids.includes("01a7e2ad0382"),
    "a Bot that is switched off is standing in the office, and it cannot answer",
  );
});

test("the Chief of Staff stands first and everyone else is alphabetical", () => {
  const members = crew().toCrew(REAL_BOTS, activityById());
  assert.equal(members[0].name, "Chief of Staff", "the first desk is not the Chief of Staff");
  const rest = members.slice(1).map((m: any) => m.name);
  assert.deepEqual(
    rest,
    [...rest].sort((a, b) => a.localeCompare(b)),
    "the rest of the crew is not in alphabetical order",
  );
});

test("a member is the Bot: its own name, tagline, persona, sector and kind", () => {
  const members = crew().toCrew(REAL_BOTS, activityById());
  for (const bot of ENABLED) {
    const member = members.find((m: any) => m.botId === bot.id);
    assert.ok(member, `no member for ${bot.name}`);
    assert.equal(member.name, bot.name, `${bot.name} is not shown under its own name`);
    assert.equal(member.tagline, bot.tagline, `${bot.name} lost its tagline`);
    assert.equal(member.persona, bot.persona, `${bot.name} lost its persona`);
    assert.equal(member.sector, bot.sector, `${bot.name} lost its sector`);
    assert.equal(member.kind, bot.kind, `${bot.name} lost its kind`);
  }
});

test("the models are the Bot's own chain, in order, with the id of each link", () => {
  const members = crew().toCrew(REAL_BOTS, activityById());
  const designer = members.find((m: any) => m.name === "Designer");
  assert.deepEqual(
    designer.models,
    ["DeepSeek-Flash", "MiniMax-M3", "MiniMax-M3-priority", "MiniMax-M2.7", "image-01"],
    "the Designer does not carry its own chain, in its own order",
  );
  const local = members.find((m: any) => m.name.startsWith("Local Model Studio"));
  assert.deepEqual(
    local.models,
    ["custom:Ternary-Bonsai-2-27B-Q2_0.gguf"],
    "the local Bot's custom model id was dropped or rewritten",
  );
});

test("a chain link with no model id is dropped, not rendered as an empty string", () => {
  const bot: FixtureBot = {
    ...ENABLED[0],
    model_chain: [{ model_id: "DeepSeek-Flash" }, { model_id: "  " }, {} as any, { model_id: "MiniMax-M3" }],
  };
  const members = crew().toCrew([bot], {});
  assert.deepEqual(members[0].models, ["DeepSeek-Flash", "MiniMax-M3"]);
});

test("the status is the server's own word, never a translation of it", () => {
  const members = crew().toCrew(REAL_BOTS, activityById());
  for (const bot of ENABLED) {
    const member = members.find((m: any) => m.botId === bot.id);
    assert.equal(member.lastAction, bot.status, `${bot.name}'s status was rewritten`);
  }
  // The live payload carries a status the client's union does not
  // declare. It must reach the room as itself, not be mapped to
  // something the type happens to allow.
  const active = members.find((m: any) => m.name.startsWith("Local Model Studio"));
  assert.equal(active.lastAction, "active", "the observed status 'active' did not survive");
});

test("a Bot with no status at all says unknown rather than an empty line", () => {
  const bot = { ...ENABLED[0], status: "" } as FixtureBot;
  const members = crew().toCrew([bot], {});
  assert.equal(members[0].lastAction, "unknown");
});

test("an event inside the window marks the member working and dates it", () => {
  const bot = ENABLED.find((b) => b.name === "Writer")!;
  // The live capture has no Bot with an event yet, so this row is the
  // shape the endpoint sends for one that has: `active` is computed
  // from a window the server is asked about.
  const row: BotActivityRow = {
    ...REAL_ACTIVITY.find((r) => r.id === bot.id)!,
    active: true,
    last_event: "talking",
    last_event_at: 1_798_557_041.0148506,
  };
  const members = crew().toCrew([bot], activityById([row]));
  assert.equal(members[0].active, true, "a Bot with a live event is not marked working");
  assert.equal(members[0].lastActiveAt, row.last_event_at, "the member is not dated by its event");
});

test("last active falls back to the heartbeat, and is never when there is neither", () => {
  const bot = { ...ENABLED[0], last_heartbeat_at: 1_700_000_000 } as FixtureBot;
  const withHeartbeat = crew().toCrew([bot], {});
  assert.equal(withHeartbeat[0].lastActiveAt, 1_700_000_000, "the heartbeat was ignored");

  const quiet = crew().toCrew([ENABLED[0]], activityById());
  assert.equal(quiet[0].lastActiveAt, 0, "a Bot that has never done anything was given a date");
  assert.equal(quiet[0].active, false, "a Bot with no event is marked working");
});

test("the office never invents a task for a Bot", () => {
  const members = crew().toCrew(REAL_BOTS, activityById());
  for (const member of members) {
    assert.equal(member.taskId, null, `${member.name} was given a task id the server never sent`);
  }
});

test("a member is shaped like the seat the room was built for", () => {
  const members = crew().toCrew(REAL_BOTS, activityById());
  for (const member of members) {
    for (const key of ["slotId", "role", "family", "index", "lastAction", "lastActiveAt", "taskId"]) {
      assert.ok(key in member, `${member.name} has no ${key}, so the room cannot lay it out`);
    }
    assert.equal(member.slotId, member.botId, "the room keys on a slot id that is not the Bot id");
    assert.equal(typeof member.index, "number", `${member.name} has a non-numeric index`);
  }
});

test("nothing about a missing payload throws or invents an agent", () => {
  const { toCrew } = crew();
  assert.deepEqual(toCrew(null), [], "a null payload produced agents");
  assert.deepEqual(toCrew(undefined), [], "an undefined payload produced agents");
  assert.deepEqual(toCrew([]), [], "an empty payload produced agents");
  assert.deepEqual(toCrew("not a list" as any), [], "a non-array payload produced agents");
  assert.deepEqual(toCrew(REAL_BOTS, null), crew().toCrew(REAL_BOTS, {}), "a null activity map changed the crew");
});

test("a Bot with no id cannot stand in the room, and a nameless one is shown by its id", () => {
  const { toCrew } = crew();
  const members = toCrew([{ ...ENABLED[0], id: "" }, { ...ENABLED[0], id: "abc", name: "   " }], {});
  assert.equal(members.length, 1, "a Bot with no id was laid out at a desk");
  assert.equal(members[0].botId, "abc");
  assert.equal(members[0].name, "abc", "a Bot with a blank name was shown with an empty name");
});

test("the focused member is the one walked up to, clamped into the room", () => {
  const { toCrew, focusedMember } = crew();
  const members = toCrew(REAL_BOTS, activityById());
  assert.equal(focusedMember(members, 0).botId, members[0].botId);
  assert.equal(focusedMember(members, members.length - 1).botId, members.at(-1).botId);
  assert.equal(focusedMember(members, 999).botId, members.at(-1).botId, "a far index did not clamp to the last desk");
  assert.equal(focusedMember(members, -3).botId, members[0].botId, "a negative index did not clamp to the first desk");
  assert.equal(focusedMember(members, 1.9).botId, members[1].botId, "a fractional index was not floored");
  assert.equal(focusedMember(members, Number.NaN).botId, members[0].botId, "NaN did not land on the first desk");
  assert.equal(focusedMember([], 0), null, "an empty room has a focused member");
  assert.equal(focusedMember(null as any, 0), null, "a missing crew has a focused member");
});

test("the page's two payloads build the crew without the page keying anything", () => {
  // The page fetches `GET /api/v2/bots` and `GET /api/v2/bots/active` and
  // hands both straight in. Keying the rows by id is this module's job,
  // not the page's: a second implementation of it in the page is a
  // second place for the two readers to drift apart.
  const { crewFrom, toCrew } = crew();
  const members = crewFrom(REAL_BOTS, REAL_ACTIVITY);
  const keyed = toCrew(REAL_BOTS, activityById());
  assert.deepEqual(
    members.map((m: any) => m.botId),
    keyed.map((m: any) => m.botId),
    "the crew built from the two payloads is not the crew built from a keyed map",
  );
  assert.deepEqual(members, keyed, "the two ways of building the crew disagree");
});

test("activity rows that are missing or carry no id do not cost an agent its desk", () => {
  const { crewFrom } = crew();
  assert.equal(crewFrom(REAL_BOTS, null).length, ENABLED.length, "no activity payload emptied the office");
  assert.equal(crewFrom(REAL_BOTS, undefined).length, ENABLED.length);
  assert.equal(
    crewFrom(REAL_BOTS, [{} as any, null as any, { id: 42 } as any]).length,
    ENABLED.length,
    "a malformed activity row changed the crew",
  );
  const writer = crewFrom(REAL_BOTS, REAL_ACTIVITY).find((m: any) => m.name === "Writer");
  assert.equal(writer.active, false, "a row that was never keyed still marked an agent working");
});


// ---- the transcripts ----------------------------------------------------

test("each Bot keeps its own conversation", () => {
  const { createChatStore } = store();
  const s = createChatStore();
  s.set("writer", [{ role: "user", content: "to the writer" }]);
  s.set("designer", [{ role: "user", content: "to the designer" }]);
  assert.deepEqual(s.get("writer"), [{ role: "user", content: "to the writer" }]);
  assert.deepEqual(s.get("designer"), [{ role: "user", content: "to the designer" }]);
});

test("an agent nobody has talked to reads as the same empty transcript every time", () => {
  const { createChatStore } = store();
  const s = createChatStore();
  // useSyncExternalStore needs a snapshot that is the SAME value when
  // nothing changed: a fresh [] on every read is an infinite render.
  assert.equal(s.get("nobody"), s.get("nobody"), "the empty transcript is a new array on every read");
  assert.deepEqual(s.get("nobody"), []);
});

test("writing a transcript tells the panel, and clearing one does too", () => {
  const { createChatStore } = store();
  const s = createChatStore();
  let calls = 0;
  const off = s.subscribe(() => { calls += 1; });
  s.set("writer", [{ role: "user", content: "hello" }]);
  assert.equal(calls, 1, "the panel was not told about a new turn");
  s.clear("writer");
  assert.equal(calls, 2, "the panel was not told the conversation was cleared");
  assert.deepEqual(s.get("writer"), []);
  off();
  s.set("writer", [{ role: "user", content: "again" }]);
  assert.equal(calls, 2, "an unsubscribed panel was still told");
});

test("clearing one agent's conversation leaves every other one alone", () => {
  const { createChatStore } = store();
  const s = createChatStore();
  s.set("writer", [{ role: "user", content: "a" }]);
  s.set("designer", [{ role: "user", content: "b" }]);
  s.clear("writer");
  assert.deepEqual(s.get("writer"), []);
  assert.deepEqual(s.get("designer"), [{ role: "user", content: "b" }], "another agent's words were cleared");
  s.set("writer", [{ role: "user", content: "c" }]);
  s.clear();
  assert.deepEqual(s.get("writer"), [], "clearing everything left a transcript behind");
  assert.deepEqual(s.get("designer"), [], "clearing everything left a transcript behind");
});

test("the office's own store is one store, and it is not a fresh one per render", () => {
  const { createChatStore, defaultChatStore } = store();
  assert.ok(defaultChatStore, "there is no module-level store for the office to use");
  assert.notEqual(defaultChatStore, createChatStore(), "the office's store is a new one on every read");
  for (const method of ["get", "set", "clear", "subscribe"]) {
    assert.equal(typeof defaultChatStore[method], "function", `the office's store has no ${method}`);
  }
});
