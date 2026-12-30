// API client for Agent Corp control plane + company containers.
// All requests are typed; errors surface to the caller.

export interface Company {
  id: string
  name: string
  tagline: string
  type: string
  status: string
  personas: any[]
  guardrails: string[]
  // v2.2.357. The company's standing policy: true means it never puts a
  // job in "declined" -- it accepts every brief it is given.
  never_decline: boolean
  created_at: number
  updated_at: number
  container_id: string | null
  container_port: number
  network_alias: string
  // v0.8.4: URL the control plane uses to reach this company.
  // Empty string for legacy pre-v0.8.4 rows (fallback to localhost).
  base_url?: string
  // v0.8.7: true when base_url is empty (legacy pre-v0.8.4 row).
  legacy_pre_v084?: boolean
  // v0.8.8: when this company has been superseded via /recreate,
  // this is the new company's id. Status will also be 'superseded'.
  replaced_by?: string | null
  credits?: { starting: number; current: number; spent: number }
  models?: { provider: string; model_id: string; capability: string; enabled: boolean; has_key: boolean }[]
  viability?: any
}

export interface CatalogModel {
  provider: string
  model_id: string
  capability: string
  display: string
  input_per_1m?: number
  output_per_1m?: number
  per_image?: number
  per_second?: number
  per_1m_chars?: number
  default?: boolean
}

export interface LogMessage {
  id: string
  timestamp: number
  from_role: string
  to_role: string
  kind: string
  body: any
  task_id?: string | null
}

export interface CompanyAgent {
  role: string
  last_action: string
  last_active_at: number
  current_task_id: string | null
}

async function http<T>(path: string, init?: RequestInit): Promise<T> {
  const r = await fetch(path, {
    ...init,
    headers: {
      'Content-Type': 'application/json',
      ...(init?.headers || {}),
    },
  })
  if (!r.ok) {
    const text = await r.text()
    throw new Error(`${r.status} ${r.statusText}: ${text}`)
  }
  return r.json() as Promise<T>
}

export const api = {
  // catalog
  catalog: () => http<{ models: CatalogModel[] }>('/api/catalog'),
  catalogByCapability: (cap: string) => http<{ models: CatalogModel[] }>(`/api/catalog?capability=${cap}`),
  quickstart: () => http<{ models: any[] }>('/api/catalog/quickstart'),
  // companies
  listCompanies: () => http<{ companies: Company[] }>('/api/companies'),
  createCompany: (body: any) => http<Company>('/api/companies', { method: 'POST', body: JSON.stringify(body) }),
  getCompany: (id: string) => http<Company>(`/api/companies/${id}`),
  // v0.8.4: the crew, through the control-plane proxy. The record is keyed
  // by SLOT ID ("Designer-1") and the `role` field inside each value
  // repeats, so callers must work from Object.entries, never Object.values.
  getAgents: (id: string) => http<Record<string, CompanyAgent>>(`/api/companies/${id}/agents`),
  deleteCompany: (id: string) => http<{ deleted: string }>(`/api/companies/${id}`, { method: 'DELETE' }),
  // v2.2.357. The operator's switch for the company's standing policy,
  // and the company's own facts (name, scope, guardrails). The kernel
  // reads the same facts from the company's own config, so the switch
  // here is the switch there.
  patchCompany: (id: string, patch: { never_decline?: boolean; name?: string; tagline?: string; type?: string; personas?: any[]; guardrails?: string[] }) =>
    http<Company>(`/api/companies/${id}`, { method: 'PATCH', body: JSON.stringify(patch) }),
  recharge: (id: string, amount: number) => http<{ current_balance: number }>(`/api/companies/${id}/recharge`, { method: 'POST', body: JSON.stringify({ amount }) }),
  submitJob: (id: string, body: { title: string; spec: any; deadline_seconds?: number }) => http<{ task_id: string; state: string; deadline_at: number }>(`/api/companies/${id}/jobs`, { method: 'POST', body: JSON.stringify(body) }),
  retireJob: (id: string, jobId: string) => http<any>(`/api/companies/${id}/jobs/${jobId}/retire`, { method: 'POST' }),
  // v0.8.8: replace a dead or legacy company with a fresh one that
  // carries over persona, guardrails, models, API keys, credit balance,
  // and conversation log. Returns the new company's id.
  recreateCompany: (id: string) => http<{ old_id: string; new_id: string; new_company: Company; carried_over: { personas: boolean; guardrails: boolean; models: number; credit_balance: number; log_lines: number } }>(`/api/companies/${id}/recreate`, { method: 'POST' }),
  extendDeadline: (id: string, jobId: string, addSeconds: number) => http<{ task_id: string; deadline_at: number }>(`/api/companies/${id}/jobs/${jobId}/deadline`, { method: 'POST', body: JSON.stringify({ add_seconds: addSeconds }) }),
  getDeadline: (id: string, jobId: string) => http<{ task_id: string; deadline_at: number; remaining_s: number; state: string }>(`/api/companies/${id}/jobs/${jobId}/deadline`),
  // logs + meter
  getLog: (id: string, limit = 200) => http<{ messages: LogMessage[] }>(`/api/companies/${id}/log?limit=${limit}`),
  getMeter: (id: string) => http<any>(`/api/companies/${id}/meter`),
  // v0.8.15: deliverables (workspace files) the agents produced.
  // Returns { files: [{ path, size, mtime, mtime_iso }], count, workspace, path }
  // Download uses /api/companies/{id}/deliverables/raw?path=foo.md which
  // streams the bytes as a file attachment.
  listDeliverables: (id: string) => http<{ files: { path: string; size: number; mtime: number; mtime_iso: string }[]; count: number; workspace: string; path: string }>(`/api/companies/${id}/deliverables`),
  deliverableUrl: (id: string, filePath: string) => `/api/companies/${id}/deliverables/raw?path=${encodeURIComponent(filePath)}`,
}

export function wsUrl(companyId: string): string {
  const proto = location.protocol === 'https:' ? 'wss' : 'ws'
  return `${proto}://${location.host}/api/companies/${companyId}/stream`
}
