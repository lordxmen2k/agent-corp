import type { OfficeLayout, Vec2 } from './layout'

/**
 * The polyline the operator walks from desk `from` to desk `to`, going
 * round the ring the shorter way. Inclusive of both ends. Forward on a tie.
 *
 * Every consecutive pair in the result is an ADJACENT pair of visit points,
 * which the layout test proves clears every footprint. A path of any length
 * is therefore safe.
 */
export function walkPath(layout: OfficeLayout, from: number, to: number): Vec2[] {
  const n = layout.desks.length
  if (n === 0) return []
  if (from < 0 || from >= n || to < 0 || to >= n) return []
  if (from === to) return [layout.desks[from].visit]

  const forward = (to - from + n) % n
  const backward = (from - to + n) % n
  const path: Vec2[] = []
  if (forward <= backward) {
    for (let i = 0; i <= forward; i++) path.push(layout.desks[(from + i) % n].visit)
  } else {
    for (let i = 0; i <= backward; i++) path.push(layout.desks[(from - i + n * 2) % n].visit)
  }
  return path
}
