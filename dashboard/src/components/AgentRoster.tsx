// Compact "roster" view: no Phaser, just a list of agent cards
// showing what each one is doing. Used when "Office view" is off.

import { CompanyAgent } from '../lib/api'

const ROLE_COLORS: Record<string, string> = {
  CEO: 'border-emerald-700/50 text-emerald-300',
  CFO: 'border-amber-700/50 text-amber-300',
  COO: 'border-purple-700/50 text-purple-300',
  Designer: 'border-pink-700/50 text-pink-300',
  Copywriter: 'border-cyan-700/50 text-cyan-300',
  QC: 'border-red-700/50 text-red-300',
  Sales: 'border-lime-700/50 text-lime-300',
}

const ROLE_DESCRIPTIONS: Record<string, string> = {
  CEO: 'Receives jobs, plans, dispatches, owns viability report',
  CFO: 'Quotes every job, tracks credit burn, pings on low balance',
  COO: 'Schedules and assigns workers, balances parallel jobs',
  Designer: 'Produces visual deliverables (image / video)',
  Copywriter: 'Produces text + voiceover deliverables',
  QC: 'Reviews every deliverable against spec + brand guardrails',
  Sales: 'Market-fit gate: green / yellow / red before work starts',
}

export function AgentRoster({ agents }: { agents: CompanyAgent[] }) {
  return (
    <div className="h-full overflow-y-auto p-4 space-y-2">
      <div className="text-xs text-slate-500 mb-2">Roster mode (office view off)</div>
      {agents.map(a => {
        const colorClass = ROLE_COLORS[a.role] || 'border-border text-slate-300'
        const desc = ROLE_DESCRIPTIONS[a.role] || ''
        return (
          <div key={a.role} className={`border bg-surface rounded-lg p-3 ${colorClass}`}>
            <div className="flex items-center justify-between mb-1">
              <div className="font-semibold text-slate-100">{a.role}</div>
              <div className="text-xs font-mono opacity-70">{a.last_action}</div>
            </div>
            <div className="text-xs text-slate-400">{desc}</div>
            {a.current_task_id && (
              <div className="text-xs text-slate-500 mt-1 font-mono">task: {a.current_task_id.slice(0, 12)}</div>
            )}
          </div>
        )
      })}
    </div>
  )
}
