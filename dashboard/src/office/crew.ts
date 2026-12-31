import type { Bot } from '../v2/lib/api'
import type { AgentSlot } from './roster'

/**
 * WHO STANDS IN THE OFFICE.
 *
 * The office used to draw the company's 33 worker SEATS: a record with
 * four fields -- role, last action, last active, current task -- and no
 * name, no persona, no prompt and no model. Three seats of one role were
 * three identical desks, and the room dressed them as three different
 * people. That was decoration the data never asked for, and it is what
 * made the operator ask whether "Report Writer-2" was a different
 * person.
 *
 * The office now draws the v2 BOTS, because they are the only agents in
 * the product that can answer a message: each one has a name, a
 * tagline, a persona, a system prompt and a model chain. The seats are
 * still on the Team tab, where they belong -- they are the pool that
 * runs a job, not a team you can talk to.
 *
 * A member keeps the office's structural shape (`AgentSlot`), so the
 * room, the walk, the store and the scene do not change at all: only
 * what is being laid out changes.
 */

export interface CrewActivity {
  id: string
  active?: boolean
  last_event?: string | null
  last_event_at?: number
  last_heartbeat_at?: number | null
}

export interface CrewMember extends AgentSlot {
  /** The Bot this member is. `slotId` is its id, which is what the room keys on. */
  botId: string
  name: string
  tagline: string
  persona: string
  sector: string
  kind: string
  /** The model ids in the Bot's own chain, in the order it will try them. */
  models: string[]
  /** An event in the last few seconds, from `GET /api/v2/bots/active`. */
  active: boolean
}

/** The Chief of Staff stands first; everyone else is alphabetical. */
const KIND_RANK: Record<string, number> = { chief_of_staff: 0 }

/**
 * The crew, in the order the operator walks past them.
 *
 * A Bot that is switched off is left out: it cannot answer, and a room
 * full of people who refuse to talk would be a lie about the team.
 */
export function toCrew(
  bots: Bot[] | null | undefined,
  activity: Record<string, CrewActivity> | null | undefined = {},
): CrewMember[] {
  if (!Array.isArray(bots)) return []
  const seen = activity ?? {}

  const members: CrewMember[] = []
  for (const bot of bots) {
    if (!bot || typeof bot.id !== 'string' || bot.id.length === 0) continue
    if (bot.enabled === false) continue

    const name = String(bot.name ?? '').trim() || bot.id
    const live = seen[bot.id]
    const lastEventAt = Number(live?.last_event_at) || 0
    const heartbeat = Number(bot.last_heartbeat_at) || 0

    members.push({
      slotId: bot.id,
      botId: bot.id,
      name,
      role: name,
      family: name,
      index: 0,
      // The Bot's own status word, not a translation of it: the room
      // colours what the server said.
      lastAction: String(bot.status ?? '').trim() || 'unknown',
      lastActiveAt: lastEventAt || heartbeat,
      // A Bot has no current task: a job belongs to a thread, and the
      // office does not invent one.
      taskId: null,
      tagline: String(bot.tagline ?? '').trim(),
      persona: String(bot.persona ?? '').trim(),
      sector: String(bot.sector ?? '').trim(),
      kind: String(bot.kind ?? '').trim(),
      models: (Array.isArray(bot.model_chain) ? bot.model_chain : [])
        .map((link) => String(link?.model_id ?? '').trim())
        .filter((id) => id.length > 0),
      active: Boolean(live?.active),
    })
  }

  return members.sort((p, q) => {
    const rp = KIND_RANK[p.kind] ?? 1
    const rq = KIND_RANK[q.kind] ?? 1
    if (rp !== rq) return rp - rq
    const byName = p.name.localeCompare(q.name)
    if (byName !== 0) return byName
    return p.slotId.localeCompare(q.slotId)
  })
}

/** The member the operator is standing in front of, or null on an empty crew. */
export function focusedMember(crew: CrewMember[], focusIndex: number): CrewMember | null {
  if (!Array.isArray(crew) || crew.length === 0) return null
  const shown = Math.max(0, Math.min(crew.length - 1, Number.isFinite(focusIndex) ? Math.floor(focusIndex) : 0))
  return crew[shown] ?? null
}

/**
 * The crew, from the two payloads the page fetches.
 *
 * `GET /api/v2/bots` gives the Bots and `GET /api/v2/bots/active` gives
 * one small row per Bot. Keying those rows by id is done HERE, not in
 * the page: a second implementation of it in the page would be a second
 * reader of the same payload, and two readers drift.
 *
 * A row with no id, or no rows at all, costs nobody their desk: an agent
 * whose activity is unknown is simply not marked working.
 */
export function crewFrom(
  bots: Bot[] | null | undefined,
  rows: CrewActivity[] | null | undefined,
): CrewMember[] {
  const seen: Record<string, CrewActivity> = {}
  if (Array.isArray(rows)) {
    for (const row of rows) {
      if (row && typeof row.id === 'string' && row.id.length > 0) seen[row.id] = row
    }
  }
  return toCrew(bots, seen)
}
