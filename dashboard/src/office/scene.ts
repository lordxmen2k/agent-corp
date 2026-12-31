import * as THREE from 'three'
import { AVATAR_R, DESK_W, DESK_D, type OfficeLayout } from './layout'
import type { AgentSlot } from './roster'

/**
 * THE SCENE GRAPH.
 *
 * Plain three, no WebGL needed to build it, so the room is testable in Node.
 * Geometry and materials are shared: one capsule for every agent, one box
 * for every desk, one material per status colour.
 *
 * Every agent is a HOLDER group standing on the floor with the capsule as
 * its body. The capsule is the fallback figure and, once a real character
 * model is attached, it is squashed into the status disc the character
 * stands on. Keeping both in one holder is what lets the room show people
 * without giving up the capsule that the headless tests and the no-WebGL
 * fallback depend on.
 */

export const STATUS_COLORS: Record<string, number> = {
  // The company crew's vocabulary (`last_action` on a worker seat).
  idle: 0x64748b,
  waiting: 0xf59e0b,
  talking: 0x38bdf8,
  // The v2 Bots' own vocabulary (`status` on a Bot). Two of these are
  // what the deployed product reported on 2026-12-30 -- `starting` on
  // ten Bots and `active` on the local one -- and the rest are the
  // values the server's BotStatus declares. `active` is NOT in that
  // declared union and IS what the server sends, which is why this map
  // is keyed by the word rather than by a type. A colour for a declared
  // value is not a colour for a value nobody has seen: the neutral
  // fallback below is what an unrecognised word gets.
  starting: 0xf59e0b,
  active: 0x34d399,
  running: 0x38bdf8,
  paused: 0x64748b,
  error: 0xf87171,
  superseded: 0x6b7280,
}

/** The colour for a `last_action` nobody has observed. */
export const NEUTRAL_COLOR = 0x9ca3af

export function statusColor(lastAction: string): number {
  // Own keys only: a prototype key such as "constructor" or "toString"
  // resolves to a function on the object literal, which is not a colour.
  return Object.hasOwn(STATUS_COLORS, lastAction) ? STATUS_COLORS[lastAction] : NEUTRAL_COLOR
}

export const AVATAR_BODY = 0.9
/** The capsule's full height, tip to tip. */
export const CAPSULE_HEIGHT = AVATAR_BODY + 2 * AVATAR_R
const DESK_HEIGHT = 0.7
const TABLE_HEIGHT = 0.7
const FLOOR_THICKNESS = 0.1

/** An agent's place in the room: the group on the floor and the figure in it. */
export interface Avatar {
  slotId: string
  root: THREE.Group
  body: THREE.Mesh
}

/**
 * A holder on the floor carrying a capsule body centred above it. The caller
 * owns the geometry and the material and must dispose them.
 */
export function makeAvatar(
  name: string,
  geometry: THREE.BufferGeometry,
  material: THREE.Material,
): { root: THREE.Group; body: THREE.Mesh } {
  const root = new THREE.Group()
  root.name = name
  const body = new THREE.Mesh(geometry, material)
  body.name = `${name}:body`
  body.position.y = CAPSULE_HEIGHT / 2
  root.add(body)
  return { root, body }
}

export interface OfficeScene {
  group: THREE.Group
  setStatus(slotId: string, lastAction: string): void
  /** Every agent's holder, in desk order. */
  avatars(): Avatar[]
  avatarOf(slotId: string): THREE.Group | undefined
  /** The capsule inside a holder. It carries the status colour. */
  bodyOf(slotId: string): THREE.Mesh | undefined
  dispose(): void
}

export function buildOffice(layout: OfficeLayout, roster: AgentSlot[]): OfficeScene {
  const group = new THREE.Group()
  const geometries: THREE.BufferGeometry[] = []
  const materials: THREE.Material[] = []
  const track = <T extends THREE.BufferGeometry>(g: T): T => { geometries.push(g); return g }
  const trackMat = <T extends THREE.Material>(m: T): T => { materials.push(m); return m }

  const unitBox = track(new THREE.BoxGeometry(1, 1, 1))
  const capsule = track(new THREE.CapsuleGeometry(AVATAR_R, AVATAR_BODY, 4, 12))

  const deskMat = trackMat(new THREE.MeshStandardMaterial({ color: 0x334155 }))
  const floorMat = trackMat(new THREE.MeshStandardMaterial({ color: 0x1e293b }))
  const tableMat = trackMat(new THREE.MeshStandardMaterial({ color: 0x475569 }))

  const statusMats = new Map<number, THREE.MeshStandardMaterial>()
  const matFor = (color: number): THREE.MeshStandardMaterial => {
    let m = statusMats.get(color)
    if (!m) {
      m = trackMat(new THREE.MeshStandardMaterial({ color }))
      statusMats.set(color, m)
    }
    return m
  }

  const roomW = layout.room.maxX - layout.room.minX
  const roomD = layout.room.maxZ - layout.room.minZ
  const floor = new THREE.Mesh(unitBox, floorMat)
  floor.name = 'floor'
  floor.scale.set(roomW, FLOOR_THICKNESS, roomD)
  floor.position.set(0, -FLOOR_THICKNESS / 2, 0)
  group.add(floor)

  const avatars: Avatar[] = []
  const bySlot = new Map<string, Avatar>()

  for (const p of layout.desks) {
    const slot = roster.find((s) => s.slotId === p.slotId)
    const northSouth = p.wall === 'north' || p.wall === 'south'

    const desk = new THREE.Mesh(unitBox, deskMat)
    desk.name = `desk:${p.slotId}`
    desk.scale.set(northSouth ? DESK_W : DESK_D, DESK_HEIGHT, northSouth ? DESK_D : DESK_W)
    desk.position.set(p.desk.x, DESK_HEIGHT / 2, p.desk.z)
    group.add(desk)

    const { root, body } = makeAvatar(
      `avatar:${p.slotId}`,
      capsule,
      matFor(statusColor(slot?.lastAction ?? 'idle')),
    )
    root.userData.slotId = p.slotId
    root.position.set(p.avatar.x, 0, p.avatar.z)
    root.rotation.y = p.facing
    group.add(root)
    const avatar: Avatar = { slotId: p.slotId, root, body }
    avatars.push(avatar)
    bySlot.set(p.slotId, avatar)
  }

  if (layout.table) {
    const t = layout.table
    const table = new THREE.Mesh(unitBox, tableMat)
    table.name = 'table'
    table.scale.set(t.maxX - t.minX, TABLE_HEIGHT, t.maxZ - t.minZ)
    table.position.set((t.minX + t.maxX) / 2, TABLE_HEIGHT / 2, (t.minZ + t.maxZ) / 2)
    group.add(table)
  }

  return {
    group,
    setStatus(slotId, lastAction) {
      const avatar = bySlot.get(slotId)
      if (!avatar) return
      avatar.body.material = matFor(statusColor(lastAction))
    },
    avatars: () => avatars,
    avatarOf: (slotId) => bySlot.get(slotId)?.root,
    bodyOf: (slotId) => bySlot.get(slotId)?.body,
    dispose() {
      geometries.forEach((g) => g.dispose())
      materials.forEach((m) => m.dispose())
      geometries.length = 0
      materials.length = 0
      statusMats.clear()
      avatars.length = 0
      bySlot.clear()
      group.clear()
    },
  }
}
