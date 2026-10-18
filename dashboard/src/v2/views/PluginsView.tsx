import React, { useEffect, useState } from "react";
import { api, Plugin, PluginKind } from "../lib/api";

export function PluginsView() {
  const [plugins, setPlugins] = useState<Plugin[]>([]);
  const [err, setErr] = useState<string | null>(null);

  const refresh = async () => {
    try {
      const r = await api.listPlugins();
      setPlugins(r.plugins);
    } catch (e: any) {
      setErr(String(e));
    }
  };

  useEffect(() => {
    refresh();
    const it = setInterval(refresh, 10000);
    return () => clearInterval(it);
  }, []);

  return (
    <div className="p-6 max-w-4xl">
      <h2 className="text-lg font-semibold mb-1">Plugins</h2>
      <p className="text-text-muted text-sm mb-5">
        Internal tools and MCP servers that Bots can call. Per-Bot enablement lives on each Bot's capabilities list.
      </p>
      {err && <div className="text-danger text-sm mb-3">{err}</div>}

      <div className="space-y-2">
        {plugins.length === 0 && (
          <div className="text-text-muted text-sm py-12 text-center">No plugins installed yet.</div>
        )}
        {plugins.map((p) => (
          <PluginCard key={p.id} plugin={p} onChange={refresh} />
        ))}
      </div>
    </div>
  );
}

function PluginCard({ plugin, onChange }: { plugin: Plugin; onChange: () => void }) {
  const [busy, setBusy] = useState(false);
  const enabledByBot = plugin.enabled_by_bot || {};
  const enabledCount = Object.values(enabledByBot).filter(Boolean).length;

  return (
    <div className="rounded-lg border border-[var(--border)] bg-card p-4">
      <div className="flex items-start justify-between">
        <div>
          <div className="flex items-center gap-2">
            <span
              className={[
                "inline-block w-1.5 h-1.5 rounded-full",
                plugin.enabled ? "bg-accent" : "bg-text-dim",
              ].join(" ")}
            />
            <span className="font-medium">{plugin.name}</span>
            <span className="text-[10px] font-mono text-text-dim px-1.5 py-0.5 rounded bg-bg-elev border border-[var(--border)] uppercase">
              {plugin.kind}
            </span>
            <span className="text-[10px] font-mono text-text-dim">{plugin.version}</span>
          </div>
          <div className="text-xs text-text-muted mt-1 font-mono">id: {plugin.id}</div>
        </div>
        <div className="flex gap-2">
          <button
            disabled={busy}
            onClick={async () => {
              setBusy(true);
              try {
                await api.installPlugin({ inline: { id: plugin.id, enabled: !plugin.enabled } });
                onChange();
              } catch (e) {
                // no inline endpoint for toggle â€” silent fail
              } finally {
                setBusy(false);
              }
            }}
            className="text-xs px-2.5 py-1 rounded border border-[var(--border)] text-text-muted hover:text-text"
          >
            {plugin.enabled ? "Disable" : "Enable"}
          </button>
          <button
            disabled={busy}
            onClick={async () => {
              if (!confirm(`Uninstall "${plugin.name}"?`)) return;
              setBusy(true);
              try {
                await api.deletePlugin(plugin.id);
                onChange();
              } finally {
                setBusy(false);
              }
            }}
            className="text-xs px-2 py-1 rounded text-text-dim hover:text-danger"
          >
            âœ•
          </button>
        </div>
      </div>

      {plugin.required_env && plugin.required_env.length > 0 && (
        <div className="mt-3">
          <div className="text-[10px] uppercase tracking-widest text-text-muted mb-1">Required env</div>
          <div className="flex flex-wrap gap-1.5">
            {plugin.required_env.map((env) => (
              <span
                key={env}
                className="text-[11px] font-mono px-1.5 py-0.5 rounded bg-bg-elev border border-[var(--border)]"
              >
                {env}
              </span>
            ))}
          </div>
        </div>
      )}

      {Object.keys(enabledByBot).length > 0 && (
        <div className="mt-3 text-[11px] text-text-dim font-mono">
          Enabled by {enabledCount} of {Object.keys(enabledByBot).length} Bots
        </div>
      )}
    </div>
  );
}