/**
 * THE OFFICE MODULE'S SHAPE.
 *
 * The canvas itself cannot be rendered headlessly, so its behaviour is
 * covered by the real-browser pass. What is checked here is everything that
 * can be checked without a renderer: the module loads, the lazy default
 * export exists, and the view never throws on the inputs a running page
 * really produces.
 */
import { test } from "node:test";
import assert from "node:assert/strict";
import { mkdtempSync, rmSync, readFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import esbuild from "esbuild";
import { REAL_AGENTS } from "./office-fixtures.ts";

const HERE = dirname(fileURLToPath(import.meta.url));
const DASHBOARD = resolve(HERE, "..");
const OFFICE = join(DASHBOARD, "src", "office");
const VIEW = join(OFFICE, "OfficeView.tsx");
const CANVAS = join(OFFICE, "OfficeCanvas.tsx");

async function load(src: string, tag: string): Promise<any> {
  const dir = mkdtempSync(join(DASHBOARD, "tests", `.${tag}-`));
  const outfile = join(dir, `${tag}.mjs`);
  try {
    await esbuild.build({
      entryPoints: [src],
      bundle: true,
      format: "esm",
      platform: "node",
      jsx: "automatic",
      outfile,
      external: ["react", "react-dom", "react/jsx-runtime", "three"],
      banner: { js: "import { createRequire } from 'node:module'; const require = createRequire(import.meta.url);" },
      logLevel: "silent",
    });
    return await import(pathToFileURL(outfile).href);
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
}

function codeOnly(source: string): string {
  return source.replace(/\/\*[\s\S]*?\*\//g, "").replace(/^\s*\/\/.*$/gm, "");
}

const C = await load(CANVAS, "canvas");
const R = await load(join(OFFICE, "roster.ts"), "view-roster");
const L = await load(join(OFFICE, "layout.ts"), "view-layout");
const S = await load(join(OFFICE, "scene.ts"), "view-scene");
const W = await load(join(OFFICE, "walk.ts"), "view-walk");
const THREE = await import("three");
const ROSTER = R.toRoster(REAL_AGENTS);

test("OfficeView exports a default, which React.lazy requires", async () => {
  const mod = await load(VIEW, "view");
  assert.equal(typeof mod.default, "function", "there is no default export for React.lazy");
  assert.equal(typeof mod.OfficeView, "function", "the named export is missing");
});

test("the canvas pauses rendering while hidden", () => {
  const src = codeOnly(readFileSync(CANVAS, "utf8"));
  assert.ok(/cancelAnimationFrame/.test(src), "the canvas never cancels a frame, so it cannot pause");
  assert.ok(/visibilitychange/.test(src), "the canvas ignores document visibility");
  assert.ok(/clientWidth/.test(src), "the canvas never re-measures its container");
});

test("the canvas disposes its renderer on unmount", () => {
  const src = codeOnly(readFileSync(CANVAS, "utf8"));
  assert.ok(/renderer\.dispose\(\)/.test(src), "the renderer is never disposed");
  assert.ok(/disconnect\(\)/.test(src), "the ResizeObserver is never disconnected");
});

test("the canvas reports a WebGL failure instead of leaving a blank panel", () => {
  const src = codeOnly(readFileSync(CANVAS, "utf8"));
  assert.ok(/onWebglFailed/.test(src), "the canvas has no WebGL failure path");
  assert.ok(/webglcontextlost/.test(src), "the canvas ignores a lost context");
});

test("the view rebuilds the layout only when the slot id set changes", () => {
  const src = codeOnly(readFileSync(VIEW, "utf8"));
  assert.ok(/signature/.test(src), "there is no slot-id signature, so the 5s poll would rebuild the room");
});

test("the office module has no import of the control plane or the kernel", () => {
  for (const file of [VIEW, CANVAS]) {
    const src = codeOnly(readFileSync(file, "utf8"));
    assert.ok(!/from ['"]\.\.\/\.\.\/\.\.\/control-plane/.test(src), `${file} reaches into the control plane`);
  }
});

test("the pointer handler picks against the current office scene, not the captured one", () => {
  const src = codeOnly(readFileSync(CANVAS, "utf8"));
  assert.ok(
    !/intersectObjects\(\s*office\.group/.test(src),
    "the pointer handler raycasts the mount-time office, which the layout effect disposes",
  );
  assert.ok(
    /state\.office\.group/.test(src),
    "the pointer handler never reads the current office scene",
  );
  assert.ok(/pickSlotId\s*\(/.test(src), "there is no pick helper for the pointer handler to call");
});

function cameraAbove(target: any): any {
  const cam = new THREE.OrthographicCamera(-4, 4, 4, -4, 0.1, 200);
  cam.position.set(target.x, target.y + 30, target.z + 8);
  cam.lookAt(target.x, target.y, target.z);
  cam.updateMatrixWorld(true);
  cam.updateProjectionMatrix();
  return cam;
}

test("pickSlotId names the avatar under the point, null on floor, and null once disposed", () => {
  assert.equal(typeof C.pickSlotId, "function", "there is no pick helper exported from the canvas");
  const layout = L.layoutOffice(ROSTER);
  const office = S.buildOffice(layout, ROSTER);
  office.group.updateMatrixWorld(true);

  const desk = layout.desks[0];
  const avatar = office.group.children.find((c: any) => c.name === `avatar:${desk.slotId}`);
  assert.ok(avatar, "the built scene has no avatar for the first desk");
  const center = new THREE.Vector3();
  avatar.getWorldPosition(center);
  const camera = cameraAbove(center);

  const onAvatar = center.clone().project(camera);
  assert.ok(
    Math.abs(onAvatar.x) <= 1 && Math.abs(onAvatar.y) <= 1,
    "the avatar is outside the test camera's frame",
  );
  assert.equal(
    C.pickSlotId(office.group, camera, new THREE.Vector2(onAvatar.x, onAvatar.y)),
    desk.slotId,
    "raycasting at an avatar's own position did not name that avatar",
  );

  const visit = layout.desks[0].visit;
  const onFloor = new THREE.Vector3(visit.x, 0, visit.z).project(camera);
  assert.ok(
    Math.abs(onFloor.x) <= 1 && Math.abs(onFloor.y) <= 1,
    "the floor point is outside the test camera's frame",
  );
  assert.equal(
    C.pickSlotId(office.group, camera, new THREE.Vector2(onFloor.x, onFloor.y)),
    null,
    "empty floor should pick nothing",
  );

  office.dispose();
  assert.equal(
    C.pickSlotId(office.group, camera, new THREE.Vector2(onAvatar.x, onAvatar.y)),
    null,
    "a disposed office picks nothing, which is why the mount-time office must not be captured",
  );
});

test("a click on a mesh with no slot id of its own still names the agent that owns it", () => {
  // A character is many meshes and the status disc is a child of the avatar
  // holder; neither carries an identity of its own. Picking has to walk up,
  // or dressing the room would silently kill click-to-focus.
  const root = new THREE.Group();
  const holder = new THREE.Group();
  holder.userData.slotId = "Designer-2";
  const mesh = new THREE.Mesh(new THREE.BoxGeometry(1, 1, 1), new THREE.MeshBasicMaterial());
  mesh.position.y = 0.5;
  holder.add(mesh);
  root.add(holder);
  root.updateMatrixWorld(true);

  const camera = cameraAbove(new THREE.Vector3(0, 0, 0));
  const at = new THREE.Vector3(0, 0.5, 0).project(camera);
  assert.equal(
    C.pickSlotId(root, camera, new THREE.Vector2(at.x, at.y)),
    "Designer-2",
    "picking did not walk up to the holder that owns the mesh",
  );
});

test("the canvas reports characters that never loaded instead of silently showing capsules", () => {
  const src = codeOnly(readFileSync(CANVAS, "utf8"));
  assert.ok(/loadCharacterAssets/.test(src), "the canvas never loads the character models");
  assert.ok(/dressAgents/.test(src), "the canvas never dresses the room");
  assert.ok(/dressOperator/.test(src), "the canvas never dresses the operator");
  assert.ok(/onCharactersFailed/.test(src), "the canvas has no path to report a failed model load");
  assert.ok(/dataset\.characters/.test(src), "the canvas does not record whether the models loaded");
});

test("the view tells the operator when the crew is drawn as markers", () => {
  const src = codeOnly(readFileSync(VIEW, "utf8"));
  assert.ok(/charactersFailed/.test(src), "the view keeps no state for a failed model load");
  assert.ok(/office-characters-failed/.test(src), "the view shows nothing when the models fail");
});

test("no frame is scheduled unless visible, in front, and not already scheduled", () => {
  const src = codeOnly(readFileSync(CANVAS, "utf8"));
  const sites = src.match(/requestAnimationFrame\s*\(/g) ?? [];
  assert.equal(sites.length, 1, `expected a single scheduling site, found ${sites.length}`);
  const at = src.search(/requestAnimationFrame\s*\(/);
  const guard = src.slice(Math.max(0, at - 300), at);
  assert.ok(/state\.visible/.test(guard), "the scheduling site does not check the visible prop");
  assert.ok(/document\.hidden/.test(guard), "the scheduling site does not check the tab's visibility");
  assert.ok(/state\.raf\s*!==\s*0/.test(guard), "the scheduling site does not refuse a second frame chain");
  assert.equal(
    (src.match(/\bcancelAnimationFrame\s*\(/g) ?? []).length,
    1,
    "expected a single cancellation site",
  );
  assert.ok(
    /cancelAnimationFrame\(state\.raf\)[\s\S]{0,40}state\.raf = 0/.test(src),
    "cancelling a frame does not clear state.raf",
  );
});

test("a lost context that is never restored escalates to the HTML fallback", () => {
  const src = codeOnly(readFileSync(CANVAS, "utf8"));
  assert.ok(/CONTEXT_RESTORE_TIMEOUT_MS\s*=\s*\d+/.test(src), "there is no named restore-timeout constant");
  assert.equal(
    (src.match(/\bsetTimeout\s*\(/g) ?? []).length,
    1,
    "expected exactly one escalation timer",
  );
  assert.ok(
    /setTimeout\([\s\S]{0,200}?CONTEXT_RESTORE_TIMEOUT_MS/.test(src),
    "the timer does not use the named duration",
  );
  assert.ok(
    /setTimeout\([\s\S]{0,300}?onFailRef\.current\(\)/.test(src),
    "the timer never reports the failure upward",
  );
  assert.ok(
    /onContextRestored[\s\S]{0,300}?clearTimeout\(/.test(src),
    "restore does not clear the escalation timer",
  );
  assert.ok(
    /return \(\) => \{[\s\S]{0,400}?clearTimeout\(/.test(src),
    "the escalation timer outlives the component",
  );
});

function safeDeskIndex(deskCount: number, focusIndex: number): number {
  assert.equal(
    typeof C.clampDeskIndex,
    "function",
    "the canvas exports no pure desk-index clamp",
  );
  return C.clampDeskIndex(deskCount, focusIndex);
}

test("the canvas clamps a desk index into the room, never returning a non-finite or out-of-range index", () => {
  assert.equal(safeDeskIndex(33, 0), 0);
  assert.equal(safeDeskIndex(33, 32), 32);
  assert.equal(safeDeskIndex(33, 33), 32, "an out-of-range index was not clamped to the last desk");
  assert.equal(safeDeskIndex(33, 999), 32, "a far out-of-range index was not clamped to the last desk");
  assert.equal(safeDeskIndex(33, -1), 0, "a negative index was not clamped to the first desk");
  assert.equal(safeDeskIndex(33, 1.5), 1, "a fractional index was not floored, unlike resolveFocus");
  assert.equal(safeDeskIndex(33, -1.5), 0, "a negative fractional index was not clamped to the first desk");
  assert.equal(safeDeskIndex(33, Number.NaN), 0, "NaN was not mapped to the first desk");
  assert.equal(safeDeskIndex(33, Number.POSITIVE_INFINITY), 0, "+Infinity was not mapped to the first desk");
  assert.equal(safeDeskIndex(33, Number.NEGATIVE_INFINITY), 0, "-Infinity was not mapped to the first desk");
  assert.equal(safeDeskIndex(0, 5), 0, "an empty room did not map to index 0");
  for (const n of [0, 1, 20, 33]) {
    for (const i of [-5, 0, 1.5, 19, 32, 999, Number.NaN, Number.POSITIVE_INFINITY, Number.NEGATIVE_INFINITY]) {
      const out = safeDeskIndex(n, i);
      assert.ok(Number.isInteger(out), `clampDeskIndex(${n}, ${i}) returned a non-integer: ${out}`);
      const max = n > 0 ? n - 1 : 0;
      assert.ok(out >= 0 && out <= max, `clampDeskIndex(${n}, ${i}) returned ${out}, outside [0, ${max}]`);
    }
  }
});

test("a 20-desk room with focusIndex 32 places the operator on a desk, not at the (0,0) fallback", () => {
  const room = ROSTER.slice(0, 20);
  const layout = L.layoutOffice(room);
  assert.equal(layout.desks.length, 20, "the fixture did not build a 20-desk room");
  const safe = safeDeskIndex(layout.desks.length, 32);
  const at = layout.desks[safe].visit;
  assert.ok(
    !(at.x === 0 && at.z === 0),
    "an out-of-range focus fell back to the (0,0) origin, which sits inside the table",
  );
  assert.ok(Number.isFinite(at.x) && Number.isFinite(at.z), "the operator position is not finite");
  const path = W.walkPath(layout, safe, safe);
  assert.ok(path.length > 0, "the operator got an empty walk path for the focused desk");
  assert.deepEqual(path[0], at, "the walk path does not start at the focused desk's visit point");
});

test("the canvas routes both effects through the desk-index clamp, not a raw focus index", () => {
  const src = codeOnly(readFileSync(CANVAS, "utf8"));
  const uses = src.match(/\bclampDeskIndex\s*\(/g) ?? [];
  assert.ok(uses.length >= 2, `expected both canvas effects to clamp the focus, found ${uses.length} call site(s)`);
  assert.ok(!/layout\.desks\[focusIndex\]/.test(src), "the canvas still indexes desks by the raw focus index");
  assert.ok(!/st\.currentIndex = focusIndex/.test(src), "the canvas still stores the raw focus index as the operator's desk");
});

test("the arrow-key handler ignores a focused select so the company picker keeps its arrows", () => {
  const src = codeOnly(readFileSync(VIEW, "utf8"));
  assert.ok(
    /ev\.target instanceof HTMLSelectElement/.test(src),
    "the arrow-key guard does not exclude a focused <select>, so ArrowLeft/ArrowRight hijack it",
  );
});

test("the canvas releases its WebGL context after removing the loss listeners", () => {
  const src = codeOnly(readFileSync(CANVAS, "utf8"));
  const force = src.search(/renderer\.forceContextLoss\s*\(/);
  assert.ok(force !== -1, "the renderer never releases its WebGL context on unmount");
  const lost = src.search(/removeEventListener\(\s*['"]webglcontextlost['"]/);
  const restored = src.search(/removeEventListener\(\s*['"]webglcontextrestored['"]/);
  assert.ok(lost !== -1 && restored !== -1, "the canvas never removes its context-loss listeners");
  assert.ok(
    force > lost && force > restored,
    "forceContextLoss runs before the context-loss listeners are removed, so teardown would escalate to the fallback",
  );
});
