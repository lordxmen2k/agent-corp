import React, { useEffect, useMemo, useState } from "react";
import { api, Plugin, PluginPreset, PluginLibraryEntry, Bot } from "../lib/api";
import { BotPortrait } from "../BotPortrait";

type Tab = "connect" | "installed" | "library" | "create";

const TAB_DEFS: Array<{ id: Tab; label: string; sub: string; icon: string }> = [
  { id: "connect",   label: "Connect",   sub: "One-click install for popular services",      icon: "⊕" },
  { id: "installed", label: "Installed", sub: "Connections you already set up",               icon: "✓" },
  { id: "library",   label: "Library",   sub: "Built-in tools that work out of the box",      icon: "◇" },
  { id: "create",    label: "Create",    sub: "Bring your own MCP server",                    icon: "✎" },
];

function statusBadge(s: Plugin["status"]): { label: string; cls: string; dot: string } {
  switch (s) {
    case "running":   return { label: "Running",   cls: "text-accent",       dot: "bg-accent" };
    case "starting":  return { label: "Starting…", cls: "text-cyan",         dot: "bg-cyan" };
    case "unhealthy": return { label: "Unhealthy", cls: "text-amber",         dot: "bg-amber" };
    case "crashed":   return { label: "Crashed",   cls: "text-danger",       dot: "bg-danger" };
    case "disabled":  return { label: "Off",       cls: "text-text-muted",   dot: "bg-text-dim" };
    default:          return { label: "Unknown",   cls: "text-text-muted",   dot: "bg-text-dim" };
  }
}

export function PluginsView() {
  const [tab, setTab] = useState<Tab>("connect");
  const [plugins, setPlugins] = useState<Plugin[]>([]);
  const [presets, setPresets] = useState<PluginPreset[]>([]);
  const [library, setLibrary] = useState<PluginLibraryEntry[]>([]);
  const [bots, setBots] = useState<Bot[]>([]);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [installingPreset, setInstallingPreset] = useState<PluginPreset | null>(null);
  const [managingPlugin, setManagingPlugin] = useState<Plugin | null>(null);

  const refresh = async () => {
    try {
      const [p, pr, lib, b] = await Promise.all([
        api.listPlugins(),
        api.pluginPresets(),
        api.pluginLibrary(),
        api.listBots(),
      ]);
      setPlugins(p.plugins);
      setPresets(pr.presets);
      setLibrary(lib.library);
      setBots(b.bots);
    } catch (e: any) {
      setErr(String(e));
    }
  };

  useEffect(() => {
    refresh();
    const t = setInterval(refresh, 5000);
    return () => clearInterval(t);
  }, []);

  const installedByPresetId = useMemo(() => {
    const m: Record<string, Plugin> = {};
    for (const p of plugins) {
      const pid = p.manifest?.preset_id;
      if (pid) m[pid] = p;
    }
    return m;
  }, [plugins]);

  const installedByLibraryId = useMemo(() => {
    const m: Record<string, Plugin> = {};
    for (const p of plugins) {
      const lid = p.manifest?.library_id;
      if (lid) m[lid] = p;
    }
    return m;
  }, [plugins]);

  return (
    <div className="h-full overflow-y-auto">
      <div className="max-w-5xl mx-auto px-6 py-10">
        <div className="mb-1 text-text-muted text-xs uppercase tracking-widest">Connections</div>
        <h1 className="text-3xl font-semibold tracking-tight mb-1">Connect your Team to the outside world</h1>
        <p className="text-sm text-text-muted mb-6 max-w-2xl">
          Add tools and data sources so your Bots can search the web, read your files, query your databases, and work in your favorite apps.
        </p>

        {/* Tabs */}
        <div className="flex gap-1 border-b border-[var(--border)] mb-6">
          {TAB_DEFS.map((t) => (
            <button
              key={t.id}
              onClick={() => setTab(t.id)}
              className={[
                "px-4 py-2.5 text-sm transition-colors border-b-2 -mb-px",
                tab === t.id
                  ? "border-accent text-text"
                  : "border-transparent text-text-muted hover:text-text",
              ].join(" ")}
            >
              <span className="mr-1.5">{t.icon}</span>
              {t.label}
              {t.id === "installed" && plugins.length > 0 && (
                <span className="ml-1.5 text-[10px] text-text-dim">·{plugins.length}</span>
              )}
              {t.id === "library" && (
                <span className="ml-1.5 text-[10px] text-text-dim">·{library.length}</span>
              )}
            </button>
          ))}
        </div>

        {err && <div className="mb-4 text-danger text-sm">{err}</div>}

        {tab === "connect" && (
          <ConnectTab
            presets={presets}
            installedByPresetId={installedByPresetId}
            onInstall={(p) => setInstallingPreset(p)}
          />
        )}

        {tab === "installed" && (
          <InstalledTab
            plugins={plugins}
            bots={bots}
            onManage={(p) => setManagingPlugin(p)}
            refresh={refresh}
          />
        )}

        {tab === "library" && (
          <LibraryTab
            library={library}
            installedByLibraryId={installedByLibraryId}
            refresh={refresh}
            setErr={setErr}
            setBusy={setBusy}
            busy={busy}
          />
        )}

        {tab === "create" && <CreateTab refresh={refresh} setErr={setErr} setBusy={setBusy} busy={busy} />}

        {installingPreset && (
          <InstallPresetModal
            preset={installingPreset}
            onClose={() => setInstallingPreset(null)}
            onDone={() => {
              setInstallingPreset(null);
              refresh();
            }}
            setErr={setErr}
          />
        )}

        {managingPlugin && (
          <ManagePluginModal
            plugin={managingPlugin}
            bots={bots}
            onClose={() => setManagingPlugin(null)}
            onDone={() => {
              setManagingPlugin(null);
              refresh();
            }}
            setErr={setErr}
          />
        )}
      </div>
    </div>
  );
}


// ============================================================
// Connect tab — service presets
// ============================================================

function ConnectTab({ presets, installedByPresetId, onInstall }: {
  presets: PluginPreset[];
  installedByPresetId: Record<string, Plugin>;
  onInstall: (p: PluginPreset) => void;
}) {
  // Group by category
  const byCat: Record<string, PluginPreset[]> = {};
  for (const p of presets) (byCat[p.category] ||= []).push(p);

  return (
    <div className="space-y-8">
      <p className="text-sm text-text-muted">
        Pick a service and we'll wire it up. We use the official MCP server for each — the same protocol Cursor and Claude Desktop speak.
      </p>

      {Object.entries(byCat).map(([cat, items]) => (
        <div key={cat}>
          <div className="text-[10px] uppercase tracking-widest text-text-muted mb-3">{cat}</div>
          <div className="grid grid-cols-2 gap-3">
            {items.map((p) => {
              const installed = installedByPresetId[p.id];
              return (
                <div
                  key={p.id}
                  className="rounded-xl border border-[var(--border)] bg-card p-4 hover:border-accent/40 transition-colors"
                >
                  <div className="flex items-start gap-3">
                    <div className="text-2xl">{p.icon}</div>
                    <div className="flex-1 min-w-0">
                      <div className="flex items-center justify-between">
                        <div className="font-medium">{p.name}</div>
                        {installed ? (
                          <span className="text-[10px] text-accent">✓ installed</span>
                        ) : (
                          <span className="text-[10px] text-text-dim">not installed</span>
                        )}
                      </div>
                      <div className="text-xs text-text-muted mt-0.5">{p.summary}</div>
                      {p.tags && (
                        <div className="flex gap-1.5 mt-2 flex-wrap">
                          {p.tags.map((t) => (
                            <span key={t} className="text-[10px] text-text-dim px-1.5 py-0.5 rounded bg-bg-elev">{t}</span>
                          ))}
                        </div>
                      )}
                      <div className="mt-3 flex items-center justify-between">
                        <a
                          href={p.docs_url}
                          target="_blank"
                          rel="noreferrer"
                          className="text-[11px] text-text-dim hover:text-text-muted"
                        >
                          Setup guide ↗
                        </a>
                        <button
                          onClick={() => onInstall(p)}
                          className="px-3 py-1.5 rounded-md bg-accent text-bg text-xs font-medium hover:bg-accent/90 transition-colors"
                        >
                          {installed ? "Reconnect" : "Connect"}
                        </button>
                      </div>
                    </div>
                  </div>
                </div>
              );
            })}
          </div>
        </div>
      ))}
    </div>
  );
}


// ============================================================
// Installed tab
// ============================================================

function InstalledTab({ plugins, bots, onManage, refresh }: {
  plugins: Plugin[];
  bots: Bot[];
  onManage: (p: Plugin) => void;
  refresh: () => Promise<void>;
}) {
  const [testing, setTesting] = useState<string | null>(null);

  if (plugins.length === 0) {
    return (
      <div className="rounded-2xl border border-dashed border-[var(--border)] p-10 text-center">
        <div className="text-4xl mb-2">🔌</div>
        <div className="text-sm text-text-muted mb-1">Nothing connected yet.</div>
        <div className="text-xs text-text-dim">Start with the Connect tab or the Library tab.</div>
      </div>
    );
  }

  const testOne = async (id: string) => {
    setTesting(id);
    try {
      await api.testPlugin(id);
      await refresh();
    } finally {
      setTesting(null);
    }
  };

  return (
    <div className="space-y-3">
      {plugins.map((p) => {
        const badge = statusBadge(p.status);
        const isBuiltin = p.kind === "internal" || (p.command === "__builtin__");
        return (
          <div key={p.id} className="rounded-xl border border-[var(--border)] bg-card p-4">
            <div className="flex items-start gap-4">
              <div className="text-3xl">{p.manifest?.icon || (isBuiltin ? "🧩" : "🔌")}</div>
              <div className="flex-1 min-w-0">
                <div className="flex items-center gap-2">
                  <div className="font-medium">{p.name}</div>
                  <span className={`inline-flex items-center gap-1.5 text-[10px] uppercase tracking-widest ${badge.cls}`}>
                    <span className={`w-1.5 h-1.5 rounded-full ${badge.dot} ${p.status === "running" ? "animate-pulse" : ""}`} />
                    {badge.label}
                  </span>
                  <span className="text-[10px] text-text-dim">
                    {isBuiltin ? "built-in" : p.command}
                  </span>
                </div>
                <div className="text-xs text-text-muted mt-1 line-clamp-2">
                  {p.manifest?.description || p.manifest?.summary || "—"}
                </div>
                <div className="mt-2 flex items-center gap-4 text-[11px] text-text-dim">
                  <span>{p.call_count ?? 0} calls</span>
                  <span>·</span>
                  <span>{(p.avg_latency_ms ?? 0).toFixed(0)}ms avg</span>
                  <span>·</span>
                  <span>{p.tools_count ?? (p.tools?.length ?? 0)} tools</span>
                  {p.last_error && (
                    <>
                      <span>·</span>
                      <span className="text-danger truncate max-w-[280px]" title={p.last_error}>err: {p.last_error}</span>
                    </>
                  )}
                </div>
                {p.tools && p.tools.length > 0 && (
                  <div className="mt-2 flex gap-1.5 flex-wrap">
                    {p.tools.slice(0, 6).map((t: any) => (
                      <span key={t.name} className="text-[10px] px-1.5 py-0.5 rounded bg-bg-elev text-text-muted font-mono">
                        {t.name}
                      </span>
                    ))}
                    {p.tools.length > 6 && (
                      <span className="text-[10px] text-text-dim">+{p.tools.length - 6}</span>
                    )}
                  </div>
                )}
              </div>
              <div className="flex flex-col gap-1.5 shrink-0">
                <button
                  onClick={() => testOne(p.id)}
                  disabled={testing === p.id || isBuiltin}
                  className="px-3 py-1.5 rounded-md border border-[var(--border)] text-text-muted hover:text-text text-xs disabled:opacity-50"
                  title={isBuiltin ? "Built-in plugin — always running" : "Spawn subprocess and verify handshake"}
                >
                  {testing === p.id ? "Testing…" : isBuiltin ? "Always on" : "Test"}
                </button>
                <button
                  onClick={() => onManage(p)}
                  className="px-3 py-1.5 rounded-md border border-[var(--border)] text-text-muted hover:text-text text-xs"
                >
                  Manage
                </button>
              </div>
            </div>
          </div>
        );
      })}
    </div>
  );
}


// ============================================================
// Library tab — built-in plugins
// ============================================================

function LibraryTab({ library, installedByLibraryId, refresh, setErr, setBusy, busy }: {
  library: PluginLibraryEntry[];
  installedByLibraryId: Record<string, Plugin>;
  refresh: () => Promise<void>;
  setErr: (s: string | null) => void;
  setBusy: (b: boolean) => void;
  busy: boolean;
}) {
  const add = async (entry: PluginLibraryEntry) => {
    setErr(null);
    setBusy(true);
    try {
      await api.installFromLibrary({ library_id: entry.id });
      await refresh();
    } catch (e: any) {
      setErr(String(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div>
      <p className="text-sm text-text-muted mb-5">
        These run inside the control plane — no extra software, no API keys, no internet required. Click "Add to Library" and they're immediately usable by your Bots.
      </p>
      <div className="grid grid-cols-2 gap-3">
        {library.map((entry) => {
          const installed = installedByLibraryId[entry.id];
          return (
            <div key={entry.id} className="rounded-xl border border-[var(--border)] bg-card p-4">
              <div className="flex items-start gap-3">
                <div className="text-2xl">{entry.icon}</div>
                <div className="flex-1 min-w-0">
                  <div className="flex items-center justify-between">
                    <div className="font-medium">{entry.name}</div>
                    <span className="text-[10px] uppercase tracking-widest text-text-dim">{entry.category}</span>
                  </div>
                  <div className="text-xs text-text-muted mt-0.5">{entry.description}</div>
                  <div className="mt-2 flex flex-wrap gap-1.5">
                    {entry.tools.map((t: any) => (
                      <span key={t.name} className="text-[10px] px-1.5 py-0.5 rounded bg-bg-elev text-text-muted font-mono">
                        {t.name}
                      </span>
                    ))}
                  </div>
                  <div className="mt-3 flex justify-end">
                    <button
                      onClick={() => add(entry)}
                      disabled={busy || !!installed}
                      className="px-3 py-1.5 rounded-md bg-accent text-bg text-xs font-medium hover:bg-accent/90 disabled:opacity-50"
                    >
                      {installed ? "✓ Added" : "Add to Library"}
                    </button>
                  </div>
                </div>
              </div>
            </div>
          );
        })}
      </div>
    </div>
  );
}


// ============================================================
// Create tab — custom MCP server
// ============================================================

function CreateTab({ refresh, setErr, setBusy, busy }: {
  refresh: () => Promise<void>;
  setErr: (s: string | null) => void;
  setBusy: (b: boolean) => void;
  busy: boolean;
}) {
  const [name, setName] = useState("");
  const [icon, setIcon] = useState("🧩");
  const [command, setCommand] = useState("npx");
  const [args, setArgs] = useState("-y @modelcontextprotocol/server-filesystem /data/workspaces");
  const [envText, setEnvText] = useState("");
  const [description, setDescription] = useState("");

  const submit = async () => {
    if (!name.trim() || !command.trim()) {
      setErr("name and command are required");
      return;
    }
    setErr(null);
    setBusy(true);
    try {
      const argsList = args.split(/\s+/).filter(Boolean);
      let envObj: Record<string, string> = {};
      if (envText.trim()) {
        for (const line of envText.split(/\n+/)) {
          const m = line.match(/^([A-Z_][A-Z0-9_]*)\s*=\s*(.+)$/);
          if (m) envObj[m[1]] = m[2];
        }
      }
      await api.installCustom({
        name,
        command,
        args: argsList,
        env: envObj,
        description,
        icon,
      });
      setName("");
      setArgs("");
      setEnvText("");
      setDescription("");
      await refresh();
    } catch (e: any) {
      setErr(String(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="max-w-2xl">
      <p className="text-sm text-text-muted mb-5">
        Paste an MCP server's command and arguments. Anything on PATH in the control-plane container works (<code className="font-mono text-text">npx</code>, <code className="font-mono text-text">uvx</code>, <code className="font-mono text-text">python</code>, etc.). We'll spawn it on first enable and verify the JSON-RPC handshake.
      </p>

      <div className="space-y-4">
        <Field label="Name">
          <input
            value={name}
            onChange={(e) => setName(e.target.value)}
            placeholder="GitLab (internal)"
            className="rounded-md px-3 py-2 text-sm focus:outline-none w-full"
          />
        </Field>

        <Field label="Icon">
          <input
            value={icon}
            onChange={(e) => setIcon(e.target.value)}
            placeholder="🧩"
            className="rounded-md px-3 py-2 text-sm focus:outline-none w-24"
          />
        </Field>

        <Field label="Command">
          <input
            value={command}
            onChange={(e) => setCommand(e.target.value)}
            placeholder="npx"
            className="rounded-md px-3 py-2 text-sm focus:outline-none w-full font-mono"
          />
        </Field>

        <Field label="Arguments" hint="space-separated; quoted strings are supported">
          <input
            value={args}
            onChange={(e) => setArgs(e.target.value)}
            placeholder="-y @scope/server-name"
            className="rounded-md px-3 py-2 text-sm focus:outline-none w-full font-mono"
          />
        </Field>

        <Field label="Environment variables" hint="one per line: KEY=value">
          <textarea
            value={envText}
            onChange={(e) => setEnvText(e.target.value)}
            rows={3}
            placeholder={"API_KEY=...\nAPI_BASE=https://..."}
            className="rounded-md px-3 py-2 text-sm focus:outline-none w-full font-mono"
          />
        </Field>

        <Field label="Description (optional)">
          <textarea
            value={description}
            onChange={(e) => setDescription(e.target.value)}
            rows={2}
            placeholder="What this connection gives your Bots"
            className="rounded-md px-3 py-2 text-sm focus:outline-none w-full"
          />
        </Field>

        <div className="flex items-center justify-end gap-2 pt-2">
          <button
            onClick={submit}
            disabled={busy || !name.trim() || !command.trim()}
            className="px-4 py-2 rounded-md bg-accent text-bg text-sm font-medium hover:bg-accent/90 disabled:opacity-50"
          >
            {busy ? "Installing…" : "Install"}
          </button>
        </div>
      </div>
    </div>
  );
}


// ============================================================
// Modal: install preset with env values
// ============================================================

function InstallPresetModal({ preset, onClose, onDone, setErr }: {
  preset: PluginPreset;
  onClose: () => void;
  onDone: () => void;
  setErr: (s: string | null) => void;
}) {
  const [envValues, setEnvValues] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);

  const submit = async () => {
    setErr(null);
    setBusy(true);
    try {
      await api.installFromPreset({ preset_id: preset.id, env: envValues });
      onDone();
    } catch (e: any) {
      setErr(String(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Modal title={`Connect ${preset.name}`} onClose={onClose}>
      <div className="space-y-4">
        <p className="text-sm text-text-muted">{preset.install_hint}</p>

        <div className="rounded-lg border border-[var(--border)] bg-bg-elev p-3 font-mono text-xs">
          <div className="text-text-dim mb-1">Command</div>
          <div className="text-text">{preset.command} {preset.args.join(" ")}</div>
        </div>

        {preset.env.length === 0 && (
          <div className="text-sm text-text-muted">No credentials needed — just click Install.</div>
        )}

        {preset.env.map((e) => (
          <Field key={e.key} label={e.label} hint={e.help}>
            <input
              type="password"
              value={envValues[e.key] || ""}
              onChange={(ev) => setEnvValues({ ...envValues, [e.key]: ev.target.value })}
              placeholder={e.key}
              className="rounded-md px-3 py-2 text-sm focus:outline-none w-full font-mono"
            />
          </Field>
        ))}

        {preset.docs_url && (
          <a href={preset.docs_url} target="_blank" rel="noreferrer" className="text-xs text-text-dim hover:text-text-muted block">
            Setup guide ↗
          </a>
        )}

        <div className="flex items-center justify-end gap-2 pt-2">
          <button onClick={onClose} className="px-3 py-1.5 rounded-md text-text-muted text-sm hover:text-text">Cancel</button>
          <button
            onClick={submit}
            disabled={busy || preset.env.some((e) => !envValues[e.key]?.trim())}
            className="px-4 py-2 rounded-md bg-accent text-bg text-sm font-medium hover:bg-accent/90 disabled:opacity-50"
          >
            {busy ? "Connecting…" : "Install"}
          </button>
        </div>
      </div>
    </Modal>
  );
}


// ============================================================
// Modal: manage installed plugin (enable/disable, env, per-Bot)
// ============================================================

function ManagePluginModal({ plugin, bots, onClose, onDone, setErr }: {
  plugin: Plugin;
  bots: Bot[];
  onClose: () => void;
  onDone: () => void;
  setErr: (s: string | null) => void;
}) {
  const [busy, setBusy] = useState(false);
  const [showAdvanced, setShowAdvanced] = useState(false);
  const [toolTest, setToolTest] = useState<{ name: string; args: string; result: string }>({ name: "", args: "{}", result: "" });

  const isBuiltin = plugin.kind === "internal" || plugin.command === "__builtin__";

  const toggle = async () => {
    setBusy(true);
    setErr(null);
    try {
      if (plugin.enabled) await api.disablePlugin(plugin.id);
      else await api.enablePlugin(plugin.id);
      onDone();
    } catch (e: any) {
      setErr(String(e));
    } finally {
      setBusy(false);
    }
  };

  const remove = async () => {
    if (!confirm(`Remove "${plugin.name}"? Your Bots will lose access to it.`)) return;
    setBusy(true);
    setErr(null);
    try {
      await api.deletePlugin(plugin.id);
      onDone();
    } catch (e: any) {
      setErr(String(e));
    } finally {
      setBusy(false);
    }
  };

  const test = async () => {
    setBusy(true);
    setErr(null);
    try {
      const r = await api.testPlugin(plugin.id);
      setToolTest({ ...toolTest, result: JSON.stringify(r, null, 2) });
    } catch (e: any) {
      setErr(String(e));
    } finally {
      setBusy(false);
    }
  };

  const callTool = async () => {
    if (!toolTest.name) {
      setErr("Tool name required");
      return;
    }
    setBusy(true);
    setErr(null);
    try {
      let args: any = {};
      try { args = JSON.parse(toolTest.args || "{}"); } catch { setErr("Args must be valid JSON"); setBusy(false); return; }
      const r = await api.callPluginTool(plugin.id, { tool: toolTest.name, arguments: args });
      setToolTest({ ...toolTest, result: JSON.stringify(r, null, 2) });
    } catch (e: any) {
      setErr(String(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Modal title={`Manage ${plugin.name}`} onClose={onClose}>
      <div className="space-y-4">
        <div className="text-sm text-text-muted">
          {plugin.manifest?.description || plugin.manifest?.summary || "—"}
        </div>

        {/* Status + buttons */}
        <div className="flex items-center justify-between rounded-lg border border-[var(--border)] bg-bg-elev p-3">
          <div>
            <div className="text-xs text-text-muted">Status</div>
            <div className="text-sm">{plugin.status || "unknown"}</div>
            {plugin.last_error && (
              <div className="text-xs text-danger mt-1 truncate max-w-md" title={plugin.last_error}>
                {plugin.last_error}
              </div>
            )}
          </div>
          <div className="flex gap-2">
            <button
              onClick={toggle}
              disabled={busy || isBuiltin}
              className="px-3 py-1.5 rounded-md border border-[var(--border)] text-text-muted hover:text-text text-sm disabled:opacity-50"
            >
              {plugin.enabled ? "Disable" : "Enable"}
            </button>
            <button
              onClick={remove}
              disabled={busy}
              className="px-3 py-1.5 rounded-md border border-danger/40 text-danger hover:bg-danger/10 text-sm disabled:opacity-50"
            >
              Remove
            </button>
          </div>
        </div>

        {/* Tools */}
        <div>
          <div className="text-xs text-text-muted mb-2">Tools ({plugin.tools?.length ?? 0})</div>
          <div className="rounded-lg border border-[var(--border)] bg-bg-elev p-3 max-h-48 overflow-y-auto">
            {plugin.tools && plugin.tools.length > 0 ? (
              <ul className="space-y-2">
                {plugin.tools.map((t: any) => (
                  <li key={t.name}>
                    <div className="text-sm font-mono">{t.name}</div>
                    <div className="text-xs text-text-muted">{t.description}</div>
                  </li>
                ))}
              </ul>
            ) : (
              <div className="text-xs text-text-dim">No tools discovered yet. Try Test to start the subprocess.</div>
            )}
          </div>
        </div>

        {/* Advanced: call a tool */}
        <button
          onClick={() => setShowAdvanced(!showAdvanced)}
          className="text-xs text-text-dim hover:text-text-muted"
        >
          {showAdvanced ? "▼" : "▶"} Advanced — call a tool
        </button>
        {showAdvanced && (
          <div className="rounded-lg border border-[var(--border)] bg-bg-elev p-3 space-y-2">
            <div className="flex gap-2">
              <input
                value={toolTest.name}
                onChange={(e) => setToolTest({ ...toolTest, name: e.target.value })}
                placeholder="tool name"
                className="rounded-md px-2 py-1.5 text-xs font-mono focus:outline-none flex-1"
              />
              <button onClick={callTool} disabled={busy} className="px-2.5 py-1.5 rounded-md bg-accent text-bg text-xs disabled:opacity-50">
                Call
              </button>
              <button onClick={test} disabled={busy || isBuiltin} className="px-2.5 py-1.5 rounded-md border border-[var(--border)] text-text-muted text-xs disabled:opacity-50">
                Reload
              </button>
            </div>
            <textarea
              value={toolTest.args}
              onChange={(e) => setToolTest({ ...toolTest, args: e.target.value })}
              rows={2}
              placeholder='{"query": "..."}'
              className="rounded-md px-2 py-1.5 text-xs font-mono focus:outline-none w-full"
            />
            {toolTest.result && (
              <pre className="text-[11px] font-mono text-text-muted bg-bg p-2 rounded overflow-x-auto max-h-48 overflow-y-auto">
                {toolTest.result}
              </pre>
            )}
          </div>
        )}

        {/* Per-Bot enablement (always visible if there are bots) */}
        {bots.length > 0 && (
          <div>
            <div className="text-xs text-text-muted mb-2">Enable per Bot</div>
            <div className="grid grid-cols-2 gap-1.5">
              {bots.map((b) => {
                const isOn = plugin.enabled_by_bot?.[b.id] ?? true;
                return (
                  <label key={b.id} className="flex items-center gap-2 text-xs cursor-pointer rounded border border-[var(--border)] bg-bg-elev px-2 py-1.5">
                    <input
                      type="checkbox"
                      checked={isOn}
                      onChange={async (e) => {
                        try {
                          const next = { ...(plugin.enabled_by_bot || {}), [b.id]: e.target.checked };
                          await api.patchPlugin(plugin.id, { enabled_by_bot: next });
                          onDone();
                        } catch (err) { setErr(String(err)); }
                      }}
                    />
                    <BotPortrait role={b.name} size={20} />
                    <span className="truncate">{b.name}</span>
                  </label>
                );
              })}
            </div>
          </div>
        )}

        <div className="flex items-center justify-end pt-2">
          <button onClick={onClose} className="px-3 py-1.5 rounded-md text-text-muted text-sm hover:text-text">Close</button>
        </div>
      </div>
    </Modal>
  );
}


// ============================================================
// Tiny shared helpers
// ============================================================

function Field({ label, hint, children }: { label: string; hint?: string; children: React.ReactNode }) {
  return (
    <div>
      <div className="text-xs text-text-muted mb-1">{label}</div>
      {children}
      {hint && <div className="text-[11px] text-text-dim mt-1">{hint}</div>}
    </div>
  );
}

function Modal({ title, onClose, children }: { title: string; onClose: () => void; children: React.ReactNode }) {
  return (
    <div className="fixed inset-0 z-50 bg-black/60 backdrop-blur-sm grid place-items-center p-4" onClick={onClose}>
      <div
        className="w-full max-w-2xl max-h-[85vh] overflow-y-auto rounded-2xl border border-[var(--border)] bg-bg p-6 shadow-2xl"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center justify-between mb-4">
          <div className="text-lg font-semibold">{title}</div>
          <button onClick={onClose} className="text-text-muted hover:text-text text-xl leading-none">×</button>
        </div>
        {children}
      </div>
    </div>
  );
}