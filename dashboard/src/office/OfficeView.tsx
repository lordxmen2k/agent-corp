import { useCallback, useEffect, useMemo, useRef, useState, useSyncExternalStore } from 'react'
import type { CompanyAgent } from '../lib/api'
import { toRoster } from './roster'
import { layoutOffice } from './layout'
import type { OfficeStore } from './store'
import { reconcileFocus } from './store'
import { OfficeArrows } from './OfficePanel'
import { OfficeFallback } from './OfficeFallback'
import { OfficeCanvas } from './OfficeCanvas'

export interface OfficeViewProps {
  agents: Record<string, CompanyAgent> | null | undefined
  store: OfficeStore
  visible: boolean
}

export function OfficeView({ agents, store, visible }: OfficeViewProps) {
  const roster = useMemo(() => toRoster(agents), [agents])

  // The room is re-laid-out only when the SET OF SLOT IDS changes. Without
  // this signature the 5s agents poll would rebuild 33 desks every 5s.
  const signature = roster.map((s) => s.slotId).join('\u0000')
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const layout = useMemo(() => layoutOffice(roster), [signature])

  const focusIndex = useSyncExternalStore(store.subscribe, store.getFocus)
  const [webglFailed, setWebglFailed] = useState(false)
  const [charactersFailed, setCharactersFailed] = useState(false)
  const prevSlotRef = useRef<string | null>(null)

  useEffect(() => { store.setCount(roster.length) }, [store, roster.length])

  useEffect(() => {
    const next = reconcileFocus(prevSlotRef.current, roster)
    store.setFocus(next)
    prevSlotRef.current = roster[next]?.slotId ?? null
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [signature])

  useEffect(() => { prevSlotRef.current = roster[focusIndex]?.slotId ?? null }, [focusIndex, roster])

  const onPick = useCallback((slotId: string) => {
    const i = roster.findIndex((s) => s.slotId === slotId)
    if (i >= 0) store.setFocus(i)
  }, [roster, store])

  useEffect(() => {
    if (!visible) return
    const onKey = (ev: KeyboardEvent) => {
      if (
        ev.target instanceof HTMLInputElement
        || ev.target instanceof HTMLTextAreaElement
        || ev.target instanceof HTMLSelectElement
      ) return
      if (ev.key === 'ArrowRight') { store.next(); ev.preventDefault() }
      else if (ev.key === 'ArrowLeft') { store.prev(); ev.preventDefault() }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [visible, store])

  if (roster.length === 0) {
    return <div className="p-6 text-text-muted">No agents are running in this company yet.</div>
  }

  if (webglFailed) {
    return (
      <OfficeFallback
        roster={roster}
        focusIndex={focusIndex}
        onNext={store.next}
        onPrev={store.prev}
      />
    )
  }

  return (
    <div className="relative h-full w-full">
      <OfficeCanvas
        layout={layout}
        roster={roster}
        focusIndex={focusIndex}
        visible={visible}
        onPick={onPick}
        onWebglFailed={() => setWebglFailed(true)}
        onCharactersFailed={() => setCharactersFailed(true)}
      />
      {charactersFailed && (
        <div
          className="pointer-events-none absolute left-3 top-3 rounded bg-black/60 px-2 py-1 text-xs text-text-muted"
          data-testid="office-characters-failed"
        >
          The character models did not load, so the crew is drawn as markers.
        </div>
      )}
      <div className="pointer-events-none absolute inset-x-0 bottom-4 flex justify-center">
        <div className="pointer-events-auto">
          <OfficeArrows
            roster={roster}
            focusIndex={focusIndex}
            onNext={store.next}
            onPrev={store.prev}
          />
        </div>
      </div>
    </div>
  )
}

export default OfficeView
