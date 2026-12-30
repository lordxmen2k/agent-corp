import * as THREE from 'three'
import { GLTFLoader } from 'three/addons/loaders/GLTFLoader.js'
import { clone as cloneSkinned } from 'three/addons/utils/SkeletonUtils.js'
import { CAPSULE_HEIGHT, type Avatar } from './scene'
import { AVATAR_R } from './layout'

/**
 * THE PEOPLE.
 *
 * The room's figures are two low-poly rigged characters (CC0, Quaternius)
 * built by `scripts/prepare-characters.mjs` into `public/models`. This module
 * loads them, clones one per agent, gives each agent its own clothes and
 * hair colours so a crew of 33 does not read as 33 copies, and plays the
 * idle clip so nobody stands in the T-pose the models rest in.
 *
 * Nothing here is required for the room to work: every function degrades to
 * null and the caller keeps the capsule the scene already built. A model
 * that fails to download, or that arrives without the clips this module
 * needs, leaves the capsule in place rather than putting a broken figure in
 * the room.
 */

/** The files `scripts/prepare-characters.mjs` writes, relative to the site root. */
export const CHARACTER_FILES = ['agent-suit.glb', 'agent-jacket.glb'] as const

/** How tall a person stands in the room, world units. */
export const CHARACTER_HEIGHT = 1.7
/** The capsule is squashed to this fraction of its height to become the disc
 *  a person stands on. It keeps the status colour and stays pickable. */
export const STATUS_DISC_SCALE_Y = 0.03
/** The disc is wider than the capsule it came from. An agent on the north or
 *  east wall stands behind its desk as the camera sees it, and the desk
 *  hides the floor for about a unit behind its front edge: at the capsule's
 *  own radius the status colour vanished completely on half the room. */
export const STATUS_DISC_RADIUS = 0.62
const STATUS_DISC_THICKNESS = CAPSULE_HEIGHT * STATUS_DISC_SCALE_Y

/** Which palette a material name is tinted from. Names absent here are left
 *  exactly as the model authored them, which keeps skin, eyes and shoes. */
type PaletteKey = 'shirt' | 'pants' | 'hair' | 'accent'

const TINT_TARGETS: Record<string, PaletteKey> = {
  Shirt: 'shirt',
  Pants: 'pants',
  Hair: 'hair',
  HairBase: 'hair',
  TieTexture: 'accent',
}

export const SHIRT_COLORS = [0x1f2937, 0x1e3a8a, 0x7f1d1d, 0x14532d, 0x4338ca, 0x0f766e, 0x92400e, 0x374151] as const
export const PANTS_COLORS = [0x111827, 0x1f2937, 0x334155, 0x292524, 0x1e293b] as const
export const HAIR_COLORS = [0x1c1917, 0x451a03, 0x78350f, 0x9ca3af, 0x0f172a, 0xb45309] as const
export const ACCENT_COLORS = [0xb91c1c, 0x1d4ed8, 0x047857, 0x6d28d9, 0xb45309, 0x475569] as const

/** The operator keeps the green the capsule had, so "green is me" survives. */
export const OPERATOR_SHIRT = 0x22c55e

export interface CharacterAsset {
  scene: THREE.Object3D
  clips: THREE.AnimationClip[]
  /** Rest-pose height in world units, and where the soles sit. */
  height: number
  minY: number
}

/** What an agent wears. Indices, not colours, so a look is a stable fact
 *  about a slot id rather than something that changes when a palette grows. */
export interface Look {
  asset: number
  shirt: number
  pants: number
  hair: number
  accent: number
  /** Where in the idle clip this agent starts, 0 to 1, so the room does not
   *  breathe in unison. */
  phase: number
}

export interface TintOverride {
  shirt?: number
  pants?: number
  hair?: number
  accent?: number
}

/** FNV-1a over the slot id. Deterministic: the same agent is always dressed
 *  the same way, across reloads and across machines. */
export function hashSlotId(slotId: string): number {
  let h = 0x811c9dc5
  for (let i = 0; i < slotId.length; i++) {
    h ^= slotId.charCodeAt(i)
    h = Math.imul(h, 0x01000193)
  }
  return h >>> 0
}

/** A second, independent hash of the first, so shirt and trousers do not
 *  move together when a slot id changes by one character. */
function mix(h: number, salt: number): number {
  let x = (h ^ Math.imul(salt, 0x9e3779b1)) >>> 0
  x = Math.imul(x ^ (x >>> 16), 0x85ebca6b) >>> 0
  x = Math.imul(x ^ (x >>> 13), 0xc2b2ae35) >>> 0
  return (x ^ (x >>> 16)) >>> 0
}

const pick = (h: number, salt: number, size: number): number =>
  size <= 0 ? 0 : mix(h, salt) % size

export function lookFor(slotId: string, assetCount: number): Look {
  const h = hashSlotId(slotId)
  return {
    asset: pick(h, 1, assetCount),
    shirt: pick(h, 2, SHIRT_COLORS.length),
    pants: pick(h, 3, PANTS_COLORS.length),
    hair: pick(h, 4, HAIR_COLORS.length),
    accent: pick(h, 5, ACCENT_COLORS.length),
    phase: mix(h, 6) / 0x100000000,
  }
}

/** The scale that makes a model of `height` stand `target` tall. A model
 *  with no usable height is left at its authored scale rather than
 *  collapsed to nothing. */
export function fitScale(height: number, target: number): number {
  if (!Number.isFinite(height) || height <= 0) return 1
  if (!Number.isFinite(target) || target <= 0) return 1
  return target / height
}

/** The slot id an object belongs to, walking up to the holder that owns it.
 *  A character is many meshes; a click on any of them names the agent. */
export function resolveSlotId(object: THREE.Object3D | null): string | null {
  let node: THREE.Object3D | null = object
  while (node) {
    if (typeof node.userData.slotId === 'string') return node.userData.slotId
    node = node.parent
  }
  return null
}

/**
 * Turn `current` toward `target` along the shorter arc, easing at `rate`
 * per second. The result stays in [-PI, PI] so a heading never winds up.
 */
export function approachAngle(current: number, target: number, rate: number, dt: number): number {
  if (!Number.isFinite(current) || !Number.isFinite(target)) return 0
  if (!Number.isFinite(rate) || !Number.isFinite(dt) || dt <= 0 || rate <= 0) return current
  let delta = (target - current) % (2 * Math.PI)
  if (delta > Math.PI) delta -= 2 * Math.PI
  if (delta < -Math.PI) delta += 2 * Math.PI
  const next = current + delta * (1 - Math.exp(-rate * dt))
  const wrapped = next % (2 * Math.PI)
  return wrapped > Math.PI ? wrapped - 2 * Math.PI : wrapped < -Math.PI ? wrapped + 2 * Math.PI : wrapped
}

const clipNamed = (clips: readonly THREE.AnimationClip[], suffix: string): THREE.AnimationClip | null =>
  clips.find((c) => c.name.endsWith(suffix)) ?? null

/**
 * Download the character models. A file that fails, or that has no idle
 * clip, is reported in `failed` and left out: an idle clip is not optional,
 * because the models rest in a T-pose and a T-posed agent is worse than a
 * capsule.
 */
export async function loadCharacterAssets(
  urls: readonly string[],
): Promise<{ assets: CharacterAsset[]; failed: string[] }> {
  const loader = new GLTFLoader()
  const settled = await Promise.all(
    urls.map(async (url) => {
      try {
        const gltf = await loader.loadAsync(url)
        if (!clipNamed(gltf.animations, '_Idle')) return { url, asset: null }
        const box = new THREE.Box3().setFromObject(gltf.scene)
        const height = box.max.y - box.min.y
        if (!Number.isFinite(height) || height <= 0) return { url, asset: null }
        return {
          url,
          asset: { scene: gltf.scene, clips: gltf.animations, height, minY: box.min.y } as CharacterAsset,
        }
      } catch {
        return { url, asset: null }
      }
    }),
  )
  return {
    assets: settled.map((s) => s.asset).filter((a): a is CharacterAsset => a !== null),
    failed: settled.filter((s) => s.asset === null).map((s) => s.url),
  }
}

export interface Dressed {
  update(dt: number): void
  dispose(): void
}

export interface Walker extends Dressed {
  /** Blend toward the walk clip or back to idle. */
  setMoving(moving: boolean): void
  /** Turn the holder toward a heading, easing. */
  face(angle: number, dt: number): void
}

interface Attached {
  model: THREE.Object3D
  mixer: THREE.AnimationMixer
  owned: THREE.Material[]
  idle: THREE.AnimationClip
  walk: THREE.AnimationClip | null
}

function attach(
  avatar: Avatar,
  asset: CharacterAsset,
  look: Look,
  override: TintOverride | undefined,
): Attached | null {
  const idle = clipNamed(asset.clips, '_Idle')
  if (!idle) return null

  const scale = fitScale(asset.height, CHARACTER_HEIGHT)
  const model = cloneSkinned(asset.scene)
  model.scale.setScalar(scale)
  model.position.set(0, -asset.minY * scale, 0)

  const colours: Record<PaletteKey, number> = {
    shirt: override?.shirt ?? SHIRT_COLORS[look.shirt % SHIRT_COLORS.length],
    pants: override?.pants ?? PANTS_COLORS[look.pants % PANTS_COLORS.length],
    hair: override?.hair ?? HAIR_COLORS[look.hair % HAIR_COLORS.length],
    accent: override?.accent ?? ACCENT_COLORS[look.accent % ACCENT_COLORS.length],
  }

  const owned: THREE.Material[] = []
  model.traverse((node) => {
    node.userData.slotId = avatar.slotId
    const mesh = node as THREE.Mesh
    if (!mesh.isMesh || Array.isArray(mesh.material)) return
    const source = mesh.material as THREE.Material
    const key = TINT_TARGETS[source.name]
    if (!key) return
    const tinted = source.clone()
    tinted.name = source.name
    ;(tinted as THREE.MeshStandardMaterial).color.setHex(colours[key])
    owned.push(tinted)
    mesh.material = tinted
  })

  avatar.root.add(model)
  // The capsule stops being a body and becomes the disc under the feet.
  const widen = STATUS_DISC_RADIUS / AVATAR_R
  avatar.body.scale.set(widen, STATUS_DISC_SCALE_Y, widen)
  avatar.body.position.y = STATUS_DISC_THICKNESS / 2

  const mixer = new THREE.AnimationMixer(model)
  return { model, mixer, owned, idle, walk: clipNamed(asset.clips, '_Walk') }
}

function detach(avatar: Avatar, attached: Attached): void {
  attached.mixer.stopAllAction()
  attached.mixer.uncacheRoot(attached.model)
  avatar.root.remove(attached.model)
  attached.owned.forEach((m) => m.dispose())
  attached.model.traverse((node) => {
    const skinned = node as THREE.SkinnedMesh
    // Every clone owns its skeleton and the bone texture that comes with it.
    // The geometry is shared with the loaded model and must stay alive.
    if (skinned.isSkinnedMesh) skinned.skeleton.dispose()
  })
  avatar.body.scale.set(1, 1, 1)
  avatar.body.position.y = CAPSULE_HEIGHT / 2
}

/** Put a person in an agent's place, idling. Null leaves the capsule. */export function dressAvatar(
  avatar: Avatar,
  assets: readonly CharacterAsset[],
  look: Look,
  override?: TintOverride,
): Dressed | null {
  const asset = assets[look.asset]
  if (!asset) return null
  const attached = attach(avatar, asset, look, override)
  if (!attached) return null
  const action = attached.mixer.clipAction(attached.idle)
  action.play()
  attached.mixer.setTime(look.phase * attached.idle.duration)
  return {
    update(dt) {
      attached.mixer.update(dt)
    },
    dispose() {
      detach(avatar, attached)
    },
  }
}

/**
 * Put a person in the operator's place, who walks when the operator walks.
 * Null when there is no walk clip: an operator sliding around in an idle
 * pose is worse than the capsule.
 */
export function dressWalker(
  avatar: Avatar,
  assets: readonly CharacterAsset[],
  look: Look,
  override?: TintOverride,
): Walker | null {
  const asset = assets[look.asset]
  if (!asset) return null
  const attached = attach(avatar, asset, look, override)
  if (!attached || !attached.walk) {
    if (attached) detach(avatar, attached)
    return null
  }
  const idle = attached.mixer.clipAction(attached.idle)
  const walk = attached.mixer.clipAction(attached.walk)
  idle.play()
  walk.play()
  walk.setEffectiveWeight(0)
  let blend = 0
  let moving = false
  return {
    setMoving(next) {
      moving = next
    },
    face(angle, dt) {
      avatar.root.rotation.y = approachAngle(avatar.root.rotation.y, angle, 10, dt)
    },
    update(dt) {
      const target = moving ? 1 : 0
      blend += (target - blend) * (1 - Math.exp(-12 * dt))
      if (Math.abs(target - blend) < 0.001) blend = target
      walk.setEffectiveWeight(blend)
      idle.setEffectiveWeight(1 - blend)
      attached.mixer.update(dt)
    },
    dispose() {
      detach(avatar, attached)
    },
  }
}

/**
 * Release the loaded models' GPU memory. Call this only after every
 * dressing made from them has been disposed: clones share these geometries.
 */
export function disposeCharacterAssets(assets: readonly CharacterAsset[]): void {
  for (const asset of assets) {
    asset.scene.traverse((node) => {
      const mesh = node as THREE.Mesh
      if (!mesh.isMesh) return
      mesh.geometry.dispose()
      const materials = Array.isArray(mesh.material) ? mesh.material : [mesh.material]
      materials.forEach((m) => m.dispose())
      const skinned = node as THREE.SkinnedMesh
      if (skinned.isSkinnedMesh) skinned.skeleton.dispose()
    })
  }
}
