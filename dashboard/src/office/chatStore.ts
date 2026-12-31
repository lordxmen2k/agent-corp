import type { ChatTurn } from './chat'

/**
 * ONE TRANSCRIPT PER AGENT.
 *
 * The office walks: the operator moves from one agent to the next and
 * back. A transcript held in the panel's own state would follow the
 * operator round the room, so the words said to the Writer would appear
 * under the Designer's name -- or vanish, if the panel were keyed by the
 * agent and remounted.
 *
 * So the transcripts live here, keyed by Bot id, and the panel reads
 * the one for the agent it is showing. Walking away and coming back
 * finds the conversation exactly as it was left.
 */
export interface ChatStore {
  /** The transcript for an agent. The same empty array when there is none. */
  get(botId: string): ChatTurn[]
  set(botId: string, turns: ChatTurn[]): void
  /** One agent's transcript, or every transcript when no id is given. */
  clear(botId?: string): void
  subscribe(listener: () => void): () => void
}

export function createChatStore(): ChatStore {
  const byBot = new Map<string, ChatTurn[]>()
  const listeners = new Set<() => void>()
  const emit = () => { listeners.forEach((l) => l()) }
  // A stable empty array: `useSyncExternalStore` needs a snapshot that
  // is the SAME value when nothing has changed.
  const EMPTY: ChatTurn[] = []

  return {
    get: (botId) => byBot.get(botId) ?? EMPTY,
    set(botId, turns) {
      byBot.set(botId, Array.isArray(turns) ? turns : EMPTY)
      emit()
    },
    clear(botId) {
      if (botId === undefined) byBot.clear()
      else byBot.delete(botId)
      emit()
    },
    subscribe(listener) {
      listeners.add(listener)
      return () => { listeners.delete(listener) }
    },
  }
}

/**
 * The store the office uses.
 *
 * Module-level on purpose: the office is kept mounted across tab
 * switches, and a conversation the operator had with an agent must not
 * be thrown away by a remount.
 */
export const defaultChatStore: ChatStore = createChatStore()
