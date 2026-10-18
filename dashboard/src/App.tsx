import { Routes, Route, Link, useLocation } from 'react-router-dom'
import { CompaniesList } from './views/CompaniesList'
import { CompanyDetail } from './views/CompanyDetail'
import { Onboarding } from './views/Onboarding'
import V2App from './v2/App'
import './v2/theme.css'  // v2 tokens are scoped under .v2-scope so this is safe to load globally

export default function App() {
  const loc = useLocation()
  const onV2 = loc.pathname.startsWith('/v2')
  return (
    <div className="h-full flex flex-col">
      <header className="border-b border-border bg-surface px-6 py-3 flex items-center justify-between">
        <Link to="/" className="font-semibold text-lg tracking-tight">
          <span className="text-accent">●</span> Agent Corp
          {onV2 && (
            <span className="ml-2 text-xs font-normal text-text-muted align-middle">v2 — Bot-first</span>
          )}
        </Link>
        <nav className="text-sm text-slate-400 flex items-center gap-4">
          {!onV2 && loc.pathname !== '/' && (
            <Link to="/" className="hover:text-slate-200">← All companies</Link>
          )}
          <Link to="/v2/bots" className="hover:text-slate-200 text-accent/80">v2 Dashboard →</Link>
        </nav>
      </header>
      <main className="flex-1 overflow-hidden">
        <Routes>
          <Route path="/" element={<CompaniesList />} />
          <Route path="/onboarding" element={<Onboarding />} />
          <Route path="/c/:id" element={<CompanyDetail />} />
          {/* v2 Bot-first surface */}
          <Route path="/v2/*" element={<V2App />} />
        </Routes>
      </main>
    </div>
  )
}