import { Routes, Route, Link, useLocation } from 'react-router-dom'
import { CompaniesList } from './views/CompaniesList'
import { CompanyDetail } from './views/CompanyDetail'
import { Onboarding } from './views/Onboarding'

export default function App() {
  const loc = useLocation()
  return (
    <div className="h-full flex flex-col">
      <header className="border-b border-border bg-surface px-6 py-3 flex items-center justify-between">
        <Link to="/" className="font-semibold text-lg tracking-tight">
          <span className="text-accent">●</span> Agent Corp
        </Link>
        <nav className="text-sm text-slate-400">
          {loc.pathname !== '/' && (
            <Link to="/" className="hover:text-slate-200">← All companies</Link>
          )}
        </nav>
      </header>
      <main className="flex-1 overflow-hidden">
        <Routes>
          <Route path="/" element={<CompaniesList />} />
          <Route path="/onboarding" element={<Onboarding />} />
          <Route path="/c/:id" element={<CompanyDetail />} />
        </Routes>
      </main>
    </div>
  )
}
