import React, { useEffect, useState } from "react";
import { api, UserAccount } from "../lib/api";

const ACCENTS = [
  { id: "cyan", color: "#67E8F9" },
  { id: "violet", color: "#A78BFA" },
  { id: "amber", color: "#FBBF24" },
  { id: "rose", color: "#FB7185" },
] as const;

export function SettingsView() {
  const [me, setMe] = useState<UserAccount | null>(null);
  const [budget, setBudget] = useState<string>("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);

  const load = async () => {
    try {
      const m = await api.me();
      setMe(m);
      setBudget(m.thinking_tokens_budget_per_hour != null ? String(m.thinking_tokens_budget_per_hour) : "");
    } catch (e: any) {
      setErr(String(e));
    }
  };

  useEffect(() => {
    load();
  }, []);

  const save = async () => {
    if (!me) return;
    setBusy(true);
    setErr(null);
    setSaved(false);
    try {
      const patch: Partial<UserAccount> = {
        thinking_tokens_budget_per_hour: budget ? Number(budget) : null,
        force_thinking_everywhere: me.force_thinking_everywhere,
        accent_color: me.accent_color,
        display_name: me.display_name,
      };
      await api.patchMe(patch);
      setSaved(true);
      setTimeout(() => setSaved(false), 1500);
    } catch (e: any) {
      setErr(String(e));
    } finally {
      setBusy(false);
    }
  };

  if (!me) return <div className="p-6 text-text-muted text-sm">Loadingâ€¦</div>;

  return (
    <div className="p-6 max-w-2xl">
      <h2 className="text-lg font-semibold mb-1">Settings</h2>
      <p className="text-text-muted text-sm mb-6">User-level preferences that apply across all Bots.</p>
      {err && <div className="text-danger text-sm mb-3">{err}</div>}

      <section className="mb-6">
        <label className="block text-xs uppercase tracking-widest text-text-muted mb-1">Display name</label>
        <input
          value={me.display_name}
          onChange={(e) => setMe({ ...me, display_name: e.target.value })}
          className="w-full bg-card border border-[var(--border)] rounded-md px-3 py-2 text-sm focus:outline-none focus:border-accent/40"
        />
      </section>

      <section className="mb-6">
        <label className="block text-xs uppercase tracking-widest text-text-muted mb-1">
          Thinking tokens budget per hour
        </label>
        <input
          type="number"
          value={budget}
          onChange={(e) => setBudget(e.target.value)}
          placeholder="no cap"
          className="w-48 bg-card border border-[var(--border)] rounded-md px-3 py-2 text-sm focus:outline-none focus:border-accent/40"
        />
        <div className="text-[11px] text-text-dim mt-1">Cap across all Bots. Per-Bot overrides via cost cap.</div>
      </section>

      <section className="mb-6">
        <label className="flex items-center gap-2 text-sm">
          <input
            type="checkbox"
            checked={me.force_thinking_everywhere}
            onChange={(e) => setMe({ ...me, force_thinking_everywhere: e.target.checked })}
            className="accent-accent"
          />
          Force reasoning on for every Bot call (overrides per-Bot setting)
        </label>
      </section>

      <section className="mb-6">
        <label className="block text-xs uppercase tracking-widest text-text-muted mb-2">Accent color</label>
        <div className="flex gap-2">
          {ACCENTS.map((a) => (
            <button
              key={a.id}
              onClick={() => setMe({ ...me, accent_color: a.id })}
              className={[
                "w-8 h-8 rounded-full border-2 transition-all",
                me.accent_color === a.id ? "border-text scale-110" : "border-[var(--border)]",
              ].join(" ")}
              style={{ backgroundColor: a.color }}
              aria-label={a.id}
            />
          ))}
        </div>
      </section>

      <section className="mb-6 p-4 rounded-lg border border-[var(--border)] bg-card">
        <div className="text-xs uppercase tracking-widest text-text-muted mb-1">Master API key</div>
        {me.master_api_key_set ? (
          <div className="text-sm text-accent">âœ“ Set (encrypted at rest)</div>
        ) : (
          <div className="text-sm text-amber">Not set â€” Bots will fall back to per-provider env vars.</div>
        )}
      </section>

      <button
        disabled={busy}
        onClick={save}
        className="px-4 py-2 rounded-md bg-accent text-bg font-medium text-sm hover:bg-accent/90 disabled:opacity-50"
      >
        {busy ? "Savingâ€¦" : saved ? "âœ“ Saved" : "Save"}
      </button>
    </div>
  );
}