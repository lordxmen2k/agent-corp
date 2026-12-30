import type { AgentSlot } from './roster'

/**
 * THE HTML AROUND THE CANVAS.
 *
 * No three.js in this file, so both components render under
 * renderToStaticMarkup and are testable without a browser. The arrows sit
 * over the canvas; the card sits in the right-hand panel below the tab
 * strip.
 */

export interface OfficeArrowsProps {
  roster: AgentSlot[]
  focusIndex: number
  onNext: () => void
  onPrev: () => void
}

export interface OfficeCardProps {
  roster: AgentSlot[]
  focusIndex: number
}

/**
 * A relative time, or "never" for an agent that has never been active.
 * `now` is a parameter so a test can be deterministic.
 */
export function formatLastActive(ts: number, now: number = Date.now() / 1000): string {
  if (!Number.isFinite(ts) || ts <= 0) return 'never'
  const ref = Number.isFinite(now) ? now : Date.now() / 1000
  const delta = Math.max(0, ref - ts)
  if (delta < 60) return 'just now'
  if (delta < 3600) return `${Math.floor(delta / 60)} min ago`
  if (delta < 86400) return `${Math.floor(delta / 3600)} h ago`
  return `${Math.floor(delta / 86400)} d ago`
}

/**
 * The empty guard and the focus clamp, shared by both components so they
 * cannot diverge. A non-finite or fractional focus is clamped to a finite
 * integer as well as to the roster bounds; otherwise the index would miss
 * the array and render `undefined`.
 */
function resolveFocus(
  roster: AgentSlot[],
  focusIndex: number,
): { slot: AgentSlot; shown: number } | null {
  if (roster.length === 0) return null
  const shown = Math.max(0, Math.min(roster.length - 1, Number.isFinite(focusIndex) ? Math.floor(focusIndex) : 0))
  const slot = roster[shown]
  return slot ? { slot, shown } : null
}

export function OfficeArrows({ roster, focusIndex, onNext, onPrev }: OfficeArrowsProps) {
  const focus = resolveFocus(roster, focusIndex)
  if (!focus) {
    return null
  }
  const shown = focus.shown
  return (
    <div className="flex items-center gap-3">
      <button
        type="button"
        onClick={onPrev}
        aria-label="Previous agent"
        className="px-3 py-2 border border-[var(--border)] rounded text-text-muted hover:border-accent"
      >
        ◀
      </button>
      <span className="text-xs text-text-muted font-mono" data-testid="office-counter">
        {shown + 1} of {roster.length}
      </span>
      <button
        type="button"
        onClick={onNext}
        aria-label="Next agent"
        className="px-3 py-2 border border-[var(--border)] rounded text-text-muted hover:border-accent"
      >
        ▶
      </button>
    </div>
  )
}

export function OfficeCard({ roster, focusIndex }: OfficeCardProps) {
  const focus = resolveFocus(roster, focusIndex)
  if (!focus) {
    return <div className="p-4 text-sm text-text-muted">No agents are running in this company yet.</div>
  }
  const { slot, shown } = focus
  return (
    <div className="space-y-3" data-testid="office-card">
      <div className="flex items-baseline justify-between">
        <div className="text-sm font-semibold text-text" data-testid="office-slot">{slot.slotId}</div>
        <div className="text-xs text-text-dim font-mono">{shown + 1} of {roster.length}</div>
      </div>
      <div className="text-xs text-text-muted">{slot.role} · {slot.family}</div>
      <dl className="text-xs space-y-1">
        <div className="flex justify-between gap-3">
          <dt className="text-text-dim">Status</dt>
          <dd className="text-text capitalize">{slot.lastAction}</dd>
        </div>
        <div className="flex justify-between gap-3">
          <dt className="text-text-dim">Task</dt>
          <dd className="text-text font-mono">{slot.taskId ? slot.taskId.slice(0, 8) : 'none'}</dd>
        </div>
        <div className="flex justify-between gap-3">
          <dt className="text-text-dim">Last active</dt>
          <dd className="text-text">{formatLastActive(slot.lastActiveAt)}</dd>
        </div>
      </dl>
    </div>
  )
}
