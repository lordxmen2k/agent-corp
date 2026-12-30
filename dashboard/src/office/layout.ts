import type { AgentSlot } from './roster'

/**
 * THE ROOM.
 *
 * Desks line all four walls and face inward. The meeting table sits in the
 * middle of the open floor. The operator walks the ring between them, so
 * position means something: departments are literal stretches of wall,
 * because the roster is sorted by role family and placed in order around
 * the perimeter.
 *
 * Along the inward axis from a wall the order is: wall, agent avatar, desk,
 * operator visit point.
 */

export interface Vec2 { x: number; z: number }
export interface Rect { minX: number; maxX: number; minZ: number; maxZ: number }
export type Wall = 'north' | 'east' | 'south' | 'west'

export interface Footprint {
  kind: 'desk' | 'avatar' | 'table'
  minX: number
  maxX: number
  minZ: number
  maxZ: number
}

export interface DeskPlacement {
  slotId: string
  order: number
  wall: Wall
  /** Rotation about y, radians, pointing inward. */
  facing: number
  avatar: Vec2
  desk: Vec2
  visit: Vec2
}

export interface OfficeLayout {
  desks: DeskPlacement[]
  room: Rect
  table: Rect | null
  footprints: Footprint[]
}

export const DESK_PITCH = 2.2
export const DESK_W = 1.6
export const DESK_D = 0.8
export const AVATAR_R = 0.35
export const AVATAR_INSET = 0.9
export const DESK_INSET = 1.8
export const VISIT_INSET = 3.1
export const CORNER_GAP = 2.2
export const TABLE_MARGIN = 3.0
export const TABLE_MAX_W = 8.0
export const TABLE_MAX_D = 4.0
export const TABLE_MIN_HALF = 1.5
export const MIN_CLEARANCE = 0.2

/** How many desks each long and short wall can hold for a crew of n. */
export function sideCounts(n: number): { long: number; short: number } {
  if (n <= 0) return { long: 0, short: 0 }
  const long = Math.ceil(n / 4)
  // Every non-empty crew gets at least one desk per short wall, so the room
  // is always deep enough for VISIT_INSET on both short walls. A zero short
  // side would leave a crew of 1 or 2 with a room shallower than VISIT_INSET,
  // flipping their visit points across the centre and through the desks.
  const short = Math.max(1, Math.ceil((n - 2 * long) / 2))
  return { long, short }
}

/**
 * The inward normal of each wall, as a yaw angle. The avatar behind a desk
 * looks along it, toward the room.
 */
const FACING: Record<Wall, number> = {
  north: Math.atan2(0, 1),
  east: Math.atan2(-1, 0),
  south: Math.atan2(0, -1),
  west: Math.atan2(1, 0),
}

function placeOnWall(
  slot: AgentSlot,
  order: number,
  wall: Wall,
  k: number,
  width: number,
  depth: number,
): DeskPlacement {
  const halfW = width / 2
  const halfD = depth / 2
  const northSouth = wall === 'north' || wall === 'south'
  const along = northSouth ? halfW : halfD

  // The ring is continuous: north runs west to east, east runs north to
  // south, south runs east to west, west runs south to north.
  const step = DESK_PITCH * (k + 0.5)
  const at = wall === 'north' || wall === 'east' ? -along + CORNER_GAP + step : along - CORNER_GAP - step

  let avatar: Vec2
  let desk: Vec2
  let visit: Vec2
  if (wall === 'north') {
    avatar = { x: at, z: -halfD + AVATAR_INSET }
    desk = { x: at, z: -halfD + DESK_INSET }
    visit = { x: at, z: -halfD + VISIT_INSET }
  } else if (wall === 'south') {
    avatar = { x: at, z: halfD - AVATAR_INSET }
    desk = { x: at, z: halfD - DESK_INSET }
    visit = { x: at, z: halfD - VISIT_INSET }
  } else if (wall === 'east') {
    avatar = { x: halfW - AVATAR_INSET, z: at }
    desk = { x: halfW - DESK_INSET, z: at }
    visit = { x: halfW - VISIT_INSET, z: at }
  } else {
    avatar = { x: -halfW + AVATAR_INSET, z: at }
    desk = { x: -halfW + DESK_INSET, z: at }
    visit = { x: -halfW + VISIT_INSET, z: at }
  }

  return { slotId: slot.slotId, order, wall, facing: FACING[wall], avatar, desk, visit }
}

function rectAround(c: Vec2, halfX: number, halfZ: number): Rect {
  return { minX: c.x - halfX, maxX: c.x + halfX, minZ: c.z - halfZ, maxZ: c.z + halfZ }
}

export function layoutOffice(roster: AgentSlot[]): OfficeLayout {
  const n = roster.length
  const { long, short } = sideCounts(n)
  const width = long * DESK_PITCH + 2 * CORNER_GAP
  const depth = short * DESK_PITCH + 2 * CORNER_GAP
  const room: Rect = { minX: -width / 2, maxX: width / 2, minZ: -depth / 2, maxZ: depth / 2 }

  const caps: { wall: Wall; cap: number }[] = [
    { wall: 'north', cap: long },
    { wall: 'east', cap: short },
    { wall: 'south', cap: long },
    { wall: 'west', cap: short },
  ]

  const desks: DeskPlacement[] = []
  let i = 0
  for (const { wall, cap } of caps) {
    for (let k = 0; k < cap && i < n; k++, i++) {
      desks.push(placeOnWall(roster[i], i, wall, k, width, depth))
    }
  }

  const footprints: Footprint[] = []
  for (const d of desks) {
    const northSouth = d.wall === 'north' || d.wall === 'south'
    // The desk's long axis runs along the wall.
    const halfX = northSouth ? DESK_W / 2 : DESK_D / 2
    const halfZ = northSouth ? DESK_D / 2 : DESK_W / 2
    footprints.push({ kind: 'desk', ...rectAround(d.desk, halfX, halfZ) })
    // The avatar footprint is its bounding square, which is conservative:
    // clearing the square clears the circle.
    footprints.push({ kind: 'avatar', ...rectAround(d.avatar, AVATAR_R, AVATAR_R) })
  }

  const halfTableW = Math.min(TABLE_MAX_W / 2, width / 2 - VISIT_INSET - TABLE_MARGIN)
  const halfTableD = Math.min(TABLE_MAX_D / 2, depth / 2 - VISIT_INSET - TABLE_MARGIN)
  const table: Rect | null =
    halfTableW >= TABLE_MIN_HALF && halfTableD >= TABLE_MIN_HALF
      ? { minX: -halfTableW, maxX: halfTableW, minZ: -halfTableD, maxZ: halfTableD }
      : null
  if (table) footprints.push({ kind: 'table', ...table })

  return { desks, room, table, footprints }
}

function pointSegDist(p: Vec2, a: Vec2, b: Vec2): number {
  const dx = b.x - a.x
  const dz = b.z - a.z
  const len2 = dx * dx + dz * dz
  if (len2 === 0) return Math.hypot(p.x - a.x, p.z - a.z)
  let t = ((p.x - a.x) * dx + (p.z - a.z) * dz) / len2
  t = Math.max(0, Math.min(1, t))
  return Math.hypot(p.x - (a.x + t * dx), p.z - (a.z + t * dz))
}

function segmentsIntersect(p1: Vec2, p2: Vec2, p3: Vec2, p4: Vec2): boolean {
  const cross = (a: Vec2, b: Vec2, c: Vec2) =>
    (b.x - a.x) * (c.z - a.z) - (b.z - a.z) * (c.x - a.x)
  const d1 = cross(p3, p4, p1)
  const d2 = cross(p3, p4, p2)
  const d3 = cross(p1, p2, p3)
  const d4 = cross(p1, p2, p4)
  return ((d1 > 0 && d2 < 0) || (d1 < 0 && d2 > 0)) && ((d3 > 0 && d4 < 0) || (d3 < 0 && d4 > 0))
}

function segSegDist(p1: Vec2, p2: Vec2, p3: Vec2, p4: Vec2): number {
  if (segmentsIntersect(p1, p2, p3, p4)) return 0
  return Math.min(
    pointSegDist(p1, p3, p4),
    pointSegDist(p2, p3, p4),
    pointSegDist(p3, p1, p2),
    pointSegDist(p4, p1, p2),
  )
}

function pointInRect(p: Vec2, r: Footprint): boolean {
  return p.x >= r.minX && p.x <= r.maxX && p.z >= r.minZ && p.z <= r.maxZ
}

/**
 * The smallest distance from the segment a-b to any footprint. Zero when the
 * segment touches or enters one. Every walk in this office is a chain of
 * adjacent visit points, so asserting this per adjacent pair covers paths of
 * any length.
 *
 * Returns Infinity when the footprint list is empty: "no obstruction". The
 * empty room has no desks and no table, so callers must treat Infinity as
 * clear and never render it.
 */
export function segmentClearance(layout: OfficeLayout, a: Vec2, b: Vec2): number {
  let min = Infinity
  for (const f of layout.footprints) {
    if (pointInRect(a, f) || pointInRect(b, f)) return 0
    const corners: Vec2[] = [
      { x: f.minX, z: f.minZ },
      { x: f.maxX, z: f.minZ },
      { x: f.maxX, z: f.maxZ },
      { x: f.minX, z: f.maxZ },
    ]
    for (let i = 0; i < 4; i++) {
      min = Math.min(min, segSegDist(a, b, corners[i], corners[(i + 1) % 4]))
    }
  }
  return min
}

/** Operator walk speed, world units per second. */
export const WALK_SPEED = 6.0
/** Camera azimuth and true isometric elevation, degrees. */
export const CAMERA_AZIMUTH = 45
export const CAMERA_ELEVATION = 35.264
/** Orthographic frustum height, world units. Deliberately smaller than the
 *  room's projected extent so the camera has to follow. */
export const VIEW_HEIGHT = 14
/** Camera follow smoothing rate, per second. */
export const CAMERA_RATE = 6
