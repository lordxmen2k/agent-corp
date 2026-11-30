import { useEffect, useState, useRef, useCallback } from 'react'
import { useParams, Link } from 'react-router-dom'
import { api, Company, CompanyAgent, LogMessage, wsUrl } from '../lib/api'
import { OfficeScene } from '../components/OfficeScene'
import { AgentRoster } from '../components/AgentRoster'

type Tab = 'jobs' | 'log' | 'team' | 'catalog' | 'pings'

export function CompanyDetail() {
  const { id = '' } = useParams<{ id: string }>()
  const [company, setCompany] = useState<Company | null>(null)
  const [agents, setAgents] = useState<Record<string, CompanyAgent>>({})
  const [log, setLog] = useState<LogMessage[]>([])
  const [tab, setTab] = useState<Tab>('jobs')
  const [officeView, setOfficeView] = useState(true)
  const [showJobInput, setShowJobInput] = useState(false)
  const [jobTitle, setJobTitle] = useState('')
  const [jobSpec, setJobSpec] = useState('')
  const [submittingJob, setSubmittingJob] = useState(false)
  // v3.1: deadline presets for the job form
  const [jobDeadlinePreset, setJobDeadlinePreset] = useState('1800')
  const [meter, setMeter] = useState<any>(null)
  // v2.2.357. The company's standing policy, and whether a change to it
  // is in flight.
  const [savingPolicy, setSavingPolicy] = useState(false)
  const [tasks, setTasks] = useState<any[]>([])
  const [pings, setPings] = useState<any[]>([])
  // v0.8.16: deliverables grouped by task. by_task is keyed by task id;
  // each entry has { title, files: [{ path, size, mtime_iso, ... }] }
  const [deliverablesByTask, setDeliverablesByTask] = useState<Record<string, { title: string; files: { path: string; size: number; mtime: number; mtime_iso: string }[] }>>({})
  const wsRef = useRef<WebSocket | null>(null)

  const refresh = useCallback(async () => {
    try {
      const c = await api.getCompany(id)
      setCompany(c)
      const m = await api.getMeter(id)
      setMeter(m)
      const l = await api.getLog(id, 200)
      setLog(l.messages)
      // agents + tasks + pings: go through the control plane proxy
      // (v0.8.4). The control plane forwards to the company container
      // via c.base_url (bridge-network alias in docker mode, localhost
      // in subprocess mode). The browser never reaches for the
      // company's port directly because the port may not be reachable
      // from the host when the company runs in a different network.
      try {
        const ar = await fetch(`/api/companies/${id}/agents`)
        if (ar.ok) setAgents(await ar.json())
      } catch {}
      try {
        const tr = await fetch(`/api/companies/${id}/tasks`)
        if (tr.ok) {
          const tj = await tr.json()
          setTasks(tj.tasks || [])
        }
      } catch {}
      try {
        const pr = await fetch(`/api/companies/${id}/pings`)
        if (pr.ok) {
          const pj = await pr.json()
          setPings(pj.pings || [])
        }
      } catch {}
      // v0.8.16: deliverables grouped by task (backend returns by_task)
      try {
        const dr = await fetch(`/api/companies/${id}/deliverables`)
        if (dr.ok) {
          const dj = await dr.json()
          setDeliverablesByTask(dj.by_task || {})
        }
      } catch {}
    } catch (e) {
      // company not reachable; will retry on next refresh
    }
  }, [id])

  useEffect(() => {
    refresh()
    const t = setInterval(refresh, 5000)
    return () => clearInterval(t)
  }, [refresh])

  // WebSocket: live agent state + new messages
  useEffect(() => {
    if (!id) return
    const ws = new WebSocket(wsUrl(id))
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
  }, [id])

  async function submitJob() {
    if (!jobTitle.trim()) return
    setSubmittingJob(true)
    try {
      let spec: any = {}
      if (jobSpec.trim()) {
        try { spec = JSON.parse(jobSpec) } catch { spec = { text: jobSpec } }
      }
      const dl = parseInt(jobDeadlinePreset, 10)
      await api.submitJob(id, {
        title: jobTitle, spec,
        deadline_seconds: isNaN(dl) ? 1800 : dl,
      })
      setShowJobInput(false)
      setJobTitle('')
      setJobSpec('')
      setTimeout(refresh, 500)
    } catch (e: any) {
      alert(`Submit failed: ${e.message}`)
    } finally {
      setSubmittingJob(false)
    }
  }

  async function retireJob(taskId: string) {
    if (!confirm('Retire this job? It moves to the archive.')) return
    try {
      await api.retireJob(id, taskId)
      setTimeout(refresh, 500)
    } catch (e: any) {
      alert(`Retire failed: ${e.message}`)
    }
  }

  async function extendDeadline(taskId: string, addSeconds: number) {
    try {
      await api.extendDeadline(id, taskId, addSeconds)
      setTimeout(refresh, 500)
    } catch (e: any) {
      alert(`Extend failed: ${e.message}`)
    }
  }

  async function recharge() {
    const amtStr = prompt('How many credits to add?', '100000')
    if (!amtStr) return
    const amt = parseFloat(amtStr)
    if (!isFinite(amt) || amt <= 0) return
    try {
      await api.recharge(id, amt)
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
      await api.patchCompany(id, { never_decline: next })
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
      const r = await api.recreateCompany(id)
      const carried = r.carried_over
      alert(
        `Recreated. New company id: ${r.new_id}\n\n` +
        `Carried over: ${carried.personas ? 'persona' : 'no persona'}, ` +
        `${carried.guardrails ? 'guardrails' : 'no guardrails'}, ` +
        `${carried.models} model(s), ` +
        `${Math.floor(carried.credit_balance).toLocaleString()} credits, ` +
        `${carried.log_lines} log line(s).`
      )
      // Navigate to the new company so the user lands on a working page.
      window.location.href = `/companies/${r.new_id}`
    } catch (e: any) {
      alert(`Recreate failed: ${e.message}`)
    }
  }

  if (!company) {
    return <div className="p-6 text-slate-400">Loading company…</div>
  }

  return (
    <div className="h-full flex flex-col">
      {/* header */}
      <div className="border-b border-border bg-surface px-6 py-3 flex items-center justify-between">
        <div>
          <h1 className="text-lg font-semibold">{company.name}</h1>
          <p className="text-xs text-slate-400">{company.tagline || '—'}</p>
        </div>
        <div className="flex items-center gap-4 text-sm">
          {meter && (
            <div className="text-right">
              <div className="text-slate-500 text-xs">Credits</div>
              <div className="text-slate-200 font-mono">
                {Math.floor(meter.credit_account.current).toLocaleString()}
                <span className="text-slate-500"> / {Math.floor(meter.credit_account.starting).toLocaleString()}</span>
              </div>
            </div>
          )}
          <button
            onClick={recharge}
            className="text-xs px-2 py-1 border border-border rounded text-slate-300 hover:border-accent"
          >+ Credits</button>
          <button
            onClick={recreate}
            className="text-xs px-2 py-1 border border-amber-700 rounded text-amber-300 hover:border-amber-500"
            title="Spawn a fresh container with the same persona, guardrails, models, API keys, credits, and conversation log"
          >Recreate</button>
          <label
            className="flex items-center gap-2 text-xs text-slate-400 cursor-pointer"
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
          <label className="flex items-center gap-2 text-xs text-slate-400 cursor-pointer">
            <input
              type="checkbox"
              checked={officeView}
              onChange={e => setOfficeView(e.target.checked)}
              className="accent-accent"
            />
            Office view
          </label>
        </div>
      </div>

      {/* v0.8.8: warning banner for legacy / superseded companies */}
      {company.status === 'superseded' && company.replaced_by && (
        <div className="bg-amber-900/30 border-b border-amber-700 px-6 py-2 text-sm text-amber-200 flex items-center justify-between">
          <span>
            This company was replaced. The fresh copy is
            {' '}<Link className="underline" to={`/c/${company.replaced_by}`}>{company.replaced_by}</Link>.
          </span>
          <Link className="underline" to={`/c/${company.replaced_by}`}>Go to new →</Link>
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

      {/* main split: office on left, panel on right */}
      <div className="flex-1 grid grid-cols-1 md:grid-cols-[1fr_400px] overflow-hidden">
        {/* left: 2D office OR agent roster */}
        <div className="border-r border-border bg-bg overflow-hidden relative">
          {officeView ? (
            <OfficeScene
              agents={Object.values(agents)}
              log={log}
            />
          ) : (
            <AgentRoster agents={Object.values(agents)} />
          )}
        </div>

        {/* right: tabbed panel */}
        <div className="flex flex-col overflow-hidden">
          <div className="flex border-b border-border bg-surface text-sm" role="tablist">
            {(['jobs', 'log', 'team', 'catalog', 'pings'] as const).map(t => (
              <button
                key={t}
                role="tab"
                aria-selected={tab === t}
                onClick={() => setTab(t)}
                className={`px-5 py-3 capitalize font-medium transition ${
                  tab === t
                    ? 'border-b-2 border-accent text-slate-100 bg-bg/40'
                    : 'text-slate-500 hover:text-slate-300'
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
            {tab === 'jobs' && (
              <JobsView
                tasks={tasks}
                deliverablesByTask={deliverablesByTask}
                companyId={id}
                onRetire={retireJob}
                onSubmit={() => setShowJobInput(true)}
                onExtend={extendDeadline}
              />
            )}
            {tab === 'log' && <LogView log={log} />}
            {tab === 'team' && <TeamView agents={agents} personas={company.personas} guardrails={company.guardrails} />}
            {tab === 'catalog' && <CatalogView company={company} meter={meter} />}
            {tab === 'pings' && <PingsView pings={pings} />}
          </div>
        </div>
      </div>

      {/* new job modal */}
      {showJobInput && (
        <div className="fixed inset-0 bg-black/50 flex items-center justify-center p-6 z-50">
          <div className="bg-surface border border-border rounded-lg p-6 max-w-lg w-full">
            <h2 className="text-lg font-semibold mb-4">Submit a job</h2>
            <label className="block mb-3">
              <div className="text-sm text-slate-400 mb-1">Title</div>
              <input
                value={jobTitle}
                onChange={e => setJobTitle(e.target.value)}
                placeholder="e.g. Write a 100-word product description"
                className="w-full bg-bg border border-border rounded px-3 py-2 focus:border-accent outline-none"
                autoFocus
              />
            </label>
            <label className="block mb-4">
              <div className="text-sm text-slate-400 mb-1">
                Spec <span className="text-slate-600">(optional, JSON or plain text)</span>
              </div>
              <textarea
                value={jobSpec}
                onChange={e => setJobSpec(e.target.value)}
                rows={8}
                placeholder={'{"product": "...", "audience": "...", "tone": "..."}'}
                className="w-full bg-bg border border-border rounded px-3 py-2 focus:border-accent outline-none font-mono text-sm"
              />
            </label>
            <label className="block mb-4">
              <div className="text-sm text-slate-400 mb-1">Time to complete</div>
              <select
                value={jobDeadlinePreset}
                onChange={e => setJobDeadlinePreset(e.target.value)}
                className="w-full bg-bg border border-border rounded px-3 py-2 focus:border-accent outline-none"
              >
                <option value="300">5 minutes (quick copy)</option>
                <option value="1800">30 minutes (default)</option>
                <option value="7200">2 hours (design + research)</option>
                <option value="28800">8 hours (full day)</option>
                <option value="86400">24 hours (multi-piece)</option>
                <option value="259200">3 days (long-running)</option>
                <option value="0">No deadline (run as long as it takes)</option>
              </select>
              <p className="text-xs text-slate-500 mt-1">
                The job auto-declines if not delivered by the deadline. You can extend it later from the Jobs list.
              </p>
            </label>
            <div className="flex justify-end gap-2">
              <button onClick={() => setShowJobInput(false)} className="px-3 py-2 text-slate-400 hover:text-slate-200">Cancel</button>
              <button
                onClick={submitJob}
                disabled={submittingJob}
                className="bg-accent hover:bg-emerald-600 disabled:opacity-50 text-slate-900 font-medium px-4 py-2 rounded"
              >
                {submittingJob ? 'Submitting…' : 'Submit'}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}

function JobsView({ tasks, deliverablesByTask, companyId, onRetire, onSubmit, onExtend }: {
  tasks: any[]
  deliverablesByTask: Record<string, { title: string; files: { path: string; size: number; mtime: number; mtime_iso: string }[] }>
  companyId: string
  onRetire: (id: string) => void
  onSubmit: () => void
  onExtend: (id: string, addSeconds: number) => void
}) {
  // v0.8.16: track which job rows are expanded to show files.
  // Default: expand any job that has files in deliverablesByTask.
  const [expanded, setExpanded] = useState<Record<string, boolean>>({})
  // v3.1: format the remaining time as a human-readable string.
  function fmtRemaining(secs: number): string {
    if (secs <= 0) return "overdue"
    if (secs < 60) return `${secs}s left`
    if (secs < 3600) return `${Math.round(secs / 60)}m left`
    if (secs < 86400) return `${(secs / 3600).toFixed(1)}h left`
    return `${(secs / 86400).toFixed(1)}d left`
  }
  const fmtSize = (n: number): string => {
    if (n < 1024) return `${n} B`
    if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`
    return `${(n / 1024 / 1024).toFixed(2)} MB`
  }
  return (
    <div>
      <div className="flex items-center justify-between mb-3">
        <h3 className="text-sm font-semibold text-slate-300">Jobs ({tasks.length})</h3>
        <button onClick={onSubmit} className="text-xs px-2 py-1 bg-accent text-slate-900 font-medium rounded">+ New</button>
      </div>
      {tasks.length === 0 && <div className="text-xs text-slate-500 italic">No jobs yet.</div>}
      <div className="space-y-2">
        {tasks.map(t => {
          const now = Date.now() / 1000
          const hasDeadline = t.deadline_at && t.deadline_at > 0
          const remaining = hasDeadline ? Math.round(t.deadline_at - now) : null
          const isRunning = !["delivered", "failed", "retired", "declined"].includes(t.state)
          const taskFiles = deliverablesByTask[t.id]?.files || []
          const isOpen = expanded[t.id] ?? taskFiles.length > 0  // auto-expand if files exist
          return (
            <div key={t.id} className="border border-border bg-bg rounded p-3">
              <div className="flex items-start justify-between mb-1">
                <div className="text-sm font-medium">{t.title}</div>
                <div className={`text-xs px-2 py-0.5 rounded ${
                  t.state === 'delivered' ? 'bg-emerald-900/40 text-emerald-300' :
                  t.state === 'declined' ? 'bg-orange-900/40 text-orange-300' :
                  t.state === 'failed' ? 'bg-red-900/40 text-red-300' :
                  t.state === 'retired' ? 'bg-slate-800 text-slate-400' :
                  'bg-amber-900/40 text-amber-300'
                }`}>{t.state}</div>
              </div>
              <div className="text-xs text-slate-500 font-mono">{t.id}</div>
              <div className="text-xs text-slate-400 mt-1">
                {t.cost_virtual > 0 && <>Cost: <span className="font-mono">{t.cost_virtual.toFixed(4)} cr</span> · </>}
                {t.revisions > 0 && <>Revisions: {t.revisions} · </>}
                Updated: {new Date(t.updated_at * 1000).toLocaleTimeString()}
                {hasDeadline && remaining !== null && (
                  <span className={
                    remaining < 60 ? "text-red-400 ml-1" :
                    remaining < 600 ? "text-amber-400 ml-1" :
                    "text-slate-400 ml-1"
                  }>
                    · {fmtRemaining(remaining)}
                  </span>
                )}
              </div>
              {isRunning && hasDeadline && (
                <div className="mt-2 flex gap-1 flex-wrap">
                  <button
                    onClick={() => onExtend(t.id, 1800)}
                    className="text-xs px-2 py-0.5 border border-border bg-surface hover:border-accent rounded text-slate-300"
                    title="Add 30 minutes"
                  >+30m</button>
                  <button
                    onClick={() => onExtend(t.id, 7200)}
                    className="text-xs px-2 py-0.5 border border-border bg-surface hover:border-accent rounded text-slate-300"
                    title="Add 2 hours"
                  >+2h</button>
                  <button
                    onClick={() => onExtend(t.id, 28800)}
                    className="text-xs px-2 py-0.5 border border-border bg-surface hover:border-accent rounded text-slate-300"
                    title="Add 8 hours"
                  >+8h</button>
                  <button
                    onClick={() => onExtend(t.id, 86400)}
                    className="text-xs px-2 py-0.5 border border-border bg-surface hover:border-accent rounded text-slate-300"
                    title="Add 1 day"
                  >+1d</button>
                </div>
              )}
              {/* v0.8.16: files for this job (always-visible if any, expandable otherwise) */}
              {taskFiles.length > 0 && (
                <div className="mt-3">
                  <button
                    onClick={() => setExpanded(e => ({ ...e, [t.id]: !isOpen }))}
                    className="text-xs text-slate-400 hover:text-slate-200 flex items-center gap-1"
                  >
                    <span>{isOpen ? '▼' : '▶'}</span>
                    <span>{taskFiles.length} file{taskFiles.length === 1 ? '' : 's'}</span>
                  </button>
                  {isOpen && (
                    <div className="mt-2 space-y-1">
                      {taskFiles.map(f => (
                        <div key={f.path} className="flex items-center gap-2 px-2 py-1 hover:bg-slate-800/40 rounded text-xs">
                          <a
                            href={`/api/companies/${companyId}/deliverables/raw?path=${encodeURIComponent(f.path)}`}
                            target="_blank"
                            rel="noreferrer"
                            className="text-accent hover:underline font-mono flex-1 truncate"
                            download
                          >
                            {f.path}
                          </a>
                          <span className="text-slate-500 font-mono w-16 text-right">{fmtSize(f.size)}</span>
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              )}
              {t.state === 'delivered' && (
                <button onClick={() => onRetire(t.id)} className="mt-2 text-xs text-slate-400 hover:text-slate-200">Retire</button>
              )}
            </div>
          )
        })}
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
    status: 'text-slate-400',
    tool_call: 'text-cyan-300',
    tool_result: 'text-emerald-300',
    request: 'text-amber-300',
    response: 'text-violet-300',
    pings: 'text-pink-300',
    message: 'text-slate-300',
    error: 'text-red-400',
  }
  return (
    <div className="space-y-2 font-mono text-xs">
      {log.length === 0 && <div className="text-slate-500 italic">No messages yet.</div>}
      {[...log].reverse().map(m => (
        <div key={m.id} className="border border-border/40 bg-bg/40 rounded px-3 py-2 hover:border-accent/40 transition">
          <div className="flex gap-3 items-baseline text-slate-500">
            <span className="w-20 flex-shrink-0 text-slate-600">{new Date(m.timestamp * 1000).toLocaleTimeString()}</span>
            <span className="w-16 flex-shrink-0 text-slate-400">{m.from_role}</span>
            <span className="text-slate-600">→</span>
            <span className="w-16 flex-shrink-0 text-slate-400">{m.to_role}</span>
            <span className={`w-24 flex-shrink-0 capitalize ${kindColor[m.kind] || 'text-slate-400'}`}>{m.kind}</span>
          </div>
          {m.body && Object.keys(m.body).length > 0 && (
            <pre className="mt-1 text-slate-300 whitespace-pre-wrap break-words text-[11px] leading-relaxed">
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
      <h3 className="text-sm font-semibold text-slate-300 mb-3">Agent Roster</h3>
      <div className="space-y-2 mb-6">
        {Object.values(agents).map(a => (
          <div key={a.role} className="border border-border bg-bg rounded p-2 flex items-center gap-2">
            <div className="w-8 h-8 rounded bg-slate-700 flex items-center justify-center text-xs font-mono">
              {a.role.slice(0, 2)}
            </div>
            <div className="flex-1 min-w-0">
              <div className="text-sm">{a.role}</div>
              <div className="text-xs text-slate-500">{a.last_action}{a.current_task_id ? ` · task ${a.current_task_id.slice(0, 6)}` : ''}</div>
            </div>
          </div>
        ))}
      </div>
      <h3 className="text-sm font-semibold text-slate-300 mb-2">Personas</h3>
      <div className="space-y-1 mb-6">
        {personas.map((p, i) => (
          <div key={i} className="text-xs text-slate-300 border border-border bg-bg rounded p-2">
            <div className="font-medium">{p.name}</div>
            <div className="text-slate-500">{p.description}</div>
          </div>
        ))}
      </div>
      <h3 className="text-sm font-semibold text-slate-300 mb-2">Guardrails</h3>
      <div className="space-y-1">
        {guardrails.map((g, i) => (
          <div key={i} className="text-xs text-slate-300 font-mono border border-border bg-bg rounded p-2">{g}</div>
        ))}
      </div>
    </div>
  )
}

function CatalogView({ company, meter }: { company: Company; meter: any }) {
  return (
    <div>
      <h3 className="text-sm font-semibold text-slate-300 mb-3">Models in use</h3>
      <div className="space-y-2">
        {company.models?.map(m => (
          <div key={m.model_id} className="border border-border bg-bg rounded p-2 text-xs">
            <div className="flex items-center justify-between">
              <div className="font-mono">{m.model_id}</div>
              <div className={m.enabled ? 'text-emerald-400' : 'text-slate-500'}>{m.enabled ? 'on' : 'off'}</div>
            </div>
            <div className="text-slate-500 mt-1">{m.provider} · {m.capability} {m.has_key ? '· key ✓' : '· no key'}</div>
          </div>
        ))}
      </div>
      {meter && (
        <div className="mt-4">
          <h3 className="text-sm font-semibold text-slate-300 mb-2">Recent usage</h3>
          <div className="text-xs text-slate-400 mb-1">
            {meter.meter.total_tokens.toLocaleString()} tokens · {meter.meter.credits.toFixed(4)} cr
          </div>
          <div className="space-y-1">
            {meter.meter.recent.slice(-10).reverse().map((l: any, i: number) => (
              <div key={i} className="text-xs font-mono text-slate-500">
                {l.role} · {l.model} · in {l.input_tokens} / out {l.output_tokens} · {l.cost_credits.toFixed(4)} cr
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  )
}

function PingsView({ pings }: { pings: any[] }) {
  return (
    <div>
      <h3 className="text-sm font-semibold text-slate-300 mb-3">User pings ({pings.length})</h3>
      {pings.length === 0 && <div className="text-xs text-slate-500 italic">No pings. Agents will surface here only when they need human help.</div>}
      <div className="space-y-2">
        {pings.slice().reverse().map((p, i) => (
          <div key={i} className="border border-amber-700 bg-amber-900/20 rounded p-3 text-sm">
            <div className="text-xs text-amber-400 mb-1">
              {new Date(p.timestamp * 1000).toLocaleString()} · from {p.from_role}
            </div>
            <div className="text-slate-200 mb-1">{p.reason}</div>
            {p.suggested_action && <div className="text-xs text-slate-400 italic">→ {p.suggested_action}</div>}
          </div>
        ))}
      </div>
    </div>
  )
}

function DeliverablesView({ files, companyId }: { files: { path: string; size: number; mtime: number; mtime_iso: string }[]; companyId: string }) {
  if (files.length === 0) {
    return (
      <div className="text-slate-500 text-sm">
        No deliverables yet. Agents write outputs to the workspace as the job runs.
      </div>
    )
  }
  const fmtSize = (n: number): string => {
    if (n < 1024) return `${n} B`
    if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`
    return `${(n / 1024 / 1024).toFixed(2)} MB`
  }
  return (
    <div className="space-y-1">
      {files.map(f => (
        <div key={f.path} className="flex items-center gap-2 px-2 py-1 hover:bg-slate-800/40 rounded text-xs">
          <a
            href={`/api/companies/${companyId}/deliverables/raw?path=${encodeURIComponent(f.path)}`}
            target="_blank"
            rel="noreferrer"
            className="text-accent hover:underline font-mono flex-1 truncate"
            download
          >
            {f.path}
          </a>
          <span className="text-slate-500 font-mono w-16 text-right">{fmtSize(f.size)}</span>
        </div>
      ))}
    </div>
  )
}
