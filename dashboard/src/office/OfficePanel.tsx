import { focusedMember, type CrewMember } from './crew'

/**
 * THE HTML AROUND THE CANVAS.
 *
 * No three.js in this file, so both components render under
 * renderToStaticMarkup and are testable without a browser. The arrows sit
 * over the canvas; the card sits in the right-hand panel below the tab
 * strip.
 *
 * The card describes the agent the operator has SELECTED -- the one they
 * walked up to or clicked. It says what the record says and nothing
 * more: the name, the tagline, the persona, the status the server
 * reports, when it last did something, and the models it will try.
 */

export interface OfficeArrowsProps {
  crew: CrewMember[]
  focusIndex: number
  onNext: () => void
  onPrev: () => void
}

export interface OfficeCardProps {
  crew: CrewMember[]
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

export function OfficeArrows({ crew, focusIndex, onNext, onPrev }: OfficeArrowsProps) {
  if (crew.length === 0) return null
  const shown = Math.max(0, Math.min(crew.length - 1, Number.isFinite(focusIndex) ? Math.floor(focusIndex) : 0))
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
        {shown + 1} of {crew.length}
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

export function OfficeCard({ crew, focusIndex }: OfficeCardProps) {
  const member = focusedMember(crew, focusIndex)
  if (!member) {
    return <div className="p-4 text-sm text-text-muted">No agents are available to talk to yet.</div>
  }
  const shown = crew.indexOf(member)
  return (
    <div className="space-y-3" data-testid="office-card">
      <div className="flex items-baseline justify-between">
        <div className="text-sm font-semibold text-text" data-testid="office-agent">{member.name}</div>
        <div className="text-xs text-text-dim font-mono">{shown + 1} of {crew.length}</div>
      </div>
      {member.tagline ? <div className="text-xs text-text-muted">{member.tagline}</div> : null}
      <dl className="text-xs space-y-1">
        {member.persona ? (
          <div className="flex justify-between gap-3">
            <dt className="text-text-dim">Persona</dt>
            <dd className="text-text text-right">{member.persona}</dd>
          </div>
        ) : null}
        {member.sector ? (
          <div className="flex justify-between gap-3">
            <dt className="text-text-dim">Sector</dt>
            <dd className="text-text">{member.sector}</dd>
          </div>
        ) : null}
        <div className="flex justify-between gap-3">
          <dt className="text-text-dim">Status</dt>
          <dd className="text-text capitalize" data-testid="office-status">
            {member.lastAction}{member.active ? ' · working' : ''}
          </dd>
        </div>
        <div className="flex justify-between gap-3">
          <dt className="text-text-dim">Last active</dt>
          <dd className="text-text">{formatLastActive(member.lastActiveAt)}</dd>
        </div>
        <div className="flex justify-between gap-3">
          <dt className="text-text-dim">Models</dt>
          <dd className="text-text font-mono text-right" data-testid="office-models">
            {member.models.length > 0 ? member.models.join(' → ') : 'none'}
          </dd>
        </div>
      </dl>
    </div>
  )
}
