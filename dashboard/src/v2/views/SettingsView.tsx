import React, { useEffect, useState } from "react";
import { api, UserAccount } from "../lib/api";
import { ConnectionsPanel } from "../components/ConnectionsPanel";

const ACCENTS = [
  { id: "cyan",   label: "Cyan",   color: "#67E8F9" },
  { id: "violet", label: "Violet", color: "#A78BFA" },
  { id: "amber",  label: "Amber",  color: "#FBBF24" },
  { id: "rose",   label: "Rose",   color: "#F472B6" },
] as const;

export function SettingsView() {
  const [me, setMe] = useState<UserAccount | null>(null);
  const [budget, setBudget] = useState<string>("");
  const [masterKey, setMasterKey] = useState<string>("");
  const [showKey, setShowKey] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [saved, setSaved] = useState<"none" | "saved" | "key_saved" | "key_cleared">("none");

  const load = async () => {
    try {
      const m = await api.me();
      setMe(m);
      setBudget(m.thinking_tokens_budget_per_hour != null ? String(m.thinking_tokens_budget_per_hour) : "");
    } catch (e: any) {
      setErr(String(e));
    }
  };

  useEffect(() => { load(); }, []);

  const save = async () => {
    if (!me) return;
    setBusy(true);
    setErr(null);
    try {
      const patch: any = {
        thinking_tokens_budget_per_hour: budget ? Number(budget) : null,
        force_thinking_everywhere: me.force_thinking_everywhere,
        accent_color: me.accent_color,
        display_name: me.display_name,
      };
      await api.patchMe(patch);
      setSaved("saved");
      setTimeout(() => setSaved("none"), 1500);
    } catch (e: any) {
      setErr(String(e));
    } finally {
      setBusy(false);
    }
  };

  const saveKey = async () => {
    if (!me) return;
    setBusy(true);
    setErr(null);
    try {
      const patch: any = { master_api_key: masterKey.trim() || null };
      await api.patchMe(patch);
      setMasterKey("");
      setShowKey(false);
      await load();
      setSaved(masterKey.trim() ? "key_saved" : "key_cleared");
      setTimeout(() => setSaved("none"), 2000);
    } catch (e: any) {
      setErr(String(e));
    } finally {
      setBusy(false);
    }
  };

  const clearKey = async () => {
    if (!confirm("Clear the master API key? Bots will fall back to per-provider env vars.")) return;
    setBusy(true);
    setErr(null);
    try {
      await api.patchMe({ master_api_key: null } as any);
      await load();
      setSaved("key_cleared");
      setTimeout(() => setSaved("none"), 2000);
    } catch (e: any) {
      setErr(String(e));
    } finally {
      setBusy(false);
    }
  };

  if (!me) return <div className="p-6 text-text-muted text-sm">Loading…</div>;

  return (
    <div className="h-full overflow-y-auto">
      <div className="max-w-2xl mx-auto px-6 py-10">
        <div className="mb-1 text-text-muted text-xs uppercase tracking-widest">Settings</div>
        <h1 className="text-3xl font-semibold tracking-tight mb-1">How Agent Corp looks for you</h1>
        <p className="text-sm text-text-muted mb-6">User-level preferences that apply across all Bots.</p>

        {err && <div className="mb-4 text-danger text-sm rounded-md border border-danger/40 bg-danger/10 p-3">{err}</div>}

        {/* Display name */}
        <section className="mb-7">
          <div className="text-[10px] uppercase tracking-widest text-text-muted mb-1.5">Display name</div>
          <input
            value={me.display_name}
            onChange={(e) => setMe({ ...me, display_name: e.target.value })}
            className="w-full rounded-md px-3 py-2 text-sm focus:outline-none"
          />
          <div className="text-[11px] text-text-dim mt-1">Shown in greetings, agent transcripts, and audit logs.</div>
        </section>

        {/* Thinking budget */}
        <section className="mb-7">
          <div className="text-[10px] uppercase tracking-widest text-text-muted mb-1.5">Reasoning budget per hour</div>
          <div className="flex items-center gap-3">
            <input
              type="number"
              value={budget}
              onChange={(e) => setBudget(e.target.value)}
              placeholder="no cap"
              className="w-40 rounded-md px-3 py-2 text-sm focus:outline-none"
            />
            <span className="text-text-dim text-sm">tokens</span>
          </div>
          <div className="text-[11px] text-text-dim mt-1">Cap across all Bots. Per-Bot overrides via each Bot's settings.</div>
        </section>

        {/* Force thinking */}
        <section className="mb-7">
          <label className="flex items-center gap-2 text-sm cursor-pointer">
            <input
              type="checkbox"
              checked={me.force_thinking_everywhere}
              onChange={(e) => setMe({ ...me, force_thinking_everywhere: e.target.checked })}
              className="accent-accent"
            />
            Force reasoning on for every Bot call (overrides per-Bot setting)
          </label>
        </section>

        {/* Accent color */}
        <section className="mb-7">
          <div className="text-[10px] uppercase tracking-widest text-text-muted mb-2">Accent color</div>
          <div className="flex gap-2">
            {ACCENTS.map((a) => (
              <button
                key={a.id}
                onClick={() => setMe({ ...me, accent_color: a.id })}
                className={[
                  "w-10 h-10 rounded-full border-2 transition-all relative",
                  me.accent_color === a.id ? "border-text scale-110" : "border-[var(--border)]",
                ].join(" ")}
                style={{ backgroundColor: a.color }}
                aria-label={a.label}
                title={a.label}
              >
                {me.accent_color === a.id && (
                  <span className="absolute inset-0 grid place-items-center text-bg text-lg font-bold">✓</span>
                )}
              </button>
            ))}
          </div>
        </section>

        {/* Save preferences */}
        <div className="mb-10">
          <button
            disabled={busy}
            onClick={save}
            className="px-4 py-2 rounded-md bg-accent text-bg font-medium text-sm hover:bg-accent/90 disabled:opacity-50"
          >
            {busy && saved === "none" ? "Saving…" :
             saved === "saved" ? "✓ Saved" : "Save preferences"}
          </button>
        </div>

        {/* Master API key */}
        <section className="rounded-2xl border border-[var(--border)] bg-card p-5">
          <div className="flex items-center gap-2 mb-2">
            <span className="text-base">🔑</span>
            <div className="font-medium">Master API key</div>
            {me.master_api_key_set ? (
              <span className="text-[10px] uppercase tracking-widest text-accent ml-auto">✓ set</span>
            ) : (
              <span className="text-[10px] uppercase tracking-widest text-text-dim ml-auto">not set</span>
            )}
          </div>
          <p className="text-sm text-text-muted mb-4">
            A single key that every Bot uses, overriding per-provider env vars.
            Pick this if you don't want to track API keys per Bot — set it once
            here and every Bot's model chain automatically uses it.
          </p>

          {!me.master_api_key_set && !showKey && (
            <div className="rounded-lg border border-amber/30 bg-amber/10 p-3 mb-4 text-xs text-amber">
              Not set — Bots will fall back to per-provider env vars (e.g.
              <code className="font-mono mx-1">MINIMAX_API_KEY</code>
              from <code className="font-mono">config/secrets.env</code>).
            </div>
          )}

          {me.master_api_key_set && (
            <div className="rounded-lg border border-accent/30 bg-accent-soft p-3 mb-4 text-xs text-accent">
              ✓ Encrypted at rest with the project keyring. Replace or clear below.
            </div>
          )}

          {showKey ? (
            <div className="space-y-2">
              <input
                type="password"
                value={masterKey}
                onChange={(e) => setMasterKey(e.target.value)}
                placeholder="sk-cp-... or sk-ant-..."
                className="w-full rounded-md px-3 py-2 text-sm font-mono focus:outline-none"
                autoFocus
              />
              <div className="text-[11px] text-text-dim">
                The key is sent over HTTPS, encrypted at rest, and used by every Bot that has MiniMax-M3 (or any provider matching the key prefix) in its model chain.
              </div>
              <div className="flex gap-2">
                <button
                  onClick={saveKey}
                  disabled={busy || !masterKey.trim()}
                  className="px-3 py-1.5 rounded-md bg-accent text-bg text-xs font-medium hover:bg-accent/90 disabled:opacity-50"
                >
                  {busy ? "Saving…" : "Save key"}
                </button>
                <button
                  onClick={() => { setShowKey(false); setMasterKey(""); }}
                  className="px-3 py-1.5 rounded-md border border-[var(--border)] text-text-muted text-xs hover:text-text"
                >
                  Cancel
                </button>
              </div>
            </div>
          ) : (
            <div className="flex gap-2">
              <button
                onClick={() => setShowKey(true)}
                className="px-3 py-1.5 rounded-md bg-accent text-bg text-xs font-medium hover:bg-accent/90"
              >
                {me.master_api_key_set ? "Replace key" : "Set master key"}
              </button>
              {me.master_api_key_set && (
                <button
                  onClick={clearKey}
                  disabled={busy}
                  className="px-3 py-1.5 rounded-md border border-danger/40 text-danger text-xs hover:bg-danger/10 disabled:opacity-50"
                >
                  Clear key
                </button>
              )}
            </div>
          )}

          {(saved === "key_saved" || saved === "key_cleared") && (
            <div className="mt-3 text-xs text-accent">
              ✓ {saved === "key_saved" ? "Master key saved" : "Master key cleared"}
            </div>
          )}
        </section>

        {/* Connections: the provider credentials the kernel reads at
            process start. They are edited here, not in a file outside
            the product. */}
        <ConnectionsPanel />

        {/* Danger / reset */}
        <section className="mt-10">
          <div className="text-[10px] uppercase tracking-widest text-text-dim mb-2">Advanced</div>
          <div className="rounded-lg border border-amber/30 bg-amber/5 p-3 text-xs text-text-muted">
            <strong className="text-amber">API key source priority</strong>: per-Bot keys (set in each Bot's settings)
            beat the Provider Connections above; a key you stored there beats the env vars; env vars (from <code className="font-mono">config/secrets.env</code>) beat the master key.
            So set per-Bot keys only if you want one Bot to use a different provider or a different account than the rest.
          </div>
        </section>
      </div>
    </div>
  );
}