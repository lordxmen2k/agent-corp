import { Suspense, lazy, useEffect, useMemo, useRef, useState, useCallback, useSyncExternalStore } from 'react'
import { useNavigate } from 'react-router-dom'
import { api, Company, CompanyAgent, LogMessage, wsUrl } from '../../lib/api'
import { api as v2api, type Bot, type BotActivity } from '../lib/api'
import { AgentRoster } from '../components/AgentRoster'
import { createOfficeStore } from '../../office/store'
import { OfficeCard } from '../../office/OfficePanel'
import { AgentChat } from '../../office/AgentChat'
import { focusedMember, crewFrom } from '../../office/crew'

const OfficeView = lazy(() => import('../../office/OfficeView'))

type Tab = 'office' | 'log' | 'team' | 'catalog' | 'pings'

/**
 * THE ONE COMPANY PAGE.
 *
 * The company features used to live behind /c/:id, a path the sidebar
 * never linked to. They are one page in the single application now, and
 * the path carries no id: the page picks the running company from the
 * list and offers a selector only when more than one exists.
 */
export function CompanyView() {
  const nav = useNavigate()
  const [companies, setCompanies] = useState<Company[]>([])
  const [companyId, setCompanyId] = useState<string>('')
  const [company, setCompany] = useState<Company | null>(null)
  const [agents, setAgents] = useState<Record<string, CompanyAgent>>({})
  const [log, setLog] = useState<LogMessage[]>([])
  const [tab, setTab] = useState<Tab>('office')
  const [meter, setMeter] = useState<any>(null)
  // v2.2.357. The company's standing policy, and whether a change to it
  // is in flight.
  const [savingPolicy, setSavingPolicy] = useState(false)
  const [pings, setPings] = useState<any[]>([])
  const wsRef = useRef<WebSocket | null>(null)

  // The office is created the first time its tab opens and then kept
  // mounted; switching tabs hides it with a class and pauses its render
  // loop. officeStore lives here so the card in the right-hand panel works
  // even while the lazy 3D chunk is still downloading.
  const [officeOpened, setOfficeOpened] = useState(false)
  const officeStore = useMemo(() => createOfficeStore(), [])
  const officeFocus = useSyncExternalStore(officeStore.subscribe, officeStore.getFocus)

  // WHO STANDS IN THE ROOM. The v2 Bots, not the company's worker seats:
  // a Bot has a name, a persona, a system prompt and a model chain, and a
  // seat has four fields and none of those. The seats are still on the
  // Team tab, where they belong -- they are the pool that runs a job, not
  // a team anybody can talk to.
  const [bots, setBots] = useState<Bot[]>([])
  const [activity, setActivity] = useState<BotActivity[]>([])
  const officeCrew = useMemo(() => crewFrom(bots, activity), [bots, activity])
  const focusedAgent = focusedMember(officeCrew, officeFocus)

  useEffect(() => { if (tab === 'office') setOfficeOpened(true) }, [tab])
  useEffect(() => { officeStore.setCount(officeCrew.length) }, [officeStore, officeCrew.length])

  const loadCrew = useCallback(async () => {
    try {
      const [all, live] = await Promise.all([v2api.listBots(), v2api.activeBots()])
      setBots(all.bots ?? [])
      setActivity(live.bots ?? [])
    } catch {
      /* the office keeps the crew it has; the 5s poll retries */
    }
  }, [])

  useEffect(() => {
    loadCrew()
    const t = setInterval(loadCrew, 5000)
    return () => clearInterval(t)
  }, [loadCrew])

  const loadCompanies = useCallback(async () => {
    try {
      const { companies } = await api.listCompanies()
      setCompanies(companies)
      setCompanyId((cur) => cur || (companies.find((c) => c.status === 'running') || companies[0])?.id || '')
    } catch {
      /* the page stays on its loading state and the 5s poll retries */
    }
  }, [])

  useEffect(() => {
    loadCompanies()
    const t = setInterval(loadCompanies, 5000)
    return () => clearInterval(t)
  }, [loadCompanies])

  // Switching company must not leave the previous company's facts on
  // screen while the new ones are fetched.
  useEffect(() => {
    setCompany(null)
  }, [companyId])

  const refresh = useCallback(async () => {
    if (!companyId) return
    try {
      const c = await api.getCompany(companyId)
      setCompany(c)
      const m = await api.getMeter(companyId)
      setMeter(m)
      const l = await api.getLog(companyId, 200)
      setLog(l.messages)
      // agents + pings: go through the control plane proxy (v0.8.4). The
      // control plane forwards to the company container via c.base_url
      // (bridge-network alias in docker mode, localhost in subprocess
      // mode). The browser never reaches for the company's port directly
      // because the port may not be reachable from the host when the
      // company runs in a different network.
      try {
        const ar = await api.getAgents(companyId)
        setAgents(ar)
      } catch {}
      try {
        const pr = await fetch(`/api/companies/${companyId}/pings`)
        if (pr.ok) {
          const pj = await pr.json()
          setPings(pj.pings || [])
        }
      } catch {}
    } catch (e) {
      // company not reachable; will retry on next refresh
    }
  }, [companyId])

  useEffect(() => {
    refresh()
    const t = setInterval(refresh, 5000)
    return () => clearInterval(t)
  }, [refresh])

  // WebSocket: live agent state + new messages
  useEffect(() => {
    if (!companyId) return
    const ws = new WebSocket(wsUrl(companyId))
    wsRef.current = ws
    ws.onopen = () => console.log('ws open')
    ws.onmessage = (ev) => {
      try {
        const msg: LogMessage = JSON.parse(ev.data)
        setLog(l => [...l.slice(-199), msg])
        if (msg.kind === 'ping_user') {
          setPings(p => [...p, { timestamp: msg.timestamp, from_role: msg.from_role, reason: msg.body.reason, suggested_action: msg.body.suggested_action }])
        }
      } catch (e) {}
    }
    ws.onclose = () => { wsRef.current = null }
    return () => { ws.close() }
  }, [companyId])

  async function recharge() {
    const amtStr = prompt('How many credits to add?', '100000')
    if (!amtStr) return
    const amt = parseFloat(amtStr)
    if (!isFinite(amt) || amt <= 0) return
    try {
      await api.recharge(companyId, amt)
      refresh()
    } catch (e: any) {
      alert(`Recharge failed: ${e.message}`)
    }
  }

  // v2.2.357. THE COMPANY'S STANDING POLICY. A company that never
  // declines accepts every brief it is given: the kernel refuses every
  // path that could put a job in "declined". The switch writes the
  // policy to the company's own config, and the kernel reads it live --
  // the company does not have to be recreated to pick it up.
  async function setNeverDecline(next: boolean) {
    setSavingPolicy(true)
    try {
      await api.patchCompany(companyId, { never_decline: next })
      await refresh()
    } catch (e: any) {
      alert(`Could not change the policy: ${e.message}`)
    } finally {
      setSavingPolicy(false)
    }
  }

  async function recreate() {
    if (!confirm(
      `Recreate this company? A new company is spawned with the same persona, ` +
      `guardrails, model roster, API keys, credit balance, and conversation ` +
      `log. This company becomes a "Replaced by <new>" tombstone. Continue?`
    )) return
    try {
      const r = await api.recreateCompany(companyId)
      const carried = r.carried_over
      alert(
        `Recreated. New company id: ${r.new_id}\n\n` +
        `Carried over: ${carried.personas ? 'persona' : 'no persona'}, ` +
        `${carried.guardrails ? 'guardrails' : 'no guardrails'}, ` +
        `${carried.models} model(s), ` +
        `${Math.floor(carried.credit_balance).toLocaleString()} credits, ` +
        `${carried.log_lines} log line(s).`
      )
      // Land on the new company, not on the tombstone this one becomes.
      setCompanyId(r.new_id)
      nav('/company')
    } catch (e: any) {
      alert(`Recreate failed: ${e.message}`)
    }
  }

  if (!company) {
    return <div className="p-6 text-text-muted">Loading company…</div>
  }

  return (
    <div className="h-full flex flex-col bg-[var(--bg)] text-text">
      {companies.length > 1 && (
        <div className="px-6 pt-4">
          <label className="text-xs text-text-muted mr-2" htmlFor="select-company">Company</label>
          <select
            id="select-company"
            value={companyId}
            onChange={(e) => setCompanyId(e.target.value)}
            className="bg-[var(--bg)] border border-[var(--border)] rounded px-2 py-1 text-sm"
          >
            {companies.map((c) => (
              <option key={c.id} value={c.id}>{c.name}</option>
            ))}
          </select>
        </div>
      )}

      {/* header */}
      <div className="border-b border-[var(--border)] bg-bg-elev px-6 py-3 flex items-center justify-between">
        <div>
          <h1 className="text-lg font-semibold">{company.name}</h1>
          <p className="text-xs text-text-muted">{company.tagline || '—'}</p>
        </div>
        <div className="flex items-center gap-4 text-sm">
          {meter && (
            <div className="text-right">
              <div className="text-text-dim text-xs">Credits</div>
              <div className="text-text font-mono">
                {Math.floor(meter.credit_account.current).toLocaleString()}
                <span className="text-text-dim"> / {Math.floor(meter.credit_account.starting).toLocaleString()}</span>
              </div>
            </div>
          )}
          <button
            onClick={recharge}
            className="text-xs px-2 py-1 border border-[var(--border)] rounded text-text-muted hover:border-accent"
          >+ Credits</button>
          <button
            onClick={recreate}
            className="text-xs px-2 py-1 border border-amber-700 rounded text-amber-300 hover:border-amber-500"
            title="Spawn a fresh container with the same persona, guardrails, models, API keys, credits, and conversation log"
          >Recreate</button>
          <label
            className="flex items-center gap-2 text-xs text-text-muted cursor-pointer"
            title="This company accepts every brief it is given. The kernel refuses any path that could put a job in 'declined'."
          >
            <input
              type="checkbox"
              checked={!!company.never_decline}
              disabled={savingPolicy}
              onChange={e => setNeverDecline(e.target.checked)}
              className="accent-accent"
            />
            Never decline a job
          </label>
        </div>
      </div>

      {/* v0.8.8: warning banner for legacy / superseded companies */}
      {company.status === 'superseded' && company.replaced_by && (
        <div className="bg-amber-900/30 border-b border-amber-700 px-6 py-2 text-sm text-amber-200 flex items-center justify-between">
          <span>
            This company was replaced. The fresh copy is
            {' '}<button className="underline" onClick={() => setCompanyId(company.replaced_by || '')}>{company.replaced_by}</button>.
          </span>
          <button className="underline" onClick={() => setCompanyId(company.replaced_by || '')}>Go to new →</button>
        </div>
      )}
      {company.legacy_pre_v084 && company.status !== 'superseded' && (
        <div className="bg-amber-900/30 border-b border-amber-700 px-6 py-2 text-sm text-amber-200 flex items-center justify-between">
          <span>
            This company was created before v0.8.4 and the original container is no longer reachable.
            Click <strong>Recreate</strong> in the header to spawn a fresh copy with everything carried over.
          </span>
        </div>
      )}

      {/* main split: the crew on the left, the detail panel on the right */}
      <div className="flex-1 grid grid-cols-1 md:grid-cols-[1fr_400px] overflow-hidden">
        <div className="border-r border-[var(--border)] bg-[var(--bg)] overflow-hidden relative">
          {tab !== 'office' && <AgentRoster agents={Object.entries(agents)} />}
          {officeOpened && (
            <div className={tab === 'office' ? 'h-full' : 'hidden'}>
              <Suspense fallback={<div className="p-6 text-text-muted">Opening the office…</div>}>
                <OfficeView crew={officeCrew} store={officeStore} visible={tab === 'office'} />
              </Suspense>
            </div>
          )}
        </div>

        {/* right: tabbed panel */}
        <div className="flex flex-col overflow-hidden">
          <div className="flex border-b border-[var(--border)] bg-bg-elev text-sm" role="tablist">
            {(['office', 'log', 'team', 'catalog', 'pings'] as const).map(t => (
              <button
                key={t}
                role="tab"
                aria-selected={tab === t}
                onClick={() => setTab(t)}
                className={`px-5 py-3 capitalize font-medium transition ${
                  tab === t
                    ? 'border-b-2 border-accent text-text bg-[var(--bg)]/40'
                    : 'text-text-dim hover:text-text-muted'
                }`}
              >
                {t}
                {t === 'pings' && pings.length > 0 && (
                  <span className="ml-1 text-xs text-amber-400">({pings.length})</span>
                )}
              </button>
            ))}
          </div>

          <div className="flex-1 overflow-y-auto p-4">
            {tab === 'office' && (
              <div className="space-y-4">
                <OfficeCard crew={officeCrew} focusIndex={officeFocus} />
                {/* The controls belong to the agent that is SELECTED: the
                    one walked up to or clicked. Nothing to type into when
                    the room is empty. */}
                {focusedAgent && <AgentChat botId={focusedAgent.botId} name={focusedAgent.name} tagline={focusedAgent.tagline} />}
              </div>
            )}
            {tab === 'log' && <LogView log={log} />}
            {tab === 'team' && <TeamView agents={agents} personas={company.personas} guardrails={company.guardrails} />}
            {tab === 'catalog' && <CatalogView company={company} meter={meter} />}
            {tab === 'pings' && <PingsView pings={pings} />}
          </div>
        </div>
      </div>
    </div>
  )
}

function LogView({ log }: { log: LogMessage[] }) {
  // v0.8.12: render log body as a multi-line block, NOT truncated.
  // The previous version used 'truncate flex-1' + slice(0, 200) which
  // cut every entry to '{"' because the right panel is only 400px wide.
  // Now the body wraps onto its own lines and we color-code by kind.
  const kindColor: Record<string, string> = {
    status: 'text-text-muted',
    tool_call: 'text-cyan-300',
    tool_result: 'text-emerald-300',
    request: 'text-amber-300',
    response: 'text-violet-300',
    pings: 'text-pink-300',
    message: 'text-text',
    error: 'text-red-400',
  }
  return (
    <div className="space-y-2 font-mono text-xs">
      {log.length === 0 && <div className="text-text-dim italic">No messages yet.</div>}
      {[...log].reverse().map(m => (
        <div key={m.id} className="border border-[var(--border)]/40 bg-[var(--bg)]/40 rounded px-3 py-2 hover:border-accent/40 transition">
          <div className="flex gap-3 items-baseline text-text-dim">
            <span className="w-20 flex-shrink-0 text-text-dim">{new Date(m.timestamp * 1000).toLocaleTimeString()}</span>
            <span className="w-16 flex-shrink-0 text-text-muted">{m.from_role}</span>
            <span className="text-text-dim">→</span>
            <span className="w-16 flex-shrink-0 text-text-muted">{m.to_role}</span>
            <span className={`w-24 flex-shrink-0 capitalize ${kindColor[m.kind] || 'text-text-muted'}`}>{m.kind}</span>
          </div>
          {m.body && Object.keys(m.body).length > 0 && (
            <pre className="mt-1 text-text whitespace-pre-wrap break-words text-[11px] leading-relaxed">
{JSON.stringify(m.body, null, 2)}
            </pre>
          )}
        </div>
      ))}
    </div>
  )
}

function TeamView({ agents, personas, guardrails }: { agents: Record<string, CompanyAgent>; personas: any[]; guardrails: string[] }) {
  return (
    <div>
      <h3 className="text-sm font-semibold text-text-muted mb-3">Agent Roster</h3>
      <div className="space-y-2 mb-6">
        {Object.entries(agents).map(([slotId, a]) => (
          <div key={slotId} className="border border-[var(--border)] bg-[var(--bg)] rounded p-2 flex items-center gap-2">
            <div className="w-8 h-8 rounded bg-slate-700 flex items-center justify-center text-xs font-mono">
              {slotId.slice(0, 2)}
            </div>
            <div className="flex-1 min-w-0">
              <div className="text-sm">{slotId}</div>
              <div className="text-xs text-text-dim">{a.last_action}{a.current_task_id ? ` · task ${a.current_task_id.slice(0, 6)}` : ''}</div>
            </div>
          </div>
        ))}
      </div>
      <h3 className="text-sm font-semibold text-text-muted mb-2">Personas</h3>
      <div className="space-y-1 mb-6">
        {personas.map((p, i) => (
          <div key={i} className="text-xs text-text border border-[var(--border)] bg-[var(--bg)] rounded p-2">
            <div className="font-medium">{p.name}</div>
            <div className="text-text-dim">{p.description}</div>
          </div>
        ))}
      </div>
      <h3 className="text-sm font-semibold text-text-muted mb-2">Guardrails</h3>
      <div className="space-y-1">
        {guardrails.map((g, i) => (
          <div key={i} className="text-xs text-text font-mono border border-[var(--border)] bg-[var(--bg)] rounded p-2">{g}</div>
        ))}
      </div>
    </div>
  )
}

/**
 * THE CATALOG TAB.
 *
 * The meter is the company runtime's own snapshot, passed straight
 * through by GET /api/companies/{id}/meter, and it carries
 * `input_tokens`, `output_tokens`, `credits` and `lines`. It is null
 * when the snapshot cannot be read.
 *
 * This view used to read `total_tokens` and `recent`, which the server
 * never sends: the first read threw during render, React tore the whole
 * page down, and clicking "Catalog" showed a blank screen with no error.
 * Every read here is of a field that exists, and every one is guarded --
 * a tab must never be able to take the page down.
 */
export function CatalogView({ company, meter }: { company: Company; meter: any }) {
  const snap = meter?.meter ?? null
  const lines: any[] = Array.isArray(snap?.lines) ? snap.lines : []
  const inputTokens = Number(snap?.input_tokens) || 0
  const outputTokens = Number(snap?.output_tokens) || 0
  const credits = Number(snap?.credits) || 0
  const models = company.models ?? []

  return (
    <div>
      <h3 className="text-sm font-semibold text-text-muted mb-3">Models in use</h3>
      <div className="space-y-2">
        {models.map(m => (
          <div key={m.model_id} className="border border-[var(--border)] bg-[var(--bg)] rounded p-2 text-xs">
            <div className="flex items-center justify-between">
              <div className="font-mono">{m.model_id}</div>
              <div className={m.enabled ? 'text-emerald-400' : 'text-text-dim'}>{m.enabled ? 'on' : 'off'}</div>
            </div>
            <div className="text-text-dim mt-1">{m.provider} · {m.capability} {m.has_key ? '· key ✓' : '· no key'}</div>
          </div>
        ))}
        {models.length === 0 && (
          <div className="text-xs text-text-dim italic">No models are listed for this company.</div>
        )}
      </div>
      {snap && (
        <div className="mt-4">
          <h3 className="text-sm font-semibold text-text-muted mb-2">Recent usage</h3>
          <div className="text-xs text-text-muted mb-1">
            {(inputTokens + outputTokens).toLocaleString()} tokens · {credits.toFixed(4)} cr
          </div>
          <div className="space-y-1">
            {lines.slice(-10).reverse().map((l: any, i: number) => (
              <div key={i} className="text-xs font-mono text-text-dim">
                {l.role} · {l.model} · in {l.input_tokens} / out {l.output_tokens} · {(Number(l.cost_credits) || 0).toFixed(4)} cr
              </div>
            ))}
            {lines.length === 0 && (
              <div className="text-xs text-text-dim italic">No usage recorded yet.</div>
            )}
          </div>
        </div>
      )}
    </div>
  )
}

function PingsView({ pings }: { pings: any[] }) {
  return (
    <div>
      <h3 className="text-sm font-semibold text-text-muted mb-3">User pings ({pings.length})</h3>
      {pings.length === 0 && <div className="text-xs text-text-dim italic">No pings. Agents will surface here only when they need human help.</div>}
      <div className="space-y-2">
        {pings.slice().reverse().map((p, i) => (
          <div key={i} className="border border-amber-700 bg-amber-900/20 rounded p-3 text-sm">
            <div className="text-xs text-amber-400 mb-1">
              {new Date(p.timestamp * 1000).toLocaleString()} · from {p.from_role}
            </div>
            <div className="text-text mb-1">{p.reason}</div>
            {p.suggested_action && <div className="text-xs text-text-muted italic">→ {p.suggested_action}</div>}
          </div>
        ))}
      </div>
    </div>
  )
}
