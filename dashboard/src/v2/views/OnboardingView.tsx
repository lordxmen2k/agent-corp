import { useEffect, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { api, CatalogModel } from '../../lib/api'

interface ModelPick {
  provider: string
  model_id: string
  capability: string
  api_key: string
}

export function OnboardingView() {
  const nav = useNavigate()
  const [step, setStep] = useState(0)
  const [name, setName] = useState('')
  const [tagline, setTagline] = useState('')
  const [companyType, setCompanyType] = useState('marketing_agency')
  const [picks, setPicks] = useState<ModelPick[]>([])
  const [personas, setPersonas] = useState<{ name: string; description: string }[]>([
    { name: 'Skeptical SMB owner', description: 'Watches every dollar' }
  ])
  const [guardrails, setGuardrails] = useState('no competitor logos, no AI provider watermarks, factual claims must be sourced')
  const [reasoningCatalog, setReasoningCatalog] = useState<CatalogModel[]>([])
  const [imageCatalog, setImageCatalog] = useState<CatalogModel[]>([])
  const [videoCatalog, setVideoCatalog] = useState<CatalogModel[]>([])
  const [ttsCatalog, setTtsCatalog] = useState<CatalogModel[]>([])
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    api.catalogByCapability('reasoning').then(r => setReasoningCatalog(r.models))
    api.catalogByCapability('image').then(r => setImageCatalog(r.models))
    api.catalogByCapability('video').then(r => setVideoCatalog(r.models))
    api.catalogByCapability('tts').then(r => setTtsCatalog(r.models))
  }, [])

  function togglePick(m: CatalogModel) {
    setPicks(p => {
      const exists = p.find(x => x.model_id === m.model_id)
      if (exists) return p.filter(x => x.model_id !== m.model_id)
      return [...p, { provider: m.provider, model_id: m.model_id, capability: m.capability, api_key: '' }]
    })
  }

  function setKey(modelId: string, key: string) {
    setPicks(p => p.map(x => x.model_id === modelId ? { ...x, api_key: key } : x))
  }

  async function quickStart() {
    setSubmitting(true)
    setError(null)
    try {
      const r = await api.createCompany({
        name: name || 'Quick Start Marketing',
        tagline: tagline || 'Up and running in 30 seconds',
        type: 'marketing_agency',
        quickstart: true,
      } as any)
      nav("/company")
    } catch (e: any) {
      setError(e.message)
      setSubmitting(false)
    }
  }

  async function submitFull() {
    setSubmitting(true)
    setError(null)
    try {
      const r = await api.createCompany({
        name: name || 'Untitled Co',
        tagline,
        type: companyType,
        personas: personas.filter(p => p.name.trim()),
        guardrails: guardrails.split('\n').map(s => s.trim()).filter(Boolean),
        models: picks,
      })
      nav("/company")
    } catch (e: any) {
      setError(e.message)
      setSubmitting(false)
    }
  }

  return (
    <div className="h-full p-6 overflow-y-auto">
      <div className="max-w-3xl mx-auto">
        <h1 className="text-2xl font-semibold mb-2">Create a corporation</h1>
        <p className="text-sm text-slate-400 mb-6">After this, you never touch the loop. The agents run the company.</p>

        {/* step indicator */}
        <div className="flex items-center mb-6 text-xs">
          {['Type', 'Identity', 'Models', 'Personas', 'Guardrails', 'Confirm'].map((s, i) => (
            <div key={s} className="flex items-center">
              <div className={`rounded-full w-6 h-6 flex items-center justify-center border ${
                i === step ? 'border-accent text-accent' : i < step ? 'border-emerald-700 bg-emerald-900/40 text-emerald-300' : 'border-border text-slate-500'
              }`}>{i + 1}</div>
              <div className={`ml-2 ${i === step ? 'text-slate-200' : 'text-slate-500'}`}>{s}</div>
              {i < 5 && <div className="w-8 h-px bg-border mx-3" />}
            </div>
          ))}
        </div>

        {/* step 0: type + quick start */}
        {step === 0 && (
          <div className="space-y-4">
            <h2 className="text-lg font-medium">Pick a company type</h2>
            <div className="grid grid-cols-2 md:grid-cols-3 gap-3">
              {[
                ['marketing_agency', 'Marketing Agency', 'Full support'],
                ['design_studio', 'Design Studio', 'Limited'],
                ['content_house', 'Content House', 'Limited'],
                ['software_shop', 'Software Shop', 'Limited'],
                ['custom', 'Custom', 'Limited'],
              ].map(([id, label, status]) => (
                <button
                  key={id}
                  onClick={() => setCompanyType(id)}
                  className={`p-4 rounded border text-left ${
                    companyType === id ? 'border-accent bg-accent/10' : 'border-border bg-surface hover:border-slate-500'
                  }`}
                >
                  <div className="font-medium">{label}</div>
                  <div className="text-xs text-slate-500 mt-1">{status}</div>
                </button>
              ))}
            </div>
            <div className="border-t border-border pt-4 mt-4">
              <button
                onClick={quickStart}
                disabled={submitting}
                className="bg-accent hover:bg-emerald-600 disabled:opacity-50 text-slate-900 font-medium px-4 py-2 rounded"
              >
                {submitting ? 'Spinning up…' : 'Quick Start (30 seconds)'}
              </button>
              <p className="text-xs text-slate-500 mt-2">
                Marketing Agency + MiniMax-M3 + GPT Image 2.5 Flare + Eleven v3. No key required to try.
              </p>
            </div>
            <NavButtons onNext={() => setStep(1)} nextDisabled={false} />
          </div>
        )}

        {/* step 1: identity */}
        {step === 1 && (
          <div className="space-y-4">
            <h2 className="text-lg font-medium">Name + tagline</h2>
            <label className="block">
              <div className="text-sm text-slate-400 mb-1">Company name</div>
              <input
                value={name}
                onChange={e => setName(e.target.value)}
                placeholder="e.g. Apex Marketing"
                className="w-full bg-surface border border-border rounded px-3 py-2 focus:border-accent outline-none"
              />
            </label>
            <label className="block">
              <div className="text-sm text-slate-400 mb-1">Tagline</div>
              <input
                value={tagline}
                onChange={e => setTagline(e.target.value)}
                placeholder="e.g. We turn coffee into conversions"
                className="w-full bg-surface border border-border rounded px-3 py-2 focus:border-accent outline-none"
              />
            </label>
            <NavButtons onBack={() => setStep(0)} onNext={() => setStep(2)} />
          </div>
        )}

        {/* step 2: models */}
        {step === 2 && (
          <div className="space-y-4">
            <h2 className="text-lg font-medium">Pick the models this company can use</h2>
            <p className="text-sm text-slate-400">Check a model, add an API key. The company will only use what you check.</p>
            {(['reasoning', 'image', 'video', 'tts'] as const).map(cap => {
              const list = cap === 'reasoning' ? reasoningCatalog : cap === 'image' ? imageCatalog : cap === 'video' ? videoCatalog : ttsCatalog
              return (
                <div key={cap}>
                  <h3 className="text-sm font-medium text-slate-300 mt-4 mb-2 capitalize">{cap}</h3>
                  <div className="space-y-1 max-h-64 overflow-y-auto border border-border rounded p-2 bg-surface">
                    {list.map(m => {
                      const picked = picks.find(p => p.model_id === m.model_id)
                      return (
                        <div key={m.model_id} className="flex items-center gap-2 px-2 py-1.5 hover:bg-slate-800/40 rounded">
                          <input
                            type="checkbox"
                            checked={!!picked}
                            onChange={() => togglePick(m)}
                            className="accent-accent"
                          />
                          <div className="flex-1 min-w-0">
                            <div className="text-sm">{m.display}</div>
                            <div className="text-xs text-slate-500 font-mono">{m.provider} · {m.model_id}</div>
                          </div>
                          {picked && (
                            <input
                              type="password"
                              value={picked.api_key}
                              onChange={e => setKey(m.model_id, e.target.value)}
                              placeholder="API key (optional for v0 mock runs)"
                              className="bg-bg border border-border rounded px-2 py-1 text-xs font-mono w-56"
                            />
                          )}
                        </div>
                      )
                    })}
                  </div>
                </div>
              )
            })}
            <NavButtons onBack={() => setStep(1)} onNext={() => setStep(3)} />
          </div>
        )}

        {/* step 3: personas */}
        {step === 3 && (
          <div className="space-y-4">
            <h2 className="text-lg font-medium">Customer personas</h2>
            <p className="text-sm text-slate-400">The Customer Sim agent uses these to evaluate every deliverable. 1-5 personas. Skip to use the default.</p>
            {personas.map((p, i) => (
              <div key={i} className="grid grid-cols-2 gap-2">
                <input
                  value={p.name}
                  onChange={e => setPersonas(personas.map((x, j) => j === i ? { ...x, name: e.target.value } : x))}
                  placeholder="Persona name"
                  className="bg-surface border border-border rounded px-3 py-2 focus:border-accent outline-none"
                />
                <input
                  value={p.description}
                  onChange={e => setPersonas(personas.map((x, j) => j === i ? { ...x, description: e.target.value } : x))}
                  placeholder="One-line description"
                  className="bg-surface border border-border rounded px-3 py-2 focus:border-accent outline-none"
                />
              </div>
            ))}
            {personas.length < 5 && (
              <button
                onClick={() => setPersonas([...personas, { name: '', description: '' }])}
                className="text-sm text-accent hover:text-emerald-400"
              >
                + Add persona
              </button>
            )}
            <NavButtons onBack={() => setStep(2)} onNext={() => setStep(4)} />
          </div>
        )}

        {/* step 4: guardrails */}
        {step === 4 && (
          <div className="space-y-4">
            <h2 className="text-lg font-medium">Brand guardrails</h2>
            <p className="text-sm text-slate-400">One per line. QC and HR/Compliance agents read these on every deliverable.</p>
            <textarea
              value={guardrails}
              onChange={e => setGuardrails(e.target.value)}
              rows={6}
              className="w-full bg-surface border border-border rounded px-3 py-2 focus:border-accent outline-none font-mono text-sm"
              placeholder={'no competitor logos\nno AI provider watermarks\nfactual claims must be sourced'}
            />
            <NavButtons onBack={() => setStep(3)} onNext={() => setStep(5)} />
          </div>
        )}

        {/* step 5: confirm */}
        {step === 5 && (
          <div className="space-y-4">
            <h2 className="text-lg font-medium">Confirm + create</h2>
            <div className="bg-surface border border-border rounded p-4 text-sm space-y-2">
              <div><span className="text-slate-500">Name:</span> {name || 'Untitled Co'}</div>
              <div><span className="text-slate-500">Tagline:</span> {tagline || '—'}</div>
              <div><span className="text-slate-500">Type:</span> {companyType}</div>
              <div><span className="text-slate-500">Models:</span> {picks.length} selected</div>
              <div><span className="text-slate-500">Personas:</span> {personas.filter(p => p.name).length}</div>
              <div><span className="text-slate-500">Guardrails:</span> {guardrails.split('\n').filter(Boolean).length}</div>
              <div className="text-xs text-slate-500 pt-2">
                Starting credit: <span className="text-slate-300 font-mono">1,000,000</span> (= $1,000 of virtual compute).
              </div>
            </div>
            {error && <div className="bg-red-900/30 border border-red-700 text-red-200 px-4 py-3 rounded text-sm">{error}</div>}
            <NavButtons
              onBack={() => setStep(4)}
              onNext={submitFull}
              nextLabel={submitting ? 'Creating…' : 'Create company'}
              nextDisabled={submitting}
            />
          </div>
        )}
      </div>
    </div>
  )
}

function NavButtons({
  onBack, onNext, nextLabel = 'Next', nextDisabled = false,
}: { onBack?: () => void; onNext: () => void; nextLabel?: string; nextDisabled?: boolean }) {
  return (
    <div className="flex justify-between pt-4">
      {onBack ? (
        <button onClick={onBack} className="px-4 py-2 text-slate-400 hover:text-slate-200">← Back</button>
      ) : <div />}
      <button
        onClick={onNext}
        disabled={nextDisabled}
        className="bg-accent hover:bg-emerald-600 disabled:opacity-50 text-slate-900 font-medium px-4 py-2 rounded"
      >{nextLabel}</button>
    </div>
  )
}
