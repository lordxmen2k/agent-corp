import React, { useEffect, useState } from "react";
import { api, Bot, Thread, ThinkingMode } from "../lib/api";

const STATE_COLOR: Record<string, string> = {
  open: "text-accent",
  awaiting_user: "text-amber",
  awaiting_bot: "text-cyan",
  done: "text-text-muted",
  abandoned: "text-danger",
};

function fmtRel(t: number) {
  const s = Math.max(0, Date.now() / 1000 - t);
  if (s < 60) return `${Math.floor(s)}s ago`;
  if (s < 3600) return `${Math.floor(s / 60)}m ago`;
  if (s < 86400) return `${Math.floor(s / 3600)}h ago`;
  return `${Math.floor(s / 86400)}d ago`;
}

export function ThreadsView() {
  const [threads, setThreads] = useState<Thread[]>([]);
  const [bots, setBots] = useState<Bot[]>([]);
  const [selected, setSelected] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [showNew, setShowNew] = useState(false);

  const refresh = async () => {
    try {
      const [t, b] = await Promise.all([api.listThreads(), api.listBots()]);
      setThreads(t.threads);
      setBots(b.bots);
      if (!selected && t.threads.length) setSelected(t.threads[0].id);
    } catch (e: any) {
      setErr(String(e));
    }
  };

  useEffect(() => {
    refresh();
    const it = setInterval(refresh, 5000);
    return () => clearInterval(it);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const sel = threads.find((t) => t.id === selected) || null;

  return (
    <div className="h-full flex">
      <div className="w-96 border-r border-[var(--border)] flex flex-col">
        <div className="px-5 py-4 border-b border-[var(--border)] flex items-center justify-between">
          <h2 className="text-sm font-medium">Threads</h2>
          <button
            onClick={() => setShowNew(true)}
            className="text-xs px-3 py-1.5 rounded-md bg-accent text-bg hover:bg-accent/90 transition-colors"
          >
            + New
          </button>
        </div>
        <div className="flex-1 overflow-y-auto">
          {threads.length === 0 && (
            <div className="p-6 text-text-muted text-sm text-center">No threads yet.</div>
          )}
          {threads.map((t) => (
            <button
              key={t.id}
              onClick={() => setSelected(t.id)}
              className={[
                "w-full text-left px-5 py-3 border-b border-[var(--border)] transition-colors",
                selected === t.id ? "bg-accent-soft" : "hover:bg-card",
              ].join(" ")}
            >
              <div className="flex items-center justify-between">
                <span className="font-medium text-sm truncate">{t.title}</span>
                <span className={`text-[10px] font-mono ${STATE_COLOR[t.state] || "text-text-muted"}`}>
                  {t.state}
                </span>
              </div>
              <div className="flex items-center justify-between mt-1 text-[11px] text-text-dim">
                <span className="truncate">
                  {t.assigned_bots.length === 0 ? "unassigned" : t.assigned_bots.join(", ")}
                </span>
                <span>{fmtRel(t.updated_at)}</span>
              </div>
            </button>
          ))}
        </div>
      </div>

      <div className="flex-1 overflow-y-auto">
        {err && <div className="m-5 text-danger text-sm">{err}</div>}
        {showNew && (
          <NewThreadDialog
            bots={bots}
            onClose={() => setShowNew(false)}
            onCreated={(id) => {
              setShowNew(false);
              setSelected(id);
              refresh();
            }}
          />
        )}
        {sel && !showNew && <ThreadDetail thread={sel} />}
      </div>
    </div>
  );
}

function NewThreadDialog({ bots, onClose, onCreated }: { bots: Bot[]; onClose: () => void; onCreated: (id: string) => void }) {
  const [title, setTitle] = useState("");
  const [assigned, setAssigned] = useState<string[]>(bots.length ? [bots[0].id] : []);
  const [thinking, setThinking] = useState<ThinkingMode | "inherit_from_bot">("inherit_from_bot");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  const create = async () => {
    if (!title.trim()) {
      setErr("Title is required");
      return;
    }
    setBusy(true);
    try {
      const r = await api.openThread({ title: title.trim(), assigned_bots: assigned, thinking_mode_override: thinking });
      onCreated(r.id);
    } catch (e: any) {
      setErr(String(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="p-6 max-w-xl">
      <h2 className="text-lg font-semibold mb-4">New thread</h2>
      {err && <div className="text-danger text-sm mb-3">{err}</div>}
      <label className="block text-xs uppercase tracking-widest text-text-muted mb-1">Title</label>
      <input
        value={title}
        onChange={(e) => setTitle(e.target.value)}
        placeholder="What should this thread be about?"
        className="w-full bg-card border border-[var(--border)] rounded-md px-3 py-2 text-sm focus:outline-none focus:border-accent/40 mb-4"
        autoFocus
      />
      <label className="block text-xs uppercase tracking-widest text-text-muted mb-1">Assigned bots</label>
      <div className="space-y-1.5 mb-4">
        {bots.map((b) => (
          <label key={b.id} className="flex items-center gap-2 text-sm">
            <input
              type="checkbox"
              checked={assigned.includes(b.id)}
              onChange={(e) =>
                setAssigned(e.target.checked ? [...assigned, b.id] : assigned.filter((x) => x !== b.id))
              }
              className="accent-accent"
            />
            <span>{b.name}</span>
            <span className="text-text-dim text-xs font-mono">{b.kind}</span>
          </label>
        ))}
      </div>
      <label className="block text-xs uppercase tracking-widest text-text-muted mb-1">Thinking mode (this thread)</label>
      <div className="flex gap-2 mb-5">
        {(["inherit_from_bot", "auto", "always", "off"] as const).map((m) => (
          <button
            key={m}
            onClick={() => setThinking(m)}
            className={[
              "px-3 py-1.5 rounded-md text-sm border transition-colors",
              thinking === m
                ? "border-accent/60 bg-accent-soft text-accent"
                : "border-[var(--border)] bg-card text-text-muted hover:text-text",
            ].join(" ")}
          >
            {m}
          </button>
        ))}
      </div>
      <div className="flex gap-3">
        <button
          onClick={create}
          disabled={busy}
          className="px-4 py-2 rounded-md bg-accent text-bg font-medium text-sm hover:bg-accent/90 disabled:opacity-50"
        >
          {busy ? "Creatingâ€¦" : "Create"}
        </button>
        <button onClick={onClose} className="px-4 py-2 rounded-md border border-[var(--border)] text-text-muted text-sm">
          Cancel
        </button>
      </div>
    </div>
  );
}

function ThreadDetail({ thread }: { thread: Thread }) {
  const [live, setLive] = useState<any>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const refresh = async () => {
    try {
      const l = await api.threadLive(thread.id);
      setLive(l);
    } catch (e: any) {
      setErr(String(e));
    }
  };

  useEffect(() => {
    refresh();
    const it = setInterval(refresh, 3000);
    return () => clearInterval(it);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [thread.id]);

  const dispatch = async () => {
    setBusy(true);
    setErr(null);
    try {
      await api.dispatchThread(thread.id);
      await refresh();
    } catch (e: any) {
      setErr(String(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="p-6 max-w-3xl">
      <h2 className="text-xl font-semibold tracking-tight">{thread.title}</h2>
      <div className="flex items-center gap-3 mt-2 text-xs font-mono text-text-dim">
        <span className={STATE_COLOR[thread.state] || "text-text-muted"}>{thread.state}</span>
        <span>Â·</span>
        <span>{thread.kind}</span>
        <span>Â·</span>
        <span>thinking: {thread.thinking_mode_override}</span>
      </div>

      {thread.assigned_bots.length > 0 && (
        <div className="mt-4">
          <div className="text-xs uppercase tracking-widest text-text-muted mb-1">Assigned</div>
          <div className="flex flex-wrap gap-2">
            {thread.assigned_bots.map((b) => (
              <span key={b} className="px-2 py-0.5 rounded-md bg-card border border-[var(--border)] text-xs font-mono">
                {b}
              </span>
            ))}
          </div>
        </div>
      )}

      {err && <div className="mt-4 text-danger text-sm">{err}</div>}

      <div className="mt-6 flex gap-3">
        {!thread.assigned_bots.includes(`legacy:${(live?.legacy_job_id || "").slice(0, 12)}`) && (
          <button
            disabled={busy || thread.state === "done"}
            onClick={dispatch}
            className="px-4 py-2 rounded-md bg-accent text-bg font-medium text-sm hover:bg-accent/90 disabled:opacity-50"
          >
            {busy ? "Dispatchingâ€¦" : "Dispatch â†’ runtime"}
          </button>
        )}
      </div>

      {live && (
        <section className="mt-7 p-4 rounded-lg border border-[var(--border)] bg-card font-mono text-xs">
          <div className="text-text-muted mb-2 text-[10px] uppercase tracking-widest">Live</div>
          <pre className="whitespace-pre-wrap break-all text-text">
{JSON.stringify(live, null, 2)}
          </pre>
        </section>
      )}
    </div>
  );
}