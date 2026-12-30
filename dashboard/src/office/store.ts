import type { AgentSlot } from './roster'

/**
 * Which agent the operator is standing in front of.
 *
 * Held outside React so the render loop can read it without re-rendering
 * the tree. Read from React through useSyncExternalStore.
 */
export interface OfficeStore {
  getFocus(): number
  subscribe(listener: () => void): () => void
  /** Roster size. 0 disables stepping. */
  setCount(n: number): void
  setFocus(index: number): void
  next(): void
  prev(): void
}

export function createOfficeStore(): OfficeStore {
  let focus = 0
  let count = 0
  const listeners = new Set<() => void>()
  const emit = () => { listeners.forEach((l) => l()) }

  return {
    getFocus: () => focus,
    subscribe(listener) {
      listeners.add(listener)
      return () => { listeners.delete(listener) }
    },
    setCount(n) {
      const next = Number.isFinite(n) ? Math.max(0, Math.floor(n)) : 0
      if (next === count) return
      count = next
      if (focus >= count) focus = count > 0 ? count - 1 : 0
      emit()
    },
    setFocus(index) {
      if (count === 0) { focus = 0; return }
      const requested = Number.isFinite(index) ? Math.floor(index) : 0
      const clamped = Math.max(0, Math.min(count - 1, requested))
      if (clamped === focus) return
      focus = clamped
      emit()
    },
    next() {
      if (count === 0) return
      focus = (focus + 1) % count
      emit()
    },
    prev() {
      if (count === 0) return
      focus = (focus - 1 + count) % count
      emit()
    },
  }
}

/**
 * Where focus should land after the roster changes. Keeps the SAME AGENT
 * focused rather than the same index, so a crew change does not silently
 * move the operator to a different person. 0 when that agent is gone.
 */
export function reconcileFocus(previousSlotId: string | null, roster: AgentSlot[]): number {
  if (roster.length === 0) return 0
  if (previousSlotId === null) return 0
  const i = roster.findIndex((s) => s.slotId === previousSlotId)
  return i >= 0 ? i : 0
}
