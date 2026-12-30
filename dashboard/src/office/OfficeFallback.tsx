import { OfficeArrows, OfficeCard, type OfficeArrowsProps } from './OfficePanel'

/**
 * THE OFFICE WITHOUT WEBGL.
 *
 * A separate exported component, not a branch inside the canvas, precisely
 * so a test can render it without a renderer. The operator still gets the
 * same agents, the same arrows and the same card.
 */
export function OfficeFallback({ roster, focusIndex, onNext, onPrev }: OfficeArrowsProps) {
  return (
    <div className="h-full overflow-y-auto p-4 space-y-4" data-testid="office-fallback">
      <p className="text-xs text-text-muted">
        The 3D view is unavailable in this browser, so the crew is shown as a list.
      </p>
      <OfficeArrows roster={roster} focusIndex={focusIndex} onNext={onNext} onPrev={onPrev} />
      <OfficeCard roster={roster} focusIndex={focusIndex} />
      <ul className="space-y-1">
        {roster.map((s) => (
          <li
            key={s.slotId}
            className="text-xs font-mono text-text-muted border border-[var(--border)]/40 rounded px-2 py-1"
          >
            {s.slotId} · {s.role} · {s.lastAction}
          </li>
        ))}
      </ul>
    </div>
  )
}
