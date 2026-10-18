import React, { useEffect, useState } from "react";
import { api, Bot, ThinkingMode, CatalogModel } from "../lib/api";
import { BotPortrait } from "../BotPortrait";

function fmtTs(t: number | null | undefined) {
  if (!t) return "â€”";
  const dt = new Date(t * 1000);
  return dt.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
}

function statusDot(s: Bot["status"]) {
  const color =
    s === "running"
      ? "bg-accent"
      : s === "paused"
        ? "bg-amber"
        : s === "error"
          ? "bg-danger"
          : s === "superseded"
            ? "bg-text-dim"
            : "bg-cyan";
  return <span className={`inline-block w-1.5 h-1.5 rounded-full ${color} animate-pulse-soft`} />;
}

export function BotsView() {
  const [bots, setBots] = useState<Bot[]>([]);
  const [catalog, setCatalog] = useState<CatalogModel[]>([]);
  const [selected, setSelected] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [filter, setFilter] = useState("");

  const refresh = async () => {
    try {
      const { bots } = await api.listBots();
      setBots(bots);
      if (!selected && bots.length) setSelected(bots[0].id);
    } catch (e: any) {
      setErr(String(e));
    }
  };

  useEffect(() => {
    refresh();
    api.catalog().then((r) => setCatalog(r.models)).catch(() => {});
    const t = setInterval(refresh, 5000);
    return () => clearInterval(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const selectedBot = bots.find((b) => b.id === selected) || null;
  const filtered = filter
    ? bots.filter((b) =>
        (b.name + " " + b.tagline + " " + b.sector).toLowerCase().includes(filter.toLowerCase()),
      )
    : bots;

  return (
    <div className="h-full flex">
      {/* Left: Bot roster grid */}
      <div className="w-2/5 border-r border-[var(--border)] flex flex-col">
        <div className="px-5 py-4 border-b border-[var(--border)] flex items-center gap-3">
          <input
            type="text"
            placeholder="Filter botsâ€¦"
            value={filter}
            onChange={(e) => setFilter(e.target.value)}
            className="flex-1 bg-card border border-[var(--border)] rounded-md px-3 py-1.5 text-sm placeholder:text-text-dim focus:outline-none focus:border-accent/50"
          />
          <button
            className="text-xs px-3 py-1.5 rounded-md border border-[var(--border)] text-text-muted hover:text-text hover:border-accent/40 transition-colors"
            onClick={() => refresh()}
          >
            â†»
          </button>
        </div>
        <div className="flex-1 overflow-y-auto p-4 grid grid-cols-2 gap-3">
          {filtered.map((b) => (
            <button
              key={b.id}
              onClick={() => setSelected(b.id)}
              className={[
                "text-left rounded-lg border p-3 transition-all",
                selected === b.id
                  ? "border-accent/60 bg-accent-soft shadow-soft"
                  : "border-[var(--border)] bg-card hover:bg-card-hover",
              ].join(" ")}
            >
              <div className="flex items-center gap-3">
                <BotPortrait role={b.name} size={42} />
                <div className="min-w-0">
                  <div className="flex items-center gap-2">
                    {statusDot(b.status)}
                    <div className="font-medium text-sm truncate">{b.name}</div>
                  </div>
                  <div className="text-[11px] text-text-muted truncate">{b.tagline || b.sector}</div>
                </div>
              </div>
              <div className="mt-2 flex items-center justify-between text-[10px] font-mono text-text-dim">
                <span>{b.kind === "chief_of_staff" ? "chief" : "specialist"}</span>
                <span>hb {fmtTs(b.last_heartbeat_at)}</span>
              </div>
            </button>
          ))}
        </div>
      </div>

      {/* Right: detail */}
      <div className="flex-1 overflow-y-auto">
        {err && <div className="m-5 text-danger text-sm">{err}</div>}
        {!selectedBot && !err && (
          <div className="h-full grid place-items-center text-text-muted text-sm">No bots yet.</div>
        )}
        {selectedBot && (
          <BotDetail bot={selectedBot} catalog={catalog} onSaved={refresh} onDeleted={() => {
            setSelected(null);
            refresh();
          }} />
        )}
      </div>
    </div>
  );
}

function BotDetail({ bot, catalog, onSaved, onDeleted }: { bot: Bot; catalog: CatalogModel[]; onSaved: () => void; onDeleted: () => void }) {
  const [draft, setDraft] = useState<Bot>(bot);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  useEffect(() => setDraft(bot), [bot.id, bot.updated_at]);

  const save = async () => {
    setBusy(true);
    setErr(null);
    try {
      await api.patchBot(bot.id, {
        name: draft.name,
        tagline: draft.tagline,
        thinking_mode_override: draft.thinking_mode_override,
        model_chain: draft.model_chain,
        system_prompt: draft.system_prompt,
        max_cost_usd_per_run: draft.max_cost_usd_per_run,
      });
      onSaved();
    } catch (e: any) {
      setErr(String(e));
    } finally {
      setBusy(false);
    }
  };

  const remove = async () => {
    if (!confirm(`Delete bot "${bot.name}"? This cannot be undone.`)) return;
    setBusy(true);
    try {
      await api.deleteBot(bot.id);
      onDeleted();
    } catch (e: any) {
      setErr(String(e));
    } finally {
      setBusy(false);
    }
  };

  const reasoningModels = catalog.filter((m) => m.capability === "reasoning");

  return (
    <div className="p-6 max-w-3xl">
      <div className="flex items-start gap-4">
        <BotPortrait role={bot.name} size={72} />
        <div className="flex-1">
          <input
            value={draft.name}
            onChange={(e) => setDraft({ ...draft, name: e.target.value })}
            className="bg-transparent text-2xl font-semibold tracking-tight w-full focus:outline-none border-b border-transparent focus:border-accent/40"
          />
          <input
            value={draft.tagline}
            onChange={(e) => setDraft({ ...draft, tagline: e.target.value })}
            placeholder="One-line taglineâ€¦"
            className="bg-transparent text-sm text-text-muted w-full mt-1 focus:outline-none border-b border-transparent focus:border-accent/40"
          />
          <div className="flex items-center gap-3 mt-3 text-xs font-mono text-text-dim">
            {statusDot(bot.status)}
            <span>{bot.status}</span>
            <span className="text-text-dim">Â·</span>
            <span>{bot.kind}</span>
            <span className="text-text-dim">Â·</span>
            <span>id {bot.id.slice(0, 8)}</span>
          </div>
        </div>
        <button
          onClick={remove}
          className="text-xs text-danger-soft text-danger px-3 py-1.5 rounded-md border border-[var(--border)] hover:border-danger/40 transition-colors"
        >
          Delete
        </button>
      </div>

      {err && <div className="mt-4 text-danger text-sm">{err}</div>}

      {/* Thinking mode */}
      <section className="mt-7">
        <h3 className="text-xs uppercase tracking-widest text-text-muted mb-2">Thinking mode</h3>
        <div className="flex gap-2">
          {(["auto", "always", "off"] as ThinkingMode[]).map((m) => (
            <button
              key={m}
              onClick={() => setDraft({ ...draft, thinking_mode_override: m })}
              className={[
                "px-3 py-1.5 rounded-md text-sm border transition-colors",
                draft.thinking_mode_override === m
                  ? "border-accent/60 bg-accent-soft text-accent"
                  : "border-[var(--border)] bg-card text-text-muted hover:text-text",
              ].join(" ")}
            >
              {m}
            </button>
          ))}
        </div>
        <div className="mt-1.5 text-[11px] text-text-dim">
          {draft.thinking_mode_override === "auto"
            ? "Use the model's default (M3 reasoning ON, M2.x OFF)."
            : draft.thinking_mode_override === "always"
              ? "Force reasoning on every call (slower, more accurate)."
              : "Disable reasoning (cheapest, fastest)."}
        </div>
      </section>

      {/* Model chain */}
      <section className="mt-6">
        <h3 className="text-xs uppercase tracking-widest text-text-muted mb-2">
          Model chain <span className="text-text-dim">(tried in order on failure)</span>
        </h3>
        <div className="space-y-2">
          {draft.model_chain.map((entry, i) => (
            <div key={i} className="flex gap-2 items-center">
              <span className="text-text-dim font-mono text-xs w-4 text-right">{i + 1}</span>
              <select
                value={entry.model_id}
                onChange={(e) => {
                  const next = [...draft.model_chain];
                  next[i] = { ...next[i], model_id: e.target.value };
                  setDraft({ ...draft, model_chain: next });
                }}
                className="flex-1 bg-card border border-[var(--border)] rounded-md px-2 py-1.5 text-sm focus:outline-none focus:border-accent/40"
              >
                {reasoningModels.map((m) => (
                  <option key={m.model_id} value={m.model_id}>
                    {m.display} ({m.provider}) {m.reasoning_supported ? "âœ¦" : ""}
                  </option>
                ))}
              </select>
              <select
                value={entry.prefer || "auto"}
                onChange={(e) => {
                  const next = [...draft.model_chain];
                  next[i] = { ...next[i], prefer: e.target.value as ThinkingMode };
                  setDraft({ ...draft, model_chain: next });
                }}
                className="bg-card border border-[var(--border)] rounded-md px-2 py-1.5 text-sm focus:outline-none focus:border-accent/40"
              >
                <option value="auto">auto</option>
                <option value="always">always</option>
                <option value="off">off</option>
              </select>
              <button
                onClick={() => setDraft({ ...draft, model_chain: draft.model_chain.filter((_, j) => j !== i) })}
                className="text-text-dim hover:text-danger text-sm px-2"
              >
                âœ•
              </button>
            </div>
          ))}
          <button
            onClick={() =>
              setDraft({
                ...draft,
                model_chain: [...draft.model_chain, { model_id: "MiniMax-M3", prefer: "auto" }],
              })
            }
            className="text-xs text-accent hover:text-accent/80 px-2 py-1"
          >
            + Add model
          </button>
        </div>
      </section>

      {/* System prompt */}
      <section className="mt-6">
        <h3 className="text-xs uppercase tracking-widest text-text-muted mb-2">System prompt</h3>
        <textarea
          value={draft.system_prompt || ""}
          onChange={(e) => setDraft({ ...draft, system_prompt: e.target.value })}
          rows={6}
          className="w-full bg-card border border-[var(--border)] rounded-md p-3 text-xs font-mono focus:outline-none focus:border-accent/40"
        />
      </section>

      {/* Cost cap */}
      <section className="mt-6">
        <h3 className="text-xs uppercase tracking-widest text-text-muted mb-2">Cost cap (USD / run)</h3>
        <input
          type="number"
          step="0.01"
          value={draft.max_cost_usd_per_run ?? ""}
          onChange={(e) =>
            setDraft({ ...draft, max_cost_usd_per_run: e.target.value ? Number(e.target.value) : null })
          }
          placeholder="no cap"
          className="w-40 bg-card border border-[var(--border)] rounded-md px-3 py-1.5 text-sm focus:outline-none focus:border-accent/40"
        />
      </section>

      {/* Credit */}
      {bot.credit && (
        <section className="mt-6 p-4 rounded-lg border border-[var(--border)] bg-card">
          <div className="text-xs uppercase tracking-widest text-text-muted mb-2">Credit</div>
          <div className="grid grid-cols-3 gap-4 font-mono text-sm">
            <div>
              <div className="text-text-dim text-[10px] uppercase">Balance</div>
              <div className="text-accent">${bot.credit.current_balance.toFixed(2)}</div>
            </div>
            <div>
              <div className="text-text-dim text-[10px] uppercase">Spent</div>
              <div>${bot.credit.total_spent.toFixed(2)}</div>
            </div>
            <div>
              <div className="text-text-dim text-[10px] uppercase">Thinking tokens</div>
              <div>{bot.credit.thinking_tokens_used.toLocaleString()}</div>
            </div>
          </div>
        </section>
      )}

      <div className="mt-7 flex gap-3">
        <button
          disabled={busy}
          onClick={save}
          className="px-4 py-2 rounded-md bg-accent text-bg font-medium text-sm hover:bg-accent/90 transition-colors disabled:opacity-50"
        >
          {busy ? "Savingâ€¦" : "Save changes"}
        </button>
        <button
          disabled={busy}
          onClick={() => api.toggleBot(bot.id).then(onSaved)}
          className="px-4 py-2 rounded-md border border-[var(--border)] text-text-muted hover:text-text text-sm transition-colors"
        >
          {bot.enabled ? "Pause" : "Resume"}
        </button>
      </div>
    </div>
  );
}