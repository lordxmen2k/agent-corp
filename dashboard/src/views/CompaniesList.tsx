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
            <div key={c.id} className="border border-border bg-surface rounded-lg p-4 hover:border-accent/50 transition">
              <div className="flex items-start justify-between mb-2">
                <Link to={`/c/${c.id}`} className="font-semibold text-lg hover:text-accent">
                  {c.name}
                </Link>
                <span className={`text-xs px-2 py-0.5 rounded ${
                  c.status === 'running' ? 'bg-emerald-900/40 text-emerald-300' :
                  c.status === 'starting' ? 'bg-amber-900/40 text-amber-300' :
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
                <button
                  onClick={() => handleDelete(c.id, c.name)}
                  className="text-slate-500 hover:text-red-400"
                >
                  Delete
                </button>
              </div>
            </div>
          ))}
        </div>
      </div>
    </div>
  )
}
