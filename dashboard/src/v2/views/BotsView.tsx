import React, { useEffect, useMemo, useState } from "react";
import { api, Bot, ThinkingMode, CatalogModel, Thread } from "../lib/api";
import { BotPortrait } from "../BotPortrait";
import { PortraitGrid, AvatarUploadButton } from "../components/PortraitGrid";
import { PORTRAIT_KEYS, resolveRole } from "../roles";

function timeAgo(t: number | null | undefined): string {
  if (!t) return "—";
  const s = Math.max(0, Date.now() / 1000 - t);
  if (s < 60) return "just now";
  if (s < 3600) return `${Math.floor(s / 60)}m ago`;
  if (s < 86400) return `${Math.floor(s / 3600)}h ago`;
  return `${Math.floor(s / 86400)}d ago`;
}

function statusColor(s: Bot["status"]): string {
  if (s === "running") return "bg-accent";
  if (s === "paused") return "bg-amber";
  if (s === "error") return "bg-danger";
  if (s === "superseded") return "bg-text-dim";
  return "bg-cyan";
}

function statusLabel(s: Bot["status"]): { label: string; tone: string } {
  if (s === "running") return { label: "Available", tone: "text-accent" };
  if (s === "paused") return { label: "Paused", tone: "text-amber" };
  if (s === "error") return { label: "Error", tone: "text-danger" };
  if (s === "superseded") return { label: "Retired", tone: "text-text-dim" };
  if (s === "starting") return { label: "Warming up", tone: "text-cyan" };
  return { label: s, tone: "text-text-muted" };
}

const THINKING_LABEL: Record<ThinkingMode | "auto", string> = {
  auto: "Balanced",
  always: "Thorough",
  off: "Quick",
};

export function BotsView() {
  const [bots, setBots] = useState<Bot[]>([]);
  const [threads, setThreads] = useState<Thread[]>([]);
  const [catalog, setCatalog] = useState<CatalogModel[]>([]);
  const [selected, setSelected] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [search, setSearch] = useState("");
  const [showAdvanced, setShowAdvanced] = useState(false);

  const refresh = async () => {
    try {
      const [b, t] = await Promise.all([api.listBots(), api.listThreads()]);
      setBots(b.bots);
      setThreads(t.threads);
      if (!selected && b.bots.length) setSelected(b.bots[0].id);
    } catch (e: any) {
      setErr(String(e));
    }
  };

  useEffect(() => {
    refresh();
    api.catalog().then((r) => setCatalog(r.models)).catch(() => {});
    const t = setInterval(refresh, 4000);
    return () => clearInterval(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const filtered = useMemo(() => {
    if (!search) return bots;
    const q = search.toLowerCase();
    return bots.filter((b) =>
      (b.name + " " + b.tagline + " " + (b.sector || "") + " " + (b.system_prompt || ""))
        .toLowerCase()
        .includes(q),
    );
  }, [bots, search]);

  const selectedBot = bots.find((b) => b.id === selected) || null;
  const recentForBot = useMemo(() => {
    if (!selectedBot) return [];
    return threads
      .filter((t) => t.assigned_bots.includes(selectedBot.id))
      .sort((a, b) => b.updated_at - a.updated_at)
      .slice(0, 6);
  }, [threads, selectedBot]);

  return (
    <div className="h-full overflow-y-auto">
      <div className="max-w-6xl mx-auto px-6 py-10">
        {/* Header */}
        <div className="flex items-end justify-between mb-6">
          <div>
            <div className="mb-1 text-text-muted text-xs uppercase tracking-widest">Team</div>
            <h1 className="text-3xl font-semibold tracking-tight">Your Bots</h1>
            <p className="text-sm text-text-muted mt-1 max-w-xl">
              Each Bot is a self-contained specialist with its own model, prompt, and tools. Pick one to see what it does and tune its behavior.
            </p>
          </div>
          <div className="flex items-center gap-2">
            <input
              type="text"
              placeholder="Filter team…"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              className="rounded-md px-3 py-1.5 text-sm focus:outline-none w-48"
            />
            <button
              onClick={() => setShowAdvanced(!showAdvanced)}
              className={[
                "text-xs px-3 py-1.5 rounded-md border transition-colors",
                showAdvanced
                  ? "border-accent/50 bg-accent-soft text-accent"
                  : "border-[var(--border)] text-text-muted hover:text-text",
              ].join(" ")}
            >
              {showAdvanced ? "Hide advanced" : "Advanced"}
            </button>
          </div>
        </div>

        {err && <div className="mb-4 text-danger text-sm">{err}</div>}

        {/* Two-column layout */}
        <div className="grid grid-cols-12 gap-5">
          {/* Left: roster */}
          <div className="col-span-12 lg:col-span-5">
            <div className="grid grid-cols-1 gap-2.5">
              {filtered.map((b) => {
                const sl = statusLabel(b.status);
                return (
                  <button
                    key={b.id}
                    onClick={() => setSelected(b.id)}
                    className={[
                      "text-left rounded-xl border p-3 transition-colors",
                      selected === b.id
                        ? "border-accent/50 bg-accent-soft"
                        : "border-[var(--border)] bg-card hover:border-accent/30 hover:bg-card-hover",
                    ].join(" ")}
                  >
                    <div className="flex items-start gap-3">
                      <BotPortrait role={b.name} size={44} />
                      <div className="flex-1 min-w-0">
                        <div className="flex items-center gap-2">
                          <span className={`w-1.5 h-1.5 rounded-full ${statusColor(b.status)} ${b.status === "running" ? "animate-pulse" : ""}`} />
                          <span className={`text-[10px] uppercase tracking-widest ${sl.tone}`}>{sl.label}</span>
                          <span className="text-[10px] text-text-dim">
                            {b.kind === "chief_of_staff" ? "Orchestrator" : b.sector}
                          </span>
                        </div>
                        <div className="font-medium mt-0.5">{b.name}</div>
                        <div className="text-xs text-text-muted mt-0.5 line-clamp-2">{b.tagline}</div>
                      </div>
                    </div>
                  </button>
                );
              })}
              {filtered.length === 0 && (
                <div className="rounded-xl border border-dashed border-[var(--border)] p-6 text-center text-sm text-text-muted">
                  {bots.length === 0
                    ? "No bots yet. (The control plane may still be loading.)"
                    : <>No bots match &ldquo;{search}&rdquo;.</>}
                </div>
              )}
            </div>
          </div>

          {/* Right: detail panel */}
          <div className="col-span-12 lg:col-span-7">
            {selectedBot ? (
              <BotDetail
                bot={selectedBot}
                recentThreads={recentForBot}
                catalog={catalog}
                showAdvanced={showAdvanced}
                setShowAdvanced={setShowAdvanced}
                refresh={refresh}
                setErr={setErr}
              />
            ) : (
              <div className="rounded-xl border border-dashed border-[var(--border)] p-8 text-center text-text-muted">
                Pick a Bot from the roster.
              </div>
            )}
          </div>
        </div>

        {/* Portraits: every role the product draws, and every Bot. */}
        <div className="mt-6">
          <PortraitGrid
            keys={Array.from(
              new Set([
                ...PORTRAIT_KEYS,
                ...bots.map((b) => resolveRole(b.name)),
              ]),
            )}
          />
        </div>
      </div>
    </div>
  );
}


function BotDetail({ bot, recentThreads, catalog, showAdvanced, setShowAdvanced, refresh, setErr }: {
  bot: Bot;
  recentThreads: Thread[];
  catalog: CatalogModel[];
  showAdvanced: boolean;
  setShowAdvanced: (b: boolean) => void;
  refresh: () => Promise<void>;
  setErr: (s: string | null) => void;
}) {
  const [editing, setEditing] = useState(false);
  const [prompt, setPrompt] = useState(bot.system_prompt || "");
  const [thinking, setThinking] = useState<ThinkingMode | "auto">(bot.thinking_mode_override || "auto");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    setPrompt(bot.system_prompt || "");
    setThinking(bot.thinking_mode_override || "auto");
  }, [bot.id, bot.system_prompt, bot.thinking_mode_override]);

  const sl = statusLabel(bot.status);
  const capabilities = bot.capabilities || [];
  const guardrails = bot.guardrails || [];

  const save = async () => {
    setBusy(true);
    setErr(null);
    try {
      await api.patchBot(bot.id, { system_prompt: prompt, thinking_mode_override: thinking } as any);
      setEditing(false);
      await refresh();
    } catch (e: any) {
      setErr(String(e));
    } finally {
      setBusy(false);
    }
  };

  const toggle = async () => {
    setBusy(true);
    setErr(null);
    try {
      await api.toggleBot(bot.id);
      await refresh();
    } catch (e: any) {
      setErr(String(e));
    } finally {
      setBusy(false);
    }
  };

  const remove = async () => {
    if (!confirm(`Remove "${bot.name}" permanently?`)) return;
    setBusy(true);
    setErr(null);
    try {
      await api.deleteBot(bot.id);
      await refresh();
    } catch (e: any) {
      setErr(String(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="rounded-2xl border border-[var(--border)] bg-card overflow-hidden">
      {/* Header */}
      <div className="p-5 border-b border-[var(--border)] flex items-start gap-4">
        <AvatarUploadButton
          name={bot.name}
          size={64}
          className="shrink-0"
        />
        <div className="flex-1 min-w-0">
          <div className="flex items-center gap-2">
            <span className={`w-1.5 h-1.5 rounded-full ${statusColor(bot.status)} ${bot.status === "running" ? "animate-pulse" : ""}`} />
            <span className={`text-[10px] uppercase tracking-widest ${sl.tone}`}>{sl.label}</span>
            <span className="text-[10px] text-text-dim">
              {bot.kind === "chief_of_staff" ? "Orchestrator" : (bot.sector || "Specialist")}
            </span>
          </div>
          <div className="text-xl font-semibold mt-1">{bot.name}</div>
          <div className="text-sm text-text-muted mt-0.5">{bot.tagline}</div>
        </div>
        <div className="flex gap-1.5 shrink-0">
          <button
            onClick={toggle}
            disabled={busy}
            className="px-3 py-1.5 rounded-md border border-[var(--border)] text-text-muted hover:text-text text-xs disabled:opacity-50"
          >
            {bot.enabled ? "Pause" : "Enable"}
          </button>
          <button
            onClick={remove}
            disabled={busy}
            className="px-3 py-1.5 rounded-md border border-danger/40 text-danger hover:bg-danger/10 text-xs disabled:opacity-50"
          >
            Remove
          </button>
        </div>
      </div>

      {/* Friendly default */}
      <div className="p-5 space-y-5">
        <div>
          <div className="text-[10px] uppercase tracking-widest text-text-muted mb-1.5">What I do</div>
          {capabilities.length > 0 ? (
            <div className="flex flex-wrap gap-1.5">
              {capabilities.map((c) => (
                <span key={c} className="text-xs px-2 py-1 rounded-md bg-accent-soft text-accent border border-accent/20">
                  {c.replace(/_/g, " ")}
                </span>
              ))}
            </div>
          ) : (
            <div className="text-sm text-text-muted italic">No capabilities declared.</div>
          )}
        </div>

        {guardrails.length > 0 && (
          <div>
            <div className="text-[10px] uppercase tracking-widest text-text-muted mb-1.5">What I won't do</div>
            <ul className="space-y-1">
              {guardrails.map((g, i) => (
                <li key={i} className="text-sm text-text-muted flex gap-2">
                  <span className="text-amber shrink-0">⚠</span>
                  <span>{g}</span>
                </li>
              ))}
            </ul>
          </div>
        )}

        <div>
          <div className="flex items-center justify-between mb-1.5">
            <div className="text-[10px] uppercase tracking-widest text-text-muted">System prompt</div>
            {!editing && (
              <button onClick={() => setEditing(true)} className="text-[11px] text-text-dim hover:text-text-muted">
                Edit
              </button>
            )}
          </div>
          {editing ? (
            <textarea
              value={prompt}
              onChange={(e) => setPrompt(e.target.value)}
              rows={6}
              className="rounded-md px-3 py-2 text-sm focus:outline-none w-full font-mono leading-relaxed"
            />
          ) : (
            <div className="rounded-md border border-[var(--border)] bg-bg-elev p-3 text-sm text-text-muted whitespace-pre-wrap">
              {bot.system_prompt || "(no system prompt set)"}
            </div>
          )}
          {editing && (
            <div className="mt-2 flex items-center justify-end gap-2">
              <button onClick={() => { setEditing(false); setPrompt(bot.system_prompt || ""); }} className="px-3 py-1.5 rounded-md text-text-muted text-xs hover:text-text">
                Cancel
              </button>
              <button onClick={save} disabled={busy} className="px-3 py-1.5 rounded-md bg-accent text-bg text-xs font-medium disabled:opacity-50">
                {busy ? "Saving…" : "Save"}
              </button>
            </div>
          )}
        </div>

        {/* Thinking mode — always visible, friendly label */}
        <div>
          <div className="text-[10px] uppercase tracking-widest text-text-muted mb-1.5">How thorough</div>
          <div className="flex gap-1.5">
            {(["auto", "always", "off"] as const).map((m) => (
              <button
                key={m}
                onClick={async () => {
                  setThinking(m);
                  try {
                    await api.patchBot(bot.id, { thinking_mode_override: m } as any);
                    await refresh();
                  } catch (e) { setErr(String(e)); }
                }}
                className={[
                  "px-3 py-1.5 rounded-md text-xs border transition-colors",
                  thinking === m
                    ? "border-accent/50 bg-accent-soft text-accent"
                    : "border-[var(--border)] text-text-muted hover:text-text",
                ].join(" ")}
              >
                {THINKING_LABEL[m]}
              </button>
            ))}
          </div>
        </div>

        {/* Recent work */}
        <div>
          <div className="text-[10px] uppercase tracking-widest text-text-muted mb-1.5">Recent work</div>
          {recentThreads.length === 0 ? (
            <div className="text-sm text-text-muted italic">Nothing yet. Submit something from Home and this Bot may get picked.</div>
          ) : (
            <div className="space-y-1.5">
              {recentThreads.map((t) => (
                <a
                  key={t.id}
                  href={`/v2/work?thread=${t.id}`}
                  className="block rounded-md border border-[var(--border)] bg-bg-elev p-2.5 hover:border-accent/40 transition-colors"
                >
                  <div className="flex items-center gap-2">
                    <span className="text-sm font-medium truncate flex-1">{t.title}</span>
                    <span className="text-[10px] text-text-dim">{timeAgo(t.updated_at)}</span>
                  </div>
                  <div className="text-xs text-text-muted truncate mt-0.5">
                    {t.brief || "(no brief)"}
                  </div>
                </a>
              ))}
            </div>
          )}
        </div>

        {/* Advanced: model chain, cost cap, ports, etc. */}
        {showAdvanced && (
          <div className="rounded-lg border border-amber/30 bg-amber/5 p-3 space-y-3">
            <div className="text-[10px] uppercase tracking-widest text-amber">Advanced</div>

            <div>
              <div className="text-xs text-text-muted mb-1">Model chain (in order — first one tried first)</div>
              <div className="space-y-1">
                {(bot.model_chain || []).map((m, i) => {
                  const modelInfo = catalog.find((c) => c.id === m.model_id);
                  return (
                    <div key={i} className="flex items-center gap-2 text-xs">
                      <span className="text-text-dim">{i + 1}.</span>
                      <span className="font-mono text-text">{m.model_id}</span>
                      <span className="text-text-muted">· prefer {m.prefer}</span>
                      {m.max_thinking_tokens != null && (
                        <span className="text-text-muted">· max think {m.max_thinking_tokens}</span>
                      )}
                      {modelInfo?.pricing_in_per_1k != null && (
                        <span className="text-text-dim ml-auto">${(modelInfo.pricing_in_per_1k).toFixed(4)}/1k in</span>
                      )}
                    </div>
                  );
                })}
              </div>
            </div>

            <div className="grid grid-cols-2 gap-3 text-xs">
              <div>
                <div className="text-text-muted">Status</div>
                <div className="font-mono">{bot.status}</div>
              </div>
              <div>
                <div className="text-text-muted">Last heartbeat</div>
                <div className="font-mono">{timeAgo(bot.last_heartbeat_at)}</div>
              </div>
              <div>
                <div className="text-text-muted">Container port</div>
                <div className="font-mono">{bot.container_port || "—"}</div>
              </div>
              <div>
                <div className="text-text-muted">Base URL</div>
                <div className="font-mono truncate">{bot.base_url || "—"}</div>
              </div>
              <div className="col-span-2">
                <div className="text-text-muted">ID</div>
                <div className="font-mono text-text-dim">{bot.id}</div>
              </div>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}