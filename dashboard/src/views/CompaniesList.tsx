import { useEffect, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { api, Company } from '../lib/api'

export function CompaniesList() {
  const [companies, setCompanies] = useState<Company[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const nav = useNavigate()

  useEffect(() => {
    api.listCompanies()
      .then(r => setCompanies(r.companies))
      .catch(e => setError(e.message))
      .finally(() => setLoading(false))
  }, [])

  async function handleDelete(id: string, name: string) {
    if (!confirm(`Delete "${name}"? This removes the container + all its state.`)) return
    try {
      await api.deleteCompany(id)
      setCompanies(companies => companies.filter(c => c.id !== id))
    } catch (e: any) {
      alert(`Delete failed: ${e.message}`)
    }
  }

  // v0.8.10: legacy / superseded companies get a top-of-page banner
  // with a one-click Recreate button. This is the "impossible to
  // miss" recovery path for companies whose original container is
  // gone or whose base_url is empty.
  // v0.8.14: also include subprocess-spawned companies (their
  // container_id starts with 'subprocess-'). Those die on every
  // control-plane restart, so they're always stale by the time
  // the user comes back to them.
  const legacy = (companies || []).filter(c => {
    if (c.status === 'superseded') return false
    if (c.legacy_pre_v084) return true
    const ccid = (c as any).container_id || ''
    if (ccid.startsWith('subprocess-')) return true
    return false
  })

  async function handleRecreateAll() {
    if (legacy.length === 0) return
    if (!confirm(
      `Recreate ${legacy.length} legacy company(ies)? Each one is spawned fresh ` +
      `in the current Docker backend with persona, guardrails, models, API keys, ` +
      `credits, and conversation log carried over. The old companies become ` +
      `tombstones linked to the new ones.`
    )) return
    const results: { old: string; new_id?: string; error?: string }[] = []
    for (const c of legacy) {
      try {
        const r = await api.recreateCompany(c.id)
        results.push({ old: c.id, new_id: r.new_id })
        // Remove the legacy row from the visible list
        setCompanies(prev => prev.filter(x => x.id !== c.id))
      } catch (e: any) {
        results.push({ old: c.id, error: e.message })
      }
    }
    const ok = results.filter(r => r.new_id).length
    const failed = results.filter(r => r.error)
    let msg = `Recreated ${ok}/${results.length} company(ies).\n\n`
    if (failed.length) {
      msg += `Failures:\n${failed.map(f => `  ${f.old}: ${f.error}`).join('\n')}\n\n`
    }
    msg += `You can find each new company in the list.`
    alert(msg)
  }

  return (
    <div className="h-full p-6 overflow-y-auto">
      <div className="max-w-6xl mx-auto">
        <div className="flex items-center justify-between mb-6">
          <div>
            <h1 className="text-2xl font-semibold">Your corporations</h1>
            <p className="text-sm text-slate-400 mt-1">
              Self-hosted. No human in the loop after creation. Each one runs its own agent team.
            </p>
          </div>
          <button
            onClick={() => nav('/onboarding')}
            className="bg-accent hover:bg-emerald-600 text-slate-900 font-medium px-4 py-2 rounded transition"
          >
            + New Company
          </button>
        </div>

        {loading && <div className="text-slate-400">Loading…</div>}
        {error && (
          <div className="bg-red-900/30 border border-red-700 text-red-200 px-4 py-3 rounded">
            Couldn't reach the control plane: {error}
          </div>
        )}

        {/* v0.8.10: top-of-page recovery banner for legacy companies */}
        {!loading && legacy.length > 0 && (
          <div className="mb-6 bg-red-900/40 border-2 border-red-600 rounded-lg p-5 flex items-start justify-between gap-4">
            <div>
              <h2 className="text-lg font-semibold text-red-200 mb-1">
                ⚠ {legacy.length} legacy company{legacy.length === 1 ? '' : 'ies'} need{legacy.length === 1 ? 's' : ''} recreating
              </h2>
              <p className="text-sm text-red-300/80 mb-2">
                These companies were created before v0.8.4 and their original containers are
                no longer reachable. You won't be able to submit jobs to them as-is.
              </p>
              <ul className="text-xs text-red-300/70 space-y-0.5 mb-3">
                {legacy.map(c => (
                  <li key={c.id}>
                    • <span className="font-mono">{c.id}</span> — {c.name}
                    {' '}<span className="text-red-400/60">({c.credits ? Math.floor(c.credits.current).toLocaleString() : 0} credits)</span>
                  </li>
                ))}
              </ul>
              <p className="text-xs text-red-300/70">
                Recreating carries over persona, guardrails, models, API keys, credits, and
                conversation log. The old company becomes a "Replaced by" tombstone.
              </p>
            </div>
            <button
              onClick={handleRecreateAll}
              className="shrink-0 bg-red-600 hover:bg-red-500 text-white font-semibold px-5 py-3 rounded-lg transition shadow-lg"
            >
              Recreate all
            </button>
          </div>
        )}

        {!loading && !error && companies.length === 0 && (
          <div className="border border-dashed border-border rounded-lg p-12 text-center">
            <p className="text-slate-400 mb-4">No companies yet. Spin up your first one.</p>
            <button
              onClick={() => nav('/onboarding')}
              className="bg-accent hover:bg-emerald-600 text-slate-900 font-medium px-4 py-2 rounded"
            >
              Create your first company
            </button>
          </div>
        )}

        <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
          {companies.map(c => (
            <Link
              key={c.id}
              to={`/c/${c.id}`}
              className="block border border-border bg-surface rounded-lg p-4 hover:border-accent/50 transition"
            >
              <div className="flex items-start justify-between mb-2">
                <span className="font-semibold text-lg hover:text-accent">
                  {c.name}
                </span>
                <span className={`text-xs px-2 py-0.5 rounded ${
                  c.status === 'running' ? 'bg-emerald-900/40 text-emerald-300' :
                  c.status === 'starting' ? 'bg-amber-900/40 text-amber-300' :
                  c.status === 'superseded' ? 'bg-slate-800 text-slate-500' :
                  'bg-slate-800 text-slate-400'
                }`}>{c.status}</span>
              </div>
              <p className="text-sm text-slate-400 mb-3 line-clamp-2">{c.tagline || '—'}</p>
              <div className="text-xs text-slate-500 grid grid-cols-2 gap-2 mb-3">
                <div>
                  <div className="text-slate-600">Credits</div>
                  <div className="text-slate-300 font-mono">
                    {c.credits ? Math.floor(c.credits.current).toLocaleString() : '—'}
                  </div>
                </div>
                <div>
                  <div className="text-slate-600">Container</div>
                  <div className="text-slate-300 font-mono">:{c.container_port}</div>
                </div>
              </div>
              <div className="flex items-center justify-between text-xs">
                <span className="text-slate-500 font-mono">{c.id}</span>
                <div className="flex items-center gap-3">
                  {(c.legacy_pre_v084 || ((c as any).container_id || '').startsWith('subprocess-')) && c.status !== 'superseded' && (
                    <button
                      onClick={async (e) => {
                        e.preventDefault()
                        e.stopPropagation()
                        if (!confirm(`Recreate "${c.name}"?`)) return
                        try {
                          const r = await api.recreateCompany(c.id)
                          alert(`Recreated as ${r.new_id}`)
                          setCompanies(prev => prev.filter(x => x.id !== c.id))
                          nav(`/c/${r.new_id}`)
                        } catch (err: any) {
                          alert(`Recreate failed: ${err.message}`)
                        }
                      }}
                      className="text-amber-400 hover:text-amber-300 font-medium"
                    >
                      Recreate
                    </button>
                  )}
                  <button
                    onClick={(e) => {
                      e.preventDefault()
                      e.stopPropagation()
                      handleDelete(c.id, c.name)
                    }}
                    className="text-slate-500 hover:text-red-400"
                  >
                    Delete
                  </button>
                </div>
              </div>
            </Link>
          ))}
        </div>
      </div>
    </div>
  )
}
