import type { CompanyAgent } from '../lib/api'

/**
 * One agent, identified by SLOT ID.
 *
 * The agents payload is a record keyed by slot id and its `role` field
 * repeats across slots, so `role` cannot identify an agent. `family` and
 * `index` are the slot id split into a department and a parallel slot
 * number: "Designer-2" is family "Designer", index 2.
 */
export interface AgentSlot {
  slotId: string
  role: string
  family: string
  index: number
  lastAction: string
  lastActiveAt: number
  taskId: string | null
}

const LEADERSHIP = new Map<string, number>([
  ['CEO', 0],
  ['CFO', 1],
  ['COO', 2],
])

const SLOT_RE = /^(.*?)(?:-(\d+))?$/

/** Split a slot id into its department and parallel slot number. */
export function parseSlotId(slotId: string): { family: string; index: number } {
  const m = SLOT_RE.exec(slotId)
  const rawFamily = m ? m[1] : slotId
  const family = rawFamily.length > 0 ? rawFamily : slotId
  const index = m && m[2] !== undefined ? Number(m[2]) : 0
  return { family, index }
}

/**
 * The walk order. A total order, so React keys and the office's ring of
 * desks are stable across polls: leadership first, then families
 * alphabetically, then the base slot before its parallel slots, then the
 * slot id itself as the final tie-break.
 */
export function toRoster(agents: Record<string, CompanyAgent> | null | undefined): AgentSlot[] {
  if (!agents) return []
  const slots: AgentSlot[] = Object.entries(agents).map(([slotId, a]) => {
    const { family, index } = parseSlotId(slotId)
    return {
      slotId,
      role: a?.role ?? slotId,
      family,
      index,
      lastAction: a?.last_action ?? 'idle',
      lastActiveAt: Number(a?.last_active_at) || 0,
      taskId: a?.current_task_id ?? null,
    }
  })
  return slots.sort((p, q) => {
    const rp = LEADERSHIP.get(p.family) ?? 3
    const rq = LEADERSHIP.get(q.family) ?? 3
    if (rp !== rq) return rp - rq
    const f = p.family.localeCompare(q.family)
    if (f !== 0) return f
    if (p.index !== q.index) return p.index - q.index
    return p.slotId.localeCompare(q.slotId)
  })
}
