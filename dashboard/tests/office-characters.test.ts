/**
 * THE PEOPLE.
 *
 * The office draws its crew from two GLB files that `scripts/prepare-characters.mjs`
 * builds. These tests hold two things: that the files that actually ship are
 * what the room needs (skinned, upright, facing the way the room's facing
 * angles point, with the clips the room plays, and small enough to be worth
 * shipping), and that the dressing code does what it says to a holder.
 *
 * GLTFLoader parses these files under Node because they carry no textures,
 * so the real models are loaded here rather than mocked.
 */
import { test } from "node:test";
import assert from "node:assert/strict";
import { mkdtempSync, readdirSync, readFileSync, rmSync, statSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import esbuild from "esbuild";
import { GLTFLoader } from "three/addons/loaders/GLTFLoader.js";
import { REAL_AGENTS } from "./office-fixtures.ts";

const HERE = dirname(fileURLToPath(import.meta.url));
const DASHBOARD = resolve(HERE, "..");
const OFFICE = join(DASHBOARD, "src", "office");
const MODELS = join(DASHBOARD, "public", "models");

async function load(src: string, tag: string): Promise<any> {
  const dir = mkdtempSync(join(DASHBOARD, "tests", `.${tag}-`));
  const outfile = join(dir, `${tag}.mjs`);
  try {
    await esbuild.build({
      entryPoints: [src],
      bundle: true,
      format: "esm",
      platform: "node",
      outfile,
      external: ["three"],
      logLevel: "silent",
    });
    return await import(pathToFileURL(outfile).href);
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
}

const C = await load(join(OFFICE, "characters.ts"), "characters");
const R = await load(join(OFFICE, "roster.ts"), "characters-roster");
const L = await load(join(OFFICE, "layout.ts"), "characters-layout");
const S = await load(join(OFFICE, "scene.ts"), "characters-scene");
const THREE = await import("three");

const ROSTER = R.toRoster(REAL_AGENTS);
const LAYOUT = L.layoutOffice(ROSTER);

async function loadModel(file: string): Promise<any> {
  const raw = readFileSync(join(MODELS, file));
  const ab = raw.buffer.slice(raw.byteOffset, raw.byteOffset + raw.byteLength);
  const gltf: any = await new Promise((res, rej) => new GLTFLoader().parse(ab, "", res, rej));
  const box = new THREE.Box3().setFromObject(gltf.scene);
  return { scene: gltf.scene, clips: gltf.animations, height: box.max.y - box.min.y, minY: box.min.y };
}

const SUIT = await loadModel("agent-suit.glb");
const JACKET = await loadModel("agent-jacket.glb");
const ASSETS = [SUIT, JACKET];

/** Bring every matrix from the top of the tree down, so a measurement of a
 *  freshly attached model sees the holder's position and rotation. */
function sync(node: any): void {
  let top = node;
  while (top.parent) top = top.parent;
  top.updateMatrixWorld(true);
}

function worldOf(root: any, name: string): any {
  const node = root.getObjectByName(name);
  assert.ok(node, `the model has no node named ${name}`);
  const v = new THREE.Vector3();
  node.getWorldPosition(v);
  return v;
}

/** A bone's position in the model's own space, so a holder's rotation and
 *  the fit scale do not change what is being compared. */
function localOf(model: any, name: string): any {
  sync(model);
  const node = model.getObjectByName(name);
  assert.ok(node, `the model has no node named ${name}`);
  const v = new THREE.Vector3();
  node.getWorldPosition(v);
  return model.worldToLocal(v);
}

function boxOf(model: any): any {
  sync(model);
  return new THREE.Box3().setFromObject(model);
}

function avatarFor(slotId: string): any {
  const office = S.buildOffice(LAYOUT, ROSTER);
  const avatar = office.avatars().find((a: any) => a.slotId === slotId);
  assert.ok(avatar, `the room has no avatar for ${slotId}`);
  return { office, avatar };
}

function dressedModel(avatar: any): any {
  const model = avatar.root.children.find((c: any) => c !== avatar.body);
  assert.ok(model, "the avatar has no character attached");
  return model;
}

function materialNamed(model: any, name: string): any {
  let found: any = null;
  model.traverse((o: any) => {
    if (o.isMesh && o.material && o.material.name === name) found = o.material;
  });
  return found;
}

// ---------------------------------------------------------------- the files

test("the room ships exactly the models the code asks for", () => {
  const shipped = readdirSync(MODELS).filter((f) => f.endsWith(".glb")).sort();
  assert.deepEqual(shipped, [...C.CHARACTER_FILES].sort());
});

test("every shipped model loads, is entirely skinned, and stands upright on the floor", () => {
  for (const asset of ASSETS) {
    let meshes = 0;
    let skinned = 0;
    let triangles = 0;
    asset.scene.traverse((o: any) => {
      if (!o.isMesh) return;
      meshes++;
      if (o.isSkinnedMesh) skinned++;
      triangles += o.geometry.index.count / 3;
    });
    assert.ok(meshes > 0, "the model has no meshes at all");
    assert.equal(skinned, meshes, "a mesh is not skinned, so it would not follow the bones");
    assert.ok(triangles > 500, `only ${triangles} triangles: that is not a person`);
    assert.ok(Math.abs(asset.height - 1.81) < 0.05, `height ${asset.height} is not a standing person`);
    assert.ok(Math.abs(asset.minY) < 0.05, `the soles sit at y=${asset.minY}, not on the floor`);
  }
});

test("every shipped model faces +Z, which is where the room's facing angles point", () => {
  // layout.ts builds a facing as atan2(normalX, normalZ) and applies it as
  // rotation.y, so a yaw of 0 must look along +Z. The toe bone is the
  // unambiguous witness: it sits in front of the ankle.
  for (const asset of ASSETS) {
    const ankle = worldOf(asset.scene, "FootL");
    const toe = worldOf(asset.scene, "FootL_end");
    assert.ok(
      toe.z - ankle.z > 0.05,
      `the toe is at z=${toe.z} and the ankle at z=${ankle.z}: this model would face the wall`,
    );
  }
});

test("every shipped model carries exactly an idle clip and a walk clip", () => {
  for (const asset of ASSETS) {
    const names = asset.clips.map((c: any) => c.name).sort();
    assert.equal(names.length, 2, `clips: ${names.join(", ")}`);
    assert.ok(names[0].endsWith("_Idle"), `no idle clip in ${names.join(", ")}`);
    assert.ok(names[1].endsWith("_Walk"), `no walk clip in ${names.join(", ")}`);
    for (const clip of asset.clips) {
      assert.ok(clip.duration > 0, `${clip.name} has no duration`);
      assert.ok(clip.tracks.length > 0, `${clip.name} has no tracks`);
    }
  }
});

test("the models rest in a T-pose, which is why an idle clip is never optional", () => {
  // If the clips were ever dropped, an agent would stand with its arms out.
  // The dressing code refuses to dress an asset without an idle clip, and
  // this is the reason it has to.
  for (const asset of ASSETS) {
    const box = new THREE.Box3().setFromObject(asset.scene);
    const span = box.max.x - box.min.x;
    assert.ok(span > 1.5, `rest-pose arm span is ${span}: this model does not rest in a T-pose`);
    assert.ok(span > asset.height * 0.8, "the arms do not reach out sideways at rest");
  }
});

test("the shipped models are stripped, not the 1.5 MB upstream files", () => {
  for (const file of C.CHARACTER_FILES as readonly string[]) {
    const bytes = statSync(join(MODELS, file)).size;
    assert.ok(bytes > 50_000, `${file} is ${bytes} bytes: too small to be a rigged character`);
    assert.ok(bytes < 400_000, `${file} is ${bytes} bytes: the unused clips were not stripped`);
  }
});

test("a shipped model has no textures, so it needs no image decoder", () => {
  for (const asset of ASSETS) {
    let textures = 0;
    asset.scene.traverse((o: any) => {
      if (!o.isMesh) return;
      const m = o.material;
      for (const key of ["map", "normalMap", "roughnessMap", "metalnessMap", "emissiveMap"]) {
        if (m[key]) textures++;
      }
    });
    assert.equal(textures, 0, "the model carries a texture");
  }
});

// ----------------------------------------------------------- the pure parts

test("fitScale makes a model of any usable height stand the target height", () => {
  assert.equal(C.fitScale(1.81, 1.7), 1.7 / 1.81);
  assert.equal(C.fitScale(1, 1.7), 1.7);
  for (const bad of [0, -1, Number.NaN, Number.POSITIVE_INFINITY, Number.NEGATIVE_INFINITY]) {
    assert.equal(C.fitScale(bad, 1.7), 1, `fitScale(${bad}, 1.7) must leave the model alone`);
    assert.equal(C.fitScale(1.81, bad), 1, `fitScale(1.81, ${bad}) must leave the model alone`);
  }
});

test("a look is a stable fact about a slot id", () => {
  const first = C.lookFor("Designer-2", 2);
  for (let i = 0; i < 5; i++) assert.deepEqual(C.lookFor("Designer-2", 2), first);
  assert.notDeepEqual(C.lookFor("Designer-2", 2), C.lookFor("Designer-1", 2));
});

test("every look indexes a real asset and a real colour", () => {
  for (const slot of ROSTER) {
    const look = C.lookFor(slot.slotId, ASSETS.length);
    assert.ok(Number.isInteger(look.asset) && look.asset >= 0 && look.asset < ASSETS.length, `${slot.slotId} asset ${look.asset}`);
    assert.ok(look.shirt >= 0 && look.shirt < C.SHIRT_COLORS.length);
    assert.ok(look.pants >= 0 && look.pants < C.PANTS_COLORS.length);
    assert.ok(look.hair >= 0 && look.hair < C.HAIR_COLORS.length);
    assert.ok(look.accent >= 0 && look.accent < C.ACCENT_COLORS.length);
    assert.ok(look.phase >= 0 && look.phase < 1, `${slot.slotId} phase ${look.phase}`);
  }
});

test("the real crew is not dressed identically", () => {
  const looks = ROSTER.map((s: any) => C.lookFor(s.slotId, ASSETS.length));
  const shirts = new Set(looks.map((l: any) => l.shirt));
  const assets = new Set(looks.map((l: any) => l.asset));
  const phases = new Set(looks.map((l: any) => l.phase));
  assert.ok(shirts.size >= 4, `only ${shirts.size} shirt colours across the crew`);
  assert.equal(assets.size, ASSETS.length, "one of the models is never used");
  assert.equal(phases.size, ROSTER.length, "two agents start their idle clip at the same moment");
});

test("a look survives an empty asset list", () => {
  const look = C.lookFor("CEO", 0);
  assert.equal(look.asset, 0);
  assert.ok(Number.isFinite(look.phase));
});

test("resolveSlotId walks up to the holder that owns the object", () => {
  const holder = new THREE.Group();
  holder.userData.slotId = "Writer";
  const middle = new THREE.Group();
  const leaf = new THREE.Mesh(new THREE.BoxGeometry(1, 1, 1), new THREE.MeshBasicMaterial());
  middle.add(leaf);
  holder.add(middle);
  assert.equal(C.resolveSlotId(leaf), "Writer");
  assert.equal(C.resolveSlotId(middle), "Writer");
  assert.equal(C.resolveSlotId(holder), "Writer");
  assert.equal(C.resolveSlotId(new THREE.Group()), null);
  assert.equal(C.resolveSlotId(null), null);
  // A non-string slot id is not an identity.
  const bogus = new THREE.Group();
  bogus.userData.slotId = 7;
  assert.equal(C.resolveSlotId(bogus), null);
});

test("approachAngle turns the short way round and never winds up", () => {
  assert.equal(C.approachAngle(0, 0, 10, 1), 0);
  const half = C.approachAngle(0, Math.PI / 2, 10, 1);
  assert.ok(half > 0 && half < Math.PI / 2, `did not ease toward the target: ${half}`);
  // From 170 degrees to -170 degrees the short way is through 180, not through 0.
  const across = C.approachAngle((170 * Math.PI) / 180, (-170 * Math.PI) / 180, 10, 1);
  assert.ok(Math.abs(across) > (170 * Math.PI) / 180, `turned the long way: ${across}`);
  assert.ok(Math.abs(across) <= Math.PI);
  for (const bad of [Number.NaN, Number.POSITIVE_INFINITY]) {
    assert.equal(C.approachAngle(bad, 0, 10, 1), 0);
    assert.equal(C.approachAngle(0, bad, 10, 1), 0);
  }
  assert.equal(C.approachAngle(1, 2, 0, 1), 1, "a zero rate must not turn");
  assert.equal(C.approachAngle(1, 2, 10, 0), 1, "a zero step must not turn");
});

// -------------------------------------------------------------- the dressing

test("dressing puts a person in the holder and turns the body into a status disc", () => {
  const { office, avatar } = avatarFor("CEO");
  const before = avatar.body.position.y;
  const dressed = C.dressAvatar(avatar, ASSETS, C.lookFor("CEO", ASSETS.length));
  assert.ok(dressed, "the avatar was not dressed");

  const model = dressedModel(avatar);
  assert.equal(model.parent, avatar.root);
  assert.equal(avatar.body.scale.y, C.STATUS_DISC_SCALE_Y);
  assert.equal(avatar.body.scale.x, C.STATUS_DISC_RADIUS / L.AVATAR_R);
  assert.equal(avatar.body.scale.z, C.STATUS_DISC_RADIUS / L.AVATAR_R);
  assert.ok(avatar.body.position.y < before / 10, "the body is still standing, not lying under the feet");

  const box = boxOf(model);
  assert.ok(
    Math.abs(box.max.y - box.min.y - C.CHARACTER_HEIGHT) < 0.02,
    `the person is ${box.max.y - box.min.y} tall, not ${C.CHARACTER_HEIGHT}`,
  );
  assert.ok(Math.abs(box.min.y) < 0.02, `the feet are at y=${box.min.y}, not on the floor`);

  dressed.dispose();
  assert.equal(avatar.root.children.length, 1, "the model was not removed on dispose");
  assert.equal(avatar.body.scale.y, 1, "the body was not restored on dispose");
  assert.equal(avatar.body.position.y, before, "the body was not restored on dispose");
  office.dispose();
});

test("every mesh of a dressed character names its agent, so a click anywhere on it works", () => {
  const { office, avatar } = avatarFor("Programmer-1");
  const dressed = C.dressAvatar(avatar, ASSETS, C.lookFor("Programmer-1", ASSETS.length));
  assert.ok(dressed);
  const model = dressedModel(avatar);
  let meshes = 0;
  model.traverse((o: any) => {
    assert.equal(o.userData.slotId, "Programmer-1");
    if (o.isMesh) meshes++;
  });
  assert.ok(meshes > 1, "the character is a single mesh, so this test proves nothing");
  dressed.dispose();
  office.dispose();
});

test("the idle clip is playing, so nobody stands in the T-pose", () => {
  const { office, avatar } = avatarFor("QC");
  const look = C.lookFor("QC", ASSETS.length);
  // The model as it was loaded is the T-pose the agent must never show.
  const tposeHand = worldOf(ASSETS[look.asset].scene, "MiddleHandL").x;
  assert.ok(Math.abs(tposeHand) > 0.7, `the loaded hand is at x=${tposeHand}: not a T-pose`);

  const dressed = C.dressAvatar(avatar, ASSETS, look);
  assert.ok(dressed);
  const model = dressedModel(avatar);
  const atDress = localOf(model, "MiddleHandL").x;
  assert.ok(
    Math.abs(atDress) < Math.abs(tposeHand) * 0.75,
    `the agent was dressed with its hand at x=${atDress}: it is standing in the T-pose`,
  );

  dressed.update(0.6);
  const later = localOf(model, "MiddleHandL").x;
  assert.ok(
    Math.abs(later - atDress) > 1e-4,
    "the hand did not move at all over 0.6s, so the idle clip is not playing",
  );
  assert.ok(
    Math.abs(later) < Math.abs(tposeHand) * 0.75,
    `the hand drifted back out to x=${later}`,
  );
  dressed.dispose();
  office.dispose();
});

test("two agents do not share a skeleton", () => {
  const a = avatarFor("Writer");
  const b = avatarFor("Writer-1");
  const da = C.dressAvatar(a.avatar, ASSETS, C.lookFor("Writer", ASSETS.length));
  const db = C.dressAvatar(b.avatar, ASSETS, C.lookFor("Writer-1", ASSETS.length));
  assert.ok(da && db);
  const skeletonOf = (model: any) => {
    let sk: any = null;
    model.traverse((o: any) => {
      if (o.isSkinnedMesh && !sk) sk = o.skeleton;
    });
    assert.ok(sk, "the model has no skeleton");
    return sk;
  };
  const sa = skeletonOf(dressedModel(a.avatar));
  const sb = skeletonOf(dressedModel(b.avatar));
  assert.notEqual(sa, sb, "both agents share one skeleton, so they would move as one");
  assert.notEqual(sa.bones[0], sb.bones[0], "both agents share bones");
  da.dispose();
  db.dispose();
  a.office.dispose();
  b.office.dispose();
});

test("the clothes are tinted per agent and the skin is left alone", () => {
  const a = avatarFor("Engineer");
  const b = avatarFor("Engineer-1");
  const la = C.lookFor("Engineer", ASSETS.length);
  const lb = C.lookFor("Engineer-1", ASSETS.length);
  const sourceShirtA = materialNamed(ASSETS[la.asset].scene, "Shirt");
  const sourceSkinA = materialNamed(ASSETS[la.asset].scene, "Skin");
  assert.ok(sourceShirtA && sourceSkinA, "the source model has no shirt or skin material");
  const authoredShirt = sourceShirtA.color.getHex();

  const da = C.dressAvatar(a.avatar, ASSETS, la);
  const db = C.dressAvatar(b.avatar, ASSETS, lb);
  assert.ok(da && db);
  const ma = dressedModel(a.avatar);
  const mb = dressedModel(b.avatar);

  const shirtA = materialNamed(ma, "Shirt");
  const shirtB = materialNamed(mb, "Shirt");
  assert.ok(shirtA && shirtB, "one of the characters has no shirt material");
  assert.equal(shirtA.color.getHex(), C.SHIRT_COLORS[la.shirt], "agent A is not wearing its look's shirt");
  assert.equal(shirtB.color.getHex(), C.SHIRT_COLORS[lb.shirt], "agent B is not wearing its look's shirt");
  assert.notEqual(shirtA, sourceShirtA, "the tinted shirt is the source's own material, so everyone matches");
  assert.notEqual(shirtB, sourceShirtA, "the tinted shirt is the source's own material, so everyone matches");

  const skinA = materialNamed(ma, "Skin");
  assert.equal(skinA, sourceSkinA, "the skin material was cloned, and it must not be tinted at all");

  // Tinting must not leak into the model the next agent is cloned from.
  assert.equal(
    materialNamed(ASSETS[la.asset].scene, "Shirt").color.getHex(),
    authoredShirt,
    "tinting leaked into the shared model",
  );
  da.dispose();
  db.dispose();
  a.office.dispose();
  b.office.dispose();
});

test("the status colour still reaches a dressed agent", () => {
  const { office, avatar } = avatarFor("Sales");
  const dressed = C.dressAvatar(avatar, ASSETS, C.lookFor("Sales", ASSETS.length));
  assert.ok(dressed);
  const before = avatar.body.material;
  office.setStatus("Sales", "talking");
  assert.notEqual(avatar.body.material, before, "a dressed agent stopped showing its status");
  assert.equal(avatar.body.material.color.getHex(), S.STATUS_COLORS.talking);
  dressed.dispose();
  office.dispose();
});

test("dressing refuses an empty wardrobe and an asset with no idle clip", () => {
  const { office, avatar } = avatarFor("CFO");
  assert.equal(C.dressAvatar(avatar, [], C.lookFor("CFO", 2)), null, "dressed an avatar with no models");
  assert.equal(avatar.root.children.length, 1, "a model was attached with no models to attach");

  const noIdle = { ...SUIT, clips: SUIT.clips.filter((c: any) => !c.name.endsWith("_Idle")) };
  assert.equal(C.dressAvatar(avatar, [noIdle], C.lookFor("CFO", 1)), null, "dressed a T-posed agent");
  assert.equal(avatar.root.children.length, 1, "a T-posed model was left in the room");
  assert.equal(avatar.body.scale.y, 1, "the body was squashed for a dressing that never happened");
  office.dispose();
});

test("the operator needs a walk clip, and blends into it", () => {
  const { office, avatar } = avatarFor("COO");
  const noWalk = { ...SUIT, clips: SUIT.clips.filter((c: any) => !c.name.endsWith("_Walk")) };
  assert.equal(
    C.dressWalker(avatar, [noWalk], C.lookFor("operator", 1)),
    null,
    "an operator with no walk clip would slide around in an idle pose",
  );
  assert.equal(avatar.root.children.length, 1, "the failed dressing left a model behind");

  const walker = C.dressWalker(avatar, ASSETS, C.lookFor("operator", ASSETS.length), {
    shirt: C.OPERATOR_SHIRT,
  });
  assert.ok(walker, "the operator was not dressed");
  const model = dressedModel(avatar);
  assert.equal(materialNamed(model, "Shirt").color.getHex(), C.OPERATOR_SHIRT, "the operator lost its green");

  walker.setMoving(true);
  for (let i = 0; i < 40; i++) walker.update(0.05);
  const stride = Math.abs(localOf(model, "FootL").z - localOf(model, "FootR").z);
  assert.ok(stride > 0.1, `the feet are ${stride} apart after two seconds of walking: it is not walking`);

  walker.setMoving(false);
  for (let i = 0; i < 60; i++) walker.update(0.05);
  const standing = Math.abs(localOf(model, "FootL").z - localOf(model, "FootR").z);
  assert.ok(standing < stride, "the operator never came back to a standstill");

  walker.dispose();
  office.dispose();
});

test("the walker turns its holder toward a heading", () => {
  const { office, avatar } = avatarFor("Integrator");
  const walker = C.dressWalker(avatar, ASSETS, C.lookFor("operator", ASSETS.length));
  assert.ok(walker);
  avatar.root.rotation.y = 0;
  walker.face(Math.PI / 2, 1);
  assert.ok(avatar.root.rotation.y > 0.5, `did not turn toward the heading: ${avatar.root.rotation.y}`);
  assert.ok(Math.abs(avatar.root.rotation.y) <= Math.PI);
  walker.dispose();
  office.dispose();
});

test("disposing the loaded models does not throw", async () => {
  const fresh = await loadModel("agent-suit.glb");
  assert.doesNotThrow(() => C.disposeCharacterAssets([fresh]));
  assert.doesNotThrow(() => C.disposeCharacterAssets([]));
});

// --------------------------------------------------------------- the loading

test("a model that cannot be fetched is reported, not dressed", async () => {
  const result = await C.loadCharacterAssets(["/models/there-is-no-such-model.glb"]);
  assert.deepEqual(result.assets, []);
  assert.deepEqual(result.failed, ["/models/there-is-no-such-model.glb"]);
});

test("an empty url list loads nothing and fails nothing", async () => {
  const result = await C.loadCharacterAssets([]);
  assert.deepEqual(result.assets, []);
  assert.deepEqual(result.failed, []);
});
